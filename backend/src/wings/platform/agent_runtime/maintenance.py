"""PostgreSQL 运行时分片 TTL 清理矩阵与通用检查点维护模块（ADR-0016）。

仅清理以下已超过保留阈值的终态或孤儿记录：
- `public.run_stream_events`：默认保留 24 小时，严格按 5,000 行/批分片删除与提交，
  绝不删除仍处于活跃运行态（`reserved`/`running`/`cancelling`）的事件；
- `public.active_thread_runs`：默认保留 7 天，绝不删除活跃租约；
- `public.platform_background_jobs`：`completed` 默认保留 7 天，`dead_letter` 默认保留 30 天，
  绝不删除 `pending` / `running` 作业；
- `langgraph` Schema 检查点（`checkpoints`、`checkpoint_blobs`、`checkpoint_writes`）：
  默认保留 7 天，仅基于只读通用保护集（全部未终结 `approval_requests`、未终结业务处置记录
  与全部活跃 `active_thread_runs`）排除保护线程，绝不触碰 `public` 业务表与审计表写操作。
"""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import psycopg
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from wings.platform.agent_runtime.checkpointer import to_libpq_dsn

DEFAULT_RUN_LEASES_RETENTION_DAYS = 7
DEFAULT_RUN_STREAM_EVENTS_RETENTION_HOURS = 24.0
DEFAULT_COMPLETED_JOBS_RETENTION_DAYS = 7
DEFAULT_DEAD_LETTER_JOBS_RETENTION_DAYS = 30
DEFAULT_CHECKPOINTS_RETENTION_DAYS = 7
DEFAULT_RATE_LIMIT_BUCKETS_RETENTION_HOURS = 1.0
DEFAULT_EVENTS_DELETE_BATCH_SIZE = 5000

ACTIVE_RUN_STATUSES: tuple[str, ...] = ("reserved", "running", "cancelling")

TtlTarget = Literal[
    "run_stream_events",
    "active_thread_runs",
    "completed_jobs",
    "dead_letter_jobs",
    "rate_limit_buckets",
    "checkpoints",
]
ALL_TTL_TARGETS: tuple[TtlTarget, ...] = (
    "run_stream_events",
    "active_thread_runs",
    "completed_jobs",
    "dead_letter_jobs",
    "rate_limit_buckets",
    "checkpoints",
)

# 通用 `{entity_type}:{entity_id}` 或 `{entity_type}:{entity_id}:turn:{turn_no}` 解析模式，
# 不绑定任何具体业务实体名称，天然兼容未来任意垂直插件。
_GENERIC_ENTITY_THREAD_RE = re.compile(
    r"^(?P<entity_type>[A-Za-z][A-Za-z0-9_-]*):(?P<entity_id>[^:]+)(?::turn:(?P<turn_no>\d+))?$"
)


def _empty_str_list() -> list[str]:
    return []


def _normalize_entity_type(raw: str) -> str:
    """将 CamelCase / kebab-case / snake_case 实体类型名统一归一化为小写 snake_case。"""
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw.strip())
    normalized = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", normalized)
    return normalized.replace("-", "_").lower()


@dataclass(frozen=True)
class _CheckpointProtectionSet:
    """基于只读查询构建的通用检查点保护集。"""

    thread_ids: frozenset[str]
    entity_turns: frozenset[tuple[str, str, int]]
    entities: frozenset[tuple[str, str]]
    entity_level_only: frozenset[tuple[str, str]]


class PruneCheckpointsReport(BaseModel):
    """`langgraph` 检查点 TTL 清理运行的结构化摘要报告。"""

    model_config = ConfigDict(extra="forbid")

    schema_name: str
    older_than_days: int = Field(ge=0)
    cutoff_utc: datetime
    dry_run: bool
    inspected_threads: int = Field(ge=0)
    pruned_threads: list[str] = Field(default_factory=_empty_str_list)
    preserved_active_threads: list[str] = Field(default_factory=_empty_str_list)
    preserved_recent_threads: list[str] = Field(default_factory=_empty_str_list)
    deleted_checkpoints: int = Field(ge=0)
    deleted_blobs: int = Field(ge=0)
    deleted_writes: int = Field(ge=0)


