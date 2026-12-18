"""Unit tests for ToolRegistry, scope schema projection, and ToolPolicyGate (ADR-0009)."""

from __future__ import annotations

from typing import cast

import pytest
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.agent_runtime import (
    CallerTrustScope,
    PolicyDecision,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolPolicyGate,
    ToolRegistry,
    ToolRiskTier,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import ActorRole, AuthorizationError, DomainValidationError, RiskLevel


class _DummySession:
    pass


class _WorkerShiftQueryInput(BaseModel):
    worker_id: str = Field(description="Worker identifier")
    days: int = Field(default=7, ge=1, le=30)


class _PayoutAdjustmentInput(BaseModel):
    worker_id: str
    amount_cny: int = Field(gt=0, le=5000)
    reason: str = Field(min_length=2)


class _InternalNoteInput(BaseModel):
    target_id: str
    note: str = Field(min_length=1)


def _build_registry_with_tools() -> tuple[
    ToolRegistry,
    list[tuple[AsyncSession, BaseModel]],
]:
    executed: list[tuple[AsyncSession, BaseModel]] = []
    registry = ToolRegistry()

    async def read_shifts(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        _ = ctx
        executed.append((session, args))
        parsed = cast(_WorkerShiftQueryInput, args)
        return ToolInvocationResult(
            ok=True,
            tool_name="get_worker_shifts",
            data={"worker_id": parsed.worker_id, "days": parsed.days},
        )

    async def adjust_payout(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        _ = ctx
        executed.append((session, args))
        parsed = cast(_PayoutAdjustmentInput, args)
        return ToolInvocationResult(
            ok=True,
            tool_name="create_payout_adjustment",
            data={"worker_id": parsed.worker_id, "amount_cny": parsed.amount_cny},
        )

    async def append_note(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        _ = ctx
        executed.append((session, args))
        parsed = cast(_InternalNoteInput, args)
        return ToolInvocationResult(
            ok=True,
            tool_name="append_internal_note",
            data={"target_id": parsed.target_id, "note": parsed.note},
        )

    def payout_threshold_policy(
        ctx: ToolExecutionContext,
        args: BaseModel,
    ) -> PolicyDecision | None:
        _ = ctx
        parsed = cast(_PayoutAdjustmentInput, args)
        if parsed.amount_cny > 3000:
            return PolicyDecision.DENY
        if parsed.amount_cny <= 100:
            return PolicyDecision.AUTO_ALLOW
        return PolicyDecision.REQUIRE_APPROVAL

    registry.register(
        ToolSpec(
            name="get_worker_shifts",
            description="Read worker shift attendance records.",
            input_schema=_WorkerShiftQueryInput,
            handler=read_shifts,
            side_effect=ToolSideEffect.READ_ONLY,
            subject_bound_fields=("worker_id",),
            tags=frozenset({"ticket", "copilot"}),
        )
    )
    registry.register(
        ToolSpec(
            name="create_payout_adjustment",
            description="Create a controlled payout adjustment for a worker.",
            input_schema=_PayoutAdjustmentInput,
            handler=adjust_payout,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.MEDIUM,
            subject_bound_fields=("worker_id",),
            editable_fields=frozenset({"amount_cny", "reason"}),
            required_approval_role=ActorRole.COMPLIANCE_REVIEWER,
            action_title="审批补发薪资调整",
            tags=frozenset({"ticket"}),
            policy_evaluator=payout_threshold_policy,
        )
    )
    registry.register(
        ToolSpec(
            name="append_internal_note",
            description="Append an internal audit note for staff workspace.",
            input_schema=_InternalNoteInput,
            handler=append_note,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.LOW,
            allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF}),
            editable_fields=frozenset({"note"}),
            tags=frozenset({"copilot"}),
        )
    )
    return registry, executed


def test_tool_registry_schema_projection_strips_subject_fields_for_subject_scoped() -> None:
    registry, _ = _build_registry_with_tools()

    scoped_defs = registry.export_tool_definitions(scope=CallerTrustScope.SUBJECT_SCOPED)
    scoped_by_name = {d.name: d for d in scoped_defs}
    assert set(scoped_by_name.keys()) == {"get_worker_shifts", "create_payout_adjustment"}
    shift_schema = scoped_by_name["get_worker_shifts"].parameters_schema
    assert "worker_id" not in shift_schema["properties"]
    assert "worker_id" not in shift_schema.get("required", [])
    assert "days" in shift_schema["properties"]

    staff_defs = registry.export_tool_definitions(scope=CallerTrustScope.INTERNAL_STAFF)
    staff_by_name = {d.name: d for d in staff_defs}
    assert "append_internal_note" in staff_by_name
    assert "worker_id" in staff_by_name["get_worker_shifts"].parameters_schema["properties"]


def test_tool_spec_rejects_editable_subject_bound_field_or_unknown_field() -> None:
    async def noop(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        _ = (ctx, session, args)
        return ToolInvocationResult(ok=True, tool_name="bad")

    with pytest.raises(DomainValidationError, match="must not be editable"):
        ToolSpec(
            name="bad_editable_bound",
            description="Bad tool",
            input_schema=_WorkerShiftQueryInput,
            handler=noop,
            subject_bound_fields=("worker_id",),
            editable_fields=frozenset({"worker_id"}),
        )

    with pytest.raises(DomainValidationError, match="missing from input_schema"):
        ToolSpec(
            name="bad_unknown_editable",
            description="Bad tool",
            input_schema=_WorkerShiftQueryInput,
            handler=noop,
            editable_fields=frozenset({"non_existent"}),
        )


async def test_policy_gate_enforces_subject_binding_and_tiered_write_decisions() -> None:
    registry, executed = _build_registry_with_tools()
    gate = ToolPolicyGate(registry)
    session = cast(AsyncSession, _DummySession())

    # 1. SUBJECT_SCOPED read tool neutralizes spoofed worker_id and injects ctx.worker_id
    scoped_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-REAL-001",
        work_item_type="Ticket",
        work_item_id="TK-1001",
        turn_no=1,
        prescreen_risk_level=RiskLevel.LOW,
        guardrails_passed=True,
    )
    verdict, result = await gate.invoke(
        tool_name="get_worker_shifts",
        ctx=scoped_ctx,
        session=session,
        raw_arguments={"worker_id": "WK-SPOOFED-999", "days": 5},
    )
    assert verdict.decision == PolicyDecision.AUTO_ALLOW
    assert result is not None
    assert result.data == {"worker_id": "WK-REAL-001", "days": 5}
    assert executed[-1][0] is session

    # 2. SUBJECT_SCOPED cannot invoke INTERNAL_STAFF-only write tool -> DENY without executing
    executed_before = len(executed)
    deny_verdict, deny_result = await gate.invoke(
        tool_name="append_internal_note",
        ctx=scoped_ctx,
        session=session,
        raw_arguments={"target_id": "TK-1001", "note": "secret"},
    )
    assert deny_verdict.decision == PolicyDecision.DENY
    assert deny_result is None
    assert len(executed) == executed_before

    # 3. Custom policy evaluator triggers REQUIRE_APPROVAL above threshold (>100 CNY)
    req_verdict, req_result = await gate.invoke(
        tool_name="create_payout_adjustment",
        ctx=scoped_ctx,
        session=session,
        raw_arguments={"worker_id": "WK-SPOOFED", "amount_cny": 300, "reason": "夜班补贴漏发"},
    )
    assert req_verdict.decision == PolicyDecision.REQUIRE_APPROVAL
    assert req_result is None
    assert len(executed) == executed_before
    assert req_verdict.proposal is not None
    assert req_verdict.proposal.required_role == ActorRole.COMPLIANCE_REVIEWER
    assert req_verdict.proposal.arguments == {
        "worker_id": "WK-REAL-001",
        "amount_cny": 300,
        "reason": "夜班补贴漏发",
    }
    assert req_verdict.proposal.editable_fields == ("amount_cny", "reason")
    assert req_verdict.proposal.idempotency_key.startswith("Ticket:TK-1001:1:tool_")

    # 4. High prescreen risk prevents custom AUTO_ALLOW from bypassing approval on SUBJECT_SCOPED
    high_risk_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-REAL-001",
        work_item_type="Ticket",
        work_item_id="TK-1002",
        turn_no=1,
        prescreen_risk_level=RiskLevel.HIGH,
        guardrails_passed=True,
    )
    guarded_verdict, guarded_result = await gate.invoke(
        tool_name="create_payout_adjustment",
        ctx=high_risk_ctx,
        session=session,
        raw_arguments={"amount_cny": 50, "reason": "小额补贴"},
    )
    assert guarded_verdict.decision == PolicyDecision.REQUIRE_APPROVAL
    assert guarded_result is None

    # 5. Custom policy DENY (>3000 CNY)
    denied_amt_verdict, denied_amt_res = await gate.invoke(
        tool_name="create_payout_adjustment",
        ctx=scoped_ctx,
        session=session,
        raw_arguments={"amount_cny": 4000, "reason": "超限调整"},
    )
    assert denied_amt_verdict.decision == PolicyDecision.DENY
    assert denied_amt_res is None

    # 6. INTERNAL_STAFF low-risk write tool AUTO_ALLOW + colon-safe IdempotencyKey for thread_id
    staff_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        actor_role=ActorRole.CASE_SPECIALIST,
        staff_account_id="STAFF-001",
        thread_id="ticket:TK-1001",
        turn_no=2,
    )
    staff_verdict, staff_result = await gate.invoke(
        tool_name="append_internal_note",
        ctx=staff_ctx,
        session=session,
        raw_arguments={"target_id": "TK-1001", "note": "已电话核实"},
    )
    assert staff_verdict.decision == PolicyDecision.AUTO_ALLOW
    assert staff_result is not None
    assert staff_result.data == {"target_id": "TK-1001", "note": "已电话核实"}

    # 7. thread_id containing ':' builds valid colon-safe IdempotencyKey on REQUIRE_APPROVAL
    staff_req_verdict, _ = await gate.invoke(
        tool_name="create_payout_adjustment",
        ctx=staff_ctx,
        session=session,
        raw_arguments={"worker_id": "WK-1009", "amount_cny": 500, "reason": "核定补差"},
    )
    assert staff_req_verdict.decision == PolicyDecision.REQUIRE_APPROVAL
    assert staff_req_verdict.proposal is not None
    assert staff_req_verdict.proposal.idempotency_key.startswith("WorkThread:ticket_TK-1001:2:")
    assert len(staff_req_verdict.proposal.idempotency_key.split(":")) == 4


