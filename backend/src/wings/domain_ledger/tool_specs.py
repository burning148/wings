"""domain_ledger 只读工具的统一 ToolSpec 注册模块（ADR-0008 / ADR-0009）。"""

from __future__ import annotations

from datetime import date
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.batch_decision import DECIDE_SETTLEMENT_BATCH_TOOL
from wings.domain_ledger.client_compliance import UPDATE_CLIENT_COMPLIANCE_PROFILE_TOOL
from wings.domain_ledger.internal_read_tools import (
    InternalHighRiskPendingOverviewInput,
    InternalSearchWorkersInput,
    InternalSettlementBatchSummaryInput,
    InternalWorkerRecentShiftsInput,
    get_high_risk_pending_overview,
    get_settlement_batch_summary,
    get_worker_recent_shifts_and_payouts,
    search_workers_read_only,
)
from wings.domain_ledger.ledger_reversal import REVERSE_LEDGER_ADJUSTMENT_TOOL
from wings.domain_ledger.payout_adjustment import ADJUST_PAYOUT_ITEM_TOOL
from wings.domain_ledger.payout_requeue import REQUEUE_FAILED_PAYOUT_TOOL
from wings.domain_ledger.shift_correction import CORRECT_SHIFT_RECORD_TOOL
from wings.domain_ledger.tools import (
    ClientBoundContext,
    ClientLedgerTools,
    PayoutStatusFilter,
    ToolEnvelope,
    WorkerBoundContext,
    WorkerLedgerTools,
)
from wings.platform.agent_runtime import (
    CallerTrustScope,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolRegistry,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import ActorRole, AllowedEvidenceItem, DataScope, PermissionCode


class UnifiedWorkerShiftAttendanceInput(BaseModel):
    """`get_worker_shift_attendance` 的统一输入（SYSTEM_PIPELINE 模式下会剥离 worker_id）。"""

    model_config = ConfigDict(extra="forbid")

    worker_id: str = Field(min_length=1)
    date_from: date
    date_to: date
    site_id: str | None = None

    @model_validator(mode="after")
    def _validate_range(self) -> UnifiedWorkerShiftAttendanceInput:
        if self.date_from > self.date_to:
            raise ValueError("date_from must be less than or equal to date_to")
        return self


class UnifiedWorkerPayoutBreakdownInput(BaseModel):
    """`get_worker_payout_breakdown` 的统一输入（SYSTEM_PIPELINE 模式下会剥离 worker_id）。"""

    model_config = ConfigDict(extra="forbid")

    worker_id: str = Field(min_length=1)
    date_from: date
    date_to: date
    payout_status: PayoutStatusFilter | None = None

    @model_validator(mode="after")
    def _validate_range(self) -> UnifiedWorkerPayoutBreakdownInput:
        if self.date_from > self.date_to:
            raise ValueError("date_from must be less than or equal to date_to")
        return self


class UnifiedWorkerEngagementSummaryInput(BaseModel):
    """`get_worker_engagement_summary` 的统一输入。"""

    model_config = ConfigDict(extra="forbid")

    worker_id: str = Field(min_length=1)


class UnifiedSettlementBatchAuditInput(BaseModel):
    """`get_settlement_batch_audit` 的统一输入（SYSTEM_PIPELINE 模式下会剥离 client_id）。"""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1)
    batch_id: str | None = None


class UnifiedClientComplianceProfileInput(BaseModel):
    """`get_client_compliance_profile` 的统一输入。"""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1)


def _envelope_to_invocation_result(tool_name: str, envelope: ToolEnvelope) -> ToolInvocationResult:
    evidence_items = [
        AllowedEvidenceItem(
            source_type=item.source_type,
            record_id=item.record_id,
            verified_facts=dict(item.verified_facts),
        )
        for item in envelope.evidence_index
    ]
    return ToolInvocationResult(
        ok=True,
        tool_name=tool_name,
        data=envelope.model_dump(mode="json"),
        evidence_items=evidence_items,
        redacted=True,
    )


def _resolve_tool_data_scope(ctx: ToolExecutionContext) -> DataScope | None:
    if ctx.trust_scope == CallerTrustScope.INTERNAL_STAFF:
        return ctx.data_scope
    return None


