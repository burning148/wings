"""面向所有 Wings Agent 流程的统一 LangGraph StateGraph 执行引擎（ADR-0009）。"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Literal, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.model_gateway import (
    BudgetCircuitOpenError,
    GatewayMessage,
    GatewayRequest,
    ModelGateway,
    ModelTier,
    ProviderCallError,
    StructuredOutputDegradationError,
)
from wings.model_gateway.structured import extract_json_object, validate_model_payload
from wings.platform.agent_runtime.policy_gate import ToolPolicyGate
from wings.platform.agent_runtime.stream import (
    NoOpStreamSink,
    SafeReplyDeltaEmitter,
    StreamSink,
)
from wings.platform.agent_runtime.tool_registry import ToolRegistry
from wings.platform.agent_runtime.trace import RunMetricsAccumulator
from wings.platform.agent_runtime.types import (
    ActionProposalPayload,
    CallerTrustScope,
    PolicyDecision,
    ToolExecutionContext,
    ToolInvocationResult,
)
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    AuthorizationError,
    DataScope,
    DomainValidationError,
    PermissionCode,
    PiiRedactor,
)

TierSelector = Callable[[int, int, RunMetricsAccumulator], ModelTier]
ToolResultObserver = Callable[[str, ToolInvocationResult], None]
SessionProvider = AsyncSession | async_sessionmaker[AsyncSession]
LoopStatus = Literal["completed", "awaiting_approval", "rejected", "failed"]


def _empty_metadata() -> dict[str, Any]:
    return {}


def _default_tier_selector(
    step_idx: int,
    tool_calls_used: int,
    metrics: RunMetricsAccumulator,
) -> ModelTier:
    del step_idx, tool_calls_used, metrics
    return ModelTier.STANDARD


@asynccontextmanager
async def _open_session(provider: SessionProvider) -> AsyncGenerator[AsyncSession, None]:
    if isinstance(provider, async_sessionmaker):
        async with provider() as session:
            yield session
    else:
        yield provider


def _metrics_to_dict(metrics: RunMetricsAccumulator) -> dict[str, Any]:
    return {
        "ttft_ms": metrics.ttft_ms,
        "input_tokens": metrics.input_tokens,
        "output_tokens": metrics.output_tokens,
        "cached_input_tokens": metrics.cached_input_tokens,
        "estimated_cost_cny": str(metrics.estimated_cost_cny),
        "last_provider": metrics.last_provider,
        "last_model_id": metrics.last_model_id,
        "tool_calls_used": metrics.tool_calls_used,
        "step_spans": list(metrics.step_spans),
        "started_at_ns": metrics.started_at_ns,
    }


def _metrics_from_dict(raw: Mapping[str, Any]) -> RunMetricsAccumulator:
    return RunMetricsAccumulator(
        ttft_ms=int(raw.get("ttft_ms", 0)),
        input_tokens=int(raw.get("input_tokens", 0)),
        output_tokens=int(raw.get("output_tokens", 0)),
        cached_input_tokens=int(raw.get("cached_input_tokens", 0)),
        estimated_cost_cny=Decimal(str(raw.get("estimated_cost_cny", "0"))),
        last_provider=str(raw.get("last_provider", "none")),
        last_model_id=str(raw.get("last_model_id", "deterministic")),
        tool_calls_used=int(raw.get("tool_calls_used", 0)),
        step_spans=list(cast(list[dict[str, Any]], raw.get("step_spans", []))),
        started_at_ns=int(raw.get("started_at_ns", time.time_ns())),
    )


@dataclass(frozen=True)
class AgentLoopConfig:
    """单次运行的执行上限、工具过滤条件与结构化输出配置。"""

    max_steps: int = 5
    max_tool_calls: int = 4
    tool_tags: frozenset[str] | None = None
    include_write_tools: bool = True
    draft_after_ledger_proposal: bool = False
    max_ledger_proposals: int = 1
    response_schema: type[BaseModel] | None = None
    stream_reply_field: str | None = None
    skip_structured_on_sentinel: bool = False
    metadata_base: dict[str, Any] = field(default_factory=_empty_metadata)


def _proposal_authorized(
    *,
    proposal: ActionProposalPayload,
    actor_role: ActorRole | None,
    actor_permissions: frozenset[str] | None,
    actor_data_scope: DataScope | None,
    target_client_id: str | None,
    target_site_id: str | None,
) -> bool:
    """按权限码（优先）AND 数据域校验审批恢复是否被授权。"""
    required_perm = (
        proposal.required_permission or PermissionCode.APPROVAL_TICKET_STANDARD.value
    )
    if actor_permissions is not None:
        if required_perm not in actor_permissions:
            return False
    elif actor_role is not None:
        if actor_role != proposal.required_role or actor_role != ActorRole.OPERATOR:
            return False
    else:
        return False

    if actor_data_scope is not None:
        if actor_data_scope.is_empty:
            return False
        if (
            target_client_id is not None or target_site_id is not None
        ) and not actor_data_scope.covers(target_client_id, target_site_id):
            return False
    return True


@dataclass(frozen=True, slots=True)
class ApprovalResumeDecision:
    """用于恢复挂起图执行的人工批准/改参/驳回决策载荷。"""

    approved: bool
    actor_role: ActorRole | None = None
    actor_permissions: frozenset[str] | None = None
    actor_data_scope: DataScope | None = None
    edited_fields: Mapping[str, Any] | None = None
    decision_note: str | None = None


def _empty_proposals() -> list[ActionProposalPayload]:
    return []


@dataclass
class AgentLoopOutcome:
    """AgentLoopRunner 产出的终态或中断态执行结果。"""

    status: LoopStatus
    final_text: str
    parsed_output: BaseModel | None
    pending_proposal: ActionProposalPayload | None
    approved_tool_result: ToolInvocationResult | None
    approved_final_arguments: dict[str, Any] | None
    evidence_items: list[AllowedEvidenceItem]
    tool_empty_reasons: list[str]
    failure_reason: str | None
    emitted_live_delta: bool
    metrics: RunMetricsAccumulator
    messages: list[GatewayMessage]
    pending_proposals: list[ActionProposalPayload] = field(default_factory=_empty_proposals)


class _LoopGraphState(TypedDict):
    messages: list[dict[str, Any]]
    step_idx: int
    tool_calls_used: int
    evidence_items: list[dict[str, Any]]
    tool_empty_reasons: list[str]
    status: str
    final_text: str
    parsed_output: dict[str, Any] | None
    pending_proposal: dict[str, Any] | None
    pending_proposals: list[dict[str, Any]]
    pending_tool_call_id: str | None
    approval_decision: dict[str, Any] | None
    approved_tool_result: dict[str, Any] | None
    approved_final_arguments: dict[str, Any] | None
    failure_reason: str | None
    emitted_live_delta: bool
    metrics: dict[str, Any]


@dataclass(frozen=True)
class _LoopRuntime:
    model_gateway: ModelGateway
    registry: ToolRegistry
    policy_gate: ToolPolicyGate
    session_provider: SessionProvider
    tool_ctx: ToolExecutionContext
    config: AgentLoopConfig
    tier_selector: TierSelector
    stream_sink: StreamSink
    redactor: PiiRedactor
    has_checkpointer: bool
    on_tool_result: ToolResultObserver | None = None


def _try_parse_structured_direct(
    response_schema: type[BaseModel],
    content: str,
    structured_payload: dict[str, Any] | None,
) -> BaseModel | None:
    try:
        if structured_payload is not None:
            return validate_model_payload(response_schema, structured_payload)
        raw_obj = extract_json_object(content)
        return validate_model_payload(response_schema, raw_obj)
    except ValueError:
        return None


def _build_compiled_graph(runtime: _LoopRuntime, checkpointer: Any | None) -> Any:
    known_names = runtime.tool_ctx.known_names

    async def llm_reason(state: _LoopGraphState) -> dict[str, Any]:
        step_idx = int(state["step_idx"]) + 1
        tool_calls_used = int(state["tool_calls_used"])
        metrics = _metrics_from_dict(state["metrics"])
        messages = [GatewayMessage.model_validate(m) for m in state["messages"]]
        active_tier = runtime.tier_selector(step_idx, tool_calls_used, metrics)
        tools = list(
            runtime.registry.export_tool_definitions(
                scope=runtime.tool_ctx.trust_scope,
                tags=runtime.config.tool_tags,
                include_write=runtime.config.include_write_tools,
            )
        )

        emitted_live_delta = bool(state["emitted_live_delta"])
        step_emitter: SafeReplyDeltaEmitter | None = None
        if runtime.config.stream_reply_field and not emitted_live_delta:
            step_emitter = SafeReplyDeltaEmitter(
                redactor=runtime.redactor,
                known_names=known_names,
                on_delta=runtime.stream_sink.emit_delta,
                field_name=runtime.config.stream_reply_field,
            )

        metadata = dict(runtime.config.metadata_base)
        metadata["step"] = step_idx
        metadata["tier"] = active_tier.value
        reasoning_emitted = False

        async def _on_reasoning_delta(_chunk: str) -> None:
            nonlocal reasoning_emitted
            if reasoning_emitted:
                return
            reasoning_emitted = True
            await runtime.stream_sink.emit_step(
                step_id="reasoning",
                label="正在综合事实与合规边界进行推理…",
                status="running",
                kind="thinking",
            )

        try:
            start_ns = time.time_ns()
            gw_resp = await runtime.model_gateway.invoke(
                GatewayRequest(
                    tier=active_tier,
                    messages=messages,
                    tools=tools,
                    on_text_delta=(
                        step_emitter.handle_raw_chunk if step_emitter is not None else None
                    ),
                    on_reasoning_delta=_on_reasoning_delta,
                    metadata=metadata,
                )
            )
            end_ns = time.time_ns()
            if step_emitter is not None:
                await step_emitter.flush()
                if step_emitter.emitted_any:
                    emitted_live_delta = True
            if reasoning_emitted:
                await runtime.stream_sink.emit_step(
                    step_id="reasoning",
                    label="已完成事实与合规推理",
                    status="done",
                    kind="thinking",
                )
        except BudgetCircuitOpenError as exc:
            metrics.record_error_span(
                "budget_circuit_breaker",
                exc.reason,
                extra={"scope": exc.scope},
            )
            return {
                "step_idx": step_idx,
                "status": "failed",
                "failure_reason": exc.reason,
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }
        except ProviderCallError as exc:
            metrics.record_error_span("provider_call_error", exc.code)
            return {
                "step_idx": step_idx,
                "status": "failed",
                "failure_reason": exc.code,
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }

        metrics.record_llm_response(f"llm_step_{step_idx}", gw_resp, start_ns, end_ns)

        clean_content = runtime.redactor.redact_text(gw_resp.content, known_names=known_names)
        clean_reasoning = (
            runtime.redactor.redact_text(gw_resp.reasoning_content, known_names=known_names)
            if gw_resp.reasoning_content is not None
            else None
        )

        if gw_resp.tool_calls:
            if tool_calls_used + len(gw_resp.tool_calls) > runtime.config.max_tool_calls:
                metrics.record_error_span("max_tool_calls_exceeded", "max_tool_calls_exceeded")
                return {
                    "step_idx": step_idx,
                    "status": "failed",
                    "failure_reason": "max_tool_calls_exceeded",
                    "emitted_live_delta": emitted_live_delta,
                    "metrics": _metrics_to_dict(metrics),
                }
            messages.append(
                GatewayMessage(
                    role="assistant",
                    content=clean_content,
                    tool_calls=list(gw_resp.tool_calls),
                    reasoning_content=clean_reasoning,
                    provider_metadata=dict(gw_resp.provider_metadata),
                )
            )
            return {
                "messages": [m.model_dump(mode="json") for m in messages],
                "step_idx": step_idx,
                "status": "tools_pending",
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }

        if runtime.config.response_schema is not None:
            parsed_direct = _try_parse_structured_direct(
                runtime.config.response_schema,
                gw_resp.content,
                gw_resp.structured_payload,
            )
            if parsed_direct is not None:
                messages.append(GatewayMessage(role="assistant", content=clean_content))
                return {
                    "messages": [m.model_dump(mode="json") for m in messages],
                    "step_idx": step_idx,
                    "parsed_output": parsed_direct.model_dump(mode="json"),
                    "final_text": clean_content,
                    "status": "completed",
                    "emitted_live_delta": emitted_live_delta,
                    "metrics": _metrics_to_dict(metrics),
                }

            if (
                runtime.config.skip_structured_on_sentinel
                and gw_resp.content.strip() == "deterministic-fake-response"
            ):
                messages.append(GatewayMessage(role="assistant", content=clean_content))
                return {
                    "messages": [m.model_dump(mode="json") for m in messages],
                    "step_idx": step_idx,
                    "parsed_output": None,
                    "final_text": clean_content,
                    "status": "completed",
                    "emitted_live_delta": emitted_live_delta,
                    "metrics": _metrics_to_dict(metrics),
                }

            messages.append(GatewayMessage(role="assistant", content=clean_content))
            return {
                "messages": [m.model_dump(mode="json") for m in messages],
                "step_idx": step_idx,
                "status": "needs_structured_extract",
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }

        messages.append(GatewayMessage(role="assistant", content=clean_content))
        return {
            "messages": [m.model_dump(mode="json") for m in messages],
            "step_idx": step_idx,
            "final_text": clean_content,
            "status": "completed",
            "emitted_live_delta": emitted_live_delta,
            "metrics": _metrics_to_dict(metrics),
        }

    def _route_after_llm(state: _LoopGraphState) -> str:
        status = state["status"]
        if status == "tools_pending":
            return "execute_or_gate_tools"
        if status == "needs_structured_extract":
            return "structured_extract"
        return END

    async def execute_or_gate_tools(state: _LoopGraphState) -> dict[str, Any]:
        messages = [GatewayMessage.model_validate(m) for m in state["messages"]]
        last_msg = messages[-1]
        metrics = _metrics_from_dict(state["metrics"])
        evidence_items = list(state["evidence_items"])
        empty_reasons = list(state["tool_empty_reasons"])
        tool_calls_used = int(state["tool_calls_used"])
        pending_proposals = list(state.get("pending_proposals") or [])

        allowed_names = frozenset(
            spec.name
            for spec in runtime.registry.list_specs(
                scope=None,
                tags=runtime.config.tool_tags,
                include_write=runtime.config.include_write_tools,
            )
        )

        async with _open_session(runtime.session_provider) as session:
            for call in last_msg.tool_calls:
                tool_calls_used += 1
                metrics.tool_calls_used = tool_calls_used
                safe_args = cast(
                    dict[str, Any],
                    runtime.redactor.redact_payload(dict(call.arguments), known_names=known_names),
                )
                await runtime.stream_sink.emit_tool_start(
                    tool_call_id=call.id,
                    tool_name=call.name,
                    args=safe_args,
                )

                t_start = time.time_ns()
                if call.name not in allowed_names:
                    t_end = time.time_ns()
                    reason = (
                        f"Tool '{call.name}' is not permitted in "
                        f"{runtime.tool_ctx.work_item_type or 'current'} workflow."
                    )
                    err_json = json.dumps(
                        {"error": "tool_not_permitted", "detail": reason},
                        ensure_ascii=False,
                    )
                    metrics.record_tool_span(
                        call.name,
                        safe_args,
                        start_ns=t_start,
                        end_ns=t_end,
                        policy_decision="deny",
                        ok=False,
                        evidence_count=0,
                        empty_reason=None,
                        summary=reason,
                    )
                    await runtime.stream_sink.emit_tool_result(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        summary=reason,
                        evidence_count=0,
                    )
                    messages.append(
                        GatewayMessage(
                            role="tool",
                            name=call.name,
                            tool_call_id=call.id,
                            content=err_json,
                        )
                    )
                    continue

                try:
                    verdict, result = await runtime.policy_gate.invoke(
                        tool_name=call.name,
                        ctx=runtime.tool_ctx,
                        session=session,
                        raw_arguments=dict(call.arguments),
                    )
                except (DomainValidationError, AuthorizationError) as exc:
                    t_end = time.time_ns()
                    safe_err = runtime.redactor.redact_text(str(exc), known_names=known_names)
                    err_json = json.dumps(
                        {"error": exc.code, "detail": safe_err},
                        ensure_ascii=False,
                    )
                    metrics.record_tool_span(
                        call.name,
                        safe_args,
                        start_ns=t_start,
                        end_ns=t_end,
                        policy_decision="error",
                        ok=False,
                        evidence_count=0,
                        empty_reason=None,
                        summary=f"validation_error on {call.name}",
                    )
                    await runtime.stream_sink.emit_tool_result(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        summary=f"validation_error on {call.name}",
                        evidence_count=0,
                    )
                    messages.append(
                        GatewayMessage(
                            role="tool",
                            name=call.name,
                            tool_call_id=call.id,
                            content=err_json,
                        )
                    )
                    continue

                t_end = time.time_ns()
                if verdict.decision == PolicyDecision.REQUIRE_APPROVAL and verdict.proposal:
                    metrics.record_tool_span(
                        call.name,
                        safe_args,
                        start_ns=t_start,
                        end_ns=t_end,
                        policy_decision=verdict.decision.value,
                        ok=True,
                        evidence_count=0,
                        empty_reason=None,
                        summary=verdict.reason,
                    )
                    await runtime.stream_sink.emit_policy_interrupt(verdict.proposal)
                    if (
                        runtime.config.draft_after_ledger_proposal
                        and verdict.proposal.precondition_snapshot
                    ):
                        pending_proposals.append(verdict.proposal.model_dump(mode="json"))
                        preview_json = json.dumps(
                            {
                                "status": "pending_approval",
                                "proposal_id": verdict.proposal.proposal_id,
                                "tool_name": verdict.proposal.tool_name,
                                "preview": verdict.proposal.preview,
                                "message": "拟议动作已生成，等待人工批准。",
                            },
                            ensure_ascii=False,
                        )
                        messages.append(
                            GatewayMessage(
                                role="tool",
                                name=call.name,
                                tool_call_id=call.id,
                                content=preview_json,
                            )
                        )
                        if len(pending_proposals) >= runtime.config.max_ledger_proposals:
                            for pending_call in last_msg.tool_calls:
                                if any(m.tool_call_id == pending_call.id for m in messages):
                                    continue
                                messages.append(
                                    GatewayMessage(
                                        role="tool",
                                        name=pending_call.name,
                                        tool_call_id=pending_call.id,
                                        content="该工具尚未执行。",
                                    )
                                )
                            return {
                                "messages": [m.model_dump(mode="json") for m in messages],
                                "tool_calls_used": tool_calls_used,
                                "evidence_items": evidence_items,
                                "tool_empty_reasons": empty_reasons,
                                "pending_proposal": pending_proposals[0],
                                "pending_proposals": pending_proposals,
                                "pending_tool_call_id": call.id,
                                "status": "drafting_after_proposal",
                                "metrics": _metrics_to_dict(metrics),
                            }
                        continue
                    return {
                        "messages": [m.model_dump(mode="json") for m in messages],
                        "tool_calls_used": tool_calls_used,
                        "evidence_items": evidence_items,
                        "tool_empty_reasons": empty_reasons,
                        "pending_proposal": verdict.proposal.model_dump(mode="json"),
                        "pending_proposals": [verdict.proposal.model_dump(mode="json")],
                        "pending_tool_call_id": call.id,
                        "status": "awaiting_approval",
                        "metrics": _metrics_to_dict(metrics),
                    }

                if verdict.decision == PolicyDecision.DENY or result is None:
                    metrics.record_tool_span(
                        call.name,
                        safe_args,
                        start_ns=t_start,
                        end_ns=t_end,
                        policy_decision=verdict.decision.value,
                        ok=False,
                        evidence_count=0,
                        empty_reason=None,
                        summary=verdict.reason,
                    )
                    await runtime.stream_sink.emit_tool_result(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        summary=verdict.reason,
                        evidence_count=0,
                    )
                    messages.append(
                        GatewayMessage(
                            role="tool",
                            name=call.name,
                            tool_call_id=call.id,
                            content=json.dumps(
                                {"error": "policy_denied", "reason": verdict.reason},
                                ensure_ascii=False,
                            ),
                        )
                    )
                    continue

                for ev in result.evidence_items:
                    evidence_items.append(ev.model_dump(mode="json"))

                raw_empty = result.data.get("empty_reason")
                empty_reason = str(raw_empty) if isinstance(raw_empty, str) and raw_empty else None
                if empty_reason is not None:
                    empty_reasons.append(empty_reason)

                raw_tool_payload: dict[str, Any] = (
                    dict(result.data)
                    if result.ok or result.data
                    else result.model_dump(mode="json")
                )
                redacted_payload = runtime.redactor.redact_payload(
                    raw_tool_payload,
                    known_names=known_names,
                )
                redacted_evidence = runtime.redactor.redact_payload(
                    [ev.model_dump(mode="json") for ev in result.evidence_items],
                    known_names=known_names,
                )
                content_json = json.dumps(redacted_payload, ensure_ascii=False)
                summary = f"ok={result.ok}, evidence={len(result.evidence_items)}"
                if runtime.on_tool_result is not None:
                    runtime.on_tool_result(call.name, result)
                metrics.record_tool_span(
                    call.name,
                    safe_args,
                    start_ns=t_start,
                    end_ns=t_end,
                    policy_decision=verdict.decision.value,
                    ok=result.ok,
                    evidence_count=len(result.evidence_items),
                    empty_reason=empty_reason,
                    summary=summary,
                    snapshot={
                        "content_json": content_json,
                        "evidence_items": redacted_evidence,
                    },
                )
                await runtime.stream_sink.emit_tool_result(
                    tool_call_id=call.id,
                    tool_name=call.name,
                    summary=summary,
                    evidence_count=len(result.evidence_items),
                    empty_reason=empty_reason,
                )
                messages.append(
                    GatewayMessage(
                        role="tool",
                        name=call.name,
                        tool_call_id=call.id,
                        content=content_json,
                    )
                )

        if int(state["step_idx"]) >= runtime.config.max_steps:
            if pending_proposals and runtime.config.draft_after_ledger_proposal:
                return {
                    "messages": [m.model_dump(mode="json") for m in messages],
                    "tool_calls_used": tool_calls_used,
                    "evidence_items": evidence_items,
                    "tool_empty_reasons": empty_reasons,
                    "pending_proposal": pending_proposals[0],
                    "pending_proposals": pending_proposals,
                    "status": "drafting_after_proposal",
                    "metrics": _metrics_to_dict(metrics),
                }
            metrics.record_error_span("max_steps_exceeded", "max_steps_exceeded")
            return {
                "messages": [m.model_dump(mode="json") for m in messages],
                "tool_calls_used": tool_calls_used,
                "evidence_items": evidence_items,
                "tool_empty_reasons": empty_reasons,
                "status": "failed",
                "failure_reason": "max_steps_exceeded",
                "metrics": _metrics_to_dict(metrics),
            }

        return {
            "messages": [m.model_dump(mode="json") for m in messages],
            "tool_calls_used": tool_calls_used,
            "evidence_items": evidence_items,
            "tool_empty_reasons": empty_reasons,
            "pending_proposal": pending_proposals[0] if pending_proposals else None,
            "pending_proposals": pending_proposals,
            "status": "running",
            "metrics": _metrics_to_dict(metrics),
        }

    def _route_after_tools(state: _LoopGraphState) -> str:
        status = state["status"]
        if status == "awaiting_approval":
            return "await_approval"
        if status == "drafting_after_proposal":
            return "structured_extract"
        if status == "failed":
            return END
        return "llm_reason"

    async def await_approval(state: _LoopGraphState) -> dict[str, Any]:
        """零数据库写入的专用 interrupt() 挂起节点（ADR-0003 / ADR-0009）。"""
        if not runtime.has_checkpointer:
            return {"status": "awaiting_approval"}

        resume_payload: Any = interrupt(state["pending_proposal"])
        if isinstance(resume_payload, Mapping):
            decision_dict = dict(cast(Mapping[str, Any], resume_payload))
            approved = bool(decision_dict.get("approved", False))
        else:
            approved = bool(resume_payload)
            decision_dict = {"approved": approved}

        if not approved:
            return {
                "approval_decision": decision_dict,
                "status": "rejected",
            }

        proposal_raw = state["pending_proposal"]
        if proposal_raw is not None:
            proposal = ActionProposalPayload.model_validate(proposal_raw)
            raw_role = decision_dict.get("actor_role")
            actor_role = (
                ActorRole(raw_role)
                if isinstance(raw_role, str) and raw_role in {r.value for r in ActorRole}
                else None
            )
            raw_perms = decision_dict.get("actor_permissions")
            actor_perms = (
                frozenset(str(p) for p in cast(list[Any], raw_perms))
                if isinstance(raw_perms, list)
                else None
            )
            raw_scope = decision_dict.get("actor_data_scope")
            actor_scope: DataScope | None = None
            if isinstance(raw_scope, Mapping):
                scope_map = cast(Mapping[str, Any], raw_scope)
                actor_scope = (
                    DataScope.all_access()
                    if bool(scope_map.get("is_all"))
                    else DataScope.restricted(
                        client_ids=cast(list[str], scope_map.get("client_ids", [])),
                        site_ids=cast(list[str], scope_map.get("site_ids", [])),
                    )
                )
            if not _proposal_authorized(
                proposal=proposal,
                actor_role=actor_role,
                actor_permissions=actor_perms,
                actor_data_scope=actor_scope,
                target_client_id=runtime.tool_ctx.client_id,
                target_site_id=runtime.tool_ctx.site_id,
            ):
                raise AuthorizationError(
                    "Actor is not authorized to approve proposal "
                    f"requiring '{proposal.required_permission or proposal.required_role.value}'",
                    details={
                        "actor_role": raw_role,
                        "required_role": proposal.required_role.value,
                        "required_permission": proposal.required_permission,
                    },
                )

        return {
            "approval_decision": decision_dict,
            "status": "approved_pending_exec",
        }

    def _route_after_await(state: _LoopGraphState) -> str:
        if state["status"] == "approved_pending_exec":
            return "execute_approved_action"
        return END

    async def execute_approved_action(state: _LoopGraphState) -> dict[str, Any]:
        proposal_raw = state["pending_proposal"]
        if proposal_raw is None:
            raise DomainValidationError("Missing pending_proposal on approval resume")
        proposal = ActionProposalPayload.model_validate(proposal_raw)
        decision = state["approval_decision"] or {}

        raw_role = decision.get("actor_role")
        actor_role = (
            ActorRole(raw_role)
            if isinstance(raw_role, str) and raw_role in {r.value for r in ActorRole}
            else None
        )
        raw_perms = decision.get("actor_permissions")
        actor_perms = (
            frozenset(str(p) for p in cast(list[Any], raw_perms))
            if isinstance(raw_perms, list)
            else None
        )
        raw_scope = decision.get("actor_data_scope")
        actor_scope: DataScope | None = None
        if isinstance(raw_scope, Mapping):
            scope_map = cast(Mapping[str, Any], raw_scope)
            actor_scope = (
                DataScope.all_access()
                if bool(scope_map.get("is_all"))
                else DataScope.restricted(
                    client_ids=cast(list[str], scope_map.get("client_ids", [])),
                    site_ids=cast(list[str], scope_map.get("site_ids", [])),
                )
            )
        if not _proposal_authorized(
            proposal=proposal,
            actor_role=actor_role,
            actor_permissions=actor_perms,
            actor_data_scope=actor_scope,
            target_client_id=runtime.tool_ctx.client_id,
            target_site_id=runtime.tool_ctx.site_id,
        ):
            raise AuthorizationError(
                "Actor is not authorized to approve proposal "
                f"requiring '{proposal.required_permission or proposal.required_role.value}'",
                details={
                    "actor_role": raw_role,
                    "required_role": proposal.required_role.value,
                    "required_permission": proposal.required_permission,
                },
            )

        edited_fields_raw = decision.get("edited_fields")
        edited_fields = (
            cast(Mapping[str, Any], edited_fields_raw)
            if isinstance(edited_fields_raw, Mapping)
            else None
        )
        exec_ctx = replace(
            runtime.tool_ctx,
            trust_scope=(
                CallerTrustScope.INTERNAL_STAFF
                if runtime.tool_ctx.trust_scope == CallerTrustScope.SYSTEM_PIPELINE
                else runtime.tool_ctx.trust_scope
            ),
            actor_role=actor_role,
            staff_permissions=(
                actor_perms if actor_perms is not None else runtime.tool_ctx.staff_permissions
            ),
            data_scope=(
                actor_scope if actor_scope is not None else runtime.tool_ctx.data_scope
            ),
        )

        t_start = time.time_ns()
        async with _open_session(runtime.session_provider) as session:
            result, final_args = await runtime.policy_gate.execute_approved(
                tool_name=proposal.tool_name,
                ctx=exec_ctx,
                session=session,
                original_arguments=proposal.arguments,
                edited_fields=edited_fields,
            )
        t_end = time.time_ns()

        metrics = _metrics_from_dict(state["metrics"])
        evidence_items = list(state["evidence_items"])
        for ev in result.evidence_items:
            evidence_items.append(ev.model_dump(mode="json"))

        safe_final_args = cast(
            dict[str, Any],
            runtime.redactor.redact_payload(final_args, known_names=known_names),
        )
        metrics.record_tool_span(
            proposal.tool_name,
            safe_final_args,
            start_ns=t_start,
            end_ns=t_end,
            policy_decision="approved_execute",
            ok=result.ok,
            evidence_count=len(result.evidence_items),
            empty_reason=None,
            summary=f"approved execution ok={result.ok}",
        )

        result_dict = result.model_dump(mode="json")
        if not proposal.continue_reasoning_after_approval:
            final_text = runtime.redactor.redact_text(
                json.dumps(result.data, ensure_ascii=False),
                known_names=known_names,
            )
            return {
                "evidence_items": evidence_items,
                "approved_tool_result": result_dict,
                "approved_final_arguments": final_args,
                "final_text": final_text,
                "status": "completed",
                "metrics": _metrics_to_dict(metrics),
            }

        messages = [GatewayMessage.model_validate(m) for m in state["messages"]]
        redacted_payload = runtime.redactor.redact_payload(result_dict, known_names=known_names)
        messages.append(
            GatewayMessage(
                role="tool",
                name=proposal.tool_name,
                tool_call_id=state["pending_tool_call_id"] or proposal.proposal_id,
                content=json.dumps(redacted_payload, ensure_ascii=False),
            )
        )
        return {
            "messages": [m.model_dump(mode="json") for m in messages],
            "evidence_items": evidence_items,
            "approved_tool_result": result_dict,
            "approved_final_arguments": final_args,
            "pending_proposal": None,
            "pending_tool_call_id": None,
            "approval_decision": None,
            "status": "running",
            "metrics": _metrics_to_dict(metrics),
        }

    def _route_after_approved_exec(state: _LoopGraphState) -> str:
        if state["status"] == "completed":
            return END
        return "llm_reason"

    async def structured_extract(state: _LoopGraphState) -> dict[str, Any]:
        schema = runtime.config.response_schema
        if schema is None:
            return {"status": "completed"}

        metrics = _metrics_from_dict(state["metrics"])
        messages = [GatewayMessage.model_validate(m) for m in state["messages"]]
        active_tier = runtime.tier_selector(
            int(state["step_idx"]),
            int(state["tool_calls_used"]),
            metrics,
        )
        metadata = dict(runtime.config.metadata_base)
        metadata["stage"] = "structured_extract"
        metadata["tier"] = active_tier.value

        emitted_live_delta = bool(state["emitted_live_delta"])
        struct_emitter: SafeReplyDeltaEmitter | None = None
        if runtime.config.stream_reply_field and not emitted_live_delta:
            struct_emitter = SafeReplyDeltaEmitter(
                redactor=runtime.redactor,
                known_names=known_names,
                on_delta=runtime.stream_sink.emit_delta,
                field_name=runtime.config.stream_reply_field,
            )

        reasoning_emitted = False

        async def _on_reasoning_delta(_chunk: str) -> None:
            nonlocal reasoning_emitted
            if reasoning_emitted:
                return
            reasoning_emitted = True
            await runtime.stream_sink.emit_step(
                step_id="reasoning",
                label="正在综合事实与合规边界进行推理…",
                status="running",
                kind="thinking",
            )

        try:
            start_ns = time.time_ns()
            struct_resp = await runtime.model_gateway.invoke_structured(
                GatewayRequest(
                    tier=active_tier,
                    messages=messages,
                    on_text_delta=(
                        struct_emitter.handle_raw_chunk if struct_emitter is not None else None
                    ),
                    on_reasoning_delta=_on_reasoning_delta,
                    metadata=metadata,
                ),
                schema,
            )
            end_ns = time.time_ns()
            if struct_emitter is not None:
                await struct_emitter.flush()
                if struct_emitter.emitted_any:
                    emitted_live_delta = True
            if reasoning_emitted:
                await runtime.stream_sink.emit_step(
                    step_id="reasoning",
                    label="已完成事实与合规推理",
                    status="done",
                    kind="thinking",
                )
        except BudgetCircuitOpenError as exc:
            metrics.record_error_span(
                "budget_circuit_breaker", exc.reason, extra={"scope": exc.scope}
            )
            return {
                "status": "failed",
                "failure_reason": exc.reason,
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }
        except StructuredOutputDegradationError as exc:
            metrics.record_error_span("structured_output_degradation", exc.code)
            return {
                "status": "failed",
                "failure_reason": exc.code,
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }
        except ProviderCallError as exc:
            metrics.record_error_span("provider_call_error", exc.code)
            return {
                "status": "failed",
                "failure_reason": exc.code,
                "emitted_live_delta": emitted_live_delta,
                "metrics": _metrics_to_dict(metrics),
            }

        metrics.record_structured_extract(
            cast(Any, struct_resp),
            start_ns,
            end_ns,
        )

        clean_text = runtime.redactor.redact_text(
            struct_resp.gateway_response.content,
            known_names=known_names,
        )
        return {
            "parsed_output": struct_resp.parsed.model_dump(mode="json"),
            "final_text": clean_text,
            "status": "completed",
            "emitted_live_delta": emitted_live_delta,
            "metrics": _metrics_to_dict(metrics),
        }

    builder: StateGraph[_LoopGraphState] = StateGraph(_LoopGraphState)
    builder.add_node("llm_reason", llm_reason)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("execute_or_gate_tools", execute_or_gate_tools)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("await_approval", await_approval)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("execute_approved_action", execute_approved_action)  # pyright: ignore[reportUnknownMemberType]
    builder.add_node("structured_extract", structured_extract)  # pyright: ignore[reportUnknownMemberType]

    builder.add_edge(START, "llm_reason")
    builder.add_conditional_edges(
        "llm_reason",
        _route_after_llm,
        {
            "execute_or_gate_tools": "execute_or_gate_tools",
            "structured_extract": "structured_extract",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "execute_or_gate_tools",
        _route_after_tools,
        {
            "await_approval": "await_approval",
            "structured_extract": "structured_extract",
            "llm_reason": "llm_reason",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "await_approval",
        _route_after_await,
        {
            "execute_approved_action": "execute_approved_action",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "execute_approved_action",
        _route_after_approved_exec,
        {
            "llm_reason": "llm_reason",
            END: END,
        },
    )
    builder.add_edge("structured_extract", END)

    return builder.compile(checkpointer=checkpointer)  # pyright: ignore[reportUnknownMemberType]


class AgentLoopRunner:
    """在处置事项（WorkItem）与 Copilot 流程间共享的单一 LangGraph StateGraph 运行器。"""

    def __init__(
        self,
        *,
        model_gateway: ModelGateway,
        registry: ToolRegistry,
        policy_gate: ToolPolicyGate | None = None,
        checkpointer: Any | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._model_gateway = model_gateway
        self._registry = registry
        self._policy_gate = policy_gate or ToolPolicyGate(registry)
        self._checkpointer = checkpointer
        self._redactor = redactor or PiiRedactor()

    def _build_runtime(
        self,
        *,
        session_provider: SessionProvider,
        tool_ctx: ToolExecutionContext,
        config: AgentLoopConfig,
        tier_selector: TierSelector | None,
        stream_sink: StreamSink | None,
        on_tool_result: ToolResultObserver | None = None,
    ) -> _LoopRuntime:
        return _LoopRuntime(
            model_gateway=self._model_gateway,
            registry=self._registry,
            policy_gate=self._policy_gate,
            session_provider=session_provider,
            tool_ctx=tool_ctx,
            config=config,
            tier_selector=tier_selector or _default_tier_selector,
            stream_sink=stream_sink or NoOpStreamSink(),
            redactor=self._redactor,
            has_checkpointer=self._checkpointer is not None,
            on_tool_result=on_tool_result,
        )

    def _materialize_outcome(
        self,
        raw_state: dict[str, Any],
        *,
        response_schema: type[BaseModel] | None,
    ) -> AgentLoopOutcome:
        interrupted = "__interrupt__" in raw_state or raw_state.get("status") == "awaiting_approval"
        raw_status = str(raw_state.get("status", "failed"))
        status: LoopStatus
        if interrupted:
            status = "awaiting_approval"
        elif raw_status == "rejected":
            status = "rejected"
        elif raw_status == "completed":
            status = "completed"
        else:
            status = "failed"

        parsed_model: BaseModel | None = None
        parsed_raw = raw_state.get("parsed_output")
        if response_schema is not None and isinstance(parsed_raw, Mapping):
            parsed_model = response_schema.model_validate(parsed_raw)

        pending_proposal: ActionProposalPayload | None = None
        proposal_raw = raw_state.get("pending_proposal")
        if isinstance(proposal_raw, Mapping):
            pending_proposal = ActionProposalPayload.model_validate(proposal_raw)
        pending_proposals_raw = raw_state.get("pending_proposals")
        pending_proposals: list[ActionProposalPayload] = []
        if isinstance(pending_proposals_raw, list):
            pending_proposals = [
                ActionProposalPayload.model_validate(item)
                for item in cast(list[Any], pending_proposals_raw)
                if isinstance(item, Mapping)
            ]
        if not pending_proposals and pending_proposal is not None:
            pending_proposals = [pending_proposal]

        approved_result: ToolInvocationResult | None = None
        approved_raw = raw_state.get("approved_tool_result")
        if isinstance(approved_raw, Mapping):
            approved_result = ToolInvocationResult.model_validate(approved_raw)

        approved_args_raw = raw_state.get("approved_final_arguments")
        approved_args = (
            dict(cast(Mapping[str, Any], approved_args_raw))
            if isinstance(approved_args_raw, Mapping)
            else None
        )

        evidence_raw = cast(list[dict[str, Any]], raw_state.get("evidence_items", []))
        evidence_items = [AllowedEvidenceItem.model_validate(item) for item in evidence_raw]
        messages_raw = cast(list[dict[str, Any]], raw_state.get("messages", []))
        messages = [GatewayMessage.model_validate(item) for item in messages_raw]
        metrics = _metrics_from_dict(
            cast(Mapping[str, Any], raw_state.get("metrics", {}))
        )

        return AgentLoopOutcome(
            status=status,
            final_text=str(raw_state.get("final_text", "")),
            parsed_output=parsed_model,
            pending_proposal=pending_proposal,
            approved_tool_result=approved_result,
            approved_final_arguments=approved_args,
            evidence_items=evidence_items,
            tool_empty_reasons=list(cast(list[str], raw_state.get("tool_empty_reasons", []))),
            failure_reason=cast(str | None, raw_state.get("failure_reason")),
            emitted_live_delta=bool(raw_state.get("emitted_live_delta", False)),
            metrics=metrics,
            messages=messages,
            pending_proposals=pending_proposals,
        )

    async def run(
        self,
        *,
        messages: Sequence[GatewayMessage],
        session_provider: SessionProvider,
        tool_ctx: ToolExecutionContext,
        config: AgentLoopConfig | None = None,
        tier_selector: TierSelector | None = None,
        stream_sink: StreamSink | None = None,
        thread_id: str | None = None,
        on_tool_result: ToolResultObserver | None = None,
    ) -> AgentLoopOutcome:
        """从初始消息列表出发执行统一 LangGraph 循环。"""
        effective_config = config or AgentLoopConfig()
        runtime = self._build_runtime(
            session_provider=session_provider,
            tool_ctx=tool_ctx,
            config=effective_config,
            tier_selector=tier_selector,
            stream_sink=stream_sink,
            on_tool_result=on_tool_result,
        )
        compiled = _build_compiled_graph(runtime, self._checkpointer)

        initial_metrics = RunMetricsAccumulator()
        initial_state: _LoopGraphState = {
            "messages": [m.model_dump(mode="json") for m in messages],
            "step_idx": 0,
            "tool_calls_used": 0,
            "evidence_items": [],
            "tool_empty_reasons": [],
            "status": "running",
            "final_text": "",
            "parsed_output": None,
            "pending_proposal": None,
            "pending_proposals": [],
            "pending_tool_call_id": None,
            "approval_decision": None,
            "approved_tool_result": None,
            "approved_final_arguments": None,
            "failure_reason": None,
            "emitted_live_delta": False,
            "metrics": _metrics_to_dict(initial_metrics),
        }

        invoke_config: dict[str, Any] = {}
        if self._checkpointer is not None:
            resolved_thread = thread_id or tool_ctx.thread_id
            if not resolved_thread:
                raise DomainValidationError(
                    "thread_id is required when AgentLoopRunner uses a checkpointer"
                )
            invoke_config = {"configurable": {"thread_id": resolved_thread}}

        raw_result = cast(
            dict[str, Any],
            await compiled.ainvoke(initial_state, config=invoke_config),
        )
        return self._materialize_outcome(
            raw_result,
            response_schema=effective_config.response_schema,
        )

    async def resume(
        self,
        *,
        thread_id: str,
        decision: ApprovalResumeDecision,
        session_provider: SessionProvider,
        tool_ctx: ToolExecutionContext,
        config: AgentLoopConfig | None = None,
        tier_selector: TierSelector | None = None,
        stream_sink: StreamSink | None = None,
    ) -> AgentLoopOutcome:
        """使用人工审批决策恢复由检查点挂起的图执行。"""
        if self._checkpointer is None:
            raise DomainValidationError(
                "AgentLoopRunner.resume requires an active LangGraph checkpointer"
            )
        effective_config = config or AgentLoopConfig()
        runtime = self._build_runtime(
            session_provider=session_provider,
            tool_ctx=tool_ctx,
            config=effective_config,
            tier_selector=tier_selector,
            stream_sink=stream_sink,
        )
        compiled = _build_compiled_graph(runtime, self._checkpointer)
        invoke_config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}

        if decision.approved:
            snapshot = await compiled.aget_state(invoke_config)  # pyright: ignore[reportUnknownMemberType]
            state_values = cast(Mapping[str, Any], getattr(snapshot, "values", {}) or {})
            proposal_raw = state_values.get("pending_proposal")
            if isinstance(proposal_raw, Mapping):
                proposal = ActionProposalPayload.model_validate(proposal_raw)
                if not _proposal_authorized(
                    proposal=proposal,
                    actor_role=decision.actor_role,
                    actor_permissions=decision.actor_permissions,
                    actor_data_scope=decision.actor_data_scope,
                    target_client_id=tool_ctx.client_id,
                    target_site_id=tool_ctx.site_id,
                ):
                    raise AuthorizationError(
                        "Actor is not authorized to approve proposal requiring "
                        f"'{proposal.required_permission or proposal.required_role.value}'",
                        details={
                            "actor_role": (
                                decision.actor_role.value if decision.actor_role else None
                            ),
                            "required_role": proposal.required_role.value,
                            "required_permission": proposal.required_permission,
                        },
                    )

        resume_payload: dict[str, Any] = {
            "approved": decision.approved,
            "actor_role": decision.actor_role.value if decision.actor_role is not None else None,
            "actor_permissions": (
                sorted(decision.actor_permissions)
                if decision.actor_permissions is not None
                else None
            ),
            "actor_data_scope": (
                decision.actor_data_scope.to_summary_dict()
                if decision.actor_data_scope is not None
                else None
            ),
            "edited_fields": dict(decision.edited_fields) if decision.edited_fields else None,
            "decision_note": decision.decision_note,
        }
        raw_result = cast(
            dict[str, Any],
            await compiled.ainvoke(
                Command(resume=resume_payload),
                config=invoke_config,
            ),
        )
        return self._materialize_outcome(
            raw_result,
            response_schema=effective_config.response_schema,
        )