class TableCleanupReport(BaseModel):
    """单张运行时表的 TTL 清理摘要报告。"""

    model_config = ConfigDict(extra="forbid")

    target: str
    cutoff_utc: datetime
    dry_run: bool
    deleted_rows: int = Field(ge=0)
    batches: int = Field(ge=0)
    batch_size: int | None = Field(default=None, ge=1)


class TtlCleanupReport(BaseModel):
    """全系统 TTL 清理矩阵的结构化汇总报告。"""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool
    executed_at_utc: datetime
    targets: list[TtlTarget]
    events_delete_batch_size: int = Field(ge=1)
    run_stream_events: TableCleanupReport | None = None
    active_thread_runs: TableCleanupReport | None = None
    completed_jobs: TableCleanupReport | None = None
    dead_letter_jobs: TableCleanupReport | None = None
    rate_limit_buckets: TableCleanupReport | None = None
    checkpoints: PruneCheckpointsReport | None = None


def _table_exists(conn: psycopg.Connection[Any], schema: str, table: str) -> bool:
    row = conn.execute(
        """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = %s AND table_name = %s
        LIMIT 1
        """,
        (schema, table),
    ).fetchone()
    return row is not None


def _column_exists(conn: psycopg.Connection[Any], schema: str, table: str, column: str) -> bool:
    row = conn.execute(
        """
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s AND column_name = %s
        LIMIT 1
        """,
        (schema, table, column),
    ).fetchone()
    return row is not None


def _load_protection_set(conn: psycopg.Connection[Any]) -> _CheckpointProtectionSet:
    """只读检查 `public` 表以构建通用检查点保护集（绝不执行任何写操作）。"""
    protected_thread_ids: set[str] = set()
    protected_entity_turns: set[tuple[str, str, int]] = set()
    protected_entities: set[tuple[str, str]] = set()
    entity_level_only: set[tuple[str, str]] = set()

    has_work_threads = _table_exists(conn, "public", "work_threads")
    has_approvals = _table_exists(conn, "public", "approval_requests")
    has_active_runs = _table_exists(conn, "public", "active_thread_runs")

    # 1. 全部未终结人工审批单（ApprovalRequest），兼容任意垂直插件 entity_type
    if has_approvals:
        for entity_type, entity_id, turn_no in conn.execute(
            """
            SELECT entity_type, entity_id, turn_no
            FROM public.approval_requests
            WHERE status = 'pending'
            """
        ).fetchall():
            et_norm = _normalize_entity_type(str(entity_type))
            eid = str(entity_id)
            tno = int(turn_no)
            protected_entity_turns.add((et_norm, eid, tno))
            protected_entities.add((et_norm, eid))
            # 兼容直接以 entity_id 作为 thread_id 的场景（如 WorkThread 审批单）
            protected_thread_ids.add(eid)

        if has_work_threads:
            for (wt_id,) in conn.execute(
                """
                SELECT wt.id
                FROM public.work_threads wt
                INNER JOIN public.approval_requests ar
                    ON wt.entity_type = ar.entity_type
                   AND wt.entity_id = ar.entity_id
                WHERE ar.status = 'pending'
                """
            ).fetchall():
                protected_thread_ids.add(str(wt_id))

    # 2. 未终结服务工单处置记录（Turn 级别保护）：
    # 只读查询、不依赖正则解析，用于兜底保护尚无审批单的 processing 记录。
    if _table_exists(conn, "public", "tickets"):
        for tid, turn_no, thread_id in conn.execute(
            """
            SELECT id, turn_no, thread_id
            FROM public.tickets
            WHERE status IN ('pending_approval', 'processing')
            """
        ).fetchall():
            if thread_id:
                protected_thread_ids.add(str(thread_id))
            tid_str = str(tid)
            protected_entity_turns.add(("ticket", tid_str, int(turn_no)))
            protected_entities.add(("ticket", tid_str))

    # 3. 未终结合规预审单处置记录（不可变单记录，实体级别保护）：
    # 同上，不依赖正则，兜底保护尚无 ApprovalRequest 的 processing 记录。
    if _table_exists(conn, "public", "compliance_reviews"):
        has_cr_thread_id = _column_exists(conn, "public", "compliance_reviews", "thread_id")
        if has_cr_thread_id:
            rows = conn.execute(
                """
                SELECT id, thread_id
                FROM public.compliance_reviews
                WHERE status IN ('pending_approval', 'processing')
                """
            ).fetchall()
            for cr_id, cr_thread_id in rows:
                cr_id_str = str(cr_id)
                protected_entities.add(("compliance_review", cr_id_str))
                entity_level_only.add(("compliance_review", cr_id_str))
                if cr_thread_id:
                    protected_thread_ids.add(str(cr_thread_id))
        else:
            for (cr_id,) in conn.execute(
                """
                SELECT id
                FROM public.compliance_reviews
                WHERE status IN ('pending_approval', 'processing')
                """
            ).fetchall():
                cr_id_str = str(cr_id)
                protected_entities.add(("compliance_review", cr_id_str))
                entity_level_only.add(("compliance_review", cr_id_str))

    # 4. 全部活跃运行租约（reserved / running / cancelling）
    if has_active_runs:
        for run_id, run_thread_id in conn.execute(
            """
            SELECT run_id, thread_id
            FROM public.active_thread_runs
            WHERE status = ANY(%s)
            """,
            (list(ACTIVE_RUN_STATUSES),),
        ).fetchall():
            if run_thread_id:
                protected_thread_ids.add(str(run_thread_id))
            if run_id:
                protected_thread_ids.add(str(run_id))

        if has_work_threads:
            for entity_type, entity_id in conn.execute(
                """
                SELECT wt.entity_type, wt.entity_id
                FROM public.work_threads wt
                INNER JOIN public.active_thread_runs atr
                    ON atr.thread_id = wt.id
                WHERE atr.status = ANY(%s)
                  AND wt.entity_type IS NOT NULL
                  AND wt.entity_id IS NOT NULL
                """,
                (list(ACTIVE_RUN_STATUSES),),
            ).fetchall():
                et_norm = _normalize_entity_type(str(entity_type))
                eid = str(entity_id)
                protected_entities.add((et_norm, eid))
                entity_level_only.add((et_norm, eid))

    return _CheckpointProtectionSet(
        thread_ids=frozenset(protected_thread_ids),
        entity_turns=frozenset(protected_entity_turns),
        entities=frozenset(protected_entities),
        entity_level_only=frozenset(entity_level_only),
    )


