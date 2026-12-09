"""Real-PostgreSQL integration tests for wings.agent_workflow Ticket flow (ADR-0003..0006)."""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.agent_workflow import (
    PromptRegistry,
    TicketTurnInput,
    TicketWorkflowDependencies,
    run_ticket_turn,
)
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.compliance_knowledge import ComplianceKnowledgeService, sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
)
from wings.domain_ledger import ApprovalRequest, DispositionPlan, Ticket, reset_sandbox_ledger
from wings.intake_and_guard import prescreen_ticket_message
from wings.model_gateway import (
    BudgetPolicy,
    FakeLLMProviderAdapter,
    InMemorySpendReader,
    ModelGateway,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
    load_pricing_catalog,
    load_routing_config,
)
from wings.shared import ActorRole, EvidenceSourceType, RiskLevel, TicketStatus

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
async def db_env() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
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


def _build_gateway(
    fake_adapter: FakeLLMProviderAdapter,
    *,
    spend_reader: InMemorySpendReader | None = None,
    budget_policy: BudgetPolicy | None = None,
) -> ModelGateway:
    routing = load_routing_config(CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(CONFIG_DIR / "pricing_catalog.yaml")
    return ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: fake_adapter,
            ProviderName.GOOGLE_GEMINI: fake_adapter,
        },
        spend_reader=spend_reader or InMemorySpendReader(),
        budget_policy=budget_policy or BudgetPolicy(),
    )


async def _seed_ticket(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    worker_id: str,
    site_id: str,
    city_code: str,
    raw_content: str,
    known_names: list[str],
) -> tuple[str, dict[str, object]]:
    ticket_id = f"TKT-{uuid.uuid4().hex[:8]}"
    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        knowledge = ComplianceKnowledgeService(session)
        prescreen = await prescreen_ticket_message(
            raw_content=raw_content,
            known_names=known_names,
            city_code=city_code,
            knowledge_service=knowledge,
        )
        prescreen_dict = prescreen.model_dump(mode="json")
        session.add(
            Ticket(
                id=ticket_id,
                worker_id=worker_id,
                client_id="CL-SH-001" if city_code == "SH" else "CL-SZ-001",
                site_id=site_id,
                status=TicketStatus.PROCESSING.value,
                turn_no=1,
                run_claimed_turn_no=1,
                risk_level=prescreen.risk_floor.value,
                prescreen_risk_level=prescreen.risk_floor.value,
                city_code=city_code,
                thread_id=f"ticket:{ticket_id}:turn:1",
                latest_prescreen_payload=prescreen_dict,
                guardrail_reasons=list(prescreen.guardrail_reasons),
                cumulative_cost_cny=Decimal("0"),
                created_at=now,
                updated_at=now,
            )
        )
    return ticket_id, prescreen_dict


def test_prompt_registry_loads_ticket_triage_with_deterministic_hash_fingerprint() -> None:
    registry = PromptRegistry.load_from_dir(CONFIG_DIR / "prompts")
    prompt = registry.get("ticket_triage_v1")

    assert re.match(r"^ticket_triage_v1@[0-9a-f]{8}$", prompt.prompt_version)
    assert "<untrusted_worker_message>" in prompt.system_prompt
    # Deterministic across reloads
    registry2 = PromptRegistry.load_from_dir(CONFIG_DIR / "prompts")
    assert registry2.get("ticket_triage_v1").prompt_version == prompt.prompt_version


