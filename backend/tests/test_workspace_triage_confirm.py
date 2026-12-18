"""Real-PostgreSQL HTTP API seam tests for T3 (#30): streaming progress & single-CTA confirm."""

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
from wings.domain_ledger import (
    ComplianceReview,
    Ticket,
    TicketMessage,
    reset_sandbox_ledger,
)
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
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

FORBIDDEN_TECH_TERMS = (
    "doubao",
    "gemini",
    "input_tokens",
    "output_tokens",
    "ttft_ms",
    "total_ms",
    "prompt_version",
    "git_sha",
    "step_spans",
    "get_worker_shift_attendance",
    "get_worker_payout_breakdown",
    "search_compliance_rules",
    "get_settlement_batch_audit",
    "get_client_compliance_profile",
    "reason_and_act",
    "post_guardrail",
    "persist_outcome",
)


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
async def triage_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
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


def _make_app(db_url: str, adapter: FakeLLMProviderAdapter | None = None) -> Any:
    effective_adapter = adapter or FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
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
            ProviderName.DOUBAO_ARK: effective_adapter,
            ProviderName.GOOGLE_GEMINI: effective_adapter,
        },
        validate_gateway_on_startup=False,
    )


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> None:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200


def _parse_sse_events(body_text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in body_text.split("\n\n"):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        for line in lines:
            if line.startswith("data:"):
                payload_str = line[len("data:") :].strip()
                events.append(json.loads(payload_str))
    return events


async def test_stream_translates_ag_ui_progress_to_human_lines_without_leaks(
    triage_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = triage_db
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_shift_stream",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    ),
                    ToolCall(
                        id="tc_payout_stream",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    ),
                ],
                usage=TokenUsage(input_tokens=280, output_tokens=64),
                ttft_ms=15,
                latency_ms=25,
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "overtime_and_deduction_dispute",
                        "risk_level": "medium",
                        "summary": "核实存在2小时延长工时及不合规扣款项，已拟定对零工的核实答复。",
                        "proposed_reply": (
                            "您好，已核对您在浦东门店的班次与结算记录，"
                            "我们将尽快为您补核加班津贴并退还违规扣款。"
                        ),
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                                "record_id": "SH-20260411-003",
                                "verified_facts": {
                                    "shift_date": "2026-04-11",
                                    "scheduled_hours": 8.0,
                                    "approved_hours": 8.0,
                                    "overtime_hours": 2.0,
                                    "attendance_status": "normal",
                                },
                            },
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-20260414-003",
                                "verified_facts": {
                                    "has_unlawful_deduction": True,
                                },
                            },
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=320, output_tokens=110),
                ttft_ms=18,
                latency_ms=35,
            ),
        ],
    )
    app = _make_app(db_url, adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Ingest deferred Ticket (creates processing Ticket waiting to run)
        ingest_resp = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-stream-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-003",
                "content": "4月11日加班2小时怎么没发加班费，还扣了50元工服费？",
                "occurred_at": datetime.now(tz=UTC).isoformat(),
                "execution": "deferred",
            },
        )
        assert ingest_resp.status_code == 202
        ticket_id = ingest_resp.json()["ticket_id"]
        thread_id = f"tkt-{ticket_id}"

        # Unauthenticated stream request must 401
        unauth_stream = await client.get(f"/api/v1/workspace/threads/{thread_id}/stream")
        assert unauth_stream.status_code == 401

        # Authenticated ComplianceReviewer streams human-readable progress -> done WorkThreadDetail
        # (WK-SH-003 unlawful deduction triggers high risk -> assigned to ComplianceReviewer)
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        stream_resp = await client.get(f"/api/v1/workspace/threads/{thread_id}/stream")
        assert stream_resp.status_code == 200
        assert "text/event-stream" in stream_resp.headers.get("content-type", "")

        raw_sse = stream_resp.text
        for forbidden in FORBIDDEN_TECH_TERMS:
            assert forbidden not in raw_sse

        events = _parse_sse_events(raw_sse)
        progress_texts = [e["text"] for e in events if e.get("type") == "progress"]
        done_events = [e for e in events if e.get("type") == "done"]

        assert len(progress_texts) >= 2
        assert any("班次" in t or "考勤" in t for t in progress_texts)
        assert any("结算" in t or "扣款" in t or "规则" in t or "核查" in t for t in progress_texts)
        assert len(done_events) == 1

        detail = done_events[0]["thread"]
        assert detail["id"] == thread_id
        assert detail["status"] == "pending"
        assert detail["draft"] is not None
        assert detail["draft"]["kind"] == "outbound_reply"
        assert len(detail["evidence_items"]) >= 1
        assert detail["evidence_summary"]
        ai_msgs = [m for m in detail["messages"] if m["sender"] == "ai"]
        assert len(ai_msgs) == 1
        assert ai_msgs[0]["fact_summary_card"] is not None
        assert len(ai_msgs[0]["fact_summary_card"]["items"]) >= 1

        # Calling /stream on an already-resolved/pending thread returns clean completion state
        second_stream = await client.get(f"/api/v1/workspace/threads/{thread_id}/stream")
        assert second_stream.status_code == 200
        second_events = _parse_sse_events(second_stream.text)
        assert len([e for e in second_events if e.get("type") == "done"]) == 1


