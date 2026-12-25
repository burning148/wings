"""Spec 1A-T6（#63）通用检查点保护集、分片 TTL 清理矩阵与 CLI 真实 PostgreSQL 集成测试。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.api.probes import ReadinessCheckResult, ReadinessReport
from wings.api.worker import run_worker_runtime
from wings.platform.agent_runtime import maintenance as maintenance_module
from wings.platform.agent_runtime import (
    prune_expired_checkpoints,
    prune_expired_run_stream_events,
    run_ttl_cleanup,
)
from wings.platform.jobs import SingleLeaderPeriodicScheduler

DEFAULT_T6_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t6"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
BACKEND_DIR = Path(__file__).resolve().parents[1]


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_T6_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")


def _clean_runtime_and_checkpoints(sync_dsn: str) -> None:
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        for tbl in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            conn.execute(f"DELETE FROM langgraph.{tbl}")
        for tbl in (
            "run_stream_events",
            "active_thread_runs",
            "platform_background_jobs",
            "approval_requests",
            "disposition_plans",
            "work_thread_messages",
            "staff_thread_states",
            "work_threads",
        ):
            conn.execute(f"DELETE FROM public.{tbl}")


def _insert_checkpoint_row(
    conn: psycopg.Connection[Any],
    *,
    thread_id: str,
    checkpoint_id: str,
    ts: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO langgraph.checkpoints (
            thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
            type, checkpoint, metadata
        )
        VALUES (%s, '', %s, NULL, 'msgpack', jsonb_build_object('ts', %s::text), '{}'::jsonb)
        """,
        (thread_id, checkpoint_id, ts.astimezone(UTC).isoformat()),
    )
    conn.execute(
        """
        INSERT INTO langgraph.checkpoint_blobs (
            thread_id, checkpoint_ns, channel, version, type, blob
        )
        VALUES (%s, '', 'ch', '1', 'bytes', %s)
        """,
        (thread_id, b"blob-data"),
    )
    conn.execute(
        """
        INSERT INTO langgraph.checkpoint_writes (
            thread_id, checkpoint_ns, checkpoint_id, task_id, idx,
            channel, type, blob
        )
        VALUES (%s, '', %s, 'task-1', 0, 'ch', 'bytes', %s)
        """,
        (thread_id, checkpoint_id, b"write-data"),
    )


def _insert_pending_approval(
    conn: psycopg.Connection[Any],
    *,
    entity_type: str,
    entity_id: str,
    turn_no: int,
    now: datetime,
) -> None:
    suffix = uuid.uuid4().hex[:8]
    plan_id = f"DP-T6-{suffix}"
    appr_id = f"AR-T6-{suffix}"
    conn.execute(
        """
        INSERT INTO public.disposition_plans (
            id, entity_type, entity_id, turn_no, risk_level, intent,
            summary, proposed_reply, evidence_citations, reconcile_action,
            guardrail_reasons, auto_closable, idempotency_key, created_at
        )
        VALUES (
            %s, %s, %s, %s, 'medium', 't6_test',
            'summary', 'reply', '[]'::jsonb, NULL,
            '[]'::jsonb, false, %s, %s
        )
        """,
        (plan_id, entity_type, entity_id, turn_no, f"dp-key-{suffix}", now),
    )
    conn.execute(
        """
        INSERT INTO public.approval_requests (
            id, entity_type, entity_id, turn_no, disposition_plan_id,
            status, risk_level, assigned_role, due_at, guardrail_reasons,
            has_new_pending_message, idempotency_key, created_at, updated_at
        )
        VALUES (
            %s, %s, %s, %s, %s,
            'pending', 'medium', 'CaseSpecialist', %s, '[]'::jsonb,
            false, %s, %s, %s
        )
        """,
        (
            appr_id,
            entity_type,
            entity_id,
            turn_no,
            plan_id,
            now + timedelta(hours=72),
            f"ar-key-{suffix}",
            now,
            now,
        ),
    )


