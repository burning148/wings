"""T2（#29）真实 PostgreSQL HTTP API 接缝测试：WorkThread 台账与工作台端点。"""

from __future__ import annotations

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
from sqlalchemy import delete, func, select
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
from wings.domain_ledger import (
    ComplianceReview,
    Ticket,
    TicketMessage,
    reset_sandbox_ledger,
)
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
    EvidenceSourceType,
    OutboundOrigin,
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
async def workspace_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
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


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> None:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200


async def test_migration_0009_creates_work_threads_tables() -> None:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0009"

        col_rows = conn.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name IN ('work_threads', 'work_thread_messages')
            """
        ).fetchall()
        cols_by_table: dict[str, set[str]] = {}
        for table_name, column_name in col_rows:
            cols_by_table.setdefault(table_name, set()).add(column_name)

        assert {
            "id",
            "category",
            "entity_type",
            "entity_id",
            "owner_staff_id",
            "assigned_role",
            "title",
            "subtitle",
            "status",
            "risk_level",
            "created_at",
            "updated_at",
        }.issubset(cols_by_table["work_threads"])

        assert {
            "id",
            "thread_id",
            "sender_type",
            "sender_name",
            "content",
            "fact_card_json",
            "evidence_json",
            "action_confirm_json",
            "created_at",
        }.issubset(cols_by_table["work_thread_messages"])


async def test_migration_0010_creates_staff_thread_states_table() -> None:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0010"

        col_rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'staff_thread_states'
            """
        ).fetchall()
        cols = {row[0] for row in col_rows}
        assert {
            "id",
            "staff_id",
            "thread_id",
            "custom_title",
            "title_locked",
            "pinned_at",
            "archived_at",
            "deleted_at",
            "created_at",
            "updated_at",
        } <= cols

        idx_rows = conn.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename = 'staff_thread_states'
            """
        ).fetchall()
        idx_names = {row[0] for row in idx_rows}
        assert "ix_staff_thread_states_staff_archived_deleted" in idx_names
        assert "ix_staff_thread_states_staff_pinned" in idx_names
        assert "ix_staff_thread_states_thread_id" in idx_names

        uq_rows = conn.execute(
            """
            SELECT constraint_name
            FROM information_schema.table_constraints
            WHERE table_schema = 'public'
              AND table_name = 'staff_thread_states'
              AND constraint_type = 'UNIQUE'
            """
        ).fetchall()
        assert "uq_staff_thread_states_staff_thread" in {row[0] for row in uq_rows}


async def test_workspace_requires_staff_auth_and_ignores_spoofed_role_header(
    workspace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = workspace_db
    app = _make_app(db_url)

    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        cr = ComplianceReview(
            id="CR-WS-AUTH-1",
            review_code="CR-WS-AUTH-1",
            client_id="CL-SH-001",
            site_id="SITE-SH-002",
            review_type=ComplianceReviewType.JOB_POSTING.value,
            target_text_redacted="急招兼职，限男性35岁以下，押金200元",
            status=ComplianceReviewStatus.PENDING_APPROVAL.value,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SH",
            thread_id="th-cr-auth-1",
            created_at=now,
            updated_at=now,
        )
        plan = DispositionPlan(
            id="DSP-WS-AUTH-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="compliance_review:job_posting",
            summary="检测到就业歧视与收取押金红线风险。",
            proposed_reply="建议修改为客观岗位要求并取消押金条款。",
            evidence_citations=[],
            reconcile_action={"proposed_verdict": "block", "violations": []},
            guardrail_reasons=["redline_rule_hit"],
            auto_closable=False,
            idempotency_key=f"cr-auth-plan-{uuid.uuid4().hex[:8]}",
            created_at=now,
        )
        appr = ApprovalRequest(
            id="APR-WS-AUTH-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            disposition_plan_id=plan.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(hours=2),
            guardrail_reasons=["redline_rule_hit"],
            idempotency_key=f"cr-auth-appr-{uuid.uuid4().hex[:8]}",
            created_at=now,
            updated_at=now,
        )
        session.add_all([cr, plan, appr])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 未认证请求即使携带伪造请求头也必须返回 401
        unauth_list = await client.get(
            "/api/v1/workspace/threads",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
        )
        assert unauth_list.status_code == 401

        unauth_create = await client.post("/api/v1/workspace/threads")
        assert unauth_create.status_code == 401

        unauth_detail = await client.get("/api/v1/workspace/threads/cr-CR-WS-AUTH-1")
        assert unauth_detail.status_code == 401

        # 已认证的处置专员携带伪造风控审核员请求头
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        cs_list = await client.get(
            "/api/v1/workspace/threads",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
        )
        assert cs_list.status_code == 200
        data = cs_list.json()
        assert all(item["entity_id"] != "CR-WS-AUTH-1" for item in data["pending"])


async def test_workspace_threads_role_aggregation_auto_close_escalation_and_search(
    workspace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = workspace_db
    app = _make_app(db_url)

    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        # 1. 低风险 AI 自动结案服务工单 -> 归入处置专员近期列表，不进待处理
        t_auto = Ticket(
            id="TKT-AUTO-001",
            worker_id="WK-SH-001",
            client_id="CL-SH-001",
            site_id="SITE-SH-001",
            status=TicketStatus.RESOLVED.value,
            turn_no=1,
            risk_level=RiskLevel.LOW.value,
            prescreen_risk_level=RiskLevel.LOW.value,
            city_code="SH",
            thread_id="th-auto-001",
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=25),
        )
        m_auto = TicketMessage(
            id="MSG-AUTO-001",
            ticket_id=t_auto.id,
            turn_no=1,
            role="worker",
            content_redacted="请帮我核对静安门店4月10日工时与实发金额。",
            occurred_at=now - timedelta(minutes=30),
            created_at=now - timedelta(minutes=30),
        )
        p_auto = DispositionPlan(
            id="DSP-AUTO-001",
            entity_type="Ticket",
            entity_id=t_auto.id,
            turn_no=1,
            risk_level=RiskLevel.LOW.value,
            intent="attendance_payout_check",
            summary="已核对静安门店工时与实发金额，记录一致且已足额到账。",
            proposed_reply="经核对，您4月10日班次工时与实发金额均已到账。",
            evidence_citations=[],
            auto_closable=True,
            idempotency_key=f"auto-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=25),
        )
        out_auto = OutboundMessageRecord(
            id="OUT-AUTO-001",
            entity_type="Ticket",
            entity_id=t_auto.id,
            turn_no=1,
            origin=OutboundOrigin.AI_AUTO.value,
            ai_label="【由 AI 智能助手生成】",
            content="【由 AI 智能助手生成】\n经核对，您4月10日班次工时与实发金额均已到账。",
            idempotency_key=f"auto-out-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=25),
        )

        # 2. 归属处置专员的中风险待审服务工单（保持待处理）
        t_cs_med = Ticket(
            id="TKT-CS-MED-001",
            worker_id="WK-SH-003",
            client_id="CL-SH-001",
            site_id="SITE-SH-002",
            status=TicketStatus.PENDING_APPROVAL.value,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            prescreen_risk_level=RiskLevel.MEDIUM.value,
            city_code="SH",
            thread_id="th-cs-med-001",
            created_at=now - timedelta(minutes=20),
            updated_at=now - timedelta(minutes=15),
        )
        m_cs_med = TicketMessage(
            id="MSG-CS-MED-001",
            ticket_id=t_cs_med.id,
            turn_no=1,
            role="worker",
            content_redacted="4月11日加班2小时怎么没算加班费，还扣了工服押金？",
            occurred_at=now - timedelta(minutes=20),
            created_at=now - timedelta(minutes=20),
        )
        p_cs_med = DispositionPlan(
            id="DSP-CS-MED-001",
            entity_type="Ticket",
            entity_id=t_cs_med.id,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            intent="overtime_deduction_dispute",
            summary="核实存在2小时延长工时及不合规扣款项，已拟定说明答复。",
            proposed_reply="经核查，我们将为您复核补算加班费并退还违规扣款。",
            evidence_citations=[
                {
                    "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                    "record_id": "SH-20260411-003",
                    "verified_facts": {
                        "shift_date": "2026-04-11",
                        "site_code": "SH-PUDONG-02",
                        "scheduled_hours": 8.0,
                        "approved_hours": 8.0,
                        "overtime_hours": 2.0,
                        "hourly_rate_cny": 30.0,
                        "attendance_status": "overtime_unpaid",
                    },
                    "verification_status": "verified",
                }
            ],
            guardrail_reasons=["unlawful_deduction_detected"],
            auto_closable=False,
            idempotency_key=f"cs-med-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=15),
        )
        a_cs_med = ApprovalRequest(
            id="APR-CS-MED-001",
            entity_type="Ticket",
            entity_id=t_cs_med.id,
            turn_no=1,
            disposition_plan_id=p_cs_med.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.MEDIUM.value,
            assigned_role=ActorRole.CASE_SPECIALIST.value,
            due_at=now + timedelta(hours=2),
            guardrail_reasons=["unlawful_deduction_detected"],
            idempotency_key=f"cs-med-appr-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=15),
            updated_at=now - timedelta(minutes=15),
        )

        # 3. 归属处置专员的中风险待审服务工单（后续将升级至风控审核员）
        t_esc = Ticket(
            id="TKT-ESC-001",
            worker_id="WK-SZ-001",
            client_id="CL-SZ-001",
            site_id="SITE-SZ-001",
            status=TicketStatus.PENDING_APPROVAL.value,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            prescreen_risk_level=RiskLevel.MEDIUM.value,
            city_code="SZ",
            thread_id="th-esc-001",
            created_at=now - timedelta(minutes=12),
            updated_at=now - timedelta(minutes=10),
        )
        m_esc = TicketMessage(
            id="MSG-ESC-001",
            ticket_id=t_esc.id,
            turn_no=1,
            role="worker",
            content_redacted="宝安夜班缺卡没发工资，准备走仲裁维权。",
            occurred_at=now - timedelta(minutes=12),
            created_at=now - timedelta(minutes=12),
        )
        p_esc = DispositionPlan(
            id="DSP-ESC-001",
            entity_type="Ticket",
            entity_id=t_esc.id,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            intent="missing_clock_dispute",
            summary="存在缺卡考勤异议，需人工确认处置路径。",
            proposed_reply="我们正在核实您4月12日夜班门禁出入记录。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"esc-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=10),
        )
        a_esc = ApprovalRequest(
            id="APR-ESC-001",
            entity_type="Ticket",
            entity_id=t_esc.id,
            turn_no=1,
            disposition_plan_id=p_esc.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.MEDIUM.value,
            assigned_role=ActorRole.CASE_SPECIALIST.value,
            due_at=now + timedelta(hours=2),
            idempotency_key=f"esc-appr-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(minutes=10),
        )

        # 4. 归属风控审核员的高风险待审合规预审单（含改写对比与批次）
        cr_high = ComplianceReview(
            id="CR-HIGH-001",
            review_code="CR-HIGH-001",
            client_id="CL-SZ-001",
            site_id="SITE-SZ-001",
            review_type=ComplianceReviewType.JOB_POSTING.value,
            target_text_redacted="限35岁以下男性，入职押3天工资",
            status=ComplianceReviewStatus.PENDING_APPROVAL.value,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SZ",
            thread_id="th-cr-high-001",
            violations_json=[
                {
                    "excerpt": "限35岁以下男性",
                    "rule_ref": "NAT-DISC-001@1.0",
                    "severity": "high",
                    "reason": "涉嫌年龄与性别就业歧视",
                    "rewrite_suggestion": "年满18周岁，胜任仓储分拣作业即可",
                }
            ],
            created_at=now - timedelta(minutes=5),
            updated_at=now - timedelta(minutes=2),
        )
        p_cr_high = DispositionPlan(
            id="DSP-CR-HIGH-001",
            entity_type="ComplianceReview",
            entity_id=cr_high.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="compliance_review:job_posting",
            summary="招聘文本存在就业歧视与押扣工资风险，已生成合规改写建议。",
            proposed_reply="建议调整为：年满18周岁，按周足额结算服务费。",
            evidence_citations=[
                {
                    "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                    "record_id": "NAT-DISC-001@1.0",
                    "verified_facts": {
                        "rule_code": "NAT-DISC-001",
                        "jurisdiction": "NATIONAL",
                        "category": "就业反歧视",
                        "min_risk_level": "high",
                        "citation_title": "禁止年龄与性别歧视用工红线",
                    },
                    "verification_status": "verified",
                }
            ],
            reconcile_action={
                "proposed_verdict": "pass_with_edits",
                "violations": cr_high.violations_json,
            },
            guardrail_reasons=["redline_rule_hit"],
            auto_closable=False,
            idempotency_key=f"cr-high-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=2),
        )
        a_cr_high = ApprovalRequest(
            id="APR-CR-HIGH-001",
            entity_type="ComplianceReview",
            entity_id=cr_high.id,
            turn_no=1,
            disposition_plan_id=p_cr_high.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(hours=1),
            guardrail_reasons=["redline_rule_hit"],
            idempotency_key=f"cr-high-appr-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=2),
            updated_at=now - timedelta(minutes=2),
        )

        # 包含敏感工程字段的追踪记录，绝不可泄露至 WorkThreadDetail
        tr_leak_guard = AgentRunTraceRecord(
            id="TRC-CS-MED-001",
            thread_id="th-cs-med-001",
            session_id="sess-001",
            entity_type="Ticket",
            entity_id=t_cs_med.id,
            turn_no=1,
            status="interrupted",
            step_spans=[{"name": "tool:get_worker_shift_attendance", "status": "ok"}],
            ttft_ms=432,
            total_ms=1287,
            input_tokens=987,
            output_tokens=321,
            cached_input_tokens=0,
            estimated_cost_cny=0.0123,
            git_sha="abc1234",
            prompt_version="ticket_triage_v1@deadbeef",
            rule_set_version="2026.04.v1",
            model_provider="doubao_ark",
            model_id="doubao-seed-2-0-pro-260215",
            idempotency_key=f"trc-med-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=15),
        )

        session.add_all(
            [
                t_auto,
                m_auto,
                p_auto,
                out_auto,
                t_cs_med,
                m_cs_med,
                p_cs_med,
                a_cs_med,
                t_esc,
                m_esc,
                p_esc,
                a_esc,
                cr_high,
                p_cr_high,
                a_cr_high,
                tr_leak_guard,
            ]
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 升级前处置专员视图
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        cs_resp = await client.get("/api/v1/workspace/threads")
        assert cs_resp.status_code == 200
        cs_data = cs_resp.json()

        pending_ids = [item["entity_id"] for item in cs_data["pending"]]
        recent_ids = [item["entity_id"] for item in cs_data["recent"]]
        assert set(pending_ids) == {"TKT-CS-MED-001", "TKT-ESC-001"}
        assert "TKT-AUTO-001" not in pending_ids
        assert "TKT-AUTO-001" in recent_ids
        auto_item = next(i for i in cs_data["recent"] if i["entity_id"] == "TKT-AUTO-001")
        assert auto_item["status"] == "auto_closed"
        assert "CR-HIGH-001" not in pending_ids
        assert "CR-HIGH-001" not in recent_ids

        # 处置专员将 TKT-ESC-001 升级转交风控审核员
        esc_resp = await client.post(
            "/api/v1/approvals/APR-ESC-001/actions",
            json={
                "action": "escalate",
                "risk_level": "medium",
                "decision_note": "涉及仲裁倾向，转风控审核员",
            },
        )
        assert esc_resp.status_code == 200

        # 升级后处置专员视图：TKT-ESC-001 以已升级状态移入近期列表
        cs_after = (await client.get("/api/v1/workspace/threads")).json()
        assert [i["entity_id"] for i in cs_after["pending"]] == ["TKT-CS-MED-001"]
        esc_summary = next(i for i in cs_after["recent"] if i["entity_id"] == "TKT-ESC-001")
        assert esc_summary["status"] == "escalated"

        # 处置专员查看已升级会话详情 -> 存在只读原因，无草稿
        esc_detail_cs = await client.get(f"/api/v1/workspace/threads/{esc_summary['id']}")
        assert esc_detail_cs.status_code == 200
        esc_detail_json = esc_detail_cs.json()
        assert esc_detail_json["draft"] is None
        assert esc_detail_json["read_only_reason"]

        # 处置专员查看 TKT-CS-MED-001 详情 -> 干净的证据与草稿，零字段泄露
        med_item = cs_after["pending"][0]
        med_detail_resp = await client.get(f"/api/v1/workspace/threads/{med_item['id']}")
        assert med_detail_resp.status_code == 200
        med_detail = med_detail_resp.json()
        assert med_detail["draft"] is not None
        assert med_detail["draft"]["approval_id"] == "APR-CS-MED-001"
        assert med_detail["draft"]["kind"] == "outbound_reply"
        assert len(med_detail["evidence_items"]) == 1
        assert "班次记录" in med_detail["evidence_summary"]

        serialized_med = json.dumps(med_detail, ensure_ascii=False)
        for forbidden in (
            "doubao-seed",
            "doubao_ark",
            "input_tokens",
            "output_tokens",
            "ttft_ms",
            "total_ms",
            "ticket_triage_v1@deadbeef",
            "prompt_version",
            "step_spans",
        ):
            assert forbidden not in serialized_med

        # 搜索参数按标题和副标题不区分大小写过滤
        search_resp = await client.get("/api/v1/workspace/threads", params={"q": "静安"})
        assert search_resp.status_code == 200
        search_data = search_resp.json()
        assert any(i["entity_id"] == "TKT-AUTO-001" for i in search_data["recent"])
        assert all(
            "静安" in f"{i['title']} {i['subtitle']}"
            for i in [*search_data["pending"], *search_data["recent"]]
        )

        # 风控审核员登录：优先看到高风险合规预审单，其次为已升级中风险服务工单
        await client.post("/api/v1/auth/logout")
        await _login(client, account="13900002002", password="wings-risk-123")
        cr_list = (await client.get("/api/v1/workspace/threads")).json()
        cr_pending_ids = [i["entity_id"] for i in cr_list["pending"]]
        assert cr_pending_ids == ["CR-HIGH-001", "TKT-ESC-001"]

        # 风控审核员查看 CR-HIGH-001 详情包含改写对比
        cr_thread_id = cr_list["pending"][0]["id"]
        cr_detail = (await client.get(f"/api/v1/workspace/threads/{cr_thread_id}")).json()
        assert cr_detail["draft"]["kind"] == "compliance_rewrite"
        assert len(cr_detail["draft"]["diffs"]) == 1
        assert cr_detail["draft"]["diffs"][0]["original"] == "限35岁以下男性"


async def test_copilot_thread_creation_and_owner_isolation(
    workspace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = workspace_db
    app = _make_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        create_resp = await client.post("/api/v1/workspace/threads")
        assert create_resp.status_code == 201
        created = create_resp.json()
        assert created["category"] == "Copilot"
        assert created["status"] == "chatting"
        assert created["risk_level"] == "neutral"
        assert created["messages"] == []
        thread_id = created["id"]

        list_resp = await client.get("/api/v1/workspace/threads")
        assert list_resp.status_code == 200
        assert any(item["id"] == thread_id for item in list_resp.json()["recent"])

        own_detail = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert own_detail.status_code == 200
        assert own_detail.json()["id"] == thread_id

        # 切换至风控审核员：不可见处置专员的私有 Copilot 工作会话
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        other_list = (await client.get("/api/v1/workspace/threads")).json()
        assert all(item["id"] != thread_id for item in other_list["recent"])

        forbidden_detail = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert forbidden_detail.status_code in (403, 404)

        # 越权修改他人 Copilot 会话视图状态应被拒绝
        forbidden_patch = await client.patch(
            f"/api/v1/workspace/threads/{thread_id}/view-state",
            json={"custom_title": "越权改名", "pinned": True},
        )
        assert forbidden_patch.status_code == 403


async def _snapshot_business_tables(
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    """快照底层业务单据、审批单、外发、审计与追踪表，用于断言视图状态操作零副作用。"""
    async with session_factory() as session:
        t_rows = (
            await session.execute(
                select(Ticket.id, Ticket.status, Ticket.risk_level, Ticket.updated_at).order_by(
                    Ticket.id
                )
            )
        ).all()
        cr_rows = (
            await session.execute(
                select(
                    ComplianceReview.id,
                    ComplianceReview.status,
                    ComplianceReview.risk_level,
                    ComplianceReview.updated_at,
                ).order_by(ComplianceReview.id)
            )
        ).all()
        a_rows = (
            await session.execute(
                select(
                    ApprovalRequest.id,
                    ApprovalRequest.status,
                    ApprovalRequest.assigned_role,
                    ApprovalRequest.updated_at,
                ).order_by(ApprovalRequest.id)
            )
        ).all()
        out_cnt = (
            await session.execute(select(func.count()).select_from(OutboundMessageRecord))
        ).scalar_one()
        audit_cnt = (
            await session.execute(select(func.count()).select_from(AuditEventRecord))
        ).scalar_one()
        trace_cnt = (
            await session.execute(select(func.count()).select_from(AgentRunTraceRecord))
        ).scalar_one()
    return {
        "tickets": [tuple(r) for r in t_rows],
        "reviews": [tuple(r) for r in cr_rows],
        "approvals": [tuple(r) for r in a_rows],
        "outbound_count": out_cnt,
        "audit_count": audit_cnt,
        "trace_count": trace_cnt,
    }


async def test_thread_view_state_lifecycle_and_two_same_role_accounts_isolation(
    workspace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = workspace_db
    app = _make_app(db_url)
    now = datetime.now(tz=UTC)

    # 准备同岗位第二名处置专员账号 + 两条共享 Ticket（未落盘 work_threads 的动态投影）
    async with session_factory() as session, session.begin():
        peer_exists = (
            await session.execute(
                select(StaffAccount).where(StaffAccount.id == "STAFF-CS-002")
            )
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
                    id="SDS-TEST-CS-002",
                    staff_id="STAFF-CS-002",
                    scope_type="all",
                    client_id=None,
                    site_id=None,
                    created_at=now,
                )
            )
        for idx, (tid, risk, updated) in enumerate(
            [
                ("TKT-VS-001", RiskLevel.MEDIUM, now - timedelta(minutes=20)),
                ("TKT-VS-002", RiskLevel.LOW, now - timedelta(minutes=5)),
            ],
            start=1,
        ):
            session.add(
                Ticket(
                    id=tid,
                    worker_id="WK-SH-001",
                    client_id="CL-SH-001",
                    site_id="SITE-SH-001",
                    status=TicketStatus.PENDING_APPROVAL.value,
                    risk_level=risk.value,
                    prescreen_risk_level=risk.value,
                    turn_no=1,
                    city_code="SH",
                    thread_id=f"ticket:{tid}:turn:1",
                    created_at=updated,
                    updated_at=updated,
                )
            )
            session.add(
                DispositionPlan(
                    id=f"DSP-VS-00{idx}",
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=1,
                    summary=f"核查摘要 {tid}",
                    risk_level=risk.value,
                    intent="attendance_inquiry",
                    proposed_reply=f"拟议答复 {tid}",
                    evidence_citations=[],
                    guardrail_reasons=[],
                    auto_closable=False,
                    idempotency_key=f"dsp:vs:{tid}",
                    created_at=updated,
                )
            )
            session.add(
                ApprovalRequest(
                    id=f"APR-VS-00{idx}",
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=1,
                    disposition_plan_id=f"DSP-VS-00{idx}",
                    status=ApprovalStatus.PENDING.value,
                    risk_level=risk.value,
                    assigned_role=ActorRole.CASE_SPECIALIST.value,
                    due_at=now + timedelta(hours=2),
                    idempotency_key=f"apr:vs:{tid}",
                    created_at=updated,
                    updated_at=updated,
                )
            )

    before_snap = await _snapshot_business_tables(session_factory)
    thread_1 = "tkt-TKT-VS-001"
    thread_2 = "tkt-TKT-VS-002"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 员工 A（林晓）登录
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 拒绝空标题 / 纯空白标题
        blank_resp = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"custom_title": "   "},
        )
        assert blank_resp.status_code in (400, 422)

        # 对尚未落盘 work_threads 的动态投影执行重命名 + 置顶
        patch_resp = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"custom_title": "我置顶的夜班补卡核查", "pinned": True},
        )
        assert patch_resp.status_code == 200
        patched = patch_resp.json()
        assert patched["thread_id"] == thread_2
        assert patched["title"] == "我置顶的夜班补卡核查"
        assert patched["custom_title"] == "我置顶的夜班补卡核查"
        assert patched["title_locked"] is True
        assert patched["is_pinned"] is True
        assert patched["pinned_at"] is not None

        # 置顶后排在列表首位，且详情接口同步合并视图状态
        list_a = (await client.get("/api/v1/workspace/threads")).json()
        assert list_a["pending"][0]["id"] == thread_2
        assert list_a["pending"][0]["title"] == "我置顶的夜班补卡核查"
        assert list_a["pending"][0]["is_pinned"] is True
        assert list_a["pending"][0]["title_locked"] is True

        detail_a = (await client.get(f"/api/v1/workspace/threads/{thread_2}")).json()
        assert detail_a["title"] == "我置顶的夜班补卡核查"
        assert detail_a["is_pinned"] is True
        assert detail_a["title_locked"] is True

        # 搜索能命中自定义标题
        search_a = (
            await client.get("/api/v1/workspace/threads", params={"q": "夜班补卡核查"})
        ).json()
        assert [item["id"] for item in search_a["pending"]] == [thread_2]

        # 归档：从 active 消失，进入 archived
        arch_resp = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"archived": True},
        )
        assert arch_resp.status_code == 200
        assert arch_resp.json()["is_archived"] is True

        active_after_arch = (await client.get("/api/v1/workspace/threads")).json()
        assert all(item["id"] != thread_2 for item in active_after_arch["pending"])
        archived_list = (
            await client.get("/api/v1/workspace/threads", params={"view": "archived"})
        ).json()
        assert [item["id"] for item in archived_list["pending"]] == [thread_2]

        # 取消归档 -> 回到 active，保留置顶与标题
        unarch_resp = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"archived": False},
        )
        assert unarch_resp.status_code == 200
        assert unarch_resp.json()["is_archived"] is False
        assert unarch_resp.json()["is_pinned"] is True
        assert unarch_resp.json()["title"] == "我置顶的夜班补卡核查"

        # 软删除 -> active 和 archived 均不可见，但详情仍可读取以便撤销/刷新
        del_resp = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"deleted": True},
        )
        assert del_resp.status_code == 200
        assert del_resp.json()["is_deleted"] is True

        active_after_del = (await client.get("/api/v1/workspace/threads")).json()
        assert all(item["id"] != thread_2 for item in active_after_del["pending"])
        archived_after_del = (
            await client.get("/api/v1/workspace/threads", params={"view": "archived"})
        ).json()
        assert all(item["id"] != thread_2 for item in archived_after_del["pending"])
        detail_after_del = await client.get(f"/api/v1/workspace/threads/{thread_2}")
        assert detail_after_del.status_code == 200

        # 切换到同岗位第二员工账号 B（周宁）：完全隔离！
        await client.post("/api/v1/auth/logout")
        await _login(client, account="zhou.ning@wings-hr.cn", password="wings-staff-456")

        list_b = (await client.get("/api/v1/workspace/threads")).json()
        ids_b = [item["id"] for item in list_b["pending"]]
        assert thread_1 in ids_b
        assert thread_2 in ids_b
        assert list_b["pending"][0]["id"] == thread_1  # 中风险优先，未受 A 置顶影响
        row_b2 = next(item for item in list_b["pending"] if item["id"] == thread_2)
        assert row_b2["title"] != "我置顶的夜班补卡核查"
        assert row_b2["is_pinned"] is False
        assert row_b2["is_archived"] is False
        assert row_b2["title_locked"] is False

        # B 独立重命名 thread_2
        patch_b = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"custom_title": "周宁自己的备注标题"},
        )
        assert patch_b.status_code == 200
        assert patch_b.json()["title"] == "周宁自己的备注标题"

        # 切回员工 A 并撤销软删除：A 仍看到自己的标题与置顶状态
        await client.post("/api/v1/auth/logout")
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        undo_resp = await client.patch(
            f"/api/v1/workspace/threads/{thread_2}/view-state",
            json={"deleted": False, "pinned": False},
        )
        assert undo_resp.status_code == 200
        assert undo_resp.json()["is_deleted"] is False
        assert undo_resp.json()["is_pinned"] is False
        assert undo_resp.json()["title"] == "我置顶的夜班补卡核查"

    # 校验底层业务/审批/外发/审计/追踪表完全零变更
    after_snap = await _snapshot_business_tables(session_factory)
    assert after_snap == before_snap

    # 校验共享 work_threads.title 未被员工个人改名覆盖
    async with session_factory() as session:
        wt_row = (
            await session.execute(select(WorkThread).where(WorkThread.id == thread_2))
        ).scalar_one()
        assert wt_row.title != "我置顶的夜班补卡核查"
        assert wt_row.title != "周宁自己的备注标题"


async def test_external_wakeup_hooks_restore_archived_and_deleted_threads(
    workspace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = workspace_db
    app = _make_app(db_url)
    now = datetime.now(tz=UTC)
    suffix = uuid.uuid4().hex[:8]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. 创建一个进入 pending_approval 的真实服务工单（触发 tickets/workflow.py 钩子）
        create_resp = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-wake-1-{suffix}",
                "worker_code": "WK-SZ-001",
                "site_code": "SZ-BAOAN-01",
                "content": "4月12日宝安分拣夜班干满8小时但系统显示缺卡，请核查工时。",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert create_resp.status_code == 200
        ticket_id = create_resp.json()["ticket_id"]
        thread_id = f"tkt-{ticket_id}"

        # 林晓重命名 + 置顶 + 归档 + 软删除
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        p1 = await client.patch(
            f"/api/v1/workspace/threads/{thread_id}/view-state",
            json={
                "custom_title": "宝安缺卡重点跟进",
                "pinned": True,
                "archived": True,
                "deleted": True,
            },
        )
        assert p1.status_code == 200
        assert p1.json()["is_archived"] is True
        assert p1.json()["is_deleted"] is True

        # 确认当前在 active 与 archived 中都不可见
        assert all(
            i["id"] != thread_id
            for i in (await client.get("/api/v1/workspace/threads")).json()["pending"]
        )
        assert all(
            i["id"] != thread_id
            for i in (
                await client.get("/api/v1/workspace/threads", params={"view": "archived"})
            ).json()["pending"]
        )

        # 钩子 1（tickets/intake.py）：PENDING_APPROVAL 收到跟进消息自动唤醒并保留标题与置顶
        followup_resp = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-wake-followup-{suffix}",
                "worker_code": "WK-SZ-001",
                "site_code": "SZ-BAOAN-01",
                "ticket_id": ticket_id,
                "content": "补充一下，当晚班长也在现场确认我完成了分拣任务。",
                "occurred_at": "2026-04-15T10:15:00Z",
                "execution": "sync",
            },
        )
        assert followup_resp.status_code == 200

        woken_list = (await client.get("/api/v1/workspace/threads")).json()
        woken_item = next(
            (i for i in woken_list["pending"] if i["id"] == thread_id), None
        )
        assert woken_item is not None
        assert woken_item["title"] == "宝安缺卡重点跟进"
        assert woken_item["title_locked"] is True
        assert woken_item["is_pinned"] is True
        assert woken_item["is_archived"] is False

        # 钩子 2（hitl/service.py）：陈默此前已归档隐藏该工单，升级转交时自动唤醒陈默视野
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        cr_hide = await client.patch(
            f"/api/v1/workspace/threads/{thread_id}/view-state",
            json={
                "custom_title": "风控侧留存标题",
                "pinned": True,
                "archived": True,
                "deleted": True,
            },
        )
        assert cr_hide.status_code == 200

        await client.post("/api/v1/auth/logout")
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        async with session_factory() as session:
            appr = (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == "Ticket",
                        ApprovalRequest.entity_id == ticket_id,
                    )
                    .order_by(ApprovalRequest.turn_no.desc())
                    .limit(1)
                )
            ).scalar_one()
        esc_resp = await client.post(
            f"/api/v1/approvals/{appr.id}/actions",
            json={"action": "escalate", "risk_level": "medium", "decision_note": "升级复核"},
        )
        assert esc_resp.status_code == 200

        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        cr_list = (await client.get("/api/v1/workspace/threads")).json()
        cr_woken = next((i for i in cr_list["pending"] if i["id"] == thread_id), None)
        assert cr_woken is not None
        assert cr_woken["title"] == "风控侧留存标题"
        assert cr_woken["is_pinned"] is True
        assert cr_woken["is_archived"] is False

        # 钩子 3 & 4：直接验证 wake_thread_for_pending 对 ComplianceReview 的唤醒语义
        from wings.platform.workspace.view_state import wake_thread_for_pending

        async with session_factory() as session, session.begin():
            cr_id = f"CR-WAKE-{suffix}"
            cr_thread_id = f"cr-{cr_id}"
            session.add(
                WorkThread(
                    id=cr_thread_id,
                    category="ComplianceReview",
                    entity_type="ComplianceReview",
                    entity_id=cr_id,
                    owner_staff_id=None,
                    assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
                    title="预审唤醒测试",
                    subtitle="测试",
                    status="pending",
                    risk_level="high",
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            session.add(
                StaffThreadState(
                    id=f"STS-WAKE-{suffix}",
                    staff_id="STAFF-CR-001",
                    thread_id=cr_thread_id,
                    custom_title="保留自定义预审标题",
                    title_locked=True,
                    pinned_at=now,
                    archived_at=now,
                    deleted_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            woken_count = await wake_thread_for_pending(
                session, entity_type="ComplianceReview", entity_id=cr_id
            )
            assert woken_count == 1
            refreshed_state = (
                await session.execute(
                    select(StaffThreadState).where(
                        StaffThreadState.id == f"STS-WAKE-{suffix}"
                    )
                )
            ).scalar_one()
            assert refreshed_state.archived_at is None
            assert refreshed_state.deleted_at is None
            assert refreshed_state.custom_title == "保留自定义预审标题"
            assert refreshed_state.title_locked is True
            assert refreshed_state.pinned_at is not None
