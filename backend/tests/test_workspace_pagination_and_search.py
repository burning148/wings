"""T3（#38）真实 PostgreSQL 集成测试：游标分页、GIN trigram 索引与 pg_trgm 全文检索。"""

from __future__ import annotations

import base64
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    OutboundMessageRecord,
)
from wings.domain_ledger import ComplianceReview, Ticket, TicketMessage, reset_sandbox_ledger
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.platform.workspace import (
    StaffAccount,
    StaffDataScopeRecord,
    StaffRoleRecord,
    StaffThreadState,
    WorkThread,
    WorkThreadMessage,
    hash_password,
)
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    ComplianceReviewStatus,
    ComplianceReviewType,
    RiskLevel,
    TicketStatus,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
FALLBACK_DEMO_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _resolve_test_db_url() -> str:
    env_url = os.environ.get("WINGS_EVAL_DATABASE_URL") or os.environ.get("EVAL_DATABASE_URL")
    if env_url:
        return env_url
    for candidate in (DEFAULT_EVAL_DB_URL, FALLBACK_DEMO_DB_URL):
        try:
            with psycopg.connect(to_sync_psycopg_dsn(candidate), connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            return candidate
        except Exception:
            continue
    return DEFAULT_EVAL_DB_URL


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL database not reachable: {exc}")


@pytest_asyncio.fixture
async def ws_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(StaffThreadState))
            await session.execute(delete(WorkThreadMessage))
            await session.execute(delete(WorkThread))
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


def _make_app(db_url: str) -> Any:
    adapter = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )


async def test_migration_0011_creates_workspace_trgm_indexes() -> None:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0011"

        rows = conn.execute(
            """
            SELECT tablename, indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public'
              AND indexname IN (
                  'ix_work_threads_title_trgm',
                  'ix_work_threads_subtitle_trgm',
                  'ix_staff_thread_states_custom_title_trgm',
                  'ix_work_thread_messages_content_trgm',
                  'ix_ticket_messages_content_redacted_trgm',
                  'ix_compliance_reviews_target_text_redacted_trgm'
              )
            """
        ).fetchall()
        idx_map = {name: (table, indexdef) for table, name, indexdef in rows}

        expected = {
            "ix_work_threads_title_trgm": ("work_threads", "title"),
            "ix_work_threads_subtitle_trgm": ("work_threads", "subtitle"),
            "ix_staff_thread_states_custom_title_trgm": ("staff_thread_states", "custom_title"),
            "ix_work_thread_messages_content_trgm": ("work_thread_messages", "content"),
            "ix_ticket_messages_content_redacted_trgm": ("ticket_messages", "content_redacted"),
            "ix_compliance_reviews_target_text_redacted_trgm": (
                "compliance_reviews",
                "target_text_redacted",
            ),
        }
        for idx_name, (table_name, col_name) in expected.items():
            assert idx_name in idx_map, f"Missing index {idx_name}"
            actual_table, indexdef = idx_map[idx_name]
            assert actual_table == table_name
            lower_def = indexdef.lower()
            assert "using gin" in lower_def
            assert "gin_trgm_ops" in lower_def
            assert col_name in lower_def


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> None:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200