@pytest_asyncio.fixture(scope="module")
async def t6_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield db_url, factory
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def _reset_tables(t6_db: tuple[str, async_sessionmaker[AsyncSession]]) -> None:
    db_url, _ = t6_db
    _clean_runtime_and_checkpoints(to_sync_psycopg_dsn(db_url))


def test_generic_approval_and_active_run_protection_without_hardcoded_regex(
    t6_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证任意 entity_type 的未终结审批单与活跃运行租约零误删，且过期终态全量删除。"""
    db_url, _ = t6_db
    sync_dsn = to_sync_psycopg_dsn(db_url)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    old_ts = now - timedelta(days=10)
    recent_ts = now - timedelta(days=3)

    # 需要被保护的线程
    thr_tkt_pending = "ticket:TKT-P1:turn:1"
    thr_cr_pending = "compliance_review:CR-P1:turn:1"
    thr_sr_pending_turn2 = "settlement_reconciliation:SR-P1:turn:2"
    thr_sr_pending_camel = "SettlementReconciliation:SR-P2"
    thr_custom_pending = "custom_plugin:CP-P1:turn:1"
    thr_wt_pending = "wt-pending-appr-1"
    thr_wt_linked_sr = "settlementreconciliation-SR-LINKED-1"
    thr_active_running = "wt-active-run-1"
    thr_active_reserved = "custom_plugin:CP-RES:turn:1"
    thr_active_cancelling = "ticket:TKT-CANCEL:turn:1"

    # 过期终态线程（必须删除）
    thr_sr_old_turn1 = "settlement_reconciliation:SR-P1:turn:1"
    thr_custom_old = "custom_plugin:CP-OLD:turn:1"
    thr_wt_old = "wt-expired-terminal-1"
    thr_tkt_old = "ticket:TKT-OLD:turn:1"
    thr_cr_old = "compliance_review:CR-OLD:turn:1"

    # 未满 7 天的近期终态线程（必须保留）
    thr_recent_custom = "custom_plugin:CP-RECENT:turn:1"

    protected_threads = [
        thr_tkt_pending,
        thr_cr_pending,
        thr_sr_pending_turn2,
        thr_sr_pending_camel,
        thr_custom_pending,
        thr_wt_pending,
        thr_wt_linked_sr,
        thr_active_running,
        thr_active_reserved,
        thr_active_cancelling,
    ]
    expired_threads = [
        thr_sr_old_turn1,
        thr_custom_old,
        thr_wt_old,
        thr_tkt_old,
        thr_cr_old,
    ]

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        for idx, tid in enumerate(protected_threads):
            _insert_checkpoint_row(conn, thread_id=tid, checkpoint_id=f"cp-prot-{idx}", ts=old_ts)
        for idx, tid in enumerate(expired_threads):
            _insert_checkpoint_row(conn, thread_id=tid, checkpoint_id=f"cp-exp-{idx}", ts=old_ts)
        _insert_checkpoint_row(
            conn, thread_id=thr_recent_custom, checkpoint_id="cp-rec-1", ts=recent_ts
        )

        # 未终结审批单（覆盖多种未来垂直插件）
        _insert_pending_approval(conn, entity_type="Ticket", entity_id="TKT-P1", turn_no=1, now=now)
        _insert_pending_approval(
            conn, entity_type="ComplianceReview", entity_id="CR-P1", turn_no=1, now=now
        )
        _insert_pending_approval(
            conn,
            entity_type="SettlementReconciliation",
            entity_id="SR-P1",
            turn_no=2,
            now=now,
        )
        _insert_pending_approval(
            conn,
            entity_type="SettlementReconciliation",
            entity_id="SR-P2",
            turn_no=1,
            now=now,
        )
        _insert_pending_approval(
            conn, entity_type="CustomPlugin", entity_id="CP-P1", turn_no=1, now=now
        )
        _insert_pending_approval(
            conn, entity_type="WorkThread", entity_id=thr_wt_pending, turn_no=1, now=now
        )

        # 通过 work_threads 关联到 pending approval 的 WorkThread ID
        conn.execute(
            """
            INSERT INTO public.work_threads (
                id, category, entity_type, entity_id, title, subtitle,
                status, risk_level, created_at, updated_at
            )
            VALUES (
                %s, 'Copilot', 'SettlementReconciliation', 'SR-LINKED-1',
                'linked', 'sub', 'pending', 'medium', %s, %s
            )
            """,
            (thr_wt_linked_sr, old_ts, old_ts),
        )
        _insert_pending_approval(
            conn,
            entity_type="SettlementReconciliation",
            entity_id="SR-LINKED-1",
            turn_no=1,
            now=now,
        )

        # 三态活跃运行租约
        for idx, (status_val, tid) in enumerate(
            [
                ("running", thr_active_running),
                ("reserved", thr_active_reserved),
                ("cancelling", thr_active_cancelling),
            ]
        ):
            conn.execute(
                """
                INSERT INTO public.active_thread_runs (
                    run_id, thread_id, staff_id, worker_id, status,
                    cancel_requested, heartbeat_at, created_at, updated_at
                )
                VALUES (%s, %s, 'staff-1', 'w-1', %s, %s, %s, %s, %s)
                """,
                (
                    f"run-act-{idx}",
                    tid,
                    status_val,
                    status_val == "cancelling",
                    now,
                    old_ts,
                    now,
                ),
            )

        # 记录 public 业务与审计表快照，校验零写副作用
        snapshot_tables = (
            "approval_requests",
            "disposition_plans",
            "work_threads",
            "active_thread_runs",
            "audit_events",
            "agent_run_traces",
        )
        counts_before = {
            tbl: int(conn.execute(f"SELECT COUNT(*) FROM public.{tbl}").fetchone()[0])  # type: ignore[index]
            for tbl in snapshot_tables
        }

    report = prune_expired_checkpoints(
        db_url,
        older_than_days=7,
        dry_run=False,
        now_utc=now,
    )

    assert set(report.pruned_threads) == set(expired_threads)
    assert set(report.preserved_active_threads) == set(protected_threads)
    assert report.preserved_recent_threads == [thr_recent_custom]
    assert report.deleted_checkpoints == len(expired_threads)
    assert report.deleted_blobs == len(expired_threads)
    assert report.deleted_writes == len(expired_threads)

    with psycopg.connect(sync_dsn) as conn:
        for tbl in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            rem_exp = conn.execute(
                f"SELECT COUNT(*) FROM langgraph.{tbl} WHERE thread_id = ANY(%s)",
                (expired_threads,),
            ).fetchone()
            assert rem_exp is not None and rem_exp[0] == 0

            rem_prot = conn.execute(
                f"SELECT COUNT(*) FROM langgraph.{tbl} WHERE thread_id = ANY(%s)",
                (protected_threads,),
            ).fetchone()
            assert rem_prot is not None and rem_prot[0] == len(protected_threads)

        counts_after = {
            tbl: int(conn.execute(f"SELECT COUNT(*) FROM public.{tbl}").fetchone()[0])  # type: ignore[index]
            for tbl in snapshot_tables
        }
        assert counts_after == counts_before


def test_prune_rechecks_after_lock_and_preserves_newly_written_checkpoint(
    t6_db: tuple[str, async_sessionmaker[AsyncSession]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """扫描后、加锁前新写入的近期检查点必须在删除前被复查保留。"""
    db_url, _ = t6_db
    sync_dsn = to_sync_psycopg_dsn(db_url)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    old_ts = now - timedelta(days=10)
    recent_ts = now - timedelta(days=1)
    thread_id = "custom_plugin:CP-RACE:turn:1"

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        _insert_checkpoint_row(
            conn,
            thread_id=thread_id,
            checkpoint_id="cp-race-old",
            ts=old_ts,
        )

    original_table_exists = maintenance_module._table_exists  # pyright: ignore[reportPrivateUsage]
    injected = False

    def _inject_new_checkpoint_before_lock(
        conn: psycopg.Connection[Any],
        schema: str,
        table: str,
    ) -> bool:
        nonlocal injected
        exists = original_table_exists(conn, schema, table)
        if table == "checkpoint_writes" and not injected:
            injected = True
            with psycopg.connect(sync_dsn, autocommit=True) as writer:
                writer.execute(
                    """
                    INSERT INTO langgraph.checkpoints (
                        thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                        type, checkpoint, metadata
                    )
                    VALUES (
                        %s, '', %s, NULL, 'msgpack',
                        jsonb_build_object('ts', %s::text), '{}'::jsonb
                    )
                    """,
                    (thread_id, "cp-race-new", recent_ts.isoformat()),
                )
        return exists

    monkeypatch.setattr(
        maintenance_module,
        "_table_exists",
        _inject_new_checkpoint_before_lock,
    )

    report = prune_expired_checkpoints(
        db_url,
        older_than_days=7,
        dry_run=False,
        now_utc=now,
    )

    assert injected is True
    assert report.pruned_threads == []
    assert report.preserved_recent_threads == [thread_id]
    assert report.deleted_checkpoints == 0
    assert report.deleted_blobs == 0
    assert report.deleted_writes == 0

    with psycopg.connect(sync_dsn) as conn:
        checkpoint_ids = {
            str(row[0])
            for row in conn.execute(
                "SELECT checkpoint_id FROM langgraph.checkpoints WHERE thread_id = %s",
                (thread_id,),
            ).fetchall()
        }
        assert checkpoint_ids == {"cp-race-old", "cp-race-new"}


def test_events_ttl_cleanup_deletes_over_5000_rows_in_batches_and_protects_active_runs(
    t6_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证 >5,000 行终态事件流按 5,000 行/批分片删除，且零误删活跃运行或未过期事件。"""
    db_url, _ = t6_db
    sync_dsn = to_sync_psycopg_dsn(db_url)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    expired_ts = now - timedelta(hours=25)
    recent_ts = now - timedelta(hours=12)

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        # 活跃运行（即便事件超过 25h，也绝不可删除）
        conn.execute(
            """
            INSERT INTO public.active_thread_runs (
                run_id, thread_id, staff_id, worker_id, status,
                cancel_requested, heartbeat_at, created_at, updated_at
            )
            VALUES ('run-live-1', 'wt-live-1', 'staff-1', 'w-1', 'running', false, %s, %s, %s)
            """,
            (now, expired_ts, now),
        )
        # 终态运行
        conn.execute(
            """
            INSERT INTO public.active_thread_runs (
                run_id, thread_id, staff_id, worker_id, status,
                cancel_requested, heartbeat_at, created_at, updated_at, finished_at
            )
            VALUES (
                'run-term-1', 'wt-term-1', 'staff-1', 'w-1', 'completed',
                false, %s, %s, %s, %s
            )
            """,
            (expired_ts, expired_ts, expired_ts, expired_ts),
        )

        # 5,250 条过期终态事件
        conn.execute(
            """
            INSERT INTO public.run_stream_events (
                run_id, seq, thread_id, event_type, payload_json, created_at
            )
            SELECT
                'run-term-1',
                g,
                'wt-term-1',
                'delta',
                '{"type":"delta","text":"x"}'::jsonb,
                %s
            FROM generate_series(1, 5250) AS g
            """,
            (expired_ts,),
        )
        # 10 条过期但属活跃运行的事件
        conn.execute(
            """
            INSERT INTO public.run_stream_events (
                run_id, seq, thread_id, event_type, payload_json, created_at
            )
            SELECT
                'run-live-1',
                g,
                'wt-live-1',
                'delta',
                '{"type":"delta","text":"keep"}'::jsonb,
                %s
            FROM generate_series(1, 10) AS g
            """,
            (expired_ts,),
        )
        # 5 条未过期（12h 前）的终态事件
        conn.execute(
            """
            INSERT INTO public.run_stream_events (
                run_id, seq, thread_id, event_type, payload_json, created_at
            )
            SELECT
                'run-term-1',
                g,
                'wt-term-1',
                'delta',
                '{"type":"delta","text":"recent"}'::jsonb,
                %s
            FROM generate_series(5251, 5255) AS g
            """,
            (recent_ts,),
        )

    dry_report = prune_expired_run_stream_events(
        db_url,
        older_than_hours=24.0,
        batch_size=5000,
        dry_run=True,
        now_utc=now,
    )
    assert dry_report.dry_run is True
    assert dry_report.deleted_rows == 5250
    assert dry_report.batches == 2

    real_report = prune_expired_run_stream_events(
        db_url,
        older_than_hours=24.0,
        batch_size=5000,
        dry_run=False,
        now_utc=now,
    )
    assert real_report.dry_run is False
    assert real_report.deleted_rows == 5250
    assert real_report.batches == 2

    with psycopg.connect(sync_dsn) as conn:
        live_cnt = conn.execute(
            "SELECT COUNT(*) FROM public.run_stream_events WHERE run_id = 'run-live-1'"
        ).fetchone()
        recent_cnt = conn.execute(
            "SELECT COUNT(*) FROM public.run_stream_events WHERE run_id = 'run-term-1'"
        ).fetchone()
        assert live_cnt is not None and live_cnt[0] == 10
        assert recent_cnt is not None and recent_cnt[0] == 5


def test_tiered_ttl_cleanup_matrix_and_cli_json_reports(
    t6_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证 7d 租约 / 24h 事件 / 7d 已完成作业 / 30d 死信作业 / 7d 检查点分级 TTL 与 CLI。"""
    db_url, _ = t6_db
    sync_dsn = to_sync_psycopg_dsn(db_url)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        # 租约：8d 终态删、6d 终态留、30d 活跃留
        for run_id, status_val, fin_at in [
            ("lease-exp-8d", "completed", now - timedelta(days=8)),
            ("lease-exp-crashed", "worker_crashed", now - timedelta(days=9)),
            ("lease-keep-6d", "stopped", now - timedelta(days=6)),
            ("lease-keep-active", "running", None),
        ]:
            created = now - timedelta(days=30)
            conn.execute(
                """
                INSERT INTO public.active_thread_runs (
                    run_id, thread_id, staff_id, worker_id, status,
                    cancel_requested, heartbeat_at, created_at, updated_at, finished_at
                )
                VALUES (%s, %s, 'staff-1', 'w-1', %s, false, %s, %s, %s, %s)
                """,
                (run_id, f"thr-{run_id}", status_val, now, created, fin_at or now, fin_at),
            )

        # 事件：25h 终态删、23h 终态留
        conn.execute(
            """
            INSERT INTO public.run_stream_events (
                run_id, seq, thread_id, event_type, payload_json, created_at
            )
            VALUES
                ('lease-keep-6d', 1, 'thr-lease-keep-6d', 'done', '{}'::jsonb, %s),
                ('lease-keep-6d', 2, 'thr-lease-keep-6d', 'done', '{}'::jsonb, %s)
            """,
            (now - timedelta(hours=25), now - timedelta(hours=23)),
        )

        # 后台作业：completed 8d 删 / 6d 留；dead_letter 31d 删 / 29d 留；pending/running 60d 留
        jobs = [
            ("job-comp-8d", "completed", now - timedelta(days=8), None),
            ("job-comp-6d", "completed", now - timedelta(days=6), None),
            ("job-dl-31d", "dead_letter", None, now - timedelta(days=31)),
            ("job-dl-29d", "dead_letter", None, now - timedelta(days=29)),
            ("job-pend-60d", "pending", None, None),
            ("job-run-60d", "running", None, None),
        ]
        for jid, st, comp_at, dl_at in jobs:
            old = now - timedelta(days=60)
            conn.execute(
                """
                INSERT INTO public.platform_background_jobs (
                    id, job_type, payload, status, attempts, max_attempts,
                    available_at, completed_at, dead_lettered_at, created_at, updated_at
                )
                VALUES (%s, 'title_gen', '{}'::jsonb, %s, 1, 3, %s, %s, %s, %s, %s)
                """,
                (jid, st, old, comp_at, dl_at, old, comp_at or dl_at or old),
            )

        # 检查点：8d 删 / 6d 留
        _insert_checkpoint_row(
            conn,
            thread_id="custom_plugin:EXP:turn:1",
            checkpoint_id="c1",
            ts=now - timedelta(days=8),
        )
        _insert_checkpoint_row(
            conn,
            thread_id="custom_plugin:REC:turn:1",
            checkpoint_id="c2",
            ts=now - timedelta(days=6),
        )

    # 先验证全量 dry-run
    dry_report = run_ttl_cleanup(db_url, dry_run=True, now_utc=now)
    assert dry_report.run_stream_events is not None
    assert dry_report.run_stream_events.deleted_rows == 1
    assert dry_report.active_thread_runs is not None
    assert dry_report.active_thread_runs.deleted_rows == 2
    assert dry_report.completed_jobs is not None
    assert dry_report.completed_jobs.deleted_rows == 1
    assert dry_report.dead_letter_jobs is not None
    assert dry_report.dead_letter_jobs.deleted_rows == 1
    assert dry_report.checkpoints is not None
    assert dry_report.checkpoints.deleted_checkpoints == 1

    # 验证真实执行
    real_report = run_ttl_cleanup(db_url, dry_run=False, now_utc=now)
    assert real_report.run_stream_events is not None
    assert real_report.run_stream_events.deleted_rows == 1
    assert real_report.active_thread_runs is not None
    assert real_report.active_thread_runs.deleted_rows == 2
    assert real_report.completed_jobs is not None
    assert real_report.completed_jobs.deleted_rows == 1
    assert real_report.dead_letter_jobs is not None
    assert real_report.dead_letter_jobs.deleted_rows == 1
    assert real_report.checkpoints is not None
    assert real_report.checkpoints.deleted_checkpoints == 1

    with psycopg.connect(sync_dsn) as conn:
        rem_leases = {
            r[0] for r in conn.execute("SELECT run_id FROM public.active_thread_runs").fetchall()
        }
        assert rem_leases == {"lease-keep-6d", "lease-keep-active"}

        rem_events = conn.execute("SELECT COUNT(*) FROM public.run_stream_events").fetchone()
        assert rem_events is not None and rem_events[0] == 1

        rem_jobs = {
            r[0] for r in conn.execute("SELECT id FROM public.platform_background_jobs").fetchall()
        }
        assert rem_jobs == {"job-comp-6d", "job-dl-29d", "job-pend-60d", "job-run-60d"}

        rem_cp = {
            r[0]
            for r in conn.execute("SELECT DISTINCT thread_id FROM langgraph.checkpoints").fetchall()
        }
        assert rem_cp == {"custom_plugin:REC:turn:1"}

    # 再清空后使用真实当前时钟插入一条 35 天前死信、一条 5 天前死信与一条 48h 前事件，
    # 验证 CLI 单项 + --dry-run + 全量 JSON 输出
    _clean_runtime_and_checkpoints(sync_dsn)
    now_real = datetime.now(tz=UTC)
    very_old = now_real - timedelta(days=35)
    recent_dl = now_real - timedelta(days=5)
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute(
            """
            INSERT INTO public.platform_background_jobs (
                id, job_type, payload, status, attempts, max_attempts,
                available_at, dead_lettered_at, created_at, updated_at
            )
            VALUES
                ('job-cli-dl', 'title_gen', '{}'::jsonb, 'dead_letter', 3, 3, %s, %s, %s, %s),
                ('job-cli-dl-keep', 'title_gen', '{}'::jsonb, 'dead_letter', 3, 3, %s, %s, %s, %s)
            """,
            (very_old, very_old, very_old, very_old, recent_dl, recent_dl, recent_dl, recent_dl),
        )
        conn.execute(
            """
            INSERT INTO public.run_stream_events (
                run_id, seq, thread_id, event_type, payload_json, created_at
            )
            VALUES ('cli-evt', 1, 'thr-cli', 'done', '{}'::jsonb, %s)
            """,
            (very_old,),
        )

    env = dict(os.environ)
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = f"{BACKEND_DIR / 'src'};{BACKEND_DIR.parent}"

    dry_cli = subprocess.run(
        [
            sys.executable,
            "-m",
            "wings.api.cli",
            "maintenance",
            "ttl-cleanup",
            "--dry-run",
            "--json",
        ],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_cli.returncode == 0, f"CLI dry-run failed: {dry_cli.stderr}"
    dry_json = json.loads(dry_cli.stdout)
    assert dry_json["dry_run"] is True
    assert dry_json["dead_letter_jobs"]["deleted_rows"] == 1
    assert dry_json["run_stream_events"]["deleted_rows"] == 1

    # 单项执行：仅清理 run_stream_events，不影响 dead_letter_jobs
    single_cli = subprocess.run(
        [
            sys.executable,
            "-m",
            "wings.api.cli",
            "maintenance",
            "ttl-cleanup",
            "--target",
            "run_stream_events",
            "--json",
        ],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert single_cli.returncode == 0, f"CLI single target failed: {single_cli.stderr}"
    single_json = json.loads(single_cli.stdout)
    assert single_json["targets"] == ["run_stream_events"]
    assert single_json["run_stream_events"]["deleted_rows"] == 1
    assert single_json["dead_letter_jobs"] is None

    with psycopg.connect(sync_dsn) as conn:
        rem_dl = conn.execute(
            "SELECT COUNT(*) FROM public.platform_background_jobs WHERE id = 'job-cli-dl'"
        ).fetchone()
        assert rem_dl is not None and rem_dl[0] == 1

    # 全量执行：清理剩余死信
    full_cli = subprocess.run(
        [
            sys.executable,
            "-m",
            "wings.api.cli",
            "maintenance",
            "ttl-cleanup",
            "--json",
        ],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert full_cli.returncode == 0, f"CLI full failed: {full_cli.stderr}"
    full_json = json.loads(full_cli.stdout)
    assert full_json["dead_letter_jobs"]["deleted_rows"] == 1

    with psycopg.connect(sync_dsn) as conn:
        rem_dl2 = conn.execute(
            "SELECT COUNT(*) FROM public.platform_background_jobs WHERE id = 'job-cli-dl'"
        ).fetchone()
        assert rem_dl2 is not None and rem_dl2[0] == 0


class _ReadyProbe:
    async def check(self) -> ReadinessReport:
        return ReadinessReport(
            ready=True,
            checks={"database": ReadinessCheckResult(ok=True, detail="ok")},
        )


@pytest.mark.asyncio
async def test_all_and_worker_roles_register_ttl_cleanup_periodic_task(
    t6_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证 app_role='all' 与 --role=worker 均在单活周期调度器上注册 ttl_cleanup。"""
    db_url, _ = t6_db
    settings_all = AppSettings(
        app_env="local",
        app_role="all",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        use_fake_provider=True,
        allow_single_provider_degraded=True,
        frontend_dist_dir=None,
    )
    app_all = create_app(
        settings=settings_all,
        readiness_probe=_ReadyProbe(),
        validate_gateway_on_startup=False,
    )
    async with app_all.router.lifespan_context(app_all):
        scheduler = app_all.state.periodic_scheduler
        assert scheduler is not None
        assert "ttl_cleanup" in scheduler.registered_task_names

    registered_in_worker: list[str] = []
    stop_event = asyncio.Event()

    def _inspect_worker(
        _queue: Any,
        scheduler: SingleLeaderPeriodicScheduler,
        _cpu_pool: Any,
    ) -> None:
        registered_in_worker.extend(scheduler.registered_task_names)
        stop_event.set()

    settings_worker = AppSettings(
        app_env="local",
        app_role="worker",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        use_fake_provider=True,
        allow_single_provider_degraded=True,
        frontend_dist_dir=None,
    )
    await run_worker_runtime(
        settings_worker,
        stop_event=stop_event,
        configure_runtime=_inspect_worker,
        validate_gateway_on_startup=False,
    )
    assert "ttl_cleanup" in registered_in_worker