async def test_ticket_workflow_low_risk_auto_closes_and_exports_redacted_spans(
    db_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = db_env
    ticket_id, _ = await _seed_ticket(
        session_factory,
        worker_id="WK-SH-001",
        site_id="SITE-SH-001",
        city_code="SH",
        raw_content="请帮我核对4月10日到4月12日在静安门店的工时和实发工资。",
        known_names=["林清河"],
    )

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_1",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-04-10", "date_to": "2026-04-12"},
                    ),
                    ToolCall(
                        id="tc_2",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    ),
                ],
                usage=TokenUsage(input_tokens=400, output_tokens=80),
                ttft_ms=15,
                latency_ms=40,
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "attendance_payout_inquiry",
                        "risk_level": "low",
                        "summary": "核对3个正常班次共24小时，实发672元已到账。",
                        "proposed_reply": (
                            "您好，经核对您4月10日至12日在静安寺门店共完成3个班次（24小时），"
                            "本期实发金额672元，状态为已到账。"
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
                usage=TokenUsage(input_tokens=800, output_tokens=160),
                ttft_ms=20,
                latency_ms=55,
            ),
        ],
    )
    exporter = InMemoryTelemetryExporter()
    deps = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake),
        telemetry_exporter=exporter,
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="6a26e14",
    )

    emitted_events: list[dict[str, object]] = []

    async def _on_event(evt: dict[str, object]) -> None:
        emitted_events.append(evt)

    result = await run_ticket_turn(
        deps=deps,
        turn_input=TicketTurnInput(ticket_id=ticket_id, turn_no=1),
        on_ag_ui_event=_on_event,
    )

    assert result.status == TicketStatus.RESOLVED
    assert result.risk_level == RiskLevel.LOW
    assert result.approval_request_id is None
    assert result.outbound_message_id is not None
    assert result.outbound_content is not None
    assert result.outbound_content.startswith("【由 AI 智能助手生成】")

    event_types = [str(e["type"]) for e in emitted_events]
    assert event_types[0] == "RUN_STARTED"
    assert "TOOL_CALL_START" in event_types
    assert "TOOL_CALL_RESULT" in event_types
    assert "STATE_SNAPSHOT" in event_types
    assert event_types[-1] == "RUN_FINISHED"

    # Verify DB persistence & 5-tuple attribution
    async with session_factory() as session:
        trace = (
            await session.execute(
                select(AgentRunTraceRecord).where(AgentRunTraceRecord.entity_id == ticket_id)
            )
        ).scalar_one()
        assert trace.status == "completed"
        assert trace.git_sha == "6a26e14"
        assert trace.prompt_version.startswith("ticket_triage_v1@")
        assert trace.rule_set_version
        assert trace.model_provider == "doubao_ark"
        assert trace.model_id == "doubao-1-5-pro-32k-250115"
        assert trace.estimated_cost_cny > Decimal("0")
        assert len(trace.step_spans) >= 3

    # Verify OTel exported spans carry 5-tuple
    assert len(exporter.exported_spans) >= 1
    root_span = exporter.exported_spans[0]
    assert root_span.attributes["wings.git_sha"] == "6a26e14"
    assert str(root_span.attributes["wings.prompt_version"]).startswith("ticket_triage_v1@")

    # Verify checkpointer wrote tables ONLY in `langgraph` schema, NOT `public`
    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        lg_tables = {
            r[0]
            for r in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'langgraph'"
            ).fetchall()
        }
        pub_ckpt = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = 'checkpoints'"
        ).fetchall()
        assert "checkpoints" in lg_tables
        assert pub_ckpt == []


async def test_ticket_workflow_budget_circuit_open_fails_closed_to_approval_with_interrupt(
    db_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = db_env
    ticket_id, _ = await _seed_ticket(
        session_factory,
        worker_id="WK-SH-001",
        site_id="SITE-SH-001",
        city_code="SH",
        raw_content="请帮我核对一下4月10日班次工时。",
        known_names=["林清河"],
    )

    fake = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    exhausted_spend = InMemorySpendReader(
        daily_spend_cny=Decimal("25.00"),
        monthly_spend_cny=Decimal("25.00"),
    )
    deps = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake, spend_reader=exhausted_spend),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="6a26e14",
    )

    emitted_events: list[dict[str, object]] = []

    async def _on_event(evt: dict[str, object]) -> None:
        emitted_events.append(evt)

    result = await run_ticket_turn(
        deps=deps,
        turn_input=TicketTurnInput(ticket_id=ticket_id, turn_no=1),
        on_ag_ui_event=_on_event,
    )

    assert len(fake.recorded_invocations) == 0
    assert result.status == TicketStatus.PENDING_APPROVAL
    assert result.approval_request_id is not None
    assert result.assigned_role == ActorRole.CASE_SPECIALIST
    assert "budget_circuit_open" in result.guardrail_reasons
    assert any(e["type"] == "INTERRUPT" for e in emitted_events)

    async with session_factory() as session:
        approval = (
            await session.execute(
                select(ApprovalRequest).where(ApprovalRequest.entity_id == ticket_id)
            )
        ).scalar_one()
        assert approval.status == "pending"
        assert approval.assigned_role == ActorRole.CASE_SPECIALIST.value
        plan = (
            await session.execute(
                select(DispositionPlan).where(DispositionPlan.id == approval.disposition_plan_id)
            )
        ).scalar_one()
        assert "budget_circuit_open" in plan.guardrail_reasons