async def _seed_pending_ticket(
    session: AsyncSession,
    *,
    ticket_id: str,
    worker_id: str = "WK-SH-001",
    site_id: str | None = "SITE-SH-001",
    client_id: str | None = "CL-SH-001",
    message_text: str,
    risk_level: RiskLevel = RiskLevel.MEDIUM,
    assigned_role: ActorRole = ActorRole.CASE_SPECIALIST,
    updated_at: datetime,
) -> str:
    plan_id = f"PLN-{uuid.uuid4().hex[:10]}"
    session.add(
        Ticket(
            id=ticket_id,
            worker_id=worker_id,
            site_id=site_id,
            client_id=client_id,
            city_code="SH",
            status=TicketStatus.PENDING_APPROVAL.value,
            risk_level=risk_level.value,
            prescreen_risk_level=risk_level.value,
            turn_no=1,
            thread_id=f"ticket:{ticket_id}:turn:1",
            is_high_signal=False,
            run_claimed_turn_no=1,
            created_at=updated_at,
            updated_at=updated_at,
        )
    )
    session.add(
        TicketMessage(
            id=f"TM-{uuid.uuid4().hex[:10]}",
            ticket_id=ticket_id,
            turn_no=1,
            role="worker",
            content_redacted=message_text,
            occurred_at=updated_at,
            created_at=updated_at,
        )
    )
    session.add(
        DispositionPlan(
            id=plan_id,
            entity_type="Ticket",
            entity_id=ticket_id,
            turn_no=1,
            risk_level=risk_level.value,
            intent="attendance_payout_check",
            summary=f"{ticket_id} 核查摘要",
            proposed_reply="核查中，请稍候。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"plan-{uuid.uuid4().hex[:10]}",
            created_at=updated_at,
        )
    )
    session.add(
        ApprovalRequest(
            id=f"APR-{uuid.uuid4().hex[:10]}",
            entity_type="Ticket",
            entity_id=ticket_id,
            turn_no=1,
            disposition_plan_id=plan_id,
            assigned_role=assigned_role.value,
            risk_level=risk_level.value,
            status=ApprovalStatus.PENDING.value,
            due_at=updated_at + timedelta(hours=2),
            guardrail_reasons=["manual_review"],
            idempotency_key=f"appr-{uuid.uuid4().hex[:10]}",
            created_at=updated_at,
            updated_at=updated_at,
        )
    )
    return f"tkt-{ticket_id}"