async def _handle_worker_shift_attendance(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(UnifiedWorkerShiftAttendanceInput, args)
    ledger = WorkerLedgerTools(
        session=session,
        context=WorkerBoundContext(
            worker_id=parsed.worker_id,
            data_scope=_resolve_tool_data_scope(ctx),
        ),
    )
    envelope = await ledger.get_worker_shift_attendance(
        date_from=parsed.date_from,
        date_to=parsed.date_to,
        site_id=parsed.site_id,
    )
    return _envelope_to_invocation_result("get_worker_shift_attendance", envelope)


async def _handle_worker_payout_breakdown(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(UnifiedWorkerPayoutBreakdownInput, args)
    ledger = WorkerLedgerTools(
        session=session,
        context=WorkerBoundContext(
            worker_id=parsed.worker_id,
            data_scope=_resolve_tool_data_scope(ctx),
        ),
    )
    envelope = await ledger.get_worker_payout_breakdown(
        date_from=parsed.date_from,
        date_to=parsed.date_to,
        payout_status=parsed.payout_status,
    )
    return _envelope_to_invocation_result("get_worker_payout_breakdown", envelope)


async def _handle_worker_engagement_summary(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(UnifiedWorkerEngagementSummaryInput, args)
    ledger = WorkerLedgerTools(
        session=session,
        context=WorkerBoundContext(
            worker_id=parsed.worker_id,
            data_scope=_resolve_tool_data_scope(ctx),
        ),
    )
    envelope = await ledger.get_worker_engagement_summary()
    return _envelope_to_invocation_result("get_worker_engagement_summary", envelope)


async def _handle_settlement_batch_audit(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(UnifiedSettlementBatchAuditInput, args)
    ledger = ClientLedgerTools(
        session=session,
        context=ClientBoundContext(
            client_id=parsed.client_id,
            data_scope=_resolve_tool_data_scope(ctx),
        ),
    )
    envelope = await ledger.get_settlement_batch_audit(batch_id=parsed.batch_id)
    return _envelope_to_invocation_result("get_settlement_batch_audit", envelope)


async def _handle_client_compliance_profile(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(UnifiedClientComplianceProfileInput, args)
    ledger = ClientLedgerTools(
        session=session,
        context=ClientBoundContext(
            client_id=parsed.client_id,
            data_scope=_resolve_tool_data_scope(ctx),
        ),
    )
    envelope = await ledger.get_client_compliance_profile(
        include_recent_batches=ctx.work_item_type != "ComplianceReview"
    )
    return _envelope_to_invocation_result("get_client_compliance_profile", envelope)


async def _handle_search_workers(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(InternalSearchWorkersInput, args)
    data_scope = _resolve_tool_data_scope(ctx)
    envelope = await search_workers_read_only(
        session,
        parsed.query,
        data_scope=data_scope,
    )
    if ctx.on_bulk_query is not None:
        raw_items: Any = envelope.data
        result_count = len(cast(list[Any], raw_items)) if isinstance(raw_items, list) else 0
        await ctx.on_bulk_query(
            "search_workers_read_only",
            {"query": parsed.query},
            data_scope.to_summary_dict() if data_scope is not None else {"is_all": True},
            result_count,
        )
    return _envelope_to_invocation_result("search_workers_read_only", envelope)


async def _handle_worker_recent_shifts(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(InternalWorkerRecentShiftsInput, args)
    envelope = await get_worker_recent_shifts_and_payouts(
        session,
        parsed.worker_query,
        days=parsed.days,
        data_scope=_resolve_tool_data_scope(ctx),
    )
    return _envelope_to_invocation_result("get_worker_recent_shifts_and_payouts", envelope)


async def _handle_settlement_batch_summary(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    parsed = cast(InternalSettlementBatchSummaryInput, args)
    data_scope = _resolve_tool_data_scope(ctx)
    envelope = await get_settlement_batch_summary(
        session,
        parsed.query,
        data_scope=data_scope,
    )
    if ctx.on_bulk_query is not None:
        raw_items: Any = envelope.data
        result_count = len(cast(list[Any], raw_items)) if isinstance(raw_items, list) else 0
        await ctx.on_bulk_query(
            "get_settlement_batch_summary",
            {"query": parsed.query},
            data_scope.to_summary_dict() if data_scope is not None else {"is_all": True},
            result_count,
        )
    return _envelope_to_invocation_result("get_settlement_batch_summary", envelope)


async def _handle_high_risk_pending_overview(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    del args
    role = ctx.resolve_actor_role_label() or ActorRole.OPERATOR.value
    envelope = await get_high_risk_pending_overview(
        session,
        staff_role=role,
        staff_permissions=ctx.staff_permissions,
        data_scope=_resolve_tool_data_scope(ctx),
    )
    return _envelope_to_invocation_result("get_high_risk_pending_overview", envelope)


def register_domain_ledger_tools(registry: ToolRegistry) -> None:
    """将全部 9 个 domain_ledger 只读 ToolSpec 注册到统一 ToolRegistry。"""
    both_scopes = frozenset({CallerTrustScope.SYSTEM_PIPELINE, CallerTrustScope.INTERNAL_STAFF})
    internal_only = frozenset({CallerTrustScope.INTERNAL_STAFF})

    specs: tuple[ToolSpec, ...] = (
        ToolSpec(
            name="get_worker_shift_attendance",
            description=(
                "Query a Worker's ShiftRecords (scheduled/approved/overtime hours, "
                "clock-in/out, attendance_status, hourly_rate_cny) within [date_from, date_to]."
            ),
            input_schema=UnifiedWorkerShiftAttendanceInput,
            handler=_handle_worker_shift_attendance,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=both_scopes,
            subject_bound_fields=("worker_id",),
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"ticket", "copilot"}),
        ),
        ToolSpec(
            name="get_worker_payout_breakdown",
            description=(
                "Query a Worker's PayoutItems (base_pay, overtime_pay, deduction_details, "
                "net_amount_cny, payout_status, failure_reason_code) in [date_from, date_to]."
            ),
            input_schema=UnifiedWorkerPayoutBreakdownInput,
            handler=_handle_worker_payout_breakdown,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=both_scopes,
            subject_bound_fields=("worker_id",),
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"ticket", "copilot"}),
        ),
        ToolSpec(
            name="get_worker_engagement_summary",
            description=(
                "Query a Worker's masked engagement summary, bank_card_status, "
                "primary_site, and shift/payout aggregates."
            ),
            input_schema=UnifiedWorkerEngagementSummaryInput,
            handler=_handle_worker_engagement_summary,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=both_scopes,
            subject_bound_fields=("worker_id",),
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"ticket", "copilot"}),
        ),
        ToolSpec(
            name="get_settlement_batch_audit",
            description=(
                "Audit Four-Flow consistency (contract, fulfillment, fund, invoice) "
                "and active formal employee overlaps against ClientEmployeeDirectory."
            ),
            input_schema=UnifiedSettlementBatchAuditInput,
            handler=_handle_settlement_batch_audit,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=both_scopes,
            subject_bound_fields=("client_id",),
            required_permission=PermissionCode.LEDGER_READ.value,
            requires_data_scope_check=True,
            tags=frozenset({"compliance_review", "copilot"}),
        ),
        ToolSpec(
            name="get_client_compliance_profile",
            description=(
                "Query a Client's compliance profile, risk_tier, historical_violation_count, "
                "and Sites. Recent SettlementBatch overview is limited to staff queries."
            ),
            input_schema=UnifiedClientComplianceProfileInput,
            handler=_handle_client_compliance_profile,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=both_scopes,
            subject_bound_fields=("client_id",),
            required_permission=PermissionCode.LEDGER_READ.value,
            requires_data_scope_check=True,
            tags=frozenset({"compliance_review", "compliance_text_review", "copilot"}),
        ),
        ToolSpec(
            name="search_workers_read_only",
            description="Search masked Worker profiles by name, worker_code, or site keyword.",
            input_schema=InternalSearchWorkersInput,
            handler=_handle_search_workers,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=internal_only,
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"copilot", "copilot_free"}),
        ),
        ToolSpec(
            name="get_worker_recent_shifts_and_payouts",
            description=(
                "Inspect a Worker's recent ShiftRecord & PayoutItem facts with anomaly flags."
            ),
            input_schema=InternalWorkerRecentShiftsInput,
            handler=_handle_worker_recent_shifts,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=internal_only,
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"copilot", "copilot_free"}),
        ),
        ToolSpec(
            name="get_settlement_batch_summary",
            description=(
                "Inspect Client SettlementBatch summary, gaps, and employee overlap counts."
            ),
            input_schema=InternalSettlementBatchSummaryInput,
            handler=_handle_settlement_batch_summary,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=internal_only,
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"copilot", "copilot_free"}),
        ),
        ToolSpec(
            name="get_high_risk_pending_overview",
            description="Summarize pending ApprovalRequests prioritized by risk and SLA.",
            input_schema=InternalHighRiskPendingOverviewInput,
            handler=_handle_high_risk_pending_overview,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=internal_only,
            required_permission=PermissionCode.LEDGER_READ.value,
            tags=frozenset({"copilot", "copilot_free"}),
        ),
    )

    for spec in specs:
        registry.register(spec)
    registry.register(CORRECT_SHIFT_RECORD_TOOL)
    registry.register(ADJUST_PAYOUT_ITEM_TOOL)
    registry.register(REQUEUE_FAILED_PAYOUT_TOOL)
    registry.register(DECIDE_SETTLEMENT_BATCH_TOOL)
    registry.register(UPDATE_CLIENT_COMPLIANCE_PROFILE_TOOL)
    registry.register(REVERSE_LEDGER_ADJUSTMENT_TOOL)
