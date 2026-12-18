"""Unit & LangGraph checkpointer tests for unified AgentLoopRunner (ADR-0009)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from wings.model_gateway import (
    BudgetPolicy,
    FakeLLMProviderAdapter,
    GatewayMessage,
    InMemorySpendReader,
    ModelGateway,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
    load_pricing_catalog,
    load_routing_config,
)
from wings.platform.agent_runtime import (
    AgentLoopConfig,
    AgentLoopRunner,
    ApprovalResumeDecision,
    CallbackStreamSink,
    CallerTrustScope,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolRegistry,
    ToolRiskTier,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    AuthorizationError,
    EvidenceSourceType,
    RiskLevel,
)

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


class _DummySession:
    pass


class _LookupInput(BaseModel):
    worker_id: str
    query: str


class _AdjustPayoutInput(BaseModel):
    worker_id: str
    amount_cny: int = Field(gt=0)
    reason: str


class _DraftOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply_text: str
    risk_level: RiskLevel


def _build_gateway(
    script: list[ScriptedResponse],
    *,
    budget_policy: BudgetPolicy | None = None,
) -> tuple[ModelGateway, FakeLLMProviderAdapter]:
    doubao = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK, script=script)
    gemini = FakeLLMProviderAdapter(provider_name=ProviderName.GOOGLE_GEMINI)
    gateway = ModelGateway(
        routing=load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml"),
        pricing=load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml"),
        adapters={
            ProviderName.DOUBAO_ARK: doubao,
            ProviderName.GOOGLE_GEMINI: gemini,
        },
        spend_reader=InMemorySpendReader(),
        budget_policy=budget_policy or BudgetPolicy(),
    )
    return gateway, doubao


def _build_test_registry(
    *,
    continue_after_approval: bool = False,
) -> tuple[ToolRegistry, list[tuple[AsyncSession, str, dict[str, Any]]]]:
    calls: list[tuple[AsyncSession, str, dict[str, Any]]] = []
    registry = ToolRegistry()

    async def handle_lookup(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        del ctx
        parsed = cast(_LookupInput, args)
        calls.append((session, "lookup_shifts", parsed.model_dump()))
        return ToolInvocationResult(
            ok=True,
            tool_name="lookup_shifts",
            data={"worker_id": parsed.worker_id, "overtime_hours": 3},
            evidence_items=[
                AllowedEvidenceItem(
                    source_type=EvidenceSourceType.SHIFT_RECORD,
                    record_id="SHF-1001",
                    verified_facts={"overtime_hours": 3},
                )
            ],
        )

    async def handle_adjust(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        del ctx
        parsed = cast(_AdjustPayoutInput, args)
        calls.append((session, "create_payout_adjustment", parsed.model_dump()))
        return ToolInvocationResult(
            ok=True,
            tool_name="create_payout_adjustment",
            data={"adjusted_cny": parsed.amount_cny, "reason": parsed.reason},
            evidence_items=[
                AllowedEvidenceItem(
                    source_type=EvidenceSourceType.PAYOUT_ITEM,
                    record_id="PAY-2001",
                    verified_facts={"adjusted_cny": parsed.amount_cny},
                )
            ],
        )

    async def handle_staff_only(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        del ctx
        calls.append((session, "staff_only_tool", args.model_dump()))
        return ToolInvocationResult(ok=True, tool_name="staff_only_tool", data={"done": True})

    registry.register(
        ToolSpec(
            name="lookup_shifts",
            description="Read worker shifts",
            input_schema=_LookupInput,
            handler=handle_lookup,
            side_effect=ToolSideEffect.READ_ONLY,
            subject_bound_fields=("worker_id",),
            tags=frozenset({"ticket"}),
        )
    )
    registry.register(
        ToolSpec(
            name="create_payout_adjustment",
            description="Adjust worker payout",
            input_schema=_AdjustPayoutInput,
            handler=handle_adjust,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.HIGH,
            subject_bound_fields=("worker_id",),
            editable_fields=frozenset({"amount_cny", "reason"}),
            required_approval_role=ActorRole.COMPLIANCE_REVIEWER,
            continue_reasoning_after_approval=continue_after_approval,
            action_title="补发加班补贴审批",
            tags=frozenset({"ticket"}),
        )
    )
    registry.register(
        ToolSpec(
            name="staff_only_tool",
            description="Internal staff tool",
            input_schema=_LookupInput,
            handler=handle_staff_only,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF}),
            tags=frozenset({"copilot"}),
        )
    )
    return registry, calls


async def test_agent_loop_stateless_read_structured_and_live_delta_redaction() -> None:
    registry, calls = _build_test_registry()
    gateway, _ = _build_gateway(
        [
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="tc-1",
                        name="lookup_shifts",
                        arguments={"worker_id": "WK-SPOOF", "query": "overtime"},
                    )
                ],
                usage=TokenUsage(input_tokens=200, output_tokens=50),
                ttft_ms=80,
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "reply_text": "已核对张三 13800138000 班次记录，加班 3 小时。",
                        "risk_level": "low",
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=300, output_tokens=80),
                ttft_ms=90,
            ),
        ]
    )

    deltas: list[str] = []
    ag_ui_events: list[dict[str, Any]] = []

    async def on_delta(chunk: str) -> None:
        deltas.append(chunk)

    async def on_ag_ui(ev: dict[str, Any]) -> None:
        ag_ui_events.append(ev)

    runner = AgentLoopRunner(model_gateway=gateway, registry=registry)
    session = cast(AsyncSession, _DummySession())
    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-REAL-001",
        work_item_type="Ticket",
        work_item_id="TK-1001",
        known_names=("张三",),
    )

    outcome = await runner.run(
        messages=[
            GatewayMessage(role="system", content="sys"),
            GatewayMessage(role="user", content="查加班"),
        ],
        session_provider=session,
        tool_ctx=ctx,
        config=AgentLoopConfig(
            tool_tags=frozenset({"ticket"}),
            response_schema=_DraftOutput,
            stream_reply_field="reply_text",
        ),
        stream_sink=CallbackStreamSink(on_delta=on_delta, on_ag_ui_event=on_ag_ui),
    )

    assert outcome.status == "completed"
    assert isinstance(outcome.parsed_output, _DraftOutput)
    assert outcome.parsed_output.risk_level == RiskLevel.LOW
    assert len(outcome.evidence_items) == 1
    assert outcome.evidence_items[0].record_id == "SHF-1001"
    assert calls[0][0] is session
    assert calls[0][2]["worker_id"] == "WK-REAL-001"

    streamed = "".join(deltas)
    assert outcome.emitted_live_delta is True
    assert "张三" not in streamed
    assert "13800138000" not in streamed
    assert "[NAME_REDACTED]" in streamed
    assert "[PHONE_REDACTED]" in streamed
    assert [ev["type"] for ev in ag_ui_events] == ["TOOL_CALL_START", "TOOL_CALL_RESULT"]


async def test_agent_loop_interrupt_edit_and_resume_deterministic_finish() -> None:
    registry, calls = _build_test_registry(continue_after_approval=False)
    gateway, doubao = _build_gateway(
        [
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="tc-write-1",
                        name="create_payout_adjustment",
                        arguments={"amount_cny": 300, "reason": "漏发夜班补贴"},
                    )
                ],
                usage=TokenUsage(input_tokens=400, output_tokens=60),
                ttft_ms=100,
            ),
            # Must NOT be consumed when continue_reasoning_after_approval=False
            ScriptedResponse(
                content="should not run",
                usage=TokenUsage(input_tokens=10, output_tokens=5),
            ),
        ]
    )

    interrupt_events: list[dict[str, Any]] = []

    async def on_ag_ui(ev: dict[str, Any]) -> None:
        interrupt_events.append(ev)

    runner = AgentLoopRunner(
        model_gateway=gateway,
        registry=registry,
        checkpointer=MemorySaver(),
    )
    session_1 = cast(AsyncSession, _DummySession())
    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-1001",
        work_item_type="Ticket",
        work_item_id="TK-5001",
        thread_id="ticket:TK-5001:turn:1",
    )
    cfg = AgentLoopConfig(tool_tags=frozenset({"ticket"}))

    paused = await runner.run(
        messages=[GatewayMessage(role="user", content="申请补发 300 元夜班补贴")],
        session_provider=session_1,
        tool_ctx=ctx,
        config=cfg,
        stream_sink=CallbackStreamSink(on_ag_ui_event=on_ag_ui),
    )

    assert paused.status == "awaiting_approval"
    assert paused.pending_proposal is not None
    assert paused.pending_proposal.tool_name == "create_payout_adjustment"
    assert paused.pending_proposal.arguments["amount_cny"] == 300
    assert calls == []  # Handler was NOT executed prior to approval
    assert any(ev["type"] == "INTERRUPT" for ev in interrupt_events)

    # Insufficient role cannot approve HIGH risk write tool
    session_2 = cast(AsyncSession, _DummySession())
    with pytest.raises(AuthorizationError):
        await runner.resume(
            thread_id="ticket:TK-5001:turn:1",
            decision=ApprovalResumeDecision(
                approved=True,
                actor_role=ActorRole.CASE_SPECIALIST,
            ),
            session_provider=session_2,
            tool_ctx=ctx,
            config=cfg,
        )
    assert calls == []

    # Approved by COMPLIANCE_REVIEWER executes on session_2 without extra LLM call
    resumed = await runner.resume(
        thread_id="ticket:TK-5001:turn:1",
        decision=ApprovalResumeDecision(
            approved=True,
            actor_role=ActorRole.COMPLIANCE_REVIEWER,
            edited_fields={"amount_cny": 250},
            decision_note="核定夜班 250 元",
        ),
        session_provider=session_2,
        tool_ctx=ctx,
        config=cfg,
    )

    assert resumed.status == "completed"
    assert resumed.approved_final_arguments == {
        "worker_id": "WK-1001",
        "amount_cny": 250,
        "reason": "漏发夜班补贴",
    }
    assert resumed.approved_tool_result is not None
    assert resumed.approved_tool_result.data == {"adjusted_cny": 250, "reason": "漏发夜班补贴"}
    assert len(calls) == 1
    assert calls[0][0] is session_2
    assert len(doubao.recorded_invocations) == 1  # No second LLM invocation!
    assert resumed.metrics.input_tokens == 400


async def test_agent_loop_resume_continues_reasoning_when_configured_and_handles_reject() -> None:
    # 1. continue_reasoning_after_approval=True continues back to llm_reason
    registry, calls = _build_test_registry(continue_after_approval=True)
    gateway, doubao = _build_gateway(
        [
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="tc-write-cont",
                        name="create_payout_adjustment",
                        arguments={"amount_cny": 200, "reason": "餐补"},
                    )
                ],
                usage=TokenUsage(input_tokens=150, output_tokens=40),
            ),
            ScriptedResponse(
                content="补发审批已完成并执行，金额 200 元。",
                usage=TokenUsage(input_tokens=220, output_tokens=30),
            ),
        ]
    )
    runner = AgentLoopRunner(model_gateway=gateway, registry=registry, checkpointer=MemorySaver())
    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-2001",
        work_item_type="Ticket",
        work_item_id="TK-6001",
        thread_id="ticket:TK-6001:turn:1",
    )
    session = cast(AsyncSession, _DummySession())

    paused = await runner.run(
        messages=[GatewayMessage(role="user", content="申请餐补")],
        session_provider=session,
        tool_ctx=ctx,
    )
    assert paused.status == "awaiting_approval"

    resumed = await runner.resume(
        thread_id="ticket:TK-6001:turn:1",
        decision=ApprovalResumeDecision(approved=True, actor_role=ActorRole.COMPLIANCE_REVIEWER),
        session_provider=session,
        tool_ctx=ctx,
    )
    assert resumed.status == "completed"
    assert "200 元" in resumed.final_text
    assert len(calls) == 1
    assert len(doubao.recorded_invocations) == 2

    # 2. Rejected approval returns status="rejected" with zero handler executions
    reg_rej, calls_rej = _build_test_registry()
    gw_rej, _ = _build_gateway(
        [
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="tc-rej",
                        name="create_payout_adjustment",
                        arguments={"amount_cny": 999, "reason": "异常申请"},
                    )
                ],
            )
        ]
    )
    runner_rej = AgentLoopRunner(model_gateway=gw_rej, registry=reg_rej, checkpointer=MemorySaver())
    ctx_rej = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-3001",
        work_item_type="Ticket",
        work_item_id="TK-7001",
        thread_id="ticket:TK-7001:turn:1",
    )
    paused_rej = await runner_rej.run(
        messages=[GatewayMessage(role="user", content="申请 999")],
        session_provider=session,
        tool_ctx=ctx_rej,
    )
    assert paused_rej.status == "awaiting_approval"

    rejected = await runner_rej.resume(
        thread_id="ticket:TK-7001:turn:1",
        decision=ApprovalResumeDecision(approved=False, actor_role=ActorRole.COMPLIANCE_REVIEWER),
        session_provider=session,
        tool_ctx=ctx_rej,
    )
    assert rejected.status == "rejected"
    assert calls_rej == []


async def test_agent_loop_handles_policy_deny_and_budget_and_tool_call_caps() -> None:
    registry, calls = _build_test_registry()

    # 1. Policy DENY returns tool error message without executing handler and lets LLM finish
    gw_deny, _ = _build_gateway(
        [
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="tc-deny",
                        name="staff_only_tool",
                        arguments={"worker_id": "WK-OTHER", "query": "all"},
                    )
                ],
            ),
            ScriptedResponse(content="无权跨主体查询，已终止。"),
        ]
    )
    runner_deny = AgentLoopRunner(model_gateway=gw_deny, registry=registry)
    session = cast(AsyncSession, _DummySession())
    scoped_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-1",
    )
    deny_outcome = await runner_deny.run(
        messages=[GatewayMessage(role="user", content="查别人")],
        session_provider=session,
        tool_ctx=scoped_ctx,
    )
    assert deny_outcome.status == "completed"
    assert calls == []
    assert any(
        m.role == "tool" and "policy_denied" in m.content for m in deny_outcome.messages
    )

    # 2. Max tool calls exceeded fails cleanly
    gw_cap, _ = _build_gateway(
        [
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(id="c1", name="lookup_shifts", arguments={"query": "a"}),
                    ToolCall(id="c2", name="lookup_shifts", arguments={"query": "b"}),
                ],
            )
        ]
    )
    runner_cap = AgentLoopRunner(model_gateway=gw_cap, registry=registry)
    cap_outcome = await runner_cap.run(
        messages=[GatewayMessage(role="user", content="查很多")],
        session_provider=session,
        tool_ctx=scoped_ctx,
        config=AgentLoopConfig(max_tool_calls=1, tool_tags=frozenset({"ticket"})),
    )
    assert cap_outcome.status == "failed"
    assert cap_outcome.failure_reason == "max_tool_calls_exceeded"

    # 3. Entity cost cap circuit breaker
    gw_budget, _ = _build_gateway(
        [
            ScriptedResponse(
                content="expensive",
                usage=TokenUsage(input_tokens=10_000, output_tokens=5_000),
            )
        ]
    )
    runner_budget = AgentLoopRunner(model_gateway=gw_budget, registry=registry)
    budget_outcome = await runner_budget.run(
        messages=[GatewayMessage(role="user", content="budget")],
        session_provider=session,
        tool_ctx=scoped_ctx,
        config=AgentLoopConfig(
            per_entity_cap_cny=Decimal("0.0001"),
            prior_entity_cost_cny=Decimal("0.0001"),
        ),
    )
    assert budget_outcome.status == "failed"
    assert budget_outcome.failure_reason == "budget_circuit_open"