async def test_cursor_pagination_active_and_archived_with_tie_breaker(
    ws_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = ws_db
    base_time = datetime(2026, 4, 15, 10, 0, 0, tzinfo=UTC)
    tie_time = base_time - timedelta(minutes=25)

    # 准备 3 条 pending、2 条已置顶普通会话、37 条常规未置顶会话（其中 5 条共享同一 updated_at）
    regular_expected_ids: list[str] = []
    pinned_ids: list[str] = []
    pending_ids: list[str] = []
    archived_ids: list[str] = []

    async with session_factory() as session, session.begin():
        for idx in range(3):
            tid = await _seed_pending_ticket(
                session,
                ticket_id=f"TKT-PG-{idx:02d}",
                message_text=f"待办工单消息 {idx}",
                updated_at=base_time - timedelta(minutes=idx),
            )
            pending_ids.append(tid)

        # 置顶其中 1 条 pending 会话
        session.add(
            WorkThread(
                id=pending_ids[2],
                category="Ticket",
                entity_type="Ticket",
                entity_id="TKT-PG-02",
                owner_staff_id=None,
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                title="已置顶待办工单",
                subtitle="置顶摘要",
                status="pending",
                risk_level="medium",
                created_at=base_time - timedelta(minutes=2),
                updated_at=base_time - timedelta(minutes=2),
            )
        )
        await session.flush()
        session.add(
            StaffThreadState(
                id="STS-PG-PIN-TKT",
                staff_id="STAFF-CS-001",
                thread_id=pending_ids[2],
                pinned_at=base_time,
                created_at=base_time,
                updated_at=base_time,
            )
        )
        pinned_ids.append(pending_ids[2])

        # 2 条已置顶普通 Copilot 会话
        for idx in range(2):
            wt_id = f"WT-PIN-{idx:02d}"
            ts = base_time - timedelta(hours=5, minutes=idx)
            session.add(
                WorkThread(
                    id=wt_id,
                    category="Copilot",
                    owner_staff_id="STAFF-CS-001",
                    assigned_role=ActorRole.CASE_SPECIALIST.value,
                    title=f"置顶会话 {idx}",
                    subtitle="置顶副标题",
                    status="chatting",
                    risk_level="neutral",
                    created_at=ts,
                    updated_at=ts,
                )
            )
            await session.flush()
            session.add(
                StaffThreadState(
                    id=f"STS-PG-PIN-{idx:02d}",
                    staff_id="STAFF-CS-001",
                    thread_id=wt_id,
                    pinned_at=base_time - timedelta(seconds=10 + idx),
                    created_at=ts,
                    updated_at=ts,
                )
            )
            pinned_ids.append(wt_id)

        # 37 条常规未置顶 Copilot 会话（编号 10..14 共享完全相同的 updated_at）
        regular_rows: list[tuple[datetime, str]] = []
        for idx in range(37):
            wt_id = f"WT-REG-{idx:02d}"
            ts = tie_time if 10 <= idx <= 14 else base_time - timedelta(minutes=10 + idx)
            session.add(
                WorkThread(
                    id=wt_id,
                    category="Copilot",
                    owner_staff_id="STAFF-CS-001",
                    assigned_role=ActorRole.CASE_SPECIALIST.value,
                    title=f"常规会话 {idx:02d}",
                    subtitle="分页测试副标题",
                    status="chatting",
                    risk_level="neutral",
                    created_at=ts,
                    updated_at=ts,
                )
            )
            regular_rows.append((ts, wt_id))

        regular_rows.sort(key=lambda item: (item[0], item[1]), reverse=True)
        regular_expected_ids = [item[1] for item in regular_rows]

        # 另外 15 条已归档 Copilot 会话（用于归档视图游标分页校验）
        arch_rows: list[tuple[datetime, str]] = []
        for idx in range(15):
            wt_id = f"WT-ARCH-{idx:02d}"
            ts = base_time - timedelta(days=2, minutes=idx)
            session.add(
                WorkThread(
                    id=wt_id,
                    category="Copilot",
                    owner_staff_id="STAFF-CS-001",
                    assigned_role=ActorRole.CASE_SPECIALIST.value,
                    title=f"归档会话 {idx:02d}",
                    subtitle="归档测试",
                    status="chatting",
                    risk_level="neutral",
                    created_at=ts,
                    updated_at=ts,
                )
            )
            arch_rows.append((ts, wt_id))
        await session.flush()
        for idx in range(15):
            wt_id = f"WT-ARCH-{idx:02d}"
            ts = base_time - timedelta(days=2, minutes=idx)
            session.add(
                StaffThreadState(
                    id=f"STS-PG-ARCH-{idx:02d}",
                    staff_id="STAFF-CS-001",
                    thread_id=wt_id,
                    archived_at=ts + timedelta(hours=1),
                    created_at=ts,
                    updated_at=ts,
                )
            )
        arch_rows.sort(key=lambda item: (item[0], item[1]), reverse=True)
        archived_ids = [item[1] for item in arch_rows]

    app = _make_app(db_url)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 第 1 页（默认 limit=30）
        p1_resp = await client.get("/api/v1/workspace/threads")
        assert p1_resp.status_code == 200
        p1 = p1_resp.json()
        assert len(p1["pending"]) == 3
        assert {item["id"] for item in p1["pinned"]} == set(pinned_ids)
        assert len(p1["recent"]) == 30
        assert p1["has_more"] is True
        assert p1["next_cursor"] is not None

        # 校验 cursor 是 Base64 JSON，包含 updated_at 与 id
        decoded_cursor = json.loads(
            base64.urlsafe_b64decode(p1["next_cursor"].encode("ascii")).decode("utf-8")
        )
        assert "updated_at" in decoded_cursor
        assert decoded_cursor["id"] == p1["recent"][-1]["id"]

        # pinned 与 recent 零重叠
        assert not ({i["id"] for i in p1["pinned"]} & {i["id"] for i in p1["recent"]})

        # 第 2 页
        p2_resp = await client.get(
            "/api/v1/workspace/threads",
            params={"cursor": p1["next_cursor"]},
        )
        assert p2_resp.status_code == 200
        p2 = p2_resp.json()
        assert p2["pending"] == []
        assert p2["pinned"] == []
        assert len(p2["recent"]) == 7
        assert p2["has_more"] is False
        assert p2["next_cursor"] is None

        # 合并两页：零重复、零漏项、严格按 (updated_at DESC, id DESC)
        combined_ids = [item["id"] for item in [*p1["recent"], *p2["recent"]]]
        assert len(combined_ids) == len(set(combined_ids)) == 37
        assert combined_ids == regular_expected_ids

        # 严格校验同 updated_at 批次的 tie-breaker 为 id DESC
        tie_set = {f"WT-REG-{i:02d}" for i in range(10, 15)}
        tie_ids_actual = [tid for tid in combined_ids if tid in tie_set]
        assert tie_ids_actual == [
            "WT-REG-14",
            "WT-REG-13",
            "WT-REG-12",
            "WT-REG-11",
            "WT-REG-10",
        ]

        # 已归档视图游标分页（limit=6 -> 6 + 6 + 3）
        arch_collected: list[str] = []
        cursor: str | None = None
        page_sizes: list[int] = []
        for _ in range(5):
            params: dict[str, Any] = {"view": "archived", "limit": 6}
            if cursor is not None:
                params["cursor"] = cursor
            ar = (await client.get("/api/v1/workspace/threads", params=params)).json()
            page_ids = [item["id"] for item in [*ar["pending"], *ar["recent"]]]
            page_sizes.append(len(page_ids))
            arch_collected.extend(page_ids)
            if not ar["has_more"]:
                assert ar["next_cursor"] is None
                break
            cursor = ar["next_cursor"]
        assert page_sizes == [6, 6, 3]
        assert arch_collected == archived_ids

        # 无效游标返回 400/422 清晰错误
        bad_cursor_resp = await client.get(
            "/api/v1/workspace/threads",
            params={"cursor": "not-a-valid-base64-cursor!!!"},
        )
        assert bad_cursor_resp.status_code in (400, 422)

        # 超出 limit 范围返回 422
        assert (
            await client.get("/api/v1/workspace/threads", params={"limit": 0})
        ).status_code == 422
        assert (
            await client.get("/api/v1/workspace/threads", params={"limit": 101})
        ).status_code == 422


async def test_pg_trgm_search_across_titles_messages_verticals_and_isolation(
    ws_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = ws_db
    now = datetime(2026, 4, 15, 11, 0, 0, tzinfo=UTC)

    async with session_factory() as session, session.begin():
        peer_exists = (
            await session.execute(select(StaffAccount).where(StaffAccount.id == "STAFF-CS-002"))
        ).scalar_one_or_none()
        if peer_exists is None:
            session.add(
                StaffAccount(
                    id="STAFF-CS-002",
                    email="zhou.ning@wings-hr.cn",
                    phone="13900002003",
                    display_name="周宁",
                    role="CaseSpecialist",
                    password_hash=hash_password("wings-staff-456"),
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            session.add(
                StaffRoleRecord(
                    staff_id="STAFF-CS-002",
                    role_id="ROLE-CASE-SPECIALIST",
                    created_at=now,
                )
            )
            session.add(
                StaffDataScopeRecord(
                    id="SDS-CS-002-ALL",
                    staff_id="STAFF-CS-002",
                    scope_type="all",
                    client_id=None,
                    site_id=None,
                    created_at=now,
                )
            )
        # 1. 林晓（CS）的 Copilot 会话：标题普通，但消息正文命中“夜班餐补差额”，且含明文手机号
        session.add(
            WorkThread(
                id="WT-SRCH-MSG",
                category="Copilot",
                owner_staff_id="STAFF-CS-001",
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                title="常规考勤核查对话",
                subtitle="不含关键词的副标题",
                status="chatting",
                risk_level="neutral",
                created_at=now - timedelta(minutes=10),
                updated_at=now - timedelta(minutes=10),
            )
        )
        # 2. 林晓软删除的 Copilot 会话（含相同关键词，绝不可出现在检索结果）
        session.add(
            WorkThread(
                id="WT-SRCH-DEL",
                category="Copilot",
                owner_staff_id="STAFF-CS-001",
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                title="已删除夜班餐补差额会话",
                subtitle="不应被检索到",
                status="chatting",
                risk_level="neutral",
                created_at=now - timedelta(minutes=9),
                updated_at=now - timedelta(minutes=9),
            )
        )
        # 3. 陈默（CR）的私有 Copilot 会话（含相同关键词，林晓绝不可检索到）
        session.add(
            WorkThread(
                id="WT-SRCH-OTHER",
                category="Copilot",
                owner_staff_id="STAFF-CR-001",
                assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
                title="风控私有夜班餐补差额备忘",
                subtitle="他人的私有会话",
                status="chatting",
                risk_level="neutral",
                created_at=now - timedelta(minutes=8),
                updated_at=now - timedelta(minutes=8),
            )
        )
        # 4. 仅副标题命中“100%_特批”字面量（测试 ILIKE 通配符转义）
        session.add(
            WorkThread(
                id="WT-SRCH-WILD",
                category="Copilot",
                owner_staff_id="STAFF-CS-001",
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                title="特殊结算备注",
                subtitle="该笔款项属于 100%_特批 通道",
                status="chatting",
                risk_level="neutral",
                created_at=now - timedelta(minutes=7),
                updated_at=now - timedelta(minutes=7),
            )
        )
        session.add(
            WorkThread(
                id="WT-SRCH-NOWILD",
                category="Copilot",
                owner_staff_id="STAFF-CS-001",
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                title="普通结算备注",
                subtitle="该笔款项属于 100X特批 通道",
                status="chatting",
                risk_level="neutral",
                created_at=now - timedelta(minutes=6),
                updated_at=now - timedelta(minutes=6),
            )
        )
        await session.flush()

        session.add(
            WorkThreadMessage(
                id="WTM-SRCH-MSG-1",
                thread_id="WT-SRCH-MSG",
                sender_type="user",
                sender_name="林晓",
                content="请核查上月夜班餐补差额争议，联系电话 13812345678，需要尽快答复。",
                created_at=now - timedelta(minutes=5),
            )
        )
        session.add(
            StaffThreadState(
                id="STS-SRCH-DEL",
                staff_id="STAFF-CS-001",
                thread_id="WT-SRCH-DEL",
                custom_title="我隐藏的夜班餐补差额",
                deleted_at=now - timedelta(minutes=4),
                created_at=now - timedelta(minutes=4),
                updated_at=now - timedelta(minutes=4),
            )
        )

        # 5. 未落盘 work_threads 的服务工单，仅 ticket_messages.content_redacted 命中“冷链补贴漏发”
        unpersisted_tkt_thread = await _seed_pending_ticket(
            session,
            ticket_id="TKT-SRCH-UNPERSIST",
            message_text="零工反映冷链补贴漏发且考勤记录异常，请协助核查。",
            updated_at=now - timedelta(minutes=3),
        )

        # 6. 合规预审单，仅 target_text_redacted 命中“押金扣留话术”
        session.add(
            ComplianceReview(
                id="CR-SRCH-001",
                review_code="CR-SRCH-001",
                client_id="CL-SH-001",
                site_id="SITE-SH-001",
                review_type=ComplianceReviewType.JOB_POSTING.value,
                target_text_redacted="招募短期分拣人员，入职需先执行押金扣留话术说明。",
                status=ComplianceReviewStatus.PENDING_APPROVAL.value,
                risk_level=RiskLevel.HIGH.value,
                prescreen_risk_level=RiskLevel.HIGH.value,
                city_code="SH",
                thread_id="compliance_review:CR-SRCH-001:turn:1",
                run_claimed_turn_no=1,
                created_at=now - timedelta(minutes=2),
                updated_at=now - timedelta(minutes=2),
            )
        )
        await session.flush()
        cr_plan_id = f"PLN-{uuid.uuid4().hex[:10]}"
        session.add(
            DispositionPlan(
                id=cr_plan_id,
                entity_type="ComplianceReview",
                entity_id="CR-SRCH-001",
                turn_no=1,
                risk_level=RiskLevel.HIGH.value,
                intent="compliance_prescreen",
                summary="检测到高风险合规条款。",
                proposed_reply="建议立即移除相关限制表述。",
                evidence_citations=[],
                auto_closable=False,
                idempotency_key=f"cr-plan-{uuid.uuid4().hex[:10]}",
                created_at=now - timedelta(minutes=2),
            )
        )
        session.add(
            ApprovalRequest(
                id=f"APR-{uuid.uuid4().hex[:10]}",
                entity_type="ComplianceReview",
                entity_id="CR-SRCH-001",
                turn_no=1,
                disposition_plan_id=cr_plan_id,
                assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
                risk_level=RiskLevel.HIGH.value,
                status=ApprovalStatus.PENDING.value,
                due_at=now + timedelta(hours=2),
                guardrail_reasons=["high_risk"],
                idempotency_key=f"cr-appr-{uuid.uuid4().hex[:10]}",
                created_at=now - timedelta(minutes=2),
                updated_at=now - timedelta(minutes=2),
            )
        )

    app = _make_app(db_url)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # (a) 命中 work_thread_messages 正文：优先返回脱敏正文片段；过滤已软删除与他人的私有 Copilot
        msg_resp = (
            await client.get("/api/v1/workspace/threads", params={"q": "夜班餐补差额"})
        ).json()
        all_ids = [
            i["id"] for i in [*msg_resp["pending"], *msg_resp["pinned"], *msg_resp["recent"]]
        ]
        assert all_ids == ["WT-SRCH-MSG"]
        snippet = msg_resp["recent"][0]["match_snippet"]
        assert snippet is not None
        assert "夜班餐补差额" in snippet
        assert "13812345678" not in snippet
        assert "[PHONE_REDACTED]" in snippet

        # (b) 命中未落盘 work_threads 的 ticket_messages.content_redacted
        tkt_resp = (
            await client.get("/api/v1/workspace/threads", params={"q": "冷链补贴漏发"})
        ).json()
        assert [i["id"] for i in tkt_resp["pending"]] == [unpersisted_tkt_thread]
        assert "冷链补贴漏发" in (tkt_resp["pending"][0]["match_snippet"] or "")

        # (c) 通配符转义：% 与 _ 只做字面匹配
        wild_resp = (
            await client.get("/api/v1/workspace/threads", params={"q": "100%_特批"})
        ).json()
        assert [i["id"] for i in wild_resp["recent"]] == ["WT-SRCH-WILD"]

        # (d) 自定义标题仅当前员工可检索
        rename_resp = await client.patch(
            f"/api/v1/workspace/threads/{unpersisted_tkt_thread}/view-state",
            json={"custom_title": "林晓专属冷链跟进单"},
        )
        assert rename_resp.status_code == 200
        custom_resp = (
            await client.get("/api/v1/workspace/threads", params={"q": "专属冷链跟进单"})
        ).json()
        assert [i["id"] for i in custom_resp["pending"]] == [unpersisted_tkt_thread]
        assert "专属冷链跟进单" in (custom_resp["pending"][0]["match_snippet"] or "")

        # 切换到同岗位周宁：搜不到林晓的自定义标题
        await client.post("/api/v1/auth/logout")
        await _login(client, account="zhou.ning@wings-hr.cn", password="wings-staff-456")
        zhou_resp = (
            await client.get("/api/v1/workspace/threads", params={"q": "专属冷链跟进单"})
        ).json()
        assert zhou_resp["pending"] == []
        assert zhou_resp["recent"] == []

        # (e) 切换到风控审核员陈默：可检索合规预审单 target_text_redacted 并返回片段
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        cr_resp = (
            await client.get("/api/v1/workspace/threads", params={"q": "押金扣留话术"})
        ).json()
        assert [i["id"] for i in cr_resp["pending"]] == ["cr-CR-SRCH-001"]
        assert "押金扣留话术" in (cr_resp["pending"][0]["match_snippet"] or "")
        # 陈默可以搜到自己的私有 Copilot
        cr_own = (
            await client.get("/api/v1/workspace/threads", params={"q": "夜班餐补差额"})
        ).json()
        assert [i["id"] for i in cr_own["recent"]] == ["WT-SRCH-OTHER"]