def _is_thread_protected(thread_id: str, protection: _CheckpointProtectionSet) -> bool:
    if thread_id in protection.thread_ids:
        return True

    match = _GENERIC_ENTITY_THREAD_RE.match(thread_id)
    if match is not None:
        et_norm = _normalize_entity_type(match.group("entity_type"))
        entity_id = match.group("entity_id")
        turn_raw = match.group("turn_no")
        if turn_raw is not None:
            turn_no = int(turn_raw)
            return (
                (et_norm, entity_id, turn_no) in protection.entity_turns
                or (et_norm, entity_id) in protection.entity_level_only
            )
        return (et_norm, entity_id) in protection.entities

    return False


def _normalize_ts(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _effective_now(now_utc: datetime | None) -> datetime:
    return (now_utc or datetime.now(tz=UTC)).astimezone(UTC)


def prune_expired_checkpoints(
    database_url: str,
    *,
    older_than_days: int = DEFAULT_CHECKPOINTS_RETENTION_DAYS,
    schema: str = "langgraph",
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> PruneCheckpointsReport:
    """清理 `langgraph` Schema 中已过期的终态线程，且绝不触及 `public` 业务表与审计表。"""
    if older_than_days < 0:
        raise ValueError("older_than_days must be >= 0")

    effective_now = _effective_now(now_utc)
    cutoff_utc = effective_now - timedelta(days=older_than_days)
    dsn = to_libpq_dsn(database_url)

    with psycopg.connect(dsn) as conn:
        if not _table_exists(conn, schema, "checkpoints"):
            return PruneCheckpointsReport(
                schema_name=schema,
                older_than_days=older_than_days,
                cutoff_utc=cutoff_utc,
                dry_run=dry_run,
                inspected_threads=0,
                deleted_checkpoints=0,
                deleted_blobs=0,
                deleted_writes=0,
            )

        protection = _load_protection_set(conn)

        thread_rows = conn.execute(
            sql.SQL(
                """
                SELECT
                    thread_id,
                    MAX(
                        CASE
                            WHEN checkpoint ? 'ts' AND checkpoint->>'ts' IS NOT NULL
                            THEN (checkpoint->>'ts')::timestamptz
                            ELSE NULL
                        END
                    ) AS latest_ts
                FROM {}.checkpoints
                GROUP BY thread_id
                ORDER BY thread_id
                """
            ).format(sql.Identifier(schema))
        ).fetchall()

        eligible_threads: list[str] = []
        preserved_active: list[str] = []
        preserved_recent: list[str] = []

        for raw_thread_id, raw_latest_ts in thread_rows:
            tid = str(raw_thread_id)
            if _is_thread_protected(tid, protection):
                preserved_active.append(tid)
                continue

            latest_ts = _normalize_ts(raw_latest_ts)
            if latest_ts is None or latest_ts >= cutoff_utc:
                preserved_recent.append(tid)
                continue

            eligible_threads.append(tid)

        deleted_checkpoints = 0
        deleted_blobs = 0
        deleted_writes = 0

        if eligible_threads:
            has_writes = _table_exists(conn, schema, "checkpoint_writes")
            has_blobs = _table_exists(conn, schema, "checkpoint_blobs")

            if dry_run:
                if has_writes:
                    r_w = conn.execute(
                        sql.SQL(
                            "SELECT COUNT(*) FROM {}.checkpoint_writes WHERE thread_id = ANY(%s)"
                        ).format(sql.Identifier(schema)),
                        (eligible_threads,),
                    ).fetchone()
                    deleted_writes = int(r_w[0]) if r_w is not None else 0
                if has_blobs:
                    r_b = conn.execute(
                        sql.SQL(
                            "SELECT COUNT(*) FROM {}.checkpoint_blobs WHERE thread_id = ANY(%s)"
                        ).format(sql.Identifier(schema)),
                        (eligible_threads,),
                    ).fetchone()
                    deleted_blobs = int(r_b[0]) if r_b is not None else 0
                r_c = conn.execute(
                    sql.SQL("SELECT COUNT(*) FROM {}.checkpoints WHERE thread_id = ANY(%s)").format(
                        sql.Identifier(schema)
                    ),
                    (eligible_threads,),
                ).fetchone()
                deleted_checkpoints = int(r_c[0]) if r_c is not None else 0
            else:
                # 与检查点写入串行化：先锁住三张检查点表，阻止清理期间的新写入，
                # 再复查保护集与候选线程最新检查点时间，避免误删刚写入的检查点。
                lock_tables = ["checkpoints"]
                if has_writes:
                    lock_tables.append("checkpoint_writes")
                if has_blobs:
                    lock_tables.append("checkpoint_blobs")
                for table_name in lock_tables:
                    conn.execute(
                        sql.SQL("LOCK TABLE {}.{} IN SHARE MODE").format(
                            sql.Identifier(schema),
                            sql.Identifier(table_name),
                        )
                    )

                protection = _load_protection_set(conn)
                recheck_rows = conn.execute(
                    sql.SQL(
                        """
                        SELECT
                            thread_id,
                            MAX(
                                CASE
                                    WHEN checkpoint ? 'ts' AND checkpoint->>'ts' IS NOT NULL
                                    THEN (checkpoint->>'ts')::timestamptz
                                    ELSE NULL
                                END
                            ) AS latest_ts
                        FROM {}.checkpoints
                        WHERE thread_id = ANY(%s)
                        GROUP BY thread_id
                        """
                    ).format(sql.Identifier(schema)),
                    (eligible_threads,),
                ).fetchall()
                recheck_latest = {str(row[0]): _normalize_ts(row[1]) for row in recheck_rows}

                still_eligible: list[str] = []
                for tid in eligible_threads:
                    if _is_thread_protected(tid, protection):
                        preserved_active.append(tid)
                        continue
                    if tid not in recheck_latest:
                        # 检查点已被其他清理进程删除，仅剩孤儿 blobs/writes 可安全清理
                        still_eligible.append(tid)
                        continue
                    latest_ts = recheck_latest[tid]
                    if latest_ts is None or latest_ts >= cutoff_utc:
                        preserved_recent.append(tid)
                        continue
                    still_eligible.append(tid)
                eligible_threads = still_eligible

                if has_writes:
                    cur_w = conn.execute(
                        sql.SQL(
                            "DELETE FROM {}.checkpoint_writes WHERE thread_id = ANY(%s)"
                        ).format(sql.Identifier(schema)),
                        (eligible_threads,),
                    )
                    deleted_writes = max(int(cur_w.rowcount), 0)
                if has_blobs:
                    cur_b = conn.execute(
                        sql.SQL("DELETE FROM {}.checkpoint_blobs WHERE thread_id = ANY(%s)").format(
                            sql.Identifier(schema)
                        ),
                        (eligible_threads,),
                    )
                    deleted_blobs = max(int(cur_b.rowcount), 0)
                cur_c = conn.execute(
                    sql.SQL("DELETE FROM {}.checkpoints WHERE thread_id = ANY(%s)").format(
                        sql.Identifier(schema)
                    ),
                    (eligible_threads,),
                )
                deleted_checkpoints = max(int(cur_c.rowcount), 0)
                conn.commit()

        return PruneCheckpointsReport(
            schema_name=schema,
            older_than_days=older_than_days,
            cutoff_utc=cutoff_utc,
            dry_run=dry_run,
            inspected_threads=len(thread_rows),
            pruned_threads=eligible_threads,
            preserved_active_threads=preserved_active,
            preserved_recent_threads=preserved_recent,
            deleted_checkpoints=deleted_checkpoints,
            deleted_blobs=deleted_blobs,
            deleted_writes=deleted_writes,
        )


def prune_expired_run_stream_events(
    database_url: str,
    *,
    older_than_hours: float = DEFAULT_RUN_STREAM_EVENTS_RETENTION_HOURS,
    batch_size: int = DEFAULT_EVENTS_DELETE_BATCH_SIZE,
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> TableCleanupReport:
    """按批分片删除过期终态/孤儿运行事件流，严禁删除活跃运行事件。"""
    if older_than_hours < 0:
        raise ValueError("older_than_hours must be >= 0")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    effective_now = _effective_now(now_utc)
    cutoff_utc = effective_now - timedelta(hours=older_than_hours)
    dsn = to_libpq_dsn(database_url)

    with psycopg.connect(dsn) as conn:
        if not _table_exists(conn, "public", "run_stream_events"):
            return TableCleanupReport(
                target="run_stream_events",
                cutoff_utc=cutoff_utc,
                dry_run=dry_run,
                deleted_rows=0,
                batches=0,
                batch_size=batch_size,
            )

        has_leases = _table_exists(conn, "public", "active_thread_runs")
        active_statuses = list(ACTIVE_RUN_STATUSES)

        if dry_run:
            if has_leases:
                row = conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM public.run_stream_events e
                    WHERE e.created_at < %s
                      AND NOT EXISTS (
                          SELECT 1
                          FROM public.active_thread_runs r
                          WHERE r.run_id = e.run_id
                            AND r.status = ANY(%s)
                      )
                    """,
                    (cutoff_utc, active_statuses),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM public.run_stream_events e
                    WHERE e.created_at < %s
                    """,
                    (cutoff_utc,),
                ).fetchone()
            eligible = int(row[0]) if row is not None else 0
            batches = math.ceil(eligible / batch_size) if eligible > 0 else 0
            return TableCleanupReport(
                target="run_stream_events",
                cutoff_utc=cutoff_utc,
                dry_run=True,
                deleted_rows=eligible,
                batches=batches,
                batch_size=batch_size,
            )

        total_deleted = 0
        batches = 0
        while True:
            if has_leases:
                cur = conn.execute(
                    """
                    WITH doomed AS (
                        SELECT e.run_id, e.seq
                        FROM public.run_stream_events e
                        WHERE e.created_at < %s
                          AND NOT EXISTS (
                              SELECT 1
                              FROM public.active_thread_runs r
                              WHERE r.run_id = e.run_id
                                AND r.status = ANY(%s)
                          )
                        ORDER BY e.created_at, e.run_id, e.seq
                        LIMIT %s
                    )
                    DELETE FROM public.run_stream_events target
                    USING doomed
                    WHERE target.run_id = doomed.run_id
                      AND target.seq = doomed.seq
                    """,
                    (cutoff_utc, active_statuses, batch_size),
                )
            else:
                cur = conn.execute(
                    """
                    WITH doomed AS (
                        SELECT e.run_id, e.seq
                        FROM public.run_stream_events e
                        WHERE e.created_at < %s
                        ORDER BY e.created_at, e.run_id, e.seq
                        LIMIT %s
                    )
                    DELETE FROM public.run_stream_events target
                    USING doomed
                    WHERE target.run_id = doomed.run_id
                      AND target.seq = doomed.seq
                    """,
                    (cutoff_utc, batch_size),
                )
            deleted = max(int(cur.rowcount), 0)
            conn.commit()
            if deleted == 0:
                break
            total_deleted += deleted
            batches += 1
            if deleted < batch_size:
                break

        return TableCleanupReport(
            target="run_stream_events",
            cutoff_utc=cutoff_utc,
            dry_run=False,
            deleted_rows=total_deleted,
            batches=batches,
            batch_size=batch_size,
        )


def prune_expired_run_leases(
    database_url: str,
    *,
    older_than_days: int = DEFAULT_RUN_LEASES_RETENTION_DAYS,
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> TableCleanupReport:
    """清理过期的终态 `public.active_thread_runs` 租约记录，严禁删除活跃租约。"""
    if older_than_days < 0:
        raise ValueError("older_than_days must be >= 0")

    effective_now = _effective_now(now_utc)
    cutoff_utc = effective_now - timedelta(days=older_than_days)
    dsn = to_libpq_dsn(database_url)

    with psycopg.connect(dsn) as conn:
        if not _table_exists(conn, "public", "active_thread_runs"):
            return TableCleanupReport(
                target="active_thread_runs",
                cutoff_utc=cutoff_utc,
                dry_run=dry_run,
                deleted_rows=0,
                batches=0,
            )

        active_statuses = list(ACTIVE_RUN_STATUSES)
        if dry_run:
            row = conn.execute(
                """
                SELECT COUNT(*)
                FROM public.active_thread_runs
                WHERE status <> ALL(%s)
                  AND COALESCE(finished_at, updated_at) < %s
                """,
                (active_statuses, cutoff_utc),
            ).fetchone()
            deleted = int(row[0]) if row is not None else 0
            return TableCleanupReport(
                target="active_thread_runs",
                cutoff_utc=cutoff_utc,
                dry_run=True,
                deleted_rows=deleted,
                batches=1 if deleted > 0 else 0,
            )

        cur = conn.execute(
            """
            DELETE FROM public.active_thread_runs
            WHERE status <> ALL(%s)
              AND COALESCE(finished_at, updated_at) < %s
            """,
            (active_statuses, cutoff_utc),
        )
        deleted = max(int(cur.rowcount), 0)
        conn.commit()
        return TableCleanupReport(
            target="active_thread_runs",
            cutoff_utc=cutoff_utc,
            dry_run=False,
            deleted_rows=deleted,
            batches=1 if deleted > 0 else 0,
        )


def prune_expired_background_jobs(
    database_url: str,
    *,
    status: Literal["completed", "dead_letter"],
    older_than_days: int,
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> TableCleanupReport:
    """清理过期的 `completed` 或 `dead_letter` 后台作业记录。"""
    if older_than_days < 0:
        raise ValueError("older_than_days must be >= 0")

    target_name = "completed_jobs" if status == "completed" else "dead_letter_jobs"
    timestamp_col = "completed_at" if status == "completed" else "dead_lettered_at"
    effective_now = _effective_now(now_utc)
    cutoff_utc = effective_now - timedelta(days=older_than_days)
    dsn = to_libpq_dsn(database_url)

    with psycopg.connect(dsn) as conn:
        if not _table_exists(conn, "public", "platform_background_jobs"):
            return TableCleanupReport(
                target=target_name,
                cutoff_utc=cutoff_utc,
                dry_run=dry_run,
                deleted_rows=0,
                batches=0,
            )

        if dry_run:
            row = conn.execute(
                sql.SQL(
                    """
                    SELECT COUNT(*)
                    FROM public.platform_background_jobs
                    WHERE status = %s
                      AND COALESCE({}, updated_at) < %s
                    """
                ).format(sql.Identifier(timestamp_col)),
                (status, cutoff_utc),
            ).fetchone()
            deleted = int(row[0]) if row is not None else 0
            return TableCleanupReport(
                target=target_name,
                cutoff_utc=cutoff_utc,
                dry_run=True,
                deleted_rows=deleted,
                batches=1 if deleted > 0 else 0,
            )

        cur = conn.execute(
            sql.SQL(
                """
                DELETE FROM public.platform_background_jobs
                WHERE status = %s
                  AND COALESCE({}, updated_at) < %s
                """
            ).format(sql.Identifier(timestamp_col)),
            (status, cutoff_utc),
        )
        deleted = max(int(cur.rowcount), 0)
        conn.commit()
        return TableCleanupReport(
            target=target_name,
            cutoff_utc=cutoff_utc,
            dry_run=False,
            deleted_rows=deleted,
            batches=1 if deleted > 0 else 0,
        )


def prune_expired_rate_limit_buckets(
    database_url: str,
    *,
    older_than_hours: float = DEFAULT_RATE_LIMIT_BUCKETS_RETENTION_HOURS,
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> TableCleanupReport:
    """清理 `public.platform_rate_limit_buckets` 中已过期的限流窗口计数桶。"""
    if older_than_hours < 0:
        raise ValueError("older_than_hours must be >= 0")

    effective_now = _effective_now(now_utc)
    cutoff_utc = effective_now - timedelta(hours=older_than_hours)
    dsn = to_libpq_dsn(database_url)

    with psycopg.connect(dsn) as conn:
        if not _table_exists(conn, "public", "platform_rate_limit_buckets"):
            return TableCleanupReport(
                target="rate_limit_buckets",
                cutoff_utc=cutoff_utc,
                dry_run=dry_run,
                deleted_rows=0,
                batches=0,
            )

        if dry_run:
            row = conn.execute(
                """
                SELECT COUNT(*)
                FROM public.platform_rate_limit_buckets
                WHERE expires_at < %s
                """,
                (cutoff_utc,),
            ).fetchone()
            deleted = int(row[0]) if row is not None else 0
            return TableCleanupReport(
                target="rate_limit_buckets",
                cutoff_utc=cutoff_utc,
                dry_run=True,
                deleted_rows=deleted,
                batches=1 if deleted > 0 else 0,
            )

        cur = conn.execute(
            """
            DELETE FROM public.platform_rate_limit_buckets
            WHERE expires_at < %s
            """,
            (cutoff_utc,),
        )
        deleted = max(int(cur.rowcount), 0)
        conn.commit()
        return TableCleanupReport(
            target="rate_limit_buckets",
            cutoff_utc=cutoff_utc,
            dry_run=False,
            deleted_rows=deleted,
            batches=1 if deleted > 0 else 0,
        )


def _resolve_targets(targets: Sequence[str] | None) -> list[TtlTarget]:
    if not targets:
        return list(ALL_TTL_TARGETS)
    resolved: list[TtlTarget] = []
    for raw in targets:
        for part in raw.split(","):
            cleaned = part.strip()
            if not cleaned:
                continue
            if cleaned == "all":
                return list(ALL_TTL_TARGETS)
            if cleaned not in ALL_TTL_TARGETS:
                raise ValueError(
                    f"Unsupported TTL cleanup target '{cleaned}'. "
                    f"Expected one of: all, {', '.join(ALL_TTL_TARGETS)}"
                )
            typed_target: TtlTarget = cleaned  # type: ignore[assignment]
            if typed_target not in resolved:
                resolved.append(typed_target)
    return resolved or list(ALL_TTL_TARGETS)


def run_ttl_cleanup(
    database_url: str,
    *,
    targets: Sequence[str] | None = None,
    run_leases_retention_days: int = DEFAULT_RUN_LEASES_RETENTION_DAYS,
    run_stream_events_retention_hours: float = DEFAULT_RUN_STREAM_EVENTS_RETENTION_HOURS,
    completed_jobs_retention_days: int = DEFAULT_COMPLETED_JOBS_RETENTION_DAYS,
    dead_letter_jobs_retention_days: int = DEFAULT_DEAD_LETTER_JOBS_RETENTION_DAYS,
    rate_limit_buckets_retention_hours: float = DEFAULT_RATE_LIMIT_BUCKETS_RETENTION_HOURS,
    checkpoints_retention_days: int = DEFAULT_CHECKPOINTS_RETENTION_DAYS,
    events_delete_batch_size: int = DEFAULT_EVENTS_DELETE_BATCH_SIZE,
    schema: str = "langgraph",
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> TtlCleanupReport:
    """按分级 TTL 策略统一执行全量或单项清理。

    默认顺序：事件流 -> 租约 -> 作业 -> 限流桶 -> 检查点。
    """
    effective_now = _effective_now(now_utc)
    selected_targets = _resolve_targets(targets)

    events_report: TableCleanupReport | None = None
    leases_report: TableCleanupReport | None = None
    completed_jobs_report: TableCleanupReport | None = None
    dead_letter_jobs_report: TableCleanupReport | None = None
    rate_limit_buckets_report: TableCleanupReport | None = None
    checkpoints_report: PruneCheckpointsReport | None = None

    if "run_stream_events" in selected_targets:
        events_report = prune_expired_run_stream_events(
            database_url,
            older_than_hours=run_stream_events_retention_hours,
            batch_size=events_delete_batch_size,
            dry_run=dry_run,
            now_utc=effective_now,
        )
    if "active_thread_runs" in selected_targets:
        leases_report = prune_expired_run_leases(
            database_url,
            older_than_days=run_leases_retention_days,
            dry_run=dry_run,
            now_utc=effective_now,
        )
    if "completed_jobs" in selected_targets:
        completed_jobs_report = prune_expired_background_jobs(
            database_url,
            status="completed",
            older_than_days=completed_jobs_retention_days,
            dry_run=dry_run,
            now_utc=effective_now,
        )
    if "dead_letter_jobs" in selected_targets:
        dead_letter_jobs_report = prune_expired_background_jobs(
            database_url,
            status="dead_letter",
            older_than_days=dead_letter_jobs_retention_days,
            dry_run=dry_run,
            now_utc=effective_now,
        )
    if "rate_limit_buckets" in selected_targets:
        rate_limit_buckets_report = prune_expired_rate_limit_buckets(
            database_url,
            older_than_hours=rate_limit_buckets_retention_hours,
            dry_run=dry_run,
            now_utc=effective_now,
        )
    if "checkpoints" in selected_targets:
        checkpoints_report = prune_expired_checkpoints(
            database_url,
            older_than_days=checkpoints_retention_days,
            schema=schema,
            dry_run=dry_run,
            now_utc=effective_now,
        )

    return TtlCleanupReport(
        dry_run=dry_run,
        executed_at_utc=effective_now,
        targets=selected_targets,
        events_delete_batch_size=events_delete_batch_size,
        run_stream_events=events_report,
        active_thread_runs=leases_report,
        completed_jobs=completed_jobs_report,
        dead_letter_jobs=dead_letter_jobs_report,
        rate_limit_buckets=rate_limit_buckets_report,
        checkpoints=checkpoints_report,
    )


async def run_ttl_cleanup_async(
    database_url: str,
    *,
    targets: Sequence[str] | None = None,
    run_leases_retention_days: int = DEFAULT_RUN_LEASES_RETENTION_DAYS,
    run_stream_events_retention_hours: float = DEFAULT_RUN_STREAM_EVENTS_RETENTION_HOURS,
    completed_jobs_retention_days: int = DEFAULT_COMPLETED_JOBS_RETENTION_DAYS,
    dead_letter_jobs_retention_days: int = DEFAULT_DEAD_LETTER_JOBS_RETENTION_DAYS,
    rate_limit_buckets_retention_hours: float = DEFAULT_RATE_LIMIT_BUCKETS_RETENTION_HOURS,
    checkpoints_retention_days: int = DEFAULT_CHECKPOINTS_RETENTION_DAYS,
    events_delete_batch_size: int = DEFAULT_EVENTS_DELETE_BATCH_SIZE,
    schema: str = "langgraph",
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> TtlCleanupReport:
    """在工作线程中执行 `run_ttl_cleanup`，避免同步 psycopg 阻塞 asyncio 事件循环。"""
    return await asyncio.to_thread(
        run_ttl_cleanup,
        database_url,
        targets=targets,
        run_leases_retention_days=run_leases_retention_days,
        run_stream_events_retention_hours=run_stream_events_retention_hours,
        completed_jobs_retention_days=completed_jobs_retention_days,
        dead_letter_jobs_retention_days=dead_letter_jobs_retention_days,
        rate_limit_buckets_retention_hours=rate_limit_buckets_retention_hours,
        checkpoints_retention_days=checkpoints_retention_days,
        events_delete_batch_size=events_delete_batch_size,
        schema=schema,
        dry_run=dry_run,
        now_utc=now_utc,
    )