async def test_policy_gate_execute_approved_validates_editable_fields_and_shares_session() -> None:
    registry, executed = _build_registry_with_tools()
    gate = ToolPolicyGate(registry)
    session = cast(AsyncSession, _DummySession())
    staff_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        actor_role=ActorRole.COMPLIANCE_REVIEWER,
        work_item_type="Ticket",
        work_item_id="TK-1001",
    )
    original_args = {"worker_id": "WK-1001", "amount_cny": 300, "reason": "夜班补贴漏发"}

    # Reject attempting to edit a non-editable / subject-bound field
    with pytest.raises(DomainValidationError, match="not editable"):
        await gate.execute_approved(
            tool_name="create_payout_adjustment",
            ctx=staff_ctx,
            session=session,
            original_arguments=original_args,
            edited_fields={"worker_id": "WK-OTHER"},
        )

    # Reject invalid edited value via Pydantic re-validation
    with pytest.raises(DomainValidationError, match="Invalid edited arguments"):
        await gate.execute_approved(
            tool_name="create_payout_adjustment",
            ctx=staff_ctx,
            session=session,
            original_arguments=original_args,
            edited_fields={"amount_cny": -50},
        )

    # Valid Edit & Approve executes on the caller's exact session and returns final args
    exec_result, final_args = await gate.execute_approved(
        tool_name="create_payout_adjustment",
        ctx=staff_ctx,
        session=session,
        original_arguments=original_args,
        edited_fields={"amount_cny": 250},
    )
    assert exec_result.ok is True
    assert exec_result.data == {"worker_id": "WK-1001", "amount_cny": 250}
    assert final_args == {"worker_id": "WK-1001", "amount_cny": 250, "reason": "夜班补贴漏发"}
    assert executed[-1][0] is session

    # Direct bind_and_validate_arguments on unauthorized scope raises AuthorizationError
    spec = registry.get("append_internal_note")
    with pytest.raises(AuthorizationError):
        registry.bind_and_validate_arguments(
            spec,
            ToolExecutionContext(trust_scope=CallerTrustScope.SUBJECT_SCOPED),
            {"target_id": "TK-1", "note": "x"},
        )