async def test_ticket_persist_outcome_replay_does_not_double_count_cumulative_cost(
    db_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = db_env
    ticket_id, _ = await _seed_ticket(
        session_factory,
        worker_id="WK-SH-001",
        site_id="SITE-SH-001",
        city_code="SH",
        raw_content="请帮我核对一下4月10日班次工时和实发金额。",
        known_names=["林清河"],
    )

    def _make_resolved_script() -> list[ScriptedResponse]:
        return [
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_replay_1",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-04-10", "date_to": "2026-04-12"},
                    )
                ],
                usage=TokenUsage(input_tokens=300, output_tokens=80),
                ttft_ms=50,
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "attendance_payout_inquiry",
                        "risk_level": "low",
                        "summary": "核对4月10日班次工时8小时正常。",
                        "proposed_reply": "您4月10日班次核定工时8小时，考勤正常。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                                "record_id": "SH-20260410-001",
                                "verified_facts": {
                                    "approved_hours": 8.0,
                                    "attendance_status": "normal",
                                },
                            }
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=400, output_tokens=120),
                ttft_ms=60,
            ),
        ]

    # First execution
    fake1 = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=_make_resolved_script(),
    )
    deps1 = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake1),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="replay-test",
    )
    res1 = await run_ticket_turn(
        deps=deps1,
        turn_input=TicketTurnInput(ticket_id=ticket_id, turn_no=1),
    )
    assert res1.estimated_cost_cny > Decimal("0")

    async with session_factory() as session:
        t_after_first = (
            await session.execute(select(Ticket).where(Ticket.id == ticket_id))
        ).scalar_one()
        cost_after_first = Decimal(t_after_first.cumulative_cost_cny)
        assert cost_after_first == res1.estimated_cost_cny

    # Replay execution on the exact same (ticket_id, turn_no=1) idempotency key
    fake2 = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=_make_resolved_script(),
    )
    deps2 = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake2),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="replay-test",
    )
    res2 = await run_ticket_turn(
        deps=deps2,
        turn_input=TicketTurnInput(ticket_id=ticket_id, turn_no=1),
    )
    assert res2.trace_id == res1.trace_id

    async with session_factory() as session:
        t_after_replay = (
            await session.execute(select(Ticket).where(Ticket.id == ticket_id))
        ).scalar_one()
        assert Decimal(t_after_replay.cumulative_cost_cny) == cost_after_first
        traces = (
            (
                await session.execute(
                    select(AgentRunTraceRecord).where(AgentRunTraceRecord.entity_id == ticket_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(traces) == 1


async def test_ticket_workflow_dynamically_routes_all_three_model_tiers(
    db_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = db_env

    # 1. Low-risk routine first-turn Ticket -> step 1 uses FAST, step 2 multi-tool uses STANDARD
    t_low, _ = await _seed_ticket(
        session_factory,
        worker_id="WK-SH-001",
        site_id="SITE-SH-001",
        city_code="SH",
        raw_content="你好，请帮我查询4月10日到12日静安门店的排班和结算到账情况。",
        known_names=["林清河"],
    )
    fake_low = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_tier_1",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-04-10", "date_to": "2026-04-12"},
                    ),
                    ToolCall(
                        id="tc_tier_2",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                    ),
                ],
                usage=TokenUsage(input_tokens=200, output_tokens=50),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "attendance_payout_inquiry",
                        "risk_level": "low",
                        "summary": "班次与结算均正常。",
                        "proposed_reply": "您好，您4月10日至12日班次正常，本期实发672元已到账。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                                "record_id": "SH-20260410-001",
                                "verified_facts": {"approved_hours": 8.0},
                            }
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=300, output_tokens=90),
            ),
        ],
    )
    deps_low = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake_low),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="tier-test",
    )
    await run_ticket_turn(deps=deps_low, turn_input=TicketTurnInput(ticket_id=t_low, turn_no=1))
    assert fake_low.recorded_invocations[0].model_id == "doubao-1-5-lite-32k-250115"
    assert fake_low.recorded_invocations[1].model_id == "doubao-1-5-pro-32k-250115"

    # 2. Medium-risk Ticket (claims missing record) -> STANDARD on step 1
    t_med, _ = await _seed_ticket(
        session_factory,
        worker_id="WK-SH-001",
        site_id="SITE-SH-001",
        city_code="SH",
        raw_content="我4月11日明明干了班次，怎么少算工时查不到记录？",
        known_names=["林清河"],
    )
    fake_med = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "missing_record_inquiry",
                        "risk_level": "medium",
                        "summary": "零工主张少算工时，需人工核查。",
                        "proposed_reply": "我们已登记您的工时异议，交由专员核对。",
                        "citations": [],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=200, output_tokens=70),
            )
        ],
    )
    deps_med = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake_med),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="tier-test",
    )
    await run_ticket_turn(deps=deps_med, turn_input=TicketTurnInput(ticket_id=t_med, turn_no=1))
    assert fake_med.recorded_invocations[0].model_id == "doubao-1-5-pro-32k-250115"

    # 3. High-risk escalation Ticket -> REASONING
    t_high, _ = await _seed_ticket(
        session_factory,
        worker_id="WK-SH-001",
        site_id="SITE-SH-001",
        city_code="SH",
        raw_content="我在门店搬货砸伤了脚，明天就打12333举报！",
        known_names=["林清河"],
    )
    fake_high = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "high_risk_complaint",
                        "risk_level": "high",
                        "summary": "涉及工伤与12333投诉，高危升级。",
                        "proposed_reply": "我们已加急转交风控专员核实处理。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                                "record_id": "NAT-INJURY-001@v1.0",
                                "verified_facts": {"emergency_report_hours": 24},
                            }
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=220, output_tokens=80),
            )
        ],
    )
    deps_high = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake_high),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="tier-test",
    )
    await run_ticket_turn(deps=deps_high, turn_input=TicketTurnInput(ticket_id=t_high, turn_no=1))
    assert fake_high.recorded_invocations[0].model_id == "doubao-1-5-thinking-pro-250415"

    # 4. Multi-turn Ticket (turn_no=2) -> REASONING even when follow-up text itself is low-risk
    fake_t2 = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "followup_clarification",
                        "risk_level": "low",
                        "summary": "多轮跟进核对确认。",
                        "proposed_reply": "已再次为您核对班次工时。",
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                                "record_id": "SH-20260410-001",
                                "verified_facts": {"approved_hours": 8.0},
                            }
                        ],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=200, output_tokens=60),
            )
        ],
    )
    deps_t2 = TicketWorkflowDependencies(
        session_factory=session_factory,
        database_url=db_url,
        model_gateway=_build_gateway(fake_t2),
        telemetry_exporter=InMemoryTelemetryExporter(),
        prompt_registry=PromptRegistry.load_from_dir(CONFIG_DIR / "prompts"),
        git_sha="tier-test",
    )
    await run_ticket_turn(deps=deps_t2, turn_input=TicketTurnInput(ticket_id=t_low, turn_no=2))
    assert fake_t2.recorded_invocations[0].model_id == "doubao-1-5-thinking-pro-250415"
