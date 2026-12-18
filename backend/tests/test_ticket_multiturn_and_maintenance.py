"""Real-PostgreSQL TDD tests for Ticket #22 (T8): multi-turn rehydration, concurrent pending
escalation, 4th-turn & ¥0.08 cost circuit breakers, and checkpoint TTL maintenance CLI.

Uses ONLY sanctioned seams (FakeLLMProviderAdapter, InMemoryTelemetryExporter) with ZERO
SQLAlchemy session or repository mocks against real PostgreSQL `wings_eval_t8` / `wings_eval`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
)
from wings.domain_ledger import Ticket, TicketMessage, reset_sandbox_ledger
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
from wings.platform.hitl import ApprovalRequest
from wings.shared import (
    ActorRole,
    EvidenceSourceType,
    OutboundOrigin,
    RiskLevel,
    TicketStatus,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _get_eval_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL eval database not reachable: {exc}")


@pytest_asyncio.fixture
async def eval_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


def _make_test_app(
    *,
    db_url: str,
    fake_adapter: FakeLLMProviderAdapter,
    exporter: InMemoryTelemetryExporter | None = None,
    daily_budget_cny: Decimal = Decimal("20.00"),
) -> Any:
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
        daily_llm_budget_cny=daily_budget_cny,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: fake_adapter,
            ProviderName.GOOGLE_GEMINI: fake_adapter,
        },
        telemetry_exporter=exporter or InMemoryTelemetryExporter(),
    )


async def test_multiturn_edit_approve_rehydration_reuses_citations_and_isolates_threads(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    discarded_ai_draft = "AI原始草稿：请自行联系门店店长核实夜班补贴，我暂时无法确认。"
    human_edited_final = (
        "人工终稿：已为您核实4月10日班次8小时及本期实发672元，并登记补发50元夜班补贴于周五到账。"
    )

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # Turn 1 Step 1: fetch shift & payout tools
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_mt_s1",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-04-10", "date_to": "2026-04-12"},
                    ),
                    ToolCall(
                        id="tc_mt_p1",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    ),
                ],
                usage=TokenUsage(input_tokens=220, output_tokens=60),
            ),
            # Turn 1 Step 2: medium risk -> pending_approval (will be Edit & Approved by human)
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "allowance_discrepancy_inquiry",
                        "risk_level": "medium",
                        "summary": "核对4月10日正常班次8小时、本期实发672元，夜班补贴待人工确认。",
                        "proposed_reply": discarded_ai_draft,
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                                "record_id": "SH-20260410-001",
                                "verified_facts": {
                                    "approved_hours": 8.0,
                                    "attendance_status": "normal",
                                },
                            },
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-20260414-001",
                                "verified_facts": {
                                    "net_amount_cny": 672.0,
                                    "payout_status": "paid",
                                },
                            },
                        ],
                        "reconcile_action": {"action": "check_night_allowance"},
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=300, output_tokens=110),
            ),
            # Turn 2 Step 1: ZERO tool calls! Reuses Turn-1 verified citations from whitelist
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "followup_confirmation",
                        "risk_level": "low",
                        "summary": "复核前轮8小时工时与672元实发事实，重申人工确认的周五补贴。",
                        "proposed_reply": (
                            "再次为您确认：您4月10日班次核定工时为8小时，本期实发672元已到账，"
                            "人工专员已登记的50元夜班补贴将于周五随薪资发放。"
                        ),
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                                "record_id": "SH-20260410-001",
                                "verified_facts": {
                                    "approved_hours": 8.0,
                                    "attendance_status": "normal",
                                },
                            },
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-20260414-001",
                                "verified_facts": {
                                    "net_amount_cny": 672.0,
                                    "payout_status": "paid",
                                },
                            },
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=260, output_tokens=90),
            ),
            # Turn 3 Step 1: deferred AG-UI follow-up, still reuses Turn-1 verified citation
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "followup_receipt_confirm",
                        "risk_level": "low",
                        "summary": "第3轮确认实发金额672元状态为已到账。",
                        "proposed_reply": "是的，本期672元已到账，周五请留意补贴入账短信。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-20260414-001",
                                "verified_facts": {
                                    "net_amount_cny": 672.0,
                                    "payout_status": "paid",
                                },
                            },
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=240, output_tokens=70),
            ),
        ],
    )
    exporter = InMemoryTelemetryExporter()
    app = _make_test_app(db_url=db_url, fake_adapter=fake, exporter=exporter)

    synthetic_pii = [
        "林清河",
        "13800001001",
        "31010119920101001X",
        "6222020000001001",
        "上海市静安区示例路101弄1号楼201室",
    ]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. Turn 1 -> pending_approval
        r1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-mt-t1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "site_code": "SH-JINGAN-01",
                "content": (
                    "我叫林清河，手机号13800001001，银行卡6222020000001001。"
                    "请帮我核对4月10日班次工时和实发金额，另外夜班补贴怎么没看到？"
                ),
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert r1.status_code == 200
        b1 = r1.json()
        tid = b1["ticket_id"]
        assert b1["turn_no"] == 1
        assert b1["thread_id"] == f"ticket:{tid}:turn:1"
        assert b1["status"] == TicketStatus.PENDING_APPROVAL.value
        assert b1["assigned_role"] == ActorRole.CASE_SPECIALIST.value

        # 2. CaseSpecialist performs Edit & Approve -> Ticket becomes resolved
        edit_resp = await client.post(
            f"/api/v1/approvals/{b1['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.CASE_SPECIALIST.value},
            json={
                "action": "edit_and_approve",
                "proposed_reply": human_edited_final,
                "decision_note": "已人工核实补贴补发计划",
            },
        )
        assert edit_resp.status_code == 200
        edit_body = edit_resp.json()
        assert edit_body["entity_status"] == TicketStatus.RESOLVED.value
        assert edit_body["outbound_origin"] == OutboundOrigin.AI_EDITED_APPROVED.value

        invocations_after_t1 = len(fake.recorded_invocations)
        assert invocations_after_t1 == 2

        # 3. Turn 2 follow-up on resolved Ticket -> reactivates & rehydrates human OutboundMessage
        r2 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-mt-t2-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid,
                "worker_code": "WK-SH-001",
                "content": "谢谢！我叫林清河，再确认一下我4月10日工时和实发金额，以及周五补贴？",
                "occurred_at": "2026-04-15T11:00:00Z",
                "execution": "sync",
            },
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["ticket_id"] == tid
        assert b2["turn_no"] == 2
        assert b2["thread_id"] == f"ticket:{tid}:turn:2"
        assert b2["status"] == TicketStatus.RESOLVED.value
        assert b2["risk_level"] == RiskLevel.LOW.value
        assert b2["outbound_origin"] == OutboundOrigin.AI_AUTO.value
        assert "【由 AI 智能助手生成】" in (b2["outbound_content"] or "")
        assert len(b2["evidence_citations"]) == 2
        assert all(c["verification_status"] == "verified" for c in b2["evidence_citations"])

        # Verify Turn 2 LLM received human-edited OutboundMessage (NOT AI draft) & verified evidence
        assert len(fake.recorded_invocations) == invocations_after_t1 + 1
        turn2_invocation = fake.recorded_invocations[-1]
        turn2_prompt_text = "\n".join(m.content for m in turn2_invocation.messages)
        assert human_edited_final in turn2_prompt_text
        assert discarded_ai_draft not in turn2_prompt_text
        assert "SH-20260410-001" in turn2_prompt_text
        assert "PO-20260414-001" in turn2_prompt_text
        assert "672.0" in turn2_prompt_text
        for raw_pii in synthetic_pii:
            assert raw_pii not in turn2_prompt_text

        # 4. Turn 3 follow-up via deferred + AG-UI SSE
        r3 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-mt-t3-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid,
                "worker_code": "WK-SH-001",
                "content": "明白啦，确认一下672元确实已经是已到账状态对吧？",
                "occurred_at": "2026-04-15T12:00:00Z",
                "execution": "deferred",
            },
        )
        assert r3.status_code == 202
        b3 = r3.json()
        assert b3["turn_no"] == 3
        assert b3["thread_id"] == f"ticket:{tid}:turn:3"
        assert b3["status"] == TicketStatus.PROCESSING.value

        sse_resp = await client.post(
            "/api/v1/ag-ui/runs",
            json={
                "entity_type": "Ticket",
                "entity_id": tid,
                "turn_no": 3,
                "thread_id": b3["thread_id"],
            },
        )
        assert sse_resp.status_code == 200
        frames = [
            json.loads(line.removeprefix("data: "))
            for line in sse_resp.text.splitlines()
            if line.startswith("data: ")
        ]
        assert frames[-1]["type"] == "RUN_FINISHED"
        assert frames[-1]["status"] == TicketStatus.RESOLVED.value

        # Verify Turn 3 prompt includes BOTH Turn 1 human final AND Turn 2 outbound
        turn3_prompt_text = "\n".join(m.content for m in fake.recorded_invocations[-1].messages)
        assert human_edited_final in turn3_prompt_text
        assert discarded_ai_draft not in turn3_prompt_text
        assert "50元夜班补贴将于周五随薪资发放" in turn3_prompt_text

    # 5. Verify PostgreSQL traces (3 isolated threads, 1 unified session_id) + ZERO raw PII
    async with session_factory() as session:
        traces = (
            (
                await session.execute(
                    select(AgentRunTraceRecord)
                    .where(
                        AgentRunTraceRecord.entity_type == "Ticket",
                        AgentRunTraceRecord.entity_id == tid,
                    )
                    .order_by(AgentRunTraceRecord.turn_no.asc())
                )
            )
            .scalars()
            .all()
        )
        assert [t.turn_no for t in traces] == [1, 2, 3]
        assert [t.thread_id for t in traces] == [
            f"ticket:{tid}:turn:1",
            f"ticket:{tid}:turn:2",
            f"ticket:{tid}:turn:3",
        ]
        assert all(t.session_id == tid for t in traces)

        outbounds = (
            (
                await session.execute(
                    select(OutboundMessageRecord)
                    .where(
                        OutboundMessageRecord.entity_type == "Ticket",
                        OutboundMessageRecord.entity_id == tid,
                    )
                    .order_by(OutboundMessageRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(outbounds) == 3

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord).where(
                        AuditEventRecord.entity_type == "Ticket",
                        AuditEventRecord.entity_id == tid,
                    )
                )
            )
            .scalars()
            .all()
        )

    # Scan LangGraph checkpoints + traces + audits + outbounds + OTel spans for ZERO raw PII
    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        cp_rows = conn.execute(
            "SELECT thread_id, checkpoint::text, metadata::text "
            "FROM langgraph.checkpoints WHERE thread_id LIKE %s",
            (f"ticket:{tid}:turn:%",),
        ).fetchall()
    cp_threads = {row[0] for row in cp_rows}
    assert cp_threads == {
        f"ticket:{tid}:turn:1",
        f"ticket:{tid}:turn:2",
        f"ticket:{tid}:turn:3",
    }
    full_blob = json.dumps(
        {
            "checkpoints": cp_rows,
            "traces": [t.step_spans for t in traces],
            "outbounds": [o.content for o in outbounds],
            "audits": [a.payload for a in audits],
            "otel": [s.attributes for s in exporter.exported_spans],
        },
        ensure_ascii=False,
    )
    for raw_pii in synthetic_pii:
        assert raw_pii not in full_blob


async def test_concurrent_message_during_pending_approval_zero_llm_marks_new_and_auto_escalates(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db

    def _med_script() -> list[ScriptedResponse]:
        return [
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_pend_1",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-01-01", "date_to": "2026-01-03"},
                    )
                ],
                usage=TokenUsage(input_tokens=120, output_tokens=40),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "missing_shift_inquiry",
                        "risk_level": "medium",
                        "summary": "区间内无班次记录，需人工复核。",
                        "proposed_reply": "系统暂未查到您1月2日的班次记录，已转人工专员复核。",
                        "citations": [],
                        "reconcile_action": {"action": "manual_shift_audit"},
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=180, output_tokens=60),
            ),
        ]

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_med_script(), *_med_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Create two medium-risk pending_approval Tickets (A older, B newer)
        ra = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-pend-a-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-006",
                "content": "1月2日我明明干了班次，怎么系统漏单查不到记录？",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert ra.status_code == 200
        ta = ra.json()
        assert ta["status"] == TicketStatus.PENDING_APPROVAL.value
        assert ta["assigned_role"] == ActorRole.CASE_SPECIALIST.value

        rb = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-pend-b-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "1月2日我明明干了班次，怎么系统漏单查不到记录也没发工资？",
                "occurred_at": "2026-04-15T10:05:00Z",
                "execution": "sync",
            },
        )
        assert rb.status_code == 200
        tb = rb.json()
        tid_b = tb["ticket_id"]
        appr_b_id = tb["approval_request_id"]
        assert tb["status"] == TicketStatus.PENDING_APPROVAL.value
        assert tb["risk_level"] == RiskLevel.MEDIUM.value
        assert tb["assigned_role"] == ActorRole.CASE_SPECIALIST.value
        orig_due_b = datetime.fromisoformat(tb["due_at"])

        invocations_before = len(fake.recorded_invocations)

        # 1. Non-escalating concurrent message in DEFERRED mode -> returns 200 immediately, 0 LLM!
        c1_evt_id = f"evt-conc-low-{uuid.uuid4().hex[:8]}"
        rc1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": c1_evt_id,
                "ticket_id": tid_b,
                "worker_code": "WK-SH-001",
                "content": "请问人工专员大概什么时候能帮我核对完成呢？",
                "occurred_at": "2026-04-15T10:10:00Z",
                "execution": "deferred",
            },
        )
        assert rc1.status_code == 200
        bc1 = rc1.json()
        assert bc1["status"] == TicketStatus.PENDING_APPROVAL.value
        assert bc1["turn_no"] == 1
        assert bc1["approval_request_id"] == appr_b_id
        assert bc1["risk_level"] == RiskLevel.MEDIUM.value
        assert bc1["assigned_role"] == ActorRole.CASE_SPECIALIST.value
        assert len(fake.recorded_invocations) == invocations_before

        # ApprovalRequest B now has has_new_pending_message=True in PostgreSQL
        async with session_factory() as db_sess:
            appr_b_row = (
                await db_sess.execute(
                    select(ApprovalRequest).where(ApprovalRequest.id == appr_b_id)
                )
            ).scalar_one()
            appr_a_row = (
                await db_sess.execute(
                    select(ApprovalRequest).where(ApprovalRequest.id == ta["approval_request_id"])
                )
            ).scalar_one()
            assert appr_b_row.has_new_pending_message is True
            assert appr_a_row.has_new_pending_message is False

        # 2. High-risk concurrent message during pending_approval -> in-place escalation!
        c2_evt_id = f"evt-conc-high-{uuid.uuid4().hex[:8]}"
        rc2 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": c2_evt_id,
                "ticket_id": tid_b,
                "worker_code": "WK-SH-001",
                "content": (
                    "我叫林清河，手机号13800001001，一直不给解决我搬货还砸伤了脚，"
                    "明天就打12333举报并申请劳动仲裁！"
                ),
                "occurred_at": "2026-04-15T10:12:00Z",
                "execution": "sync",
            },
        )
        assert rc2.status_code == 200
        bc2 = rc2.json()
        assert bc2["status"] == TicketStatus.PENDING_APPROVAL.value
        assert bc2["turn_no"] == 1
        assert bc2["approval_request_id"] == appr_b_id
        assert bc2["risk_level"] == RiskLevel.HIGH.value
        assert bc2["assigned_role"] == ActorRole.COMPLIANCE_REVIEWER.value
        assert len(fake.recorded_invocations) == invocations_before

        # Tightened SLA due_at (<= 30 min from now, strictly earlier than original 4h due_at)
        new_due_b = datetime.fromisoformat(bc2["due_at"])
        assert new_due_b < orig_due_b
        assert (new_due_b - datetime.now(tz=UTC)).total_seconds() / 60.0 <= 31.0

        # Idempotent replay of c2_evt_id returns same escalated response with zero side effects
        rc2_dup = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": c2_evt_id,
                "ticket_id": tid_b,
                "worker_code": "WK-SH-001",
                "content": "重放忽略内容",
                "occurred_at": "2026-04-15T10:12:00Z",
                "execution": "sync",
            },
        )
        assert rc2_dup.status_code == 200
        assert rc2_dup.json()["idempotent_replay"] is True
        assert rc2_dup.json()["assigned_role"] == ActorRole.COMPLIANCE_REVIEWER.value

        # CaseSpecialist is now blocked by strict role gate (403); ComplianceReviewer owns it
        cs_try = await client.post(
            f"/api/v1/approvals/{appr_b_id}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.CASE_SPECIALIST.value},
            json={"action": "approve"},
        )
        assert cs_try.status_code == 403

        # Verify DB state directly: escalated to ComplianceReviewer, 3 redacted worker messages,
        # escalation AuditEvent, and zero raw PII
        async with session_factory() as db_sess:
            appr_row = (
                await db_sess.execute(
                    select(ApprovalRequest).where(ApprovalRequest.id == appr_b_id)
                )
            ).scalar_one()
            assert appr_row.assigned_role == ActorRole.COMPLIANCE_REVIEWER.value
            assert appr_row.risk_level == RiskLevel.HIGH.value
            assert appr_row.has_new_pending_message is True

            ticket_row = (
                await db_sess.execute(select(Ticket).where(Ticket.id == tid_b))
            ).scalar_one()
            assert ticket_row.risk_level == RiskLevel.HIGH.value

            worker_msgs = (
                (
                    await db_sess.execute(
                        select(TicketMessage).where(
                            TicketMessage.ticket_id == tid_b,
                            TicketMessage.role == "worker",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(worker_msgs) == 3

            esc_events = (
                (
                    await db_sess.execute(
                        select(AuditEventRecord).where(
                            AuditEventRecord.entity_type == "Ticket",
                            AuditEventRecord.entity_id == tid_b,
                            AuditEventRecord.event_type == "concurrent_pending_message_escalated",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(esc_events) == 1
            assert esc_events[0].payload["previous_risk_level"] == "medium"
            assert esc_events[0].payload["new_risk_level"] == "high"
            assert esc_events[0].payload["previous_assigned_role"] == "CaseSpecialist"
            assert esc_events[0].payload["new_assigned_role"] == "ComplianceReviewer"

            detail_blob = json.dumps(
                {
                    "worker_msgs": [m.content_redacted for m in worker_msgs],
                    "audits": [e.payload for e in esc_events],
                },
                ensure_ascii=False,
            )
            assert "林清河" not in detail_blob
            assert "13800001001" not in detail_blob

    # Verify DB still has strictly 1 AgentRunTrace for tid_b (zero LLM re-run)
    async with session_factory() as session:
        traces_b = (
            (
                await session.execute(
                    select(AgentRunTraceRecord).where(AgentRunTraceRecord.entity_id == tid_b)
                )
            )
            .scalars()
            .all()
        )
        assert len(traces_b) == 1


async def test_fourth_turn_and_explicit_human_request_zero_token_circuit_breaker(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db

    def _low_reply(msg: str) -> ScriptedResponse:
        return ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "attendance_payout_inquiry",
                    "risk_level": "low",
                    "summary": msg,
                    "proposed_reply": msg,
                    "citations": [
                        {
                            "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                            "record_id": "PO-20260414-001",
                            "verified_facts": {"net_amount_cny": 672.0, "payout_status": "paid"},
                        }
                    ],
                    "reconcile_action": None,
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=150, output_tokens=50),
        )

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # Ticket 1 Turn 1: tool + reply
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_4t_p1",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    )
                ],
                usage=TokenUsage(input_tokens=120, output_tokens=40),
            ),
            _low_reply("第1轮：本期实发672元已到账。"),
            # Ticket 1 Turn 2 & Turn 3: reuse Turn 1 verified citation
            _low_reply("第2轮：再次确认实发672元已到账。"),
            _low_reply("第3轮：第三次确认实发672元已到账。"),
            # Ticket 2 Turn 1: tool + reply
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_hr_p1",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    )
                ],
                usage=TokenUsage(input_tokens=120, output_tokens=40),
            ),
            _low_reply("第1轮：本期实发672元已到账。"),
        ],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Part A: Complete Turns 1, 2, 3 -> resolved
        r1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-4t-1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "请帮我查一下本期实发金额。",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert r1.status_code == 200
        tid = r1.json()["ticket_id"]
        assert r1.json()["status"] == TicketStatus.RESOLVED.value

        for turn in (2, 3):
            rn = await client.post(
                "/api/v1/events/ticket-messages",
                json={
                    "event_id": f"evt-4t-{turn}-{uuid.uuid4().hex[:8]}",
                    "ticket_id": tid,
                    "worker_code": "WK-SH-001",
                    "content": f"第{turn}轮追问：确认一下672元状态。",
                    "occurred_at": f"2026-04-15T1{turn}:00:00Z",
                    "execution": "sync",
                },
            )
            assert rn.status_code == 200
            assert rn.json()["turn_no"] == turn
            assert rn.json()["status"] == TicketStatus.RESOLVED.value

        invocations_after_t3 = len(fake.recorded_invocations)

        # Turn 4 (even with execution="deferred") short-circuits ZERO tokens -> human_takeover!
        r4 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-4t-4-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid,
                "worker_code": "WK-SH-001",
                "content": "我还是不放心，第4次来问672元到底有没有扣错？",
                "occurred_at": "2026-04-15T14:00:00Z",
                "execution": "deferred",
            },
        )
        assert r4.status_code == 200
        b4 = r4.json()
        assert b4["turn_no"] == 4
        assert b4["thread_id"] == f"ticket:{tid}:turn:4"
        assert b4["status"] == TicketStatus.HUMAN_TAKEOVER.value
        assert "max_turns_exceeded" in b4["guardrail_reasons"]
        assert len(fake.recorded_invocations) == invocations_after_t3

        # Sending another message while in human_takeover appends with ZERO LLM calls
        r5 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-4t-5-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid,
                "worker_code": "WK-SH-001",
                "content": "补充一句，麻烦人工专员尽快联系我。",
                "occurred_at": "2026-04-15T14:05:00Z",
                "execution": "sync",
            },
        )
        assert r5.status_code == 200
        assert r5.json()["status"] == TicketStatus.HUMAN_TAKEOVER.value
        assert len(fake.recorded_invocations) == invocations_after_t3

        # Part B: Explicit human request on Turn 2 (deferred) -> ZERO tokens -> human_takeover!
        rh1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-hr-1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "请帮我查一下本期工资实发金额。",
                "occurred_at": "2026-04-15T15:00:00Z",
                "execution": "sync",
            },
        )
        assert rh1.status_code == 200
        tid_hr = rh1.json()["ticket_id"]
        invocations_before_hr = len(fake.recorded_invocations)

        rh2 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-hr-2-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid_hr,
                "worker_code": "WK-SH-001",
                "content": "别用机器人回复了，我要直接转人工专员！",
                "occurred_at": "2026-04-15T15:05:00Z",
                "execution": "deferred",
            },
        )
        assert rh2.status_code == 200
        bh2 = rh2.json()
        assert bh2["turn_no"] == 2
        assert bh2["status"] == TicketStatus.HUMAN_TAKEOVER.value
        assert "explicit_human_request" in bh2["guardrail_reasons"]
        assert len(fake.recorded_invocations) == invocations_before_hr

    # Verify DB Trace for Turn 4 has 0 tokens, 0 cost, unified session_id, and human_takeover audit
    async with session_factory() as session:
        t4_trace = (
            await session.execute(
                select(AgentRunTraceRecord).where(
                    AgentRunTraceRecord.entity_id == tid,
                    AgentRunTraceRecord.turn_no == 4,
                )
            )
        ).scalar_one()
        assert t4_trace.status == "human_takeover"
        assert t4_trace.session_id == tid
        assert t4_trace.thread_id == f"ticket:{tid}:turn:4"
        assert t4_trace.input_tokens == 0
        assert t4_trace.output_tokens == 0
        assert Decimal(t4_trace.estimated_cost_cny) == Decimal("0")
        assert t4_trace.model_provider == "none"

        t4_audits = (
            (
                await session.execute(
                    select(AuditEventRecord).where(
                        AuditEventRecord.entity_id == tid,
                        AuditEventRecord.turn_no == 4,
                        AuditEventRecord.event_type == "human_takeover_triggered",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(t4_audits) == 1


async def test_per_ticket_cumulative_cost_cap_0_08_cny_triggers_fail_closed(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = eval_db

    def _costly_low_reply(msg: str, in_tok: int, out_tok: int) -> ScriptedResponse:
        return ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "attendance_payout_inquiry",
                    "risk_level": "low",
                    "summary": msg,
                    "proposed_reply": msg,
                    "citations": [
                        {
                            "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                            "record_id": "PO-20260414-001",
                            "verified_facts": {"net_amount_cny": 672.0, "payout_status": "paid"},
                        }
                    ],
                    "reconcile_action": None,
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=in_tok, output_tokens=out_tok),
        )

    # 3-tier pricing:
    # - FAST (doubao-1-5-lite-32k-250115): input=0.30, output=0.60 CNY/1M
    # - STANDARD (doubao-1-5-pro-32k-250115): input=0.80, output=2.00 CNY/1M
    # - REASONING (doubao-1-5-thinking-pro-250415): input=4.00, output=16.00 CNY/1M
    # Turn 1: FAST tool(10k/5k = 0.006) + STANDARD reply(15k/10k = 0.032) = 0.038 CNY (< 0.04)
    # Turn 2: REASONING reply(3k/1.5k = 0.036 CNY) -> cumulative = 0.074 CNY (< 0.08 -> resolved)
    # Turn 3: REASONING reply(2k/1k = 0.024 CNY) -> cumulative = 0.098 CNY >= 0.08 (mid-turn)
    # Ticket B tests pre-turn breaker (already >= 0.08 -> 0 LLM calls)
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # Ticket A Turn 1 (0.038 CNY)
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_cost_1",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    )
                ],
                usage=TokenUsage(input_tokens=10_000, output_tokens=5_000),
            ),
            _costly_low_reply("第1轮确认672元。", 15_000, 10_000),
            # Ticket A Turn 2 (+0.036 = 0.074 CNY -> still resolved)
            _costly_low_reply("第2轮确认672元。", 3_000, 1_500),
            # Ticket A Turn 3 (+0.024 = 0.098 CNY >= 0.08 -> Fail-Closed ApprovalRequest!)
            _costly_low_reply("第3轮确认672元。", 2_000, 1_000),
            # Ticket B Turn 1: FAST 0.036 + STANDARD 0.046 = 0.082 CNY -> mid-turn breaker
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_cost_b1",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    )
                ],
                usage=TokenUsage(input_tokens=50_000, output_tokens=35_000),  # 0.036 CNY
            ),
            _costly_low_reply("B第1轮。", 25_000, 13_000),  # +0.046 = 0.082 CNY >= 0.08!
        ],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Ticket A: Turn 1 & Turn 2 stay under ¥0.08 -> resolved
        ra1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-cost-a1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "核对本期实发金额。",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert ra1.status_code == 200
        tid_a = ra1.json()["ticket_id"]
        assert ra1.json()["status"] == TicketStatus.RESOLVED.value

        ra2 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-cost-a2-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid_a,
                "worker_code": "WK-SH-001",
                "content": "第2轮核对实发金额。",
                "occurred_at": "2026-04-15T11:00:00Z",
                "execution": "sync",
            },
        )
        assert ra2.status_code == 200
        assert ra2.json()["status"] == TicketStatus.RESOLVED.value

        # Ticket A Turn 3 pushes cumulative cost >= ¥0.08 -> Fail-Closed ApprovalRequest!
        ra3 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-cost-a3-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid_a,
                "worker_code": "WK-SH-001",
                "content": "第3轮核对实发金额。",
                "occurred_at": "2026-04-15T12:00:00Z",
                "execution": "sync",
            },
        )
        assert ra3.status_code == 200
        ba3 = ra3.json()
        assert ba3["status"] == TicketStatus.PENDING_APPROVAL.value
        assert "budget_circuit_open" in ba3["guardrail_reasons"]
        assert "ticket_cost_cap_exceeded" in ba3["guardrail_reasons"]
        assert ba3["approval_request_id"] is not None

        # Ticket B: Turn 1 crosses ¥0.08 -> pending_approval -> CaseSpecialist approves -> Turn 2
        # starts with prior_ticket_cost >= ¥0.08 -> PRE-TURN ZERO-LLM circuit breaker!
        rb1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-cost-b1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "核对本期工资。",
                "occurred_at": "2026-04-15T13:00:00Z",
                "execution": "sync",
            },
        )
        assert rb1.status_code == 200
        bb1 = rb1.json()
        tid_b = bb1["ticket_id"]
        assert bb1["status"] == TicketStatus.PENDING_APPROVAL.value
        assert "ticket_cost_cap_exceeded" in bb1["guardrail_reasons"]

        appr_b = await client.post(
            f"/api/v1/approvals/{bb1['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.CASE_SPECIALIST.value},
            json={"action": "approve"},
        )
        assert appr_b.status_code == 200
        assert appr_b.json()["entity_status"] == TicketStatus.RESOLVED.value

        invocations_before_b2 = len(fake.recorded_invocations)

        rb2 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-cost-b2-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid_b,
                "worker_code": "WK-SH-001",
                "content": "再问一下上次那笔工资。",
                "occurred_at": "2026-04-15T14:00:00Z",
                "execution": "sync",
            },
        )
        assert rb2.status_code == 200
        bb2 = rb2.json()
        assert bb2["status"] == TicketStatus.PENDING_APPROVAL.value
        assert "budget_circuit_open" in bb2["guardrail_reasons"]
        assert "ticket_cost_cap_exceeded" in bb2["guardrail_reasons"]
        # ZERO LLM calls on Turn 2 because pre-turn cumulative cost was already >= ¥0.08!
        assert len(fake.recorded_invocations) == invocations_before_b2


async def test_maintenance_prune_checkpoints_cli_deletes_only_old_terminal_langgraph_threads(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = eval_db

    def _low_script() -> list[ScriptedResponse]:
        return [
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_pr_low",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    )
                ],
                usage=TokenUsage(input_tokens=100, output_tokens=30),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "attendance_payout_inquiry",
                        "risk_level": "low",
                        "summary": "已核对672元已到账。",
                        "proposed_reply": "本期实发672元已到账。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-20260414-001",
                                "verified_facts": {
                                    "net_amount_cny": 672.0,
                                    "payout_status": "paid",
                                },
                            }
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=150, output_tokens=50),
            ),
        ]

    def _pending_script() -> list[ScriptedResponse]:
        return [
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_pr_pend",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-01-01", "date_to": "2026-01-03"},
                    )
                ],
                usage=TokenUsage(input_tokens=100, output_tokens=30),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "missing_shift_inquiry",
                        "risk_level": "medium",
                        "summary": "无记录需人工复核。",
                        "proposed_reply": "系统暂未查到班次记录，已转人工复核。",
                        "citations": [],
                        "reconcile_action": {"action": "manual_shift_audit"},
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=150, output_tokens=50),
            ),
        ]

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_low_script(), *_pending_script(), *_low_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. Old resolved Ticket (will be pruned)
        r_old_res = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-pr-1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "查一下本期实发金额。",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert r_old_res.status_code == 200
        tid_old_resolved = r_old_res.json()["ticket_id"]
        thr_old_resolved = r_old_res.json()["thread_id"]
        assert r_old_res.json()["status"] == TicketStatus.RESOLVED.value

        # 2. Old pending_approval Ticket (MUST be preserved!)
        r_old_pend = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-pr-2-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-006",
                "content": "1月2日漏单查不到记录！",
                "occurred_at": "2026-04-15T10:05:00Z",
                "execution": "sync",
            },
        )
        assert r_old_pend.status_code == 200
        thr_old_pending = r_old_pend.json()["thread_id"]
        assert r_old_pend.json()["status"] == TicketStatus.PENDING_APPROVAL.value

        # 3. Recent resolved Ticket (MUST be preserved because < 7 days old!)
        r_recent_res = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-pr-3-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "再查一下实发金额。",
                "occurred_at": "2026-04-15T10:10:00Z",
                "execution": "sync",
            },
        )
        assert r_recent_res.status_code == 200
        thr_recent_resolved = r_recent_res.json()["thread_id"]
        assert r_recent_res.json()["status"] == TicketStatus.RESOLVED.value

    # Backdate Ticket 1 (resolved) & Ticket 2 (pending_approval) checkpoints to 10 days ago
    # and insert an old terminal compliance_review checkpoint thread
    ten_days_ago_iso = (datetime.now(tz=UTC) - timedelta(days=10)).isoformat()
    thr_old_cr = f"compliance_review:CR-OLD-{uuid.uuid4().hex[:6]}:turn:1"
    sync_dsn = to_sync_psycopg_dsn(db_url)
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute(
            """
            UPDATE langgraph.checkpoints
            SET checkpoint = jsonb_set(checkpoint, '{ts}', to_jsonb(%s::text))
            WHERE thread_id = ANY(%s)
            """,
            (ten_days_ago_iso, [thr_old_resolved, thr_old_pending]),
        )
        conn.execute(
            """
            INSERT INTO langgraph.checkpoints (
                thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                type, checkpoint, metadata
            )
            VALUES (
                %s, '', 'cp-old-cr-1', NULL,
                'msgpack', jsonb_build_object('ts', %s::text), '{}'::jsonb
            )
            """,
            (thr_old_cr, ten_days_ago_iso),
        )

        # Snapshot all public domain & audit row counts before pruning
        public_tables = (
            "tickets",
            "ticket_messages",
            "disposition_plans",
            "approval_requests",
            "outbound_messages",
            "audit_events",
            "agent_run_traces",
        )
        counts_before = {
            tbl: int(conn.execute(f"SELECT COUNT(*) FROM public.{tbl}").fetchone()[0])  # type: ignore[index]
            for tbl in public_tables
        }

    # Execute actual CLI `wings maintenance prune-checkpoints --older-than-days 7`
    backend_dir = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["DATABASE_URL"] = db_url

    # 1. Dry run reports eligible threads without deleting anything
    dry_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "wings.api.cli",
            "maintenance",
            "prune-checkpoints",
            "--older-than-days",
            "7",
            "--dry-run",
            "--json",
        ],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_proc.returncode == 0, f"CLI dry-run failed: {dry_proc.stderr}"
    dry_report = json.loads(dry_proc.stdout)
    assert dry_report["dry_run"] is True
    assert thr_old_resolved in dry_report["pruned_threads"]
    assert thr_old_cr in dry_report["pruned_threads"]
    assert thr_old_pending in dry_report["preserved_active_threads"]
    assert thr_recent_resolved in dry_report["preserved_recent_threads"]

    # Confirm dry-run deleted ZERO rows
    with psycopg.connect(sync_dsn) as conn:
        old_cnt_after_dry = conn.execute(
            "SELECT COUNT(*) FROM langgraph.checkpoints WHERE thread_id = %s",
            (thr_old_resolved,),
        ).fetchone()
        assert old_cnt_after_dry is not None and old_cnt_after_dry[0] > 0

    # 2. Real CLI execution via installed `wings` console script entrypoint
    wings_script = Path(sys.executable).with_name(
        "wings.exe" if sys.platform == "win32" else "wings"
    )
    if shutil.which("uv"):
        real_cmd = [
            "uv",
            "run",
            "wings",
            "maintenance",
            "prune-checkpoints",
            "--older-than-days",
            "7",
            "--json",
        ]
    elif wings_script.is_file():
        real_cmd = [
            str(wings_script),
            "maintenance",
            "prune-checkpoints",
            "--older-than-days",
            "7",
            "--json",
        ]
    else:
        real_cmd = [
            sys.executable,
            "-m",
            "wings.api.cli",
            "maintenance",
            "prune-checkpoints",
            "--older-than-days",
            "7",
            "--json",
        ]
    real_proc = subprocess.run(
        real_cmd,
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert real_proc.returncode == 0, f"CLI real run failed: {real_proc.stderr}"
    report = json.loads(real_proc.stdout)
    assert report["dry_run"] is False
    assert thr_old_resolved in report["pruned_threads"]
    assert thr_old_cr in report["pruned_threads"]
    assert thr_old_pending in report["preserved_active_threads"]
    assert thr_recent_resolved in report["preserved_recent_threads"]
    assert report["deleted_checkpoints"] >= 2

    # Verify DB state: old terminal threads gone from all 3 langgraph tables,
    # active pending_approval & recent threads intact, ALL public tables 100% untouched!
    with psycopg.connect(sync_dsn) as conn:
        for tbl in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            rem_old = conn.execute(
                f"SELECT COUNT(*) FROM langgraph.{tbl} WHERE thread_id = ANY(%s)",
                ([thr_old_resolved, thr_old_cr],),
            ).fetchone()
            assert rem_old is not None and rem_old[0] == 0

        rem_pending = conn.execute(
            "SELECT COUNT(*) FROM langgraph.checkpoints WHERE thread_id = %s",
            (thr_old_pending,),
        ).fetchone()
        assert rem_pending is not None and rem_pending[0] > 0

        rem_recent = conn.execute(
            "SELECT COUNT(*) FROM langgraph.checkpoints WHERE thread_id = %s",
            (thr_recent_resolved,),
        ).fetchone()
        assert rem_recent is not None and rem_recent[0] > 0

        counts_after = {
            tbl: int(conn.execute(f"SELECT COUNT(*) FROM public.{tbl}").fetchone()[0])  # type: ignore[index]
            for tbl in public_tables
        }
        assert counts_after == counts_before
        # Double-check Ticket 1's trace & audit rows still exist in public
        t1_traces = conn.execute(
            "SELECT COUNT(*) FROM public.agent_run_traces WHERE entity_id = %s",
            (tid_old_resolved,),
        ).fetchone()
        assert t1_traces is not None and t1_traces[0] == 1


async def test_rehydration_reopen_amend_excludes_unverified_citations_and_guards_boundaries(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = eval_db
    amend_text = "更正补充：经复核额外补发30元高温补贴，将于下周一到账。"

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # Turn 1: payout tool + 1 verified & 1 hallucinated citation -> pending_approval
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_ra_1",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    )
                ],
                usage=TokenUsage(input_tokens=100, output_tokens=30),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "attendance_payout_inquiry",
                        "risk_level": "low",
                        "summary": "核对实发672元。",
                        "proposed_reply": "本期实发672元已到账。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-20260414-001",
                                "verified_facts": {
                                    "net_amount_cny": 672.0,
                                    "payout_status": "paid",
                                },
                            },
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-FAKE-999",
                                "verified_facts": {"net_amount_cny": 9999.0},
                            },
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=150, output_tokens=50),
            ),
            # Turn 2: tries to cite the unverified PO-FAKE-999 -> MUST still fail citation_mismatch!
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "followup_inquiry",
                        "risk_level": "low",
                        "summary": "复述9999元。",
                        "proposed_reply": "您有9999元补贴。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                                "record_id": "PO-FAKE-999",
                                "verified_facts": {"net_amount_cny": 9999.0},
                            }
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=150, output_tokens=50),
            ),
        ],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Turn 1 -> pending_approval due to citation_mismatch on PO-FAKE-999
        r1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-ra-1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "请核对我的本期实发金额。",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert r1.status_code == 200
        b1 = r1.json()
        tid = b1["ticket_id"]
        assert b1["status"] == TicketStatus.PENDING_APPROVAL.value
        assert "citation_mismatch" in b1["guardrail_reasons"]

        # Approve Turn 1 -> resolved
        ap = await client.post(
            f"/api/v1/approvals/{b1['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.CASE_SPECIALIST.value},
            json={"action": "approve"},
        )
        assert ap.status_code == 200
        assert ap.json()["entity_status"] == TicketStatus.RESOLVED.value

        # Reopen & Amend with finalize_after_amend=True -> resolved with human_amend OutboundMessage
        am = await client.post(
            f"/api/v1/entities/Ticket/{tid}/reopen-amend",
            headers={"X-Wings-Actor-Role": ActorRole.CASE_SPECIALIST.value},
            json={
                "reason": "补充高温补贴说明",
                "amended_reply": amend_text,
                "finalize_after_amend": True,
            },
        )
        assert am.status_code == 200
        assert am.json()["entity_status"] == TicketStatus.RESOLVED.value

        # Cross-worker boundary guard -> 403 Forbidden
        cross = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-ra-cross-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid,
                "worker_code": "WK-SH-006",
                "content": "我想偷看别人工单。",
                "occurred_at": "2026-04-15T10:20:00Z",
                "execution": "sync",
            },
        )
        assert cross.status_code == 403

        # Turn 2: rehydrates amend_text, excludes PO-FAKE-999 from whitelist -> citation_mismatch!
        r2 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-ra-2-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid,
                "worker_code": "WK-SH-001",
                "content": "请问高温补贴什么时候到账？",
                "occurred_at": "2026-04-15T11:00:00Z",
                "execution": "sync",
            },
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["turn_no"] == 2
        assert b2["status"] == TicketStatus.PENDING_APPROVAL.value
        assert "citation_mismatch" in b2["guardrail_reasons"]

        turn2_prompt = "\n".join(m.content for m in fake.recorded_invocations[-1].messages)
        assert amend_text in turn2_prompt
        assert "PO-20260414-001" in turn2_prompt
        assert "PO-FAKE-999" not in turn2_prompt

        # Deferred Turn 1 creates a `processing` Ticket -> sending another message gets 409 Conflict
        r_proc = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-ra-proc1-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "content": "查一下班次。",
                "occurred_at": "2026-04-15T12:00:00Z",
                "execution": "deferred",
            },
        )
        assert r_proc.status_code == 202
        tid_proc = r_proc.json()["ticket_id"]

        r_conflict = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-ra-proc2-{uuid.uuid4().hex[:8]}",
                "ticket_id": tid_proc,
                "worker_code": "WK-SH-001",
                "content": "再发一条。",
                "occurred_at": "2026-04-15T12:01:00Z",
                "execution": "sync",
            },
        )
        assert r_conflict.status_code == 409
