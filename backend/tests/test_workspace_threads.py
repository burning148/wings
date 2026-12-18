"""Real-PostgreSQL HTTP API seam tests for T2 (#29): WorkThread ledger & workspace endpoints."""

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
from sqlalchemy import delete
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
from wings.platform.workspace import WorkThread, WorkThreadMessage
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
        # Unauthenticated must 401 even with spoofed header
        unauth_list = await client.get(
            "/api/v1/workspace/threads",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
        )
        assert unauth_list.status_code == 401

        unauth_create = await client.post("/api/v1/workspace/threads")
        assert unauth_create.status_code == 401

        unauth_detail = await client.get("/api/v1/workspace/threads/cr-CR-WS-AUTH-1")
        assert unauth_detail.status_code == 401

        # Authenticated CaseSpecialist with spoofed ComplianceReviewer header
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
        # 1. Low-risk AI auto-closed Ticket -> quiet in CaseSpecialist recent, NOT pending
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

        # 2. Medium-risk pending Ticket for CaseSpecialist (to stay pending for CS)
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

        # 3. Medium-risk pending Ticket for CaseSpecialist (escalated to ComplianceReviewer)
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

        # 4. High-risk pending ComplianceReview for ComplianceReviewer (with diffs & batch)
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

        # Trace with sensitive engineering fields that MUST NEVER leak into WorkThreadDetail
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
        # CaseSpecialist view BEFORE escalation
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

        # CaseSpecialist escalates TKT-ESC-001 to ComplianceReviewer
        esc_resp = await client.post(
            "/api/v1/approvals/APR-ESC-001/actions",
            json={
                "action": "escalate",
                "risk_level": "medium",
                "decision_note": "涉及仲裁倾向，转风控审核员",
            },
        )
        assert esc_resp.status_code == 200

        # CaseSpecialist view AFTER escalation: TKT-ESC-001 moves to recent as escalated
        cs_after = (await client.get("/api/v1/workspace/threads")).json()
        assert [i["entity_id"] for i in cs_after["pending"]] == ["TKT-CS-MED-001"]
        esc_summary = next(i for i in cs_after["recent"] if i["entity_id"] == "TKT-ESC-001")
        assert esc_summary["status"] == "escalated"

        # CaseSpecialist reads detail of escalated thread -> read_only_reason set, no draft
        esc_detail_cs = await client.get(f"/api/v1/workspace/threads/{esc_summary['id']}")
        assert esc_detail_cs.status_code == 200
        esc_detail_json = esc_detail_cs.json()
        assert esc_detail_json["draft"] is None
        assert esc_detail_json["read_only_reason"]

        # CaseSpecialist reads detail of TKT-CS-MED-001 -> clean evidence + draft, zero leaks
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

        # Search query filters by title/subtitle case-insensitively
        search_resp = await client.get("/api/v1/workspace/threads", params={"q": "静安"})
        assert search_resp.status_code == 200
        search_data = search_resp.json()
        assert any(i["entity_id"] == "TKT-AUTO-001" for i in search_data["recent"])
        assert all(
            "静安" in f"{i['title']} {i['subtitle']}"
            for i in [*search_data["pending"], *search_data["recent"]]
        )

        # ComplianceReviewer login: sees high-risk CR first, then escalated medium Ticket
        await client.post("/api/v1/auth/logout")
        await _login(client, account="13900002002", password="wings-risk-123")
        cr_list = (await client.get("/api/v1/workspace/threads")).json()
        cr_pending_ids = [i["entity_id"] for i in cr_list["pending"]]
        assert cr_pending_ids == ["CR-HIGH-001", "TKT-ESC-001"]

        # ComplianceReviewer detail for CR-HIGH-001 includes diffs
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

        # Switch to ComplianceReviewer: must NOT see CaseSpecialist's private Copilot thread
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        other_list = (await client.get("/api/v1/workspace/threads")).json()
        assert all(item["id"] != thread_id for item in other_list["recent"])

        forbidden_detail = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert forbidden_detail.status_code in (403, 404)