async def test_confirm_ticket_unedited_and_inline_edited_with_pii_guard_and_role_gate(
    triage_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = triage_db
    app = _make_app(db_url)

    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        # 1. Medium-risk pending Ticket for CaseSpecialist (will be confirmed unedited)
        t1 = Ticket(
            id="TKT-CONF-001",
            worker_id="WK-SH-001",
            client_id="CL-SH-001",
            site_id="SITE-SH-001",
            status=TicketStatus.PENDING_APPROVAL.value,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            prescreen_risk_level=RiskLevel.MEDIUM.value,
            city_code="SH",
            thread_id="th-conf-001",
            created_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(minutes=8),
        )
        m1 = TicketMessage(
            id="MSG-CONF-001",
            ticket_id=t1.id,
            turn_no=1,
            role="worker",
            content_redacted="请核对4月10日班次考勤。",
            occurred_at=now - timedelta(minutes=10),
            created_at=now - timedelta(minutes=10),
        )
        p1 = DispositionPlan(
            id="DSP-CONF-001",
            entity_type="Ticket",
            entity_id=t1.id,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            intent="attendance_inquiry",
            summary="已核对4月10日静安门店班次工时，建议说明后发出。",
            proposed_reply="您好，经核实4月10日班次工时为8小时，补贴将随下期结算发放。",
            evidence_citations=[
                {
                    "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                    "record_id": "SH-20260410-001",
                    "verified_facts": {
                        "shift_date": "2026-04-10",
                        "site_code": "SH-JINGAN-01",
                        "scheduled_hours": 8.0,
                        "approved_hours": 8.0,
                        "overtime_hours": 0.0,
                        "hourly_rate_cny": 28.0,
                        "attendance_status": "normal",
                    },
                    "verification_status": "verified",
                }
            ],
            auto_closable=False,
            idempotency_key=f"conf1-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=8),
        )
        a1 = ApprovalRequest(
            id="APR-CONF-001",
            entity_type="Ticket",
            entity_id=t1.id,
            turn_no=1,
            disposition_plan_id=p1.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.MEDIUM.value,
            assigned_role=ActorRole.CASE_SPECIALIST.value,
            due_at=now + timedelta(hours=2),
            idempotency_key=f"conf1-appr-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=8),
            updated_at=now - timedelta(minutes=8),
        )

        # 2. Medium-risk pending Ticket for CaseSpecialist (will be inline-edited with PII)
        t2 = Ticket(
            id="TKT-CONF-002",
            worker_id="WK-SH-003",
            client_id="CL-SH-001",
            site_id="SITE-SH-002",
            status=TicketStatus.PENDING_APPROVAL.value,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            prescreen_risk_level=RiskLevel.MEDIUM.value,
            city_code="SH",
            thread_id="th-conf-002",
            created_at=now - timedelta(minutes=6),
            updated_at=now - timedelta(minutes=4),
        )
        m2 = TicketMessage(
            id="MSG-CONF-002",
            ticket_id=t2.id,
            turn_no=1,
            role="worker",
            content_redacted="加班费什么时候补发？",
            occurred_at=now - timedelta(minutes=6),
            created_at=now - timedelta(minutes=6),
        )
        p2 = DispositionPlan(
            id="DSP-CONF-002",
            entity_type="Ticket",
            entity_id=t2.id,
            turn_no=1,
            risk_level=RiskLevel.MEDIUM.value,
            intent="overtime_inquiry",
            summary="核实存在2小时延长工时，等待专员确认补发话术。",
            proposed_reply="您好，经核查您4月11日加班2小时，我们将尽快为您核发补发款项。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"conf2-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=4),
        )
        a2 = ApprovalRequest(
            id="APR-CONF-002",
            entity_type="Ticket",
            entity_id=t2.id,
            turn_no=1,
            disposition_plan_id=p2.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.MEDIUM.value,
            assigned_role=ActorRole.CASE_SPECIALIST.value,
            due_at=now + timedelta(hours=2),
            idempotency_key=f"conf2-appr-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=4),
            updated_at=now - timedelta(minutes=4),
        )

        # 3. High-risk pending ComplianceReview for ComplianceReviewer
        cr_high = ComplianceReview(
            id="CR-CONF-HIGH-001",
            review_code="CR-CONF-HIGH-001",
            client_id="CL-SZ-001",
            site_id="SITE-SZ-001",
            review_type=ComplianceReviewType.JOB_POSTING.value,
            target_text_redacted="限35岁以下男性，入职押3天工资",
            status=ComplianceReviewStatus.PENDING_APPROVAL.value,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SZ",
            thread_id="th-cr-conf-high-001",
            violations_json=[
                {
                    "excerpt": "限35岁以下男性",
                    "rule_ref": "NAT-DISC-001@1.0",
                    "severity": "high",
                    "reason": "涉嫌年龄与性别就业歧视",
                    "rewrite_suggestion": "年满18周岁，身体健康且能胜任仓储分拣工作",
                }
            ],
            created_at=now - timedelta(minutes=3),
            updated_at=now - timedelta(minutes=2),
        )
        p_cr = DispositionPlan(
            id="DSP-CR-CONF-001",
            entity_type="ComplianceReview",
            entity_id=cr_high.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="compliance_review:job_posting",
            summary="检测到就业歧视与押扣工资风险，建议按下方改写后发布。",
            proposed_reply="建议调整为：年满18周岁，能胜任仓储分拣工作，按周期足额结算服务费。",
            evidence_citations=[
                {
                    "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                    "record_id": "NAT-DISC-001@1.0",
                    "verified_facts": {
                        "rule_code": "NAT-DISC-001",
                        "jurisdiction": "NATIONAL",
                        "category": "就业反歧视",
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
            idempotency_key=f"cr-conf-plan-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=2),
        )
        a_cr = ApprovalRequest(
            id="APR-CR-CONF-001",
            entity_type="ComplianceReview",
            entity_id=cr_high.id,
            turn_no=1,
            disposition_plan_id=p_cr.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(hours=1),
            guardrail_reasons=["redline_rule_hit"],
            idempotency_key=f"cr-conf-appr-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=2),
            updated_at=now - timedelta(minutes=2),
        )
        session.add_all([t1, m1, p1, a1, t2, m2, p2, a2, cr_high, p_cr, a_cr])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Unauthenticated confirm must 401
        unauth_confirm = await client.post("/api/v1/workspace/threads/tkt-TKT-CONF-001/confirm")
        assert unauth_confirm.status_code == 401

        # CaseSpecialist login
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # Role gate: CaseSpecialist CANNOT confirm ComplianceReviewer's high-risk CR
        forbidden_cr = await client.post(
            "/api/v1/workspace/threads/cr-CR-CONF-HIGH-001/confirm",
            json={},
        )
        assert forbidden_cr.status_code == 403

        # Blank edited_content must 422
        blank_edit = await client.post(
            "/api/v1/workspace/threads/tkt-TKT-CONF-001/confirm",
            json={"edited_content": "   "},
        )
        assert blank_edit.status_code == 422

        # 1. Confirm TKT-CONF-001 unedited -> APPROVE
        confirm_1 = await client.post(
            "/api/v1/workspace/threads/tkt-TKT-CONF-001/confirm",
            json={},
        )
        assert confirm_1.status_code == 200
        detail_1 = confirm_1.json()
        assert detail_1["status"] == "resolved"
        assert detail_1["draft"] is None
        assert detail_1["sent_summary"] is not None
        assert "【由 AI " in detail_1["sent_summary"]
        assert "经核实4月10日班次工时为8小时" in detail_1["sent_summary"]
        assert any(m["sender"] == "system" for m in detail_1["messages"])

        # Duplicate confirm must 409
        dup_confirm = await client.post("/api/v1/workspace/threads/tkt-TKT-CONF-001/confirm")
        assert dup_confirm.status_code == 409

        # 2. Confirm TKT-CONF-002 with inline edit containing PII -> EDIT_AND_APPROVE + PII scrubbed
        confirm_2 = await client.post(
            "/api/v1/workspace/threads/tkt-TKT-CONF-002/confirm",
            json={
                "edited_content": (
                    "顾长安您好，明晚18点前将补发2小时加班费，如有疑问请联系13800138000。"
                ),
            },
        )
        assert confirm_2.status_code == 200
        detail_2 = confirm_2.json()
        assert detail_2["status"] == "resolved"
        assert detail_2["draft"] is None
        assert detail_2["sent_summary"] is not None
        assert "13800138000" not in detail_2["sent_summary"]
        assert "顾长安" not in detail_2["sent_summary"]
        assert "明晚18点前将补发2小时加班费" in detail_2["sent_summary"]

        # Sidebar list for CaseSpecialist: both confirmed tickets moved from pending -> recent
        cs_threads = (await client.get("/api/v1/workspace/threads")).json()
        assert cs_threads["pending"] == []
        recent_ids = {item["entity_id"] for item in cs_threads["recent"]}
        assert {"TKT-CONF-001", "TKT-CONF-002"}.issubset(recent_ids)

        # ComplianceReviewer logs in and confirms CR-CONF-HIGH-001 with inline edit
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        # Role gate: ComplianceReviewer cannot confirm CaseSpecialist's thread (if still pending)
        confirm_cr = await client.post(
            "/api/v1/workspace/threads/cr-CR-CONF-HIGH-001/confirm",
            json={
                "edited_content": (
                    "请修改为：年满18周岁，胜任仓储分拣作业，按周足额结算，严禁收取押金。"
                ),
            },
        )
        assert confirm_cr.status_code == 200
        cr_detail = confirm_cr.json()
        assert cr_detail["status"] == "resolved"
        assert cr_detail["draft"] is None
        assert cr_detail["sent_summary"] is not None
        assert "严禁收取押金" in cr_detail["sent_summary"]

        cr_threads = (await client.get("/api/v1/workspace/threads")).json()
        assert all(item["entity_id"] != "CR-CONF-HIGH-001" for item in cr_threads["pending"])
        assert any(item["entity_id"] == "CR-CONF-HIGH-001" for item in cr_threads["recent"])

    # Verify PostgreSQL domain_ledger + delivery_and_audit + work_thread_messages persistence
    async with session_factory() as session:
        out_1 = (
            await session.execute(
                select(OutboundMessageRecord).where(
                    OutboundMessageRecord.entity_type == "Ticket",
                    OutboundMessageRecord.entity_id == "TKT-CONF-001",
                )
            )
        ).scalar_one()
        assert out_1.origin == OutboundOrigin.AI_APPROVED.value

        out_2 = (
            await session.execute(
                select(OutboundMessageRecord).where(
                    OutboundMessageRecord.entity_type == "Ticket",
                    OutboundMessageRecord.entity_id == "TKT-CONF-002",
                )
            )
        ).scalar_one()
        assert out_2.origin == OutboundOrigin.AI_EDITED_APPROVED.value
        assert "13800138000" not in out_2.content
        assert "顾长安" not in out_2.content

        audit_2 = (
            await session.execute(
                select(AuditEventRecord).where(
                    AuditEventRecord.entity_type == "Ticket",
                    AuditEventRecord.entity_id == "TKT-CONF-002",
                    AuditEventRecord.event_type == "approval_edited_approved",
                )
            )
        ).scalar_one()
        assert audit_2.actor_role == ActorRole.CASE_SPECIALIST.value

        cr_row = (
            await session.execute(
                select(ComplianceReview).where(ComplianceReview.id == "CR-CONF-HIGH-001")
            )
        ).scalar_one()
        assert cr_row.status == ComplianceReviewStatus.COMPLETED.value
        assert cr_row.verdict == "pass_with_edits"

        wt_msgs = (
            (
                await session.execute(
                    select(WorkThreadMessage).where(
                        WorkThreadMessage.thread_id == "tkt-TKT-CONF-001",
                        WorkThreadMessage.sender_type == "system",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(wt_msgs) == 1


async def test_compliance_settlement_batch_stream_confirm_and_copilot_guard(
    triage_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = triage_db
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_batch_audit",
                        name="get_settlement_batch_audit",
                        arguments={"batch_id": "BATCH-SZ-202604-02"},
                    ),
                    ToolCall(
                        id="tc_rules_tax",
                        name="search_compliance_rules",
                        arguments={"query": "四流合一", "city_code": "SZ"},
                    ),
                ],
                usage=TokenUsage(input_tokens=250, output_tokens=60),
                ttft_ms=10,
                latency_ms=20,
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "block",
                        "risk_level": "high",
                        "summary": "结算批次存在四流不一致与在册员工重叠，建议拦截放款。",
                        "proposed_reply": (
                            "该批次四流合一核验未通过且存在在册人员重叠，已暂缓放款，"
                            "请补充履约凭证并剔除在册人员后重新提交。"
                        ),
                        "violations": [],
                        "previous_violation_checks": [],
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SETTLEMENT_BATCH.value,
                                "record_id": "SB-SZ-202604-02",
                                "verified_facts": {"four_flow_passed": False},
                            }
                        ],
                        "reconcile_action": {"action": "block_settlement_batch"},
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=300, output_tokens=100),
                ttft_ms=12,
                latency_ms=25,
            ),
        ],
    )
    app = _make_app(db_url, adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Ingest deferred settlement_batch ComplianceReview
        ingest_cr = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-cr-batch-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SZ",
                "site_code": "SZ-BAOAN-01",
                "review_type": "settlement_batch",
                "settlement_batch_code": "BATCH-SZ-202604-02",
                "occurred_at": datetime.now(tz=UTC).isoformat(),
                "execution": "deferred",
            },
        )
        assert ingest_cr.status_code == 202
        review_id = ingest_cr.json()["review_id"]
        cr_thread_id = f"cr-{review_id}"

        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        stream_resp = await client.get(f"/api/v1/workspace/threads/{cr_thread_id}/stream")
        assert stream_resp.status_code == 200
        for forbidden in FORBIDDEN_TECH_TERMS:
            assert forbidden not in stream_resp.text

        events = _parse_sse_events(stream_resp.text)
        progress_texts = [e["text"] for e in events if e.get("type") == "progress"]
        assert any("结算批次" in t or "四流" in t for t in progress_texts)
        done_evt = next(e for e in events if e.get("type") == "done")
        detail = done_evt["thread"]
        assert detail["status"] == "pending"
        assert detail["draft"]["kind"] == "settlement_block"
        assert detail["draft"]["primary_action_label"] == "确认发出拦截通知"
        assert detail["draft"]["batch_metrics"] is not None

        # Confirm settlement block -> resolved & moved to recent
        confirm_resp = await client.post(
            f"/api/v1/workspace/threads/{cr_thread_id}/confirm",
            json={},
        )
        assert confirm_resp.status_code == 200
        confirmed = confirm_resp.json()
        assert confirmed["status"] == "resolved"
        assert confirmed["draft"] is None
        assert confirmed["sent_summary"] is not None
        assert len(confirmed["sent_messages"]) == 1

        # Copilot guard: cannot confirm Copilot thread (422) and other staff cannot stream (403)
        cp_create = await client.post("/api/v1/workspace/threads", json={"title": "自用查证"})
        assert cp_create.status_code == 201
        cp_id = cp_create.json()["id"]

        cp_confirm = await client.post(f"/api/v1/workspace/threads/{cp_id}/confirm", json={})
        assert cp_confirm.status_code == 422

        await client.post("/api/v1/auth/logout")
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        cp_stream_other = await client.get(f"/api/v1/workspace/threads/{cp_id}/stream")
        assert cp_stream_other.status_code == 403

    async with session_factory() as session:
        cr_db = (
            await session.execute(
                select(ComplianceReview).where(ComplianceReview.id == review_id)
            )
        ).scalar_one()
        assert cr_db.status == ComplianceReviewStatus.COMPLETED.value
        assert cr_db.verdict == "block"
