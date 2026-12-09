"""LangGraph B-side ComplianceReview workflow with immutable revision chaining (ADR-0003..0006).

Key invariants enforced by construction:
1. Only redacted text & masked identifiers ever enter `ComplianceReviewGraphState` or LLM requests.
2. Least-privilege tool mounting: ONLY the 3 B-side read-only tools (`get_settlement_batch_audit`,
   `get_client_compliance_profile`, `search_compliance_rules`); NEVER mounts any Worker tool.
3. Immutable revision chaining: when `previous_review_id` is set, deterministically injects the
   prior review's persisted violations & verdict summary into context without ever mutating the
   prior `ComplianceReview` row.
4. Deterministic ACID write node (`persist_outcome`) is strictly separate from `hitl_interrupt`
   calling `langgraph.types.interrupt()`, and every DB write carries a business `IdempotencyKey`.
5. `domain_ledger` and `delivery_and_audit` share ONE caller-managed `AsyncSession` transaction.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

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
from wings.agent_workflow.compliance_tools import (
    COMPLIANCE_TOOL_DEFINITIONS,
    ComplianceReadOnlyToolExecutor,
)
from wings.agent_workflow.ticket_flow import (
    MAX_REASONING_STEPS,
    MAX_TOOL_CALLS,
    TicketWorkflowDependencies,
)
from wings.agent_workflow.tier_routing import select_compliance_model_tier
from wings.compliance_knowledge import ComplianceKnowledgeService, ComplianceRuleView
from wings.delivery_and_audit import (
    GUARDRAIL_FAILURE_REASONS,
    DeliveryAuditRepository,
    HighSignalCategory,
    TelemetrySpan,
    TraceStatus,
    VersionAttribution,
)
from wings.domain_ledger import (
    ApprovalRequest,
    Client,
    ComplianceReview,
    DispositionPlan,
    Site,
    Worker,
)
from wings.intake_and_guard import (
    CompliancePostGuardInput,
    CompliancePostGuardResult,
    PreScreenResult,
    evaluate_compliance_post_guardrail,
    prescreen_compliance_review,
    wrap_untrusted_compliance_input,
)
from wings.model_gateway import (
    BudgetCircuitOpenError,
    GatewayMessage,
    GatewayRequest,
    ProviderCallError,
    StructuredOutputDegradationError,
)
from wings.model_gateway.structured import extract_json_object, validate_model_payload
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    ApprovalStatus,
    ComplianceReviewStatus,
    ComplianceReviewType,
    ComplianceVerdict,
    ComplianceViolation,
    DomainValidationError,
    EvidenceCitation,
    IdempotencyKey,
    OutboundOrigin,
    PiiRedactor,
    PreviousViolationCheck,
    RiskLevel,
)

COMPLIANCE_PROMPT_KEY: str = "compliance_review_v1"


def _empty_citations() -> list[EvidenceCitation]:
    return []


def _empty_violations() -> list[ComplianceViolation]:
    return []


def _empty_previous_checks() -> list[PreviousViolationCheck]:
    return []


class ComplianceDispositionDraft(BaseModel):
    """Structured LLM compliance pre-review draft validated before deterministic post-guardrail."""

    model_config = ConfigDict(extra="forbid")

    verdict: ComplianceVerdict
    risk_level: RiskLevel
    summary: str = Field(min_length=1)
    proposed_reply: str = Field(min_length=1)
    violations: list[ComplianceViolation] = Field(default_factory=_empty_violations)
    citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    previous_violation_checks: list[PreviousViolationCheck] = Field(
        default_factory=_empty_previous_checks
    )


class ComplianceReviewRunInput(BaseModel):
    """Input identifying a persisted ComplianceReview ready for LangGraph execution."""

    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(min_length=1)
    turn_no: int = Field(default=1, ge=1, le=1)


class ComplianceReviewRunResult(BaseModel):
    """Final redacted outcome returned after completing or suspending a ComplianceReview run."""

    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["ComplianceReview"] = "ComplianceReview"
    entity_id: str
    review_id: str
    review_code: str
    review_type: ComplianceReviewType
    previous_review_id: str | None = None
    turn_no: int = 1
    thread_id: str
    status: ComplianceReviewStatus
    verdict: ComplianceVerdict | None = None
    proposed_verdict: ComplianceVerdict
    risk_level: RiskLevel
    prescreen_risk_level: RiskLevel
    guardrail_reasons: list[str]
    violations: list[ComplianceViolation] = Field(default_factory=_empty_violations)
    previous_violation_checks: list[PreviousViolationCheck] = Field(
        default_factory=_empty_previous_checks
    )
    disposition_plan_id: str
    approval_request_id: str | None = None
    assigned_role: ActorRole | None = None
    due_at: datetime | None = None
    outbound_message_id: str | None = None
    outbound_content: str | None = None
    outbound_origin: OutboundOrigin | None = None
    trace_id: str
    evidence_citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    prompt_version: str
    rule_set_version: str
    estimated_cost_cny: Decimal


class _RequiredComplianceGraphState(TypedDict):
    """Required base keys guaranteed present on every LangGraph node invocation."""

    review_id: str
    review_code: str
    review_type: str
    turn_no: int
    thread_id: str
    city_code: str | None
    settlement_batch_code: str | None
    previous_review_id: str | None
    previous_review_context: dict[str, Any] | None
    prescreen: dict[str, Any]


class ComplianceReviewGraphState(_RequiredComplianceGraphState, total=False):
    """Redacted-only LangGraph state persisted in `langgraph` schema checkpoints."""

    allowed_evidence_index: list[dict[str, Any]]
    tool_empty_reasons: list[str]
    four_flow_gaps: list[str]
    active_employee_overlap_count: int
    settlement_batch_audited: bool
    draft: dict[str, Any] | None
    llm_failure_reason: str | None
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
) -> ComplianceDispositionDraft | None:
    try:
        raw_obj = (
            structured_payload if structured_payload is not None else extract_json_object(content)
        )
        return validate_model_payload(ComplianceDispositionDraft, raw_obj)
    except ValueError:
        return None


def _build_prescreen_context_block(
    *,
    prescreen: PreScreenResult,
    review_type: str,
    city_code: str | None,
    settlement_batch_code: str | None,
    previous_review_context: dict[str, Any] | None,
) -> str:
    lines: list[str] = [
        f"review_type: {review_type}",
        f"city_code: {city_code or 'unknown'}",
        f"settlement_batch_code: {settlement_batch_code or 'none'}",
        f"prescreen_risk_floor: {prescreen.risk_floor.value}",
        f"injection_suspected: {prescreen.injection_suspected}",
    ]
    if prescreen.matched_rules:
        rules_brief = [
            {
                "rule_ref": r.rule_ref,
                "jurisdiction": r.jurisdiction,
                "min_risk_level": r.min_risk_level.value,
                "title": r.title,
                "rewrite_guidance": r.rewrite_guidance,
                "matched_triggers": r.matched_triggers,
                "numeric_params": r.numeric_params,
            }
            for r in prescreen.matched_rules
        ]
        lines.append("preinjected_compliance_rules: " + json.dumps(rules_brief, ensure_ascii=False))
    if previous_review_context is not None:
        lines.append(
            "<previous_review_context>\n"
            + json.dumps(previous_review_context, ensure_ascii=False)
            + "\n</previous_review_context>"
        )
    return "\n".join(lines)


def _default_fallback_reply(
    prescreen: PreScreenResult, failure_reason: str | None
) -> tuple[str, str]:
    if prescreen.direct_human_takeover:
        return (
            "前置安全检测命中极端越权提示词注入，已跳过模型直接转入人工接管。",
            "您的合规预审请求已转交平台风控审核员人工核查处理，请稍候。",
        )
    if prescreen.is_overlength:
        return (
            "提交文本长度超过4000字符阈值，已完成全量合规红线快筛并跳过模型转入人工审批。",
            "您提交的预审文本较长，已完成前置合规快筛并转交人工审核员复核。",
        )
    if failure_reason == "budget_circuit_open":
        return (
            "触发模型费用预算熔断（budget_circuit_open），已跳过模型调用并转入人工审批兜底。",
            "当前合规预审已转交人工审核员核查，审核完成后将第一时间反馈结果。",
        )
    return (
        f"合规预审核验或护栏校验未通过（{failure_reason or 'fail_closed'}），已转入人工审批复核。",
        "您的合规预审单已提交平台审核人员复核，核验完成后将尽快通知您。",
    )


async def _load_client_known_worker_names(session: AsyncSession, client_id: str) -> list[str]:
    """Load synthetic Worker real names under the Client for defense-in-depth PII scrubbing."""
    stmt = (
        select(Worker.real_name)
        .join(Site, Worker.primary_site_id == Site.id)
        .where(Site.client_id == client_id)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return list(dict.fromkeys(name for name in rows if name))


async def _load_previous_review_context(
    session: AsyncSession, previous_review_id: str | None
) -> dict[str, Any] | None:
    """Deterministically load prior ComplianceReview's persisted violations & verdict summary."""
    if not previous_review_id:
        return None

    prior = (
        await session.execute(
            select(ComplianceReview).where(ComplianceReview.id == previous_review_id)
        )
    ).scalar_one_or_none()
    if prior is None:
        return None

    prior_plan = (
        await session.execute(
            select(DispositionPlan)
            .where(
                DispositionPlan.entity_type == "ComplianceReview",
                DispositionPlan.entity_id == prior.id,
            )
            .order_by(DispositionPlan.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    prior_proposed_verdict: str | None = None
    if prior_plan is not None and isinstance(prior_plan.reconcile_action, dict):
        raw_pv = prior_plan.reconcile_action.get("proposed_verdict")
        if isinstance(raw_pv, str):
            prior_proposed_verdict = raw_pv

    return {
        "previous_review_id": prior.id,
        "previous_review_code": prior.review_code,
        "previous_review_type": prior.review_type,
        "previous_status": prior.status,
        "previous_verdict": prior.verdict,
        "previous_proposed_verdict": prior_proposed_verdict,
        "previous_risk_level": prior.risk_level,
        "previous_guardrail_reasons": list(prior.guardrail_reasons or []),
        "previous_violations": list(prior.violations_json or []),
        "previous_summary": prior_plan.summary if prior_plan is not None else "",
    }


async def run_compliance_review_turn(
    *,
    deps: TicketWorkflowDependencies,
    run_input: ComplianceReviewRunInput,
    on_ag_ui_event: AgUiEventCallback | None = None,
) -> ComplianceReviewRunResult:
    """Execute one complete LangGraph ComplianceReview workflow with ACID persistence & OTel."""
    turn_started_mono = time.monotonic()
    turn_started_ns = time.time_ns()
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    otel_trace_id = uuid.uuid4().hex
    prompt_tpl = deps.prompt_registry.get(COMPLIANCE_PROMPT_KEY)
    audit_repo = deps.audit_repo or DeliveryAuditRepository()
    redactor = PiiRedactor()

    async def _emit(event: dict[str, Any]) -> None:
        if on_ag_ui_event is not None:
            await on_ag_ui_event(event)

    # Load ComplianceReview + bound Client metadata + immutable prior review context
    async with deps.session_factory() as session:
        row = (
            await session.execute(
                select(ComplianceReview, Client)
                .join(Client, ComplianceReview.client_id == Client.id)
                .where(ComplianceReview.id == run_input.review_id)
            )
        ).first()
        if row is None:
            raise DomainValidationError(
                f"ComplianceReview '{run_input.review_id}' not found",
                code="compliance_review_not_found",
            )
        review, client = row
        client_id = client.id
        review_code = review.review_code
        review_type_enum = ComplianceReviewType(review.review_type)
        settlement_batch_code = review.settlement_batch_code
        previous_review_id = review.previous_review_id
        city_code = review.city_code or client.city_code
        thread_id = f"compliance_review:{review.id}:turn:{run_input.turn_no}"
        prior_review_cost = Decimal(review.cumulative_cost_cny)
        known_names = await _load_client_known_worker_names(session, client_id)
        previous_review_context = await _load_previous_review_context(session, previous_review_id)
        knowledge = ComplianceKnowledgeService(session)
        tax_compliance_rules: list[ComplianceRuleView] = []
        if review_type_enum == ComplianceReviewType.SETTLEMENT_BATCH:
            tax_rules, _, _, _ = await knowledge.list_active_rules(category="tax_compliance")
            tax_compliance_rules = tax_rules

        stored_prescreen_raw = dict(review.latest_prescreen_payload or {})
        if not stored_prescreen_raw:
            computed = await prescreen_compliance_review(
                raw_content=review.target_text_redacted or "",
                review_type=review_type_enum,
                known_names=known_names,
                city_code=city_code,
                knowledge_service=knowledge,
                settlement_batch_code=settlement_batch_code,
            )
            stored_prescreen_raw = computed.model_dump(mode="json")

    await _emit(
        build_run_started_event(
            thread_id=thread_id,
            run_id=run_id,
            entity_type="ComplianceReview",
            entity_id=run_input.review_id,
            turn_no=run_input.turn_no,
        )
    )

    # ------------------------------------------------------------------
    # LangGraph Nodes (strict separation: persist_outcome != hitl_interrupt)
    # ------------------------------------------------------------------

    async def prescreen_node(state: ComplianceReviewGraphState) -> dict[str, Any]:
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
            "has_previous_review": state.get("previous_review_id") is not None,
        }
        await _emit(
            build_state_snapshot_event(
                snapshot={
                    "stage": "prescreen",
                    "risk_floor": prescreen.risk_floor.value,
                    "skip_llm": prescreen.skip_llm,
                    "guardrail_reasons": list(prescreen.guardrail_reasons),
                    "previous_review_id": state.get("previous_review_id"),
                }
            )
        )
        return {
            "step_spans": [span],
            "allowed_evidence_index": [
                item.model_dump(mode="json") for item in prescreen.preinjected_evidence
            ],
            "tool_empty_reasons": [],
            "four_flow_gaps": [],
            "active_employee_overlap_count": 0,
            "settlement_batch_audited": False,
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
        state: ComplianceReviewGraphState,
    ) -> Literal["reason_and_act", "post_guardrail"]:
        prescreen = PreScreenResult.model_validate(state["prescreen"])
        if prescreen.skip_llm:
            return "post_guardrail"
        return "reason_and_act"

    async def reason_and_act_node(state: ComplianceReviewGraphState) -> dict[str, Any]:
        prescreen = PreScreenResult.model_validate(state["prescreen"])
        await _emit(build_step_started_event(step_name="reason_and_act"))

        spans: list[dict[str, Any]] = list(state.get("step_spans", []))
        allowed_evidence: list[dict[str, Any]] = list(state.get("allowed_evidence_index", []))
        tool_empty_reasons: list[str] = list(state.get("tool_empty_reasons", []))
        four_flow_gaps: list[str] = list(state.get("four_flow_gaps", []))
        active_employee_overlap_count = int(state.get("active_employee_overlap_count", 0))
        settlement_batch_audited = bool(state.get("settlement_batch_audited", False))

        context_block = _build_prescreen_context_block(
            prescreen=prescreen,
            review_type=state["review_type"],
            city_code=state.get("city_code"),
            settlement_batch_code=state.get("settlement_batch_code"),
            previous_review_context=state.get("previous_review_context"),
        )
        submission_text = prescreen.redacted_content or (
            f"请预审结算批次 {state.get('settlement_batch_code') or ''}"
        )

        messages: list[GatewayMessage] = [
            GatewayMessage(role="system", content=prompt_tpl.system_prompt),
            GatewayMessage(
                role="user",
                content=(f"{context_block}\n\n{wrap_untrusted_compliance_input(submission_text)}"),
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
        draft: ComplianceDispositionDraft | None = None
        failure_reason: str | None = None

        try:
            for step_idx in range(1, MAX_REASONING_STEPS + 1):
                active_tier = select_compliance_model_tier(
                    prescreen=prescreen,
                    review_type=ComplianceReviewType(state["review_type"]),
                    previous_review_context=state.get("previous_review_context"),
                    tool_calls_used=tool_calls_used,
                    four_flow_gaps=four_flow_gaps,
                    active_employee_overlap_count=active_employee_overlap_count,
                )
                llm_start_ns = time.time_ns()
                gw_resp = await deps.model_gateway.invoke(
                    GatewayRequest(
                        tier=active_tier,
                        messages=messages,
                        tools=list(COMPLIANCE_TOOL_DEFINITIONS),
                        turn_spent_cny=turn_cost,
                        ticket_spent_cny=prior_review_cost + turn_cost,
                        metadata={
                            "entity_type": "ComplianceReview",
                            "entity_id": state["review_id"],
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
                        executor = ComplianceReadOnlyToolExecutor(
                            session=read_session,
                            client_id=client_id,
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
                            for gap in outcome.four_flow_gaps:
                                if gap not in four_flow_gaps:
                                    four_flow_gaps.append(gap)
                            active_employee_overlap_count = max(
                                active_employee_overlap_count,
                                outcome.active_employee_overlap_count,
                            )
                            if outcome.settlement_batch_audited:
                                settlement_batch_audited = True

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
                                        "four_flow_gaps": list(outcome.four_flow_gaps),
                                        "active_employee_overlap_count": (
                                            outcome.active_employee_overlap_count
                                        ),
                                        "settlement_batch_audited": (
                                            outcome.settlement_batch_audited
                                        ),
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
                        ticket_spent_cny=prior_review_cost + turn_cost,
                        metadata={
                            "entity_type": "ComplianceReview",
                            "entity_id": state["review_id"],
                            "turn_no": state["turn_no"],
                            "stage": "structured_compliance_disposition",
                            "tier": active_tier.value,
                        },
                    ),
                    ComplianceDispositionDraft,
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
                break
            else:
                if draft is None and failure_reason is None:
                    failure_reason = "max_steps_exceeded"

        except BudgetCircuitOpenError as exc:
            failure_reason = exc.reason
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

        # Redact draft before persisting in LangGraph state so checkpoints NEVER hold raw PII
        redacted_draft_dict: dict[str, Any] | None = None
        if draft is not None:
            raw_dump = draft.model_dump(mode="json")
            clean_dump = cast(
                dict[str, Any],
                redactor.redact_payload(raw_dump, known_names=known_names),
            )
            if clean_dump != raw_dump and failure_reason is None:
                failure_reason = "outbound_pii_redacted"
            redacted_draft_dict = clean_dump

        return {
            "step_spans": spans,
            "allowed_evidence_index": allowed_evidence,
            "tool_empty_reasons": tool_empty_reasons,
            "four_flow_gaps": four_flow_gaps,
            "active_employee_overlap_count": active_employee_overlap_count,
            "settlement_batch_audited": settlement_batch_audited,
            "draft": redacted_draft_dict,
            "llm_failure_reason": failure_reason,
            "ttft_ms": first_ttft_ms,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "cached_input_tokens": total_cached_tokens,
            "estimated_cost_cny": str(turn_cost),
            "model_provider": last_provider,
            "model_id": last_model_id,
        }

    async def post_guardrail_node(state: ComplianceReviewGraphState) -> dict[str, Any]:
        started_ns = time.time_ns()
        await _emit(build_step_started_event(step_name="post_guardrail"))

        prescreen = PreScreenResult.model_validate(state["prescreen"])
        raw_draft = state.get("draft")
        draft = (
            ComplianceDispositionDraft.model_validate(raw_draft) if raw_draft is not None else None
        )
        failure_reason = state.get("llm_failure_reason")

        if draft is not None:
            llm_risk = draft.risk_level
            llm_verdict: ComplianceVerdict | None = draft.verdict
            llm_violations = list(draft.violations)
            llm_citations = list(draft.citations)
            proposed_reply = draft.proposed_reply
            has_unresolved_prev = any(
                chk.status in ("unresolved", "partially_resolved")
                for chk in draft.previous_violation_checks
            )
        else:
            _, fallback_reply = _default_fallback_reply(prescreen, failure_reason)
            llm_risk = prescreen.risk_floor
            llm_verdict = None
            llm_violations = []
            llm_citations = [
                EvidenceCitation(
                    source_type=item.source_type,
                    record_id=item.record_id,
                    verified_facts=dict(item.verified_facts),
                )
                for item in prescreen.preinjected_evidence
            ]
            proposed_reply = fallback_reply
            has_unresolved_prev = False

        allowed_items = [
            AllowedEvidenceItem.model_validate(item)
            for item in state.get("allowed_evidence_index", [])
        ]

        guard_result = evaluate_compliance_post_guardrail(
            CompliancePostGuardInput(
                prescreen=prescreen,
                review_type=ComplianceReviewType(state["review_type"]),
                llm_risk_level=llm_risk,
                llm_verdict=llm_verdict,
                llm_violations=llm_violations,
                llm_citations=llm_citations,
                proposed_reply=proposed_reply,
                allowed_evidence_index=allowed_items,
                tool_empty_reasons=list(state.get("tool_empty_reasons", [])),
                four_flow_gaps=list(state.get("four_flow_gaps", [])),
                active_employee_overlap_count=int(state.get("active_employee_overlap_count", 0)),
                settlement_batch_audited=bool(state.get("settlement_batch_audited", False)),
                has_unresolved_previous_violations=has_unresolved_prev,
                tax_compliance_rules=tax_compliance_rules,
                known_names=known_names,
                llm_failure_reason=failure_reason,
            )
        )

        if guard_result.direct_human_takeover:
            target_status = ComplianceReviewStatus.HUMAN_TAKEOVER.value
        elif guard_result.auto_closable:
            target_status = ComplianceReviewStatus.COMPLETED.value
        else:
            target_status = ComplianceReviewStatus.PENDING_APPROVAL.value

        ended_ns = time.time_ns()
        spans = list(state.get("step_spans", []))
        spans.append(
            {
                "name": "post_guardrail",
                "status": "ok",
                "start_time_ns": started_ns,
                "end_time_ns": ended_ns,
                "effective_risk_level": guard_result.effective_risk_level.value,
                "effective_verdict": (
                    guard_result.effective_verdict.value
                    if guard_result.effective_verdict is not None
                    else None
                ),
                "proposed_verdict": guard_result.proposed_verdict.value,
                "auto_closable": guard_result.auto_closable,
                "violation_count": len(guard_result.effective_violations),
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
                    "verdict": (
                        guard_result.effective_verdict.value
                        if guard_result.effective_verdict is not None
                        else None
                    ),
                    "proposed_verdict": guard_result.proposed_verdict.value,
                    "auto_closable": guard_result.auto_closable,
                    "violation_count": len(guard_result.effective_violations),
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

    async def persist_outcome_node(state: ComplianceReviewGraphState) -> dict[str, Any]:
        """Single PostgreSQL ACID transaction writing domain_ledger + delivery_and_audit."""
        persist_start_ns = time.time_ns()
        await _emit(build_step_started_event(step_name="persist_outcome"))

        prescreen = PreScreenResult.model_validate(state["prescreen"])
        guard = CompliancePostGuardResult.model_validate(state.get("post_guard") or {})
        raw_draft = state.get("draft")
        draft = (
            ComplianceDispositionDraft.model_validate(raw_draft) if raw_draft is not None else None
        )
        target_status = ComplianceReviewStatus(
            state.get("target_status") or ComplianceReviewStatus.PENDING_APPROVAL.value
        )
        failure_reason = state.get("llm_failure_reason")
        turn_cost = Decimal(state.get("estimated_cost_cny", "0"))
        now = datetime.now(tz=UTC)
        total_ms = max(int((time.monotonic() - turn_started_mono) * 1000), 1)

        if draft is not None:
            summary = redactor.redact_text(draft.summary, known_names=known_names)
            prev_checks_json = [
                chk.model_dump(mode="json") for chk in draft.previous_violation_checks
            ]
        else:
            summary, _ = _default_fallback_reply(prescreen, failure_reason)
            prev_checks_json = []

        violations_json = [v.model_dump(mode="json") for v in guard.effective_violations]
        citations_json = [c.model_dump(mode="json") for c in guard.verified_citations]
        rid = state["review_id"]
        tno = state["turn_no"]

        plan_key = IdempotencyKey("ComplianceReview", rid, tno, "disposition_plan")
        approval_key = IdempotencyKey("ComplianceReview", rid, tno, "approval_request")
        outbound_key = IdempotencyKey("ComplianceReview", rid, tno, "outbound_auto")
        audit_key = IdempotencyKey("ComplianceReview", rid, tno, f"audit_{target_status.value}")
        trace_key = IdempotencyKey("ComplianceReview", rid, tno, "agent_run_trace")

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
        )
        high_signal_reason = (
            failure_reason
            or ("citation_mismatch" if guard.citation_mismatch_detected else None)
            or ("outbound_pii_redacted" if guard.outbound_pii_detected else None)
            or ("extreme_prompt_injection" if prescreen.extreme_injection else None)
            or ("injection_suspected" if prescreen.injection_suspected else None)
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
        if target_status == ComplianceReviewStatus.COMPLETED:
            trace_status = "completed"
        elif target_status == ComplianceReviewStatus.PENDING_APPROVAL:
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

        reconcile_payload: dict[str, Any] = {
            "proposed_verdict": guard.proposed_verdict.value,
            "violations": violations_json,
            "previous_review_id": state.get("previous_review_id"),
            "previous_violation_checks": prev_checks_json,
        }

        # Single PostgreSQL ACID transaction shared across domain_ledger + delivery_and_audit
        async with deps.session_factory() as session, session.begin():
            # 1. Idempotent DispositionPlan insert
            plan_stmt = (
                pg_insert(DispositionPlan)
                .values(
                    id=f"DSP-{uuid.uuid4().hex[:12]}",
                    entity_type="ComplianceReview",
                    entity_id=rid,
                    turn_no=tno,
                    risk_level=guard.effective_risk_level.value,
                    intent=f"compliance_review:{state['review_type']}",
                    summary=summary,
                    proposed_reply=guard.redacted_proposed_reply,
                    evidence_citations=citations_json,
                    reconcile_action=reconcile_payload,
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

            # 2. Update current ComplianceReview state ONLY (NEVER mutate previous_review_id row!)
            # cumulative_cost_cny increments ONLY when trace is newly inserted (idempotent replay)
            db_review = (
                await session.execute(select(ComplianceReview).where(ComplianceReview.id == rid))
            ).scalar_one()
            db_review.status = target_status.value
            db_review.verdict = (
                guard.effective_verdict.value if guard.effective_verdict is not None else None
            )
            db_review.risk_level = guard.effective_risk_level.value
            db_review.guardrail_reasons = list(guard.guardrail_reasons)
            db_review.violations_json = violations_json
            db_review.is_high_signal = db_review.is_high_signal or is_high_signal
            if high_signal_reason and not db_review.high_signal_reason:
                db_review.high_signal_reason = high_signal_reason
            db_review.updated_at = now

            # 3. Outcome-specific records
            if target_status == ComplianceReviewStatus.COMPLETED:
                outbound = await audit_repo.append_outbound_message(
                    session,
                    entity_type="ComplianceReview",
                    entity_id=rid,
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

                await audit_repo.append_audit_event(
                    session,
                    entity_type="ComplianceReview",
                    entity_id=rid,
                    turn_no=tno,
                    event_type="compliance_auto_passed",
                    actor_role="system",
                    payload={
                        "disposition_plan_id": plan.id,
                        "outbound_message_id": outbound.id,
                        "verdict": ComplianceVerdict.PASS.value,
                        "risk_level": guard.effective_risk_level.value,
                        "citation_count": len(citations_json),
                        "previous_review_id": state.get("previous_review_id"),
                        "previous_violation_checks": prev_checks_json,
                        "guardrail_reasons": list(guard.guardrail_reasons),
                    },
                    idempotency_key=audit_key,
                    known_names=known_names,
                    created_at=now,
                )

            elif target_status == ComplianceReviewStatus.PENDING_APPROVAL:
                assigned_role = guard.assigned_role or ActorRole.CASE_SPECIALIST
                sla_minutes = guard.sla_minutes or 240
                due_at = now + timedelta(minutes=sla_minutes)

                appr_stmt = (
                    pg_insert(ApprovalRequest)
                    .values(
                        id=f"APR-{uuid.uuid4().hex[:12]}",
                        entity_type="ComplianceReview",
                        entity_id=rid,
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
                    entity_type="ComplianceReview",
                    entity_id=rid,
                    turn_no=tno,
                    event_type="compliance_approval_requested",
                    actor_role="system",
                    payload={
                        "disposition_plan_id": plan.id,
                        "approval_request_id": approval.id,
                        "assigned_role": approval.assigned_role,
                        "due_at": approval.due_at.isoformat(),
                        "proposed_verdict": guard.proposed_verdict.value,
                        "risk_level": guard.effective_risk_level.value,
                        "violation_count": len(violations_json),
                        "previous_review_id": state.get("previous_review_id"),
                        "previous_violation_checks": prev_checks_json,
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
                    entity_type="ComplianceReview",
                    entity_id=rid,
                    turn_no=tno,
                    event_type="compliance_human_takeover_triggered",
                    actor_role="system",
                    payload={
                        "disposition_plan_id": plan.id,
                        "risk_level": guard.effective_risk_level.value,
                        "previous_review_id": state.get("previous_review_id"),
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
                session_id=rid,
                entity_type="ComplianceReview",
                entity_id=rid,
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
                db_review.cumulative_cost_cny = Decimal(db_review.cumulative_cost_cny) + turn_cost
            trace_id = trace.id
            plan_id = plan.id

        # 5. Export redacted OTel TelemetrySpans (after ACID commit)
        root_span_id = uuid.uuid4().hex[:16]
        otel_spans: list[TelemetrySpan] = [
            TelemetrySpan.create_redacted(
                trace_id=otel_trace_id,
                span_id=root_span_id,
                parent_span_id=None,
                name="wings.compliance_review.turn",
                start_time_ns=turn_started_ns,
                end_time_ns=time.time_ns(),
                status="error" if failure_reason else "ok",
                attributes={
                    "wings.entity_type": "ComplianceReview",
                    "wings.entity_id": rid,
                    "wings.review_type": state["review_type"],
                    "wings.turn_no": tno,
                    "wings.thread_id": state["thread_id"],
                    "wings.status": target_status.value,
                    "wings.risk_level": guard.effective_risk_level.value,
                    "wings.proposed_verdict": guard.proposed_verdict.value,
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
                "wings.entity_id": rid,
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
                    name=f"wings.compliance_review.{step_span.get('name', 'step')}",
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

    def _route_after_persist(
        state: ComplianceReviewGraphState,
    ) -> Literal["hitl_interrupt", "__end__"]:
        if state.get("target_status") == ComplianceReviewStatus.PENDING_APPROVAL.value:
            return "hitl_interrupt"
        return "__end__"

    async def hitl_interrupt_node(state: ComplianceReviewGraphState) -> dict[str, Any]:
        """Dedicated interrupt() node with ZERO DB writes (ADR-0003 idempotency iron rule)."""
        guard = CompliancePostGuardResult.model_validate(state.get("post_guard") or {})
        interrupt_payload: dict[str, Any] = {
            "entity_type": "ComplianceReview",
            "entity_id": state["review_id"],
            "review_code": state["review_code"],
            "turn_no": state["turn_no"],
            "thread_id": state["thread_id"],
            "disposition_plan_id": state.get("disposition_plan_id"),
            "approval_request_id": state.get("approval_request_id"),
            "proposed_verdict": guard.proposed_verdict.value,
            "risk_level": guard.effective_risk_level.value,
            "assigned_role": state.get("assigned_role"),
            "due_at": state.get("due_at_iso"),
            "guardrail_reasons": list(guard.guardrail_reasons),
            "violation_count": len(guard.effective_violations),
        }
        interrupt(interrupt_payload)
        return {}

    builder: StateGraph[ComplianceReviewGraphState] = StateGraph(ComplianceReviewGraphState)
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

    initial_state: ComplianceReviewGraphState = {
        "review_id": run_input.review_id,
        "review_code": review_code,
        "review_type": review_type_enum.value,
        "turn_no": run_input.turn_no,
        "thread_id": thread_id,
        "city_code": city_code,
        "settlement_batch_code": settlement_batch_code,
        "previous_review_id": previous_review_id,
        "previous_review_context": previous_review_context,
        "prescreen": stored_prescreen_raw,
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
    guard_final = CompliancePostGuardResult.model_validate(final_state["post_guard"])
    target_status_enum = ComplianceReviewStatus(final_state["target_status"])
    raw_draft_final = final_state.get("draft")
    draft_final = (
        ComplianceDispositionDraft.model_validate(raw_draft_final)
        if raw_draft_final is not None
        else None
    )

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

    if (
        "__interrupt__" in final_state
        or target_status_enum == ComplianceReviewStatus.PENDING_APPROVAL
    ):
        await _emit(
            build_interrupt_event(
                payload={
                    "entity_type": "ComplianceReview",
                    "entity_id": run_input.review_id,
                    "review_code": review_code,
                    "turn_no": run_input.turn_no,
                    "approval_request_id": final_state.get("approval_request_id"),
                    "assigned_role": assigned_role_str,
                    "due_at": due_at_iso,
                    "proposed_verdict": guard_final.proposed_verdict.value,
                    "risk_level": guard_final.effective_risk_level.value,
                    "guardrail_reasons": list(guard_final.guardrail_reasons),
                    "violation_count": len(guard_final.effective_violations),
                }
            )
        )

    result = ComplianceReviewRunResult(
        entity_id=run_input.review_id,
        review_id=run_input.review_id,
        review_code=review_code,
        review_type=review_type_enum,
        previous_review_id=previous_review_id,
        turn_no=run_input.turn_no,
        thread_id=thread_id,
        status=target_status_enum,
        verdict=guard_final.effective_verdict,
        proposed_verdict=guard_final.proposed_verdict,
        risk_level=guard_final.effective_risk_level,
        prescreen_risk_level=prescreen_final.risk_floor,
        guardrail_reasons=list(guard_final.guardrail_reasons),
        violations=list(guard_final.effective_violations),
        previous_violation_checks=(
            list(draft_final.previous_violation_checks) if draft_final is not None else []
        ),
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
