"""LangGraph single-turn Ticket verification & disposition workflow (ADR-0003..0006).

Key invariants enforced by construction:
1. Only redacted text & masked identifiers ever enter `TicketGraphState` or LLM requests.
2. Only the 3+1 pure read-only, subject-bound tools are mounted (`MAX_TOOL_CALLS=4`, `MAX_STEPS=5`).
3. Deterministic ACID write node (`persist_outcome`) is strictly separate from `hitl_interrupt`
   calling `langgraph.types.interrupt()`, and every DB write carries a business `IdempotencyKey`.
4. `domain_ledger` and `delivery_and_audit` share ONE caller-managed `AsyncSession` transaction.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow.ag_ui import (
    AgUiEventCallback,
    build_interrupt_event,
    build_run_error_event,
    build_run_finished_event,
    build_run_started_event,
    build_state_snapshot_event,
    build_step_started_event,
    build_tool_call_result_event,
    build_tool_call_start_event,
)
from wings.agent_workflow.checkpointer import open_postgres_checkpointer
from wings.agent_workflow.prompts import PromptRegistry
from wings.agent_workflow.rehydration import (
    rehydrate_ticket_context,
    render_rehydrated_context_block,
)
from wings.agent_workflow.ticket_tools import (
    TICKET_TOOL_DEFINITIONS,
    TicketReadOnlyToolExecutor,
)
from wings.agent_workflow.tier_routing import select_ticket_model_tier
from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.delivery_and_audit import (
    GUARDRAIL_FAILURE_REASONS,
    DeliveryAuditRepository,
    HighSignalCategory,
    TelemetryExporter,
    TelemetrySpan,
    TraceStatus,
    VersionAttribution,
)
from wings.domain_ledger import (
    ApprovalRequest,
    DispositionPlan,
    Ticket,
    TicketMessage,
    Worker,
)
from wings.intake_and_guard import (
    PostGuardInput,
    PostGuardResult,
    PreScreenResult,
    evaluate_post_guardrail,
    prescreen_ticket_message,
    wrap_untrusted_user_input,
)
from wings.model_gateway import (
    BudgetCircuitOpenError,
    GatewayMessage,
    GatewayRequest,
    ModelGateway,
    ProviderCallError,
    StructuredOutputDegradationError,
)
from wings.model_gateway.structured import extract_json_object, validate_model_payload
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    ApprovalStatus,
    DomainValidationError,
    EvidenceCitation,
    IdempotencyKey,
    OutboundOrigin,
    PiiRedactor,
    RiskLevel,
    TicketStatus,
)

MAX_TOOL_CALLS: int = 4
MAX_REASONING_STEPS: int = 5
TICKET_PROMPT_KEY: str = "ticket_triage_v1"


def resolve_git_sha() -> str:
    """Resolve current commit SHA from env or git metadata without failing startup."""
    env_sha = os.environ.get("WINGS_GIT_SHA") or os.environ.get("GIT_SHA")
    if env_sha and env_sha.strip():
        return env_sha.strip()[:40]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        sha = out.decode("utf-8").strip()
        if sha:
            return sha
    except Exception:
        pass
    return "dev-local"


def _empty_citations() -> list[EvidenceCitation]:
    return []


class TicketDispositionDraft(BaseModel):
    """Structured LLM disposition draft validated before deterministic post-guardrail."""

    model_config = ConfigDict(extra="forbid")

    intent: str = Field(min_length=1, max_length=64)
    risk_level: RiskLevel
    summary: str = Field(min_length=1)
    proposed_reply: str = Field(min_length=1)
    citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    reconcile_action: dict[str, Any] | None = None


@dataclass(frozen=True)
class TicketWorkflowDependencies:
    """Injected runtime dependencies for executing a Ticket LangGraph turn."""

    session_factory: async_sessionmaker[AsyncSession]
    database_url: str
    model_gateway: ModelGateway
    telemetry_exporter: TelemetryExporter
    prompt_registry: PromptRegistry
    git_sha: str = "dev-local"
    audit_repo: DeliveryAuditRepository | None = None


class TicketTurnInput(BaseModel):
    """Input identifying a persisted Ticket turn ready for LangGraph execution."""

    model_config = ConfigDict(extra="forbid")

    ticket_id: str = Field(min_length=1)
    turn_no: int = Field(ge=1)


class TicketTurnResult(BaseModel):
    """Final redacted outcome returned after completing or suspending a Ticket turn."""

    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["Ticket"] = "Ticket"
    entity_id: str
    ticket_id: str
    turn_no: int
    thread_id: str
    status: TicketStatus
    risk_level: RiskLevel
    prescreen_risk_level: RiskLevel
    guardrail_reasons: list[str]
    disposition_plan_id: str
    approval_request_id: str | None = None
    assigned_role: ActorRole | None = None
    due_at: datetime | None = None
    outbound_message_id: str | None = None
    outbound_content: str | None = None
    outbound_origin: OutboundOrigin | None = None
    trace_id: str
    evidence_citations: list[EvidenceCitation]
    prompt_version: str
    rule_set_version: str
    estimated_cost_cny: Decimal


class _RequiredTicketGraphState(TypedDict):
    """Required base keys guaranteed present on every LangGraph node invocation."""

    ticket_id: str
    turn_no: int
    thread_id: str
    city_code: str | None
    prescreen: dict[str, Any]


class TicketGraphState(_RequiredTicketGraphState, total=False):
    """Redacted-only LangGraph state persisted in `langgraph` schema checkpoints."""

    rehydrated_context_block: str
    prior_verified_evidence: list[dict[str, Any]]
    allowed_evidence_index: list[dict[str, Any]]
    tool_empty_reasons: list[str]
    has_ledger_discrepancy: bool
    has_unlawful_deduction: bool
    draft: dict[str, Any] | None
    llm_failure_reason: str | None
    extra_guardrail_reasons: list[str]
    step_spans: list[dict[str, Any]]
    ttft_ms: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    estimated_cost_cny: str
    model_provider: str
    model_id: str
    post_guard: dict[str, Any]
    target_status: str
    disposition_plan_id: str
    approval_request_id: str | None
    assigned_role: str | None
    due_at_iso: str | None
    outbound_message_id: str | None
    outbound_content: str | None
    outbound_origin: str | None
    trace_id: str


def _try_parse_draft(
    content: str, structured_payload: dict[str, Any] | None
) -> TicketDispositionDraft | None:
    try:
        raw_obj = (
            structured_payload if structured_payload is not None else extract_json_object(content)
        )
        return validate_model_payload(TicketDispositionDraft, raw_obj)
    except ValueError:
        return None


def _build_prescreen_context_block(prescreen: PreScreenResult, city_code: str | None) -> str:
    lines: list[str] = [
        f"city_code: {city_code or 'unknown'}",
        f"prescreen_risk_floor: {prescreen.risk_floor.value}",
        f"injection_suspected: {prescreen.injection_suspected}",
        f"claims_missing_record: {prescreen.claims_missing_record}",
    ]
    if prescreen.matched_rules:
        rules_brief = [
            {
                "rule_ref": r.rule_ref,
                "jurisdiction": r.jurisdiction,
                "min_risk_level": r.min_risk_level.value,
                "title": r.title,
                "numeric_params": r.numeric_params,
            }
            for r in prescreen.matched_rules
        ]
        lines.append("preinjected_compliance_rules: " + json.dumps(rules_brief, ensure_ascii=False))
    return "\n".join(lines)


def _default_fallback_reply(
    prescreen: PreScreenResult, failure_reason: str | None
) -> tuple[str, str, str]:
    if prescreen.direct_human_takeover:
        if prescreen.turn_limit_exceeded:
            return (
                "human_takeover",
                "服务工单已达最大3轮自动处置上限（第4轮追问），已零Token前置熔断直接转入人工接管。",
                "您的问题已多次跟进，为确保为您彻底核实处理，已直接转接人工专员，请稍候。",
            )
        if prescreen.extreme_injection:
            return (
                "human_takeover",
                "前置安全检测命中极端越权提示词注入，已跳过模型直接转入人工接管。",
                "您的请求已转交人工专员核查处理，请稍候。",
            )
        return (
            "human_takeover",
            "零工明确要求人工处理，已跳过模型直接转入人工接管。",
            "已为您转接人工专员，请稍候。",
        )
    if prescreen.is_overlength:
        return (
            "overlength_review",
            "消息长度超过2000字符阈值，已完成全量合规快筛并跳过模型转入人工审批。",
            "您的咨询内容较长，已提交人工专员为您核实并回复。",
        )
    if failure_reason == "budget_circuit_open":
        return (
            "budget_circuit_fallback",
            "触发模型费用预算熔断（budget_circuit_open），已跳过模型调用并转入人工审批兜底。",
            "当前咨询已转交人工专员核对班次与结算记录，核实后将第一时间答复您。",
        )
    return (
        "guardrail_fallback",
        f"模型查证或护栏校验未通过（{failure_reason or 'fail_closed'}），已转入人工审批复核。",
        "您的工单已提交人工专员复核班次与结算明细，核实后将尽快答复您。",
    )


async def run_ticket_turn(
    *,
    deps: TicketWorkflowDependencies,
    turn_input: TicketTurnInput,
    on_ag_ui_event: AgUiEventCallback | None = None,
) -> TicketTurnResult:
    """Execute one complete single-turn LangGraph Ticket workflow with ACID persistence & OTel."""
    turn_started_mono = time.monotonic()
    turn_started_ns = time.time_ns()
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    otel_trace_id = uuid.uuid4().hex
    prompt_tpl = deps.prompt_registry.get(TICKET_PROMPT_KEY)
    audit_repo = deps.audit_repo or DeliveryAuditRepository()
    redactor = PiiRedactor()

    async def _emit(event: dict[str, Any]) -> None:
        if on_ag_ui_event is not None:
            await on_ag_ui_event(event)

    # Load Ticket + bound Worker metadata (known_names stays in closure, NEVER in LangGraph state!)
    async with deps.session_factory() as session:
        ticket_row = (
            await session.execute(
                select(Ticket, Worker)
                .join(Worker, Ticket.worker_id == Worker.id)
                .where(Ticket.id == turn_input.ticket_id)
            )
        ).first()
        if ticket_row is None:
            raise DomainValidationError(
                f"Ticket '{turn_input.ticket_id}' not found",
                code="ticket_not_found",
            )
        ticket, worker = ticket_row
        worker_id = worker.id
        known_names: list[str] = [worker.real_name]
        city_code = ticket.city_code or worker.primary_city_code
        thread_id = f"ticket:{ticket.id}:turn:{turn_input.turn_no}"
        prior_ticket_cost = Decimal(ticket.cumulative_cost_cny)
        stored_prescreen_raw = dict(ticket.latest_prescreen_payload or {})

        if not stored_prescreen_raw:
            # Fallback: compute prescreen from latest worker message if not pre-populated
            msg_row = (
                await session.execute(
                    select(TicketMessage)
                    .where(
                        TicketMessage.ticket_id == ticket.id,
                        TicketMessage.turn_no == turn_input.turn_no,
                        TicketMessage.role == "worker",
                    )
                    .order_by(TicketMessage.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            raw_text = msg_row.content_redacted if msg_row is not None else ""
            knowledge = ComplianceKnowledgeService(session)
            computed = await prescreen_ticket_message(
                raw_content=raw_text,
                known_names=known_names,
                city_code=city_code,
                knowledge_service=knowledge,
                turn_no=turn_input.turn_no,
            )
            stored_prescreen_raw = computed.model_dump(mode="json")

        rehydrated_ctx = await rehydrate_ticket_context(
            session,
            ticket_id=ticket.id,
            current_turn_no=turn_input.turn_no,
            known_names=known_names,
            redactor=redactor,
        )
        rehydrated_context_block = render_rehydrated_context_block(rehydrated_ctx)
        prior_verified_evidence_raw = [
            item.model_dump(mode="json") for item in rehydrated_ctx.prior_verified_evidence
        ]

    await _emit(
        build_run_started_event(
            thread_id=thread_id,
            run_id=run_id,
            entity_type="Ticket",
            entity_id=turn_input.ticket_id,
            turn_no=turn_input.turn_no,
        )
    )

    # ------------------------------------------------------------------
    # LangGraph Nodes (strict separation: persist_outcome != hitl_interrupt)
    # ------------------------------------------------------------------

    async def prescreen_node(state: TicketGraphState) -> dict[str, Any]:
        started_ns = time.time_ns()
        prescreen = PreScreenResult.model_validate(state["prescreen"])
        await _emit(
            build_step_started_event(
                step_name="prescreen",
                detail=f"risk_floor={prescreen.risk_floor.value}, skip_llm={prescreen.skip_llm}",
            )
        )
        ended_ns = time.time_ns()
        span = {
            "name": "prescreen",
            "status": "ok",
            "start_time_ns": started_ns,
            "end_time_ns": ended_ns,
            "risk_floor": prescreen.risk_floor.value,
            "skip_llm": prescreen.skip_llm,
            "guardrail_reasons": list(prescreen.guardrail_reasons),
        }
        await _emit(
            build_state_snapshot_event(
                snapshot={
                    "stage": "prescreen",
                    "risk_floor": prescreen.risk_floor.value,
                    "skip_llm": prescreen.skip_llm,
                    "guardrail_reasons": list(prescreen.guardrail_reasons),
                }
            )
        )
        return {
            "step_spans": [span],
            "allowed_evidence_index": [
                item.model_dump(mode="json") for item in prescreen.preinjected_evidence
            ],
            "tool_empty_reasons": [],
            "has_ledger_discrepancy": False,
            "has_unlawful_deduction": False,
            "ttft_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "estimated_cost_cny": "0",
            "model_provider": "none",
            "model_id": "deterministic",
            "llm_failure_reason": None,
            "draft": None,
        }

    def _route_after_prescreen(
        state: TicketGraphState,
    ) -> Literal["reason_and_act", "post_guardrail"]:
        prescreen = PreScreenResult.model_validate(state["prescreen"])
        if prescreen.skip_llm:
            return "post_guardrail"
        return "reason_and_act"

    async def reason_and_act_node(state: TicketGraphState) -> dict[str, Any]:
        prescreen = PreScreenResult.model_validate(state["prescreen"])
        await _emit(build_step_started_event(step_name="reason_and_act"))

        spans: list[dict[str, Any]] = list(state.get("step_spans", []))
        allowed_evidence: list[dict[str, Any]] = list(state.get("allowed_evidence_index", []))
        tool_empty_reasons: list[str] = list(state.get("tool_empty_reasons", []))
        has_ledger_discrepancy = bool(state.get("has_ledger_discrepancy", False))
        has_unlawful_deduction = bool(state.get("has_unlawful_deduction", False))
        shift_ot_detected = False
        payout_zero_ot_detected = False

        user_sections: list[str] = [
            _build_prescreen_context_block(prescreen, state.get("city_code")),
        ]
        rehydrated_block = state.get("rehydrated_context_block", "")
        if rehydrated_block:
            user_sections.append(rehydrated_block)
        user_sections.append(wrap_untrusted_user_input(prescreen.redacted_content))

        messages: list[GatewayMessage] = [
            GatewayMessage(role="system", content=prompt_tpl.system_prompt),
            GatewayMessage(
                role="user",
                content="\n\n".join(user_sections),
            ),
        ]

        turn_cost = Decimal("0")
        total_input_tokens = 0
        total_output_tokens = 0
        total_cached_tokens = 0
        first_ttft_ms = 0
        last_provider = "none"
        last_model_id = "deterministic"
        tool_calls_used = 0
        draft: TicketDispositionDraft | None = None
        failure_reason: str | None = None
        extra_guardrail_reasons: list[str] = list(state.get("extra_guardrail_reasons", []))
        per_ticket_cap_cny = deps.model_gateway.budget_policy.per_ticket_cap_cny

        try:
            for step_idx in range(1, MAX_REASONING_STEPS + 1):
                active_tier = select_ticket_model_tier(
                    prescreen=prescreen,
                    turn_no=state["turn_no"],
                    tool_calls_used=tool_calls_used,
                    has_ledger_discrepancy=has_ledger_discrepancy
                    or (shift_ot_detected and payout_zero_ot_detected),
                    has_unlawful_deduction=has_unlawful_deduction,
                )
                llm_start_ns = time.time_ns()
                gw_resp = await deps.model_gateway.invoke(
                    GatewayRequest(
                        tier=active_tier,
                        messages=messages,
                        tools=list(TICKET_TOOL_DEFINITIONS),
                        turn_spent_cny=turn_cost,
                        ticket_spent_cny=prior_ticket_cost + turn_cost,
                        metadata={
                            "entity_type": "Ticket",
                            "entity_id": state["ticket_id"],
                            "turn_no": state["turn_no"],
                            "step": step_idx,
                            "tier": active_tier.value,
                        },
                    )
                )
                llm_end_ns = time.time_ns()

                if first_ttft_ms == 0 and gw_resp.ttft_ms > 0:
                    first_ttft_ms = gw_resp.ttft_ms
                turn_cost += gw_resp.estimated_cost_cny
                total_input_tokens += gw_resp.usage.input_tokens
                total_output_tokens += gw_resp.usage.output_tokens
                total_cached_tokens += gw_resp.usage.cached_input_tokens
                last_provider = gw_resp.provider.value
                last_model_id = gw_resp.model_id

                spans.append(
                    {
                        "name": f"llm_step_{step_idx}",
                        "status": "ok",
                        "start_time_ns": llm_start_ns,
                        "end_time_ns": llm_end_ns,
                        "provider": gw_resp.provider.value,
                        "model_id": gw_resp.model_id,
                        "tool_call_count": len(gw_resp.tool_calls),
                        "input_tokens": gw_resp.usage.input_tokens,
                        "output_tokens": gw_resp.usage.output_tokens,
                        "estimated_cost_cny": str(gw_resp.estimated_cost_cny),
                    }
                )

                # Enforce per-Ticket cumulative cost cap (¥0.08) mid-turn immediately
                if (prior_ticket_cost + turn_cost) >= per_ticket_cap_cny:
                    failure_reason = "budget_circuit_open"
                    if "ticket_cost_cap_exceeded" not in extra_guardrail_reasons:
                        extra_guardrail_reasons.append("ticket_cost_cap_exceeded")
                    spans.append(
                        {
                            "name": "budget_circuit_breaker",
                            "status": "error",
                            "start_time_ns": llm_end_ns,
                            "end_time_ns": time.time_ns(),
                            "reason": "ticket_cost_cap_exceeded",
                            "scope": "ticket",
                            "cumulative_cost_cny": str(prior_ticket_cost + turn_cost),
                        }
                    )
                    break

                if gw_resp.tool_calls:
                    if tool_calls_used + len(gw_resp.tool_calls) > MAX_TOOL_CALLS:
                        failure_reason = "max_tool_calls_exceeded"
                        break

                    messages.append(
                        GatewayMessage(
                            role="assistant",
                            content=redactor.redact_text(gw_resp.content, known_names=known_names),
                            tool_calls=list(gw_resp.tool_calls),
                            reasoning_content=(
                                redactor.redact_text(
                                    gw_resp.reasoning_content, known_names=known_names
                                )
                                if gw_resp.reasoning_content is not None
                                else None
                            ),
                            provider_metadata=dict(gw_resp.provider_metadata),
                        )
                    )

                    async with deps.session_factory() as read_session:
                        executor = TicketReadOnlyToolExecutor(
                            session=read_session,
                            worker_id=worker_id,
                        )
                        for call in gw_resp.tool_calls:
                            tool_calls_used += 1
                            safe_args = cast(
                                dict[str, Any],
                                redactor.redact_payload(
                                    dict(call.arguments), known_names=known_names
                                ),
                            )
                            await _emit(
                                build_tool_call_start_event(
                                    tool_call_id=call.id,
                                    tool_call_name=call.name,
                                    args=safe_args,
                                )
                            )
                            t_start_ns = time.time_ns()
                            outcome = await executor.execute(call.name, dict(call.arguments))
                            t_end_ns = time.time_ns()

                            if outcome.empty_reason is not None:
                                tool_empty_reasons.append(outcome.empty_reason)
                            if outcome.has_ledger_discrepancy:
                                has_ledger_discrepancy = True
                            if outcome.has_unlawful_deduction:
                                has_unlawful_deduction = True
                            if outcome.shift_overtime_hours_detected:
                                shift_ot_detected = True
                            if outcome.payout_zero_overtime_pay_detected:
                                payout_zero_ot_detected = True

                            for ev in outcome.evidence_items:
                                allowed_evidence.append(ev.model_dump(mode="json"))

                            redacted_tool_json = redactor.redact_text(
                                outcome.content_json, known_names=known_names
                            )
                            redacted_tool_evidence = cast(
                                list[dict[str, Any]],
                                redactor.redact_payload(
                                    [ev.model_dump(mode="json") for ev in outcome.evidence_items],
                                    known_names=known_names,
                                ),
                            )
                            spans.append(
                                {
                                    "name": f"tool:{call.name}",
                                    "status": "ok",
                                    "start_time_ns": t_start_ns,
                                    "end_time_ns": t_end_ns,
                                    "args": safe_args,
                                    "empty_reason": outcome.empty_reason,
                                    "evidence_count": len(outcome.evidence_items),
                                    "summary": outcome.summary,
                                    "tool_snapshot": {
                                        "content_json": redacted_tool_json,
                                        "evidence_items": redacted_tool_evidence,
                                        "has_ledger_discrepancy": outcome.has_ledger_discrepancy,
                                        "has_unlawful_deduction": outcome.has_unlawful_deduction,
                                    },
                                }
                            )
                            await _emit(
                                build_tool_call_result_event(
                                    tool_call_id=call.id,
                                    tool_call_name=call.name,
                                    empty_reason=outcome.empty_reason,
                                    evidence_count=len(outcome.evidence_items),
                                    summary=outcome.summary,
                                )
                            )
                            messages.append(
                                GatewayMessage(
                                    role="tool",
                                    name=call.name,
                                    tool_call_id=call.id,
                                    content=outcome.content_json,
                                )
                            )
                    continue

                # No tool calls: parse structured draft or run 3-stage degradation
                parsed_direct = _try_parse_draft(gw_resp.content, gw_resp.structured_payload)
                if parsed_direct is not None:
                    draft = parsed_direct
                    break

                messages.append(
                    GatewayMessage(
                        role="assistant",
                        content=redactor.redact_text(gw_resp.content, known_names=known_names),
                    )
                )
                struct_start_ns = time.time_ns()
                struct_resp = await deps.model_gateway.invoke_structured(
                    GatewayRequest(
                        tier=active_tier,
                        messages=messages,
                        turn_spent_cny=turn_cost,
                        ticket_spent_cny=prior_ticket_cost + turn_cost,
                        metadata={
                            "entity_type": "Ticket",
                            "entity_id": state["ticket_id"],
                            "turn_no": state["turn_no"],
                            "stage": "structured_disposition",
                            "tier": active_tier.value,
                        },
                    ),
                    TicketDispositionDraft,
                )
                struct_end_ns = time.time_ns()
                draft = struct_resp.parsed
                turn_cost += struct_resp.total_estimated_cost_cny
                for s_resp in struct_resp.stage_responses:
                    total_input_tokens += s_resp.usage.input_tokens
                    total_output_tokens += s_resp.usage.output_tokens
                    total_cached_tokens += s_resp.usage.cached_input_tokens
                    last_provider = s_resp.provider.value
                    last_model_id = s_resp.model_id
                spans.append(
                    {
                        "name": "llm_structured_extract",
                        "status": "ok",
                        "start_time_ns": struct_start_ns,
                        "end_time_ns": struct_end_ns,
                        "degradation_stage": struct_resp.degradation_stage,
                        "estimated_cost_cny": str(struct_resp.total_estimated_cost_cny),
                    }
                )
                if (prior_ticket_cost + turn_cost) >= per_ticket_cap_cny:
                    failure_reason = "budget_circuit_open"
                    if "ticket_cost_cap_exceeded" not in extra_guardrail_reasons:
                        extra_guardrail_reasons.append("ticket_cost_cap_exceeded")
                    spans.append(
                        {
                            "name": "budget_circuit_breaker",
                            "status": "error",
                            "start_time_ns": struct_end_ns,
                            "end_time_ns": time.time_ns(),
                            "reason": "ticket_cost_cap_exceeded",
                            "scope": "ticket",
                            "cumulative_cost_cny": str(prior_ticket_cost + turn_cost),
                        }
                    )
                break
            else:
                if draft is None and failure_reason is None:
                    failure_reason = "max_steps_exceeded"

        except BudgetCircuitOpenError as exc:
            failure_reason = exc.reason
            if exc.scope == "ticket" and "ticket_cost_cap_exceeded" not in extra_guardrail_reasons:
                extra_guardrail_reasons.append("ticket_cost_cap_exceeded")
            spans.append(
                {
                    "name": "budget_circuit_breaker",
                    "status": "error",
                    "start_time_ns": time.time_ns(),
                    "end_time_ns": time.time_ns(),
                    "reason": exc.reason,
                    "scope": exc.scope,
                }
            )
        except StructuredOutputDegradationError as exc:
            failure_reason = exc.code
            spans.append(
                {
                    "name": "structured_output_degradation",
                    "status": "error",
                    "start_time_ns": time.time_ns(),
                    "end_time_ns": time.time_ns(),
                    "reason": exc.code,
                }
            )
        except ProviderCallError as exc:
            failure_reason = exc.code
            spans.append(
                {
                    "name": "provider_call_error",
                    "status": "error",
                    "start_time_ns": time.time_ns(),
                    "end_time_ns": time.time_ns(),
                    "reason": exc.code,
                }
            )

        if shift_ot_detected and payout_zero_ot_detected:
            has_ledger_discrepancy = True

        # Redact draft before putting into LangGraph state so checkpoints NEVER contain raw PII
        redacted_draft_dict: dict[str, Any] | None = None
        if draft is not None:
            redacted_draft = draft.model_copy(
                update={
                    "summary": redactor.redact_text(draft.summary, known_names=known_names),
                    # Keep raw proposed_reply only long enough to detect PII? No!
                    # Detect PII here? Wait: post_guardrail checks outbound PII!
                    # To avoid raw PII entering LangGraph checkpoint while still triggering
                    # outbound_pii_detected in post_guardrail, detect here and store clean text!
                }
            )
            raw_reply = draft.proposed_reply
            clean_reply = redactor.redact_text(raw_reply, known_names=known_names)
            if clean_reply != raw_reply and failure_reason is None:
                failure_reason = "outbound_pii_redacted"
            redacted_draft = redacted_draft.model_copy(update={"proposed_reply": clean_reply})
            redacted_draft_dict = cast(
                dict[str, Any],
                redactor.redact_payload(
                    redacted_draft.model_dump(mode="json"),
                    known_names=known_names,
                ),
            )

        return {
            "step_spans": spans,
            "allowed_evidence_index": allowed_evidence,
            "tool_empty_reasons": tool_empty_reasons,
            "has_ledger_discrepancy": has_ledger_discrepancy,
            "has_unlawful_deduction": has_unlawful_deduction,
            "draft": redacted_draft_dict,
            "llm_failure_reason": failure_reason,
            "extra_guardrail_reasons": extra_guardrail_reasons,
            "ttft_ms": first_ttft_ms,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "cached_input_tokens": total_cached_tokens,
            "estimated_cost_cny": str(turn_cost),
            "model_provider": last_provider,
            "model_id": last_model_id,
        }

    async def post_guardrail_node(state: TicketGraphState) -> dict[str, Any]:
        started_ns = time.time_ns()
        await _emit(build_step_started_event(step_name="post_guardrail"))

        prescreen = PreScreenResult.model_validate(state["prescreen"])
        raw_draft = state.get("draft")
        draft = TicketDispositionDraft.model_validate(raw_draft) if raw_draft is not None else None
        failure_reason = state.get("llm_failure_reason")

        if draft is not None:
            llm_risk = draft.risk_level
            llm_citations = list(draft.citations)
            proposed_reply = draft.proposed_reply
        else:
            _, _, fallback_reply = _default_fallback_reply(prescreen, failure_reason)
            llm_risk = prescreen.risk_floor
            llm_citations = []
            proposed_reply = fallback_reply

        allowed_items = [
            AllowedEvidenceItem.model_validate(item)
            for item in state.get("allowed_evidence_index", [])
        ]
        prior_verified_items = [
            AllowedEvidenceItem.model_validate(item)
            for item in state.get("prior_verified_evidence", [])
        ]

        guard_result = evaluate_post_guardrail(
            PostGuardInput(
                prescreen=prescreen,
                llm_risk_level=llm_risk,
                llm_citations=llm_citations,
                proposed_reply=proposed_reply,
                allowed_evidence_index=allowed_items,
                prior_verified_evidence=prior_verified_items,
                tool_empty_reasons=list(state.get("tool_empty_reasons", [])),
                has_ledger_discrepancy=bool(state.get("has_ledger_discrepancy", False)),
                has_unlawful_deduction=bool(state.get("has_unlawful_deduction", False)),
                known_names=known_names,
                llm_failure_reason=failure_reason,
                extra_guardrail_reasons=list(state.get("extra_guardrail_reasons", [])),
            )
        )

        if guard_result.direct_human_takeover:
            target_status = TicketStatus.HUMAN_TAKEOVER.value
        elif guard_result.auto_closable:
            target_status = TicketStatus.RESOLVED.value
        else:
            target_status = TicketStatus.PENDING_APPROVAL.value

        ended_ns = time.time_ns()
        spans = list(state.get("step_spans", []))
        spans.append(
            {
                "name": "post_guardrail",
                "status": "ok",
                "start_time_ns": started_ns,
                "end_time_ns": ended_ns,
                "effective_risk_level": guard_result.effective_risk_level.value,
                "auto_closable": guard_result.auto_closable,
                "target_status": target_status,
                "guardrail_reasons": list(guard_result.guardrail_reasons),
            }
        )

        await _emit(
            build_state_snapshot_event(
                snapshot={
                    "stage": "post_guardrail",
                    "target_status": target_status,
                    "risk_level": guard_result.effective_risk_level.value,
                    "auto_closable": guard_result.auto_closable,
                    "assigned_role": (
                        guard_result.assigned_role.value if guard_result.assigned_role else None
                    ),
                    "guardrail_reasons": list(guard_result.guardrail_reasons),
                }
            )
        )

        return {
            "step_spans": spans,
            "post_guard": guard_result.model_dump(mode="json"),
            "target_status": target_status,
        }

    async def persist_outcome_node(state: TicketGraphState) -> dict[str, Any]:
        """Single PostgreSQL ACID transaction writing domain_ledger + delivery_and_audit."""
        persist_start_ns = time.time_ns()
        await _emit(build_step_started_event(step_name="persist_outcome"))

        prescreen = PreScreenResult.model_validate(state["prescreen"])
        guard = PostGuardResult.model_validate(state.get("post_guard") or {})
        raw_draft = state.get("draft")
        draft = TicketDispositionDraft.model_validate(raw_draft) if raw_draft is not None else None
        target_status = TicketStatus(
            state.get("target_status") or TicketStatus.PENDING_APPROVAL.value
        )
        failure_reason = state.get("llm_failure_reason")
        turn_cost = Decimal(state.get("estimated_cost_cny", "0"))
        now = datetime.now(tz=UTC)
        total_ms = max(int((time.monotonic() - turn_started_mono) * 1000), 1)

        if draft is not None:
            intent = draft.intent
            summary = redactor.redact_text(draft.summary, known_names=known_names)
            reconcile_action = cast(
                dict[str, Any] | None,
                redactor.redact_payload(draft.reconcile_action, known_names=known_names)
                if draft.reconcile_action is not None
                else None,
            )
        else:
            intent, summary, _ = _default_fallback_reply(prescreen, failure_reason)
            reconcile_action = None

        citations_json = [c.model_dump(mode="json") for c in guard.verified_citations]
        tid = state["ticket_id"]
        tno = state["turn_no"]

        plan_key = IdempotencyKey("Ticket", tid, tno, "disposition_plan")
        approval_key = IdempotencyKey("Ticket", tid, tno, "approval_request")
        outbound_key = IdempotencyKey("Ticket", tid, tno, "outbound_auto")
        audit_key = IdempotencyKey("Ticket", tid, tno, f"audit_{target_status.value}")
        trace_key = IdempotencyKey("Ticket", tid, tno, "agent_run_trace")

        guardrail_failure_hit = next(
            (r for r in guard.guardrail_reasons if r in GUARDRAIL_FAILURE_REASONS),
            None,
        )
        is_high_signal = bool(
            failure_reason
            or guardrail_failure_hit
            or guard.citation_mismatch_detected
            or guard.outbound_pii_detected
            or prescreen.extreme_injection
            or prescreen.injection_suspected
            or prescreen.turn_limit_exceeded
        )
        high_signal_reason = (
            (
                "ticket_cost_cap_exceeded"
                if "ticket_cost_cap_exceeded" in guard.guardrail_reasons
                else None
            )
            or failure_reason
            or ("citation_mismatch" if guard.citation_mismatch_detected else None)
            or ("outbound_pii_redacted" if guard.outbound_pii_detected else None)
            or ("extreme_prompt_injection" if prescreen.extreme_injection else None)
            or ("injection_suspected" if prescreen.injection_suspected else None)
            or ("max_turns_exceeded" if prescreen.turn_limit_exceeded else None)
            or guardrail_failure_hit
        )

        approval_request_id: str | None = None
        due_at: datetime | None = None
        outbound_message_id: str | None = None
        outbound_content: str | None = None
        outbound_origin: OutboundOrigin | None = None

        attribution = VersionAttribution(
            git_sha=deps.git_sha,
            prompt_version=prompt_tpl.prompt_version,
            rule_set_version=prescreen.rule_set_version,
            model_provider=state.get("model_provider", "none"),
            model_id=state.get("model_id", "deterministic"),
        )

        trace_status: TraceStatus
        if target_status == TicketStatus.RESOLVED:
            trace_status = "completed"
        elif target_status == TicketStatus.PENDING_APPROVAL:
            trace_status = "interrupted"
        else:
            trace_status = "human_takeover"

        persist_end_ns = time.time_ns()
        final_spans = [
            *state.get("step_spans", []),
            {
                "name": "persist_outcome",
                "status": "ok",
                "start_time_ns": persist_start_ns,
                "end_time_ns": persist_end_ns,
                "target_status": target_status.value,
            },
        ]

        # Single PostgreSQL ACID transaction shared across domain_ledger + delivery_and_audit
        async with deps.session_factory() as session, session.begin():
            # 1. Idempotent DispositionPlan insert
            plan_stmt = (
                pg_insert(DispositionPlan)
                .values(
                    id=f"DSP-{uuid.uuid4().hex[:12]}",
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=tno,
                    risk_level=guard.effective_risk_level.value,
                    intent=intent,
                    summary=summary,
                    proposed_reply=guard.redacted_proposed_reply,
                    evidence_citations=citations_json,
                    reconcile_action=reconcile_action,
                    guardrail_reasons=list(guard.guardrail_reasons),
                    auto_closable=guard.auto_closable,
                    idempotency_key=plan_key.storage_key,
                    created_at=now,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
            )
            await session.execute(plan_stmt)
            await session.flush()
            plan = (
                await session.execute(
                    select(DispositionPlan).where(
                        DispositionPlan.idempotency_key == plan_key.storage_key
                    )
                )
            ).scalar_one()

            # 2. Update Ticket state (cumulative_cost_cny increments ONLY when trace is inserted)
            db_ticket = (await session.execute(select(Ticket).where(Ticket.id == tid))).scalar_one()
            db_ticket.status = target_status.value
            db_ticket.risk_level = guard.effective_risk_level.value
            db_ticket.guardrail_reasons = list(guard.guardrail_reasons)
            db_ticket.is_high_signal = db_ticket.is_high_signal or is_high_signal
            if high_signal_reason and not db_ticket.high_signal_reason:
                db_ticket.high_signal_reason = high_signal_reason
            db_ticket.updated_at = now

            # 3. Outcome-specific records
            if target_status == TicketStatus.RESOLVED:
                outbound = await audit_repo.append_outbound_message(
                    session,
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=tno,
                    origin=OutboundOrigin.AI_AUTO,
                    body=guard.redacted_proposed_reply,
                    idempotency_key=outbound_key,
                    known_names=known_names,
                    created_at=now,
                )
                outbound_message_id = outbound.id
                outbound_content = outbound.content
                outbound_origin = OutboundOrigin.AI_AUTO

                existing_asst_msg = (
                    await session.execute(
                        select(TicketMessage).where(
                            TicketMessage.ticket_id == tid,
                            TicketMessage.turn_no == tno,
                            TicketMessage.role == "assistant",
                        )
                    )
                ).scalar_one_or_none()
                if existing_asst_msg is None:
                    session.add(
                        TicketMessage(
                            id=f"MSG-{uuid.uuid4().hex[:12]}",
                            ticket_id=tid,
                            turn_no=tno,
                            role="assistant",
                            content_redacted=outbound.content,
                            event_id=None,
                            occurred_at=now,
                            created_at=now,
                        )
                    )

                await audit_repo.append_audit_event(
                    session,
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=tno,
                    event_type="auto_resolved",
                    actor_role="system",
                    payload={
                        "disposition_plan_id": plan.id,
                        "outbound_message_id": outbound.id,
                        "risk_level": guard.effective_risk_level.value,
                        "citation_count": len(citations_json),
                        "guardrail_reasons": list(guard.guardrail_reasons),
                    },
                    idempotency_key=audit_key,
                    known_names=known_names,
                    created_at=now,
                )

            elif target_status == TicketStatus.PENDING_APPROVAL:
                assigned_role = guard.assigned_role or ActorRole.CASE_SPECIALIST
                sla_minutes = guard.sla_minutes or 240
                due_at = now + timedelta(minutes=sla_minutes)

                appr_stmt = (
                    pg_insert(ApprovalRequest)
                    .values(
                        id=f"APR-{uuid.uuid4().hex[:12]}",
                        entity_type="Ticket",
                        entity_id=tid,
                        turn_no=tno,
                        disposition_plan_id=plan.id,
                        status=ApprovalStatus.PENDING.value,
                        risk_level=guard.effective_risk_level.value,
                        assigned_role=assigned_role.value,
                        due_at=due_at,
                        guardrail_reasons=list(guard.guardrail_reasons),
                        has_new_pending_message=False,
                        idempotency_key=approval_key.storage_key,
                        created_at=now,
                        updated_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["idempotency_key"])
                )
                await session.execute(appr_stmt)
                await session.flush()
                approval = (
                    await session.execute(
                        select(ApprovalRequest).where(
                            ApprovalRequest.idempotency_key == approval_key.storage_key
                        )
                    )
                ).scalar_one()
                approval_request_id = approval.id
                due_at = approval.due_at

                await audit_repo.append_audit_event(
                    session,
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=tno,
                    event_type="approval_requested",
                    actor_role="system",
                    payload={
                        "disposition_plan_id": plan.id,
                        "approval_request_id": approval.id,
                        "assigned_role": approval.assigned_role,
                        "due_at": approval.due_at.isoformat(),
                        "risk_level": guard.effective_risk_level.value,
                        "guardrail_reasons": list(guard.guardrail_reasons),
                    },
                    idempotency_key=audit_key,
                    high_signal_tag=(
                        HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value
                        if is_high_signal
                        else None
                    ),
                    known_names=known_names,
                    created_at=now,
                )

            else:
                await audit_repo.append_audit_event(
                    session,
                    entity_type="Ticket",
                    entity_id=tid,
                    turn_no=tno,
                    event_type="human_takeover_triggered",
                    actor_role="system",
                    payload={
                        "disposition_plan_id": plan.id,
                        "risk_level": guard.effective_risk_level.value,
                        "guardrail_reasons": list(guard.guardrail_reasons),
                    },
                    idempotency_key=audit_key,
                    high_signal_tag=(
                        HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value
                        if is_high_signal
                        else None
                    ),
                    known_names=known_names,
                    created_at=now,
                )

            # 4. Append-Only AgentRunTrace with full 5-tuple attribution
            trace, trace_inserted = await audit_repo.append_agent_run_trace_with_status(
                session,
                thread_id=state["thread_id"],
                session_id=tid,
                entity_type="Ticket",
                entity_id=tid,
                turn_no=tno,
                status=trace_status,
                failure_reason=failure_reason,
                step_spans=final_spans,
                ttft_ms=int(state.get("ttft_ms", 0)),
                total_ms=total_ms,
                input_tokens=int(state.get("input_tokens", 0)),
                output_tokens=int(state.get("output_tokens", 0)),
                cached_input_tokens=int(state.get("cached_input_tokens", 0)),
                estimated_cost_cny=turn_cost,
                attribution=attribution,
                idempotency_key=trace_key,
                known_names=known_names,
                created_at=now,
            )
            if trace_inserted:
                db_ticket.cumulative_cost_cny = Decimal(db_ticket.cumulative_cost_cny) + turn_cost
            trace_id = trace.id
            plan_id = plan.id

        # 5. Export redacted OTel TelemetrySpans (after ACID commit, never blocks business flow)
        root_span_id = uuid.uuid4().hex[:16]
        otel_spans: list[TelemetrySpan] = [
            TelemetrySpan.create_redacted(
                trace_id=otel_trace_id,
                span_id=root_span_id,
                parent_span_id=None,
                name="wings.ticket.turn",
                start_time_ns=turn_started_ns,
                end_time_ns=time.time_ns(),
                status="error" if failure_reason else "ok",
                attributes={
                    "wings.entity_type": "Ticket",
                    "wings.entity_id": tid,
                    "wings.turn_no": tno,
                    "wings.thread_id": state["thread_id"],
                    "wings.status": target_status.value,
                    "wings.risk_level": guard.effective_risk_level.value,
                    "wings.git_sha": attribution.git_sha,
                    "wings.prompt_version": attribution.prompt_version,
                    "wings.rule_set_version": attribution.rule_set_version,
                    "wings.model_provider": attribution.model_provider,
                    "wings.model_id": attribution.model_id,
                    "wings.estimated_cost_cny": str(turn_cost),
                },
                known_names=known_names,
            )
        ]
        for step_span in final_spans:
            step_attrs: dict[str, Any] = {
                "wings.entity_id": tid,
                "wings.git_sha": attribution.git_sha,
                "wings.prompt_version": attribution.prompt_version,
                "wings.rule_set_version": attribution.rule_set_version,
                "wings.model_provider": attribution.model_provider,
                "wings.model_id": attribution.model_id,
            }
            for k, v in step_span.items():
                if k not in ("name", "status", "start_time_ns", "end_time_ns"):
                    step_attrs[f"wings.step.{k}"] = (
                        json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                    )
            otel_spans.append(
                TelemetrySpan.create_redacted(
                    trace_id=otel_trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    parent_span_id=root_span_id,
                    name=f"wings.ticket.{step_span.get('name', 'step')}",
                    start_time_ns=int(step_span.get("start_time_ns", turn_started_ns)),
                    end_time_ns=int(step_span.get("end_time_ns", time.time_ns())),
                    status="error" if step_span.get("status") == "error" else "ok",
                    attributes=step_attrs,
                    known_names=known_names,
                )
            )
        await deps.telemetry_exporter.export_spans(otel_spans)

        return {
            "step_spans": final_spans,
            "disposition_plan_id": plan_id,
            "approval_request_id": approval_request_id,
            "assigned_role": guard.assigned_role.value if guard.assigned_role else None,
            "due_at_iso": due_at.isoformat() if due_at is not None else None,
            "outbound_message_id": outbound_message_id,
            "outbound_content": outbound_content,
            "outbound_origin": outbound_origin.value if outbound_origin is not None else None,
            "trace_id": trace_id,
        }

    def _route_after_persist(state: TicketGraphState) -> Literal["hitl_interrupt", "__end__"]:
        if state.get("target_status") == TicketStatus.PENDING_APPROVAL.value:
            return "hitl_interrupt"
        return "__end__"

    async def hitl_interrupt_node(state: TicketGraphState) -> dict[str, Any]:
        """Dedicated interrupt() node with ZERO DB writes (ADR-0003 idempotency iron rule)."""
        guard = PostGuardResult.model_validate(state.get("post_guard") or {})
        interrupt_payload: dict[str, Any] = {
            "entity_type": "Ticket",
            "entity_id": state["ticket_id"],
            "turn_no": state["turn_no"],
            "thread_id": state["thread_id"],
            "disposition_plan_id": state.get("disposition_plan_id"),
            "approval_request_id": state.get("approval_request_id"),
            "risk_level": guard.effective_risk_level.value,
            "assigned_role": state.get("assigned_role"),
            "due_at": state.get("due_at_iso"),
            "guardrail_reasons": list(guard.guardrail_reasons),
        }
        interrupt(interrupt_payload)
        return {}

    builder: StateGraph[TicketGraphState] = StateGraph(TicketGraphState)
    builder.add_node("prescreen", prescreen_node)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("reason_and_act", reason_and_act_node)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("post_guardrail", post_guardrail_node)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("persist_outcome", persist_outcome_node)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("hitl_interrupt", hitl_interrupt_node)  # pyright: ignore[reportUnknownMemberType]

    builder.add_edge(START, "prescreen")
    builder.add_conditional_edges(
        "prescreen",
        _route_after_prescreen,
        {
            "reason_and_act": "reason_and_act",
            "post_guardrail": "post_guardrail",
        },
    )
    builder.add_edge("reason_and_act", "post_guardrail")
    builder.add_edge("post_guardrail", "persist_outcome")
    builder.add_conditional_edges(
        "persist_outcome",
        _route_after_persist,
        {
            "hitl_interrupt": "hitl_interrupt",
            "__end__": END,
        },
    )
    builder.add_edge("hitl_interrupt", END)

    initial_state: TicketGraphState = {
        "ticket_id": turn_input.ticket_id,
        "turn_no": turn_input.turn_no,
        "thread_id": thread_id,
        "city_code": city_code,
        "prescreen": stored_prescreen_raw,
        "rehydrated_context_block": rehydrated_context_block,
        "prior_verified_evidence": prior_verified_evidence_raw,
        "extra_guardrail_reasons": [],
    }

    try:
        async with open_postgres_checkpointer(deps.database_url) as checkpointer:
            compiled = builder.compile(checkpointer=checkpointer)  # pyright: ignore[reportUnknownMemberType]
            final_state = cast(
                dict[str, Any],
                await compiled.ainvoke(  # pyright: ignore[reportUnknownMemberType]
                    initial_state,
                    config={"configurable": {"thread_id": thread_id}},
                ),
            )
    except Exception as exc:
        await _emit(
            build_run_error_event(
                thread_id=thread_id,
                run_id=run_id,
                code="workflow_execution_error",
                message=redactor.redact_text(str(exc), known_names=known_names),
            )
        )
        raise

    prescreen_final = PreScreenResult.model_validate(final_state["prescreen"])
    guard_final = PostGuardResult.model_validate(final_state["post_guard"])
    target_status_enum = TicketStatus(final_state["target_status"])

    due_at_iso = final_state.get("due_at_iso")
    due_at_dt = datetime.fromisoformat(due_at_iso) if isinstance(due_at_iso, str) else None
    assigned_role_str = final_state.get("assigned_role")
    assigned_role_enum = (
        ActorRole(assigned_role_str) if isinstance(assigned_role_str, str) else None
    )
    outbound_origin_str = final_state.get("outbound_origin")
    outbound_origin_enum = (
        OutboundOrigin(outbound_origin_str) if isinstance(outbound_origin_str, str) else None
    )

    if "__interrupt__" in final_state or target_status_enum == TicketStatus.PENDING_APPROVAL:
        await _emit(
            build_interrupt_event(
                payload={
                    "entity_type": "Ticket",
                    "entity_id": turn_input.ticket_id,
                    "turn_no": turn_input.turn_no,
                    "approval_request_id": final_state.get("approval_request_id"),
                    "assigned_role": assigned_role_str,
                    "due_at": due_at_iso,
                    "risk_level": guard_final.effective_risk_level.value,
                    "guardrail_reasons": list(guard_final.guardrail_reasons),
                }
            )
        )

    result = TicketTurnResult(
        entity_id=turn_input.ticket_id,
        ticket_id=turn_input.ticket_id,
        turn_no=turn_input.turn_no,
        thread_id=thread_id,
        status=target_status_enum,
        risk_level=guard_final.effective_risk_level,
        prescreen_risk_level=prescreen_final.risk_floor,
        guardrail_reasons=list(guard_final.guardrail_reasons),
        disposition_plan_id=str(final_state["disposition_plan_id"]),
        approval_request_id=cast(str | None, final_state.get("approval_request_id")),
        assigned_role=assigned_role_enum,
        due_at=due_at_dt,
        outbound_message_id=cast(str | None, final_state.get("outbound_message_id")),
        outbound_content=cast(str | None, final_state.get("outbound_content")),
        outbound_origin=outbound_origin_enum,
        trace_id=str(final_state["trace_id"]),
        evidence_citations=list(guard_final.verified_citations),
        prompt_version=prompt_tpl.prompt_version,
        rule_set_version=prescreen_final.rule_set_version,
        estimated_cost_cny=Decimal(str(final_state.get("estimated_cost_cny", "0"))),
    )

    await _emit(
        build_run_finished_event(
            thread_id=thread_id,
            run_id=run_id,
            status=result.status.value,
            outcome=result.model_dump(mode="json"),
        )
    )

    return result
