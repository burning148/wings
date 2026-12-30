"""结算批次（SettlementBatch）放行与拦截决策的预检、行锁与状态更新。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import (
    ClientEmployeeDirectory,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
    Worker,
)
from wings.platform.agent_runtime import (
    CallerTrustScope,
    LedgerChange,
    LedgerTargetScope,
    PolicyDecision,
    PreconditionSnapshot,
    PreflightOutcome,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import PermissionCode


class DecideSettlementBatchInput(BaseModel):
    """对用工企业结算批次执行放行（approved）或拦截（blocked）决策。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    batch_id: str = Field(min_length=1, max_length=64)
    client_id: str = Field(min_length=1, max_length=64)
    decision: Literal["approved", "blocked"]
    reason: str = Field(min_length=1, max_length=256)


async def _load_batch(
    session: AsyncSession, args: DecideSettlementBatchInput, *, lock: bool = False
) -> SettlementBatch | None:
    query = (
        select(SettlementBatch)
        .where(
            SettlementBatch.id == args.batch_id,
            SettlementBatch.client_id == args.client_id,
        )
        .execution_options(populate_existing=True)
    )
    return (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()


async def _lock_batch(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> int | None:
    del ctx
    args = cast(DecideSettlementBatchInput, raw_args)
    batch = await _load_batch(session, args, lock=True)
    return batch.version if batch is not None else None


async def _count_active_employee_overlaps(session: AsyncSession, batch: SettlementBatch) -> int:
    """全量统计批次内与用工企业正式在册员工目录重叠的零工人数（不受操作员 DataScope 截断）。"""
    payout_worker_ids = set(
        (
            await session.execute(
                select(PayoutItem.worker_id)
                .where(
                    PayoutItem.settlement_batch_id == batch.id,
                    PayoutItem.client_id == batch.client_id,
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    shift_worker_ids = set(
        (
            await session.execute(
                select(ShiftRecord.worker_id)
                .where(
                    ShiftRecord.settlement_batch_id == batch.id,
                    ShiftRecord.client_id == batch.client_id,
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    batch_worker_ids = sorted(payout_worker_ids | shift_worker_ids)
    if not batch_worker_ids:
        return 0
    overlaps = (
        (
            await session.execute(
                select(ClientEmployeeDirectory.id)
                .join(
                    Worker,
                    Worker.identity_match_key == ClientEmployeeDirectory.identity_match_key,
                )
                .where(
                    ClientEmployeeDirectory.client_id == batch.client_id,
                    ClientEmployeeDirectory.employment_status == "active",
                    Worker.id.in_(batch_worker_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    return len(overlaps)


async def _preflight_decide_batch(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> PreflightOutcome:
    args = cast(DecideSettlementBatchInput, raw_args)
    batch = await _load_batch(session, args)
    if batch is None or (ctx.client_id and batch.client_id != ctx.client_id):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="结算批次不存在或不属于绑定企业")
    if batch.batch_status == "settled":
        return PreflightOutcome(
            PolicyDecision.DENY,
            denial_reason="已结清结算批次无法更改放行或拦截决策",
        )

    overlap_count = await _count_active_employee_overlaps(session, batch)
    if args.decision == "approved":
        gaps: list[str] = []
        if not batch.contract_signed:
            gaps.append("合同未签署")
        if not batch.fulfillment_records_complete:
            gaps.append("履约记录不完整")
        if not batch.fund_flow_matched:
            gaps.append("资金流未匹配")
        if overlap_count > 0:
            gaps.append(f"存在 {overlap_count} 名在册员工重叠")
        if gaps:
            return PreflightOutcome(
                PolicyDecision.DENY,
                denial_reason="结算批次未满足放行条件：" + "、".join(gaps),
            )

    return PreflightOutcome(
        PolicyDecision.REQUIRE_APPROVAL,
        required_permission=PermissionCode.APPROVAL_RISK_HIGH.value,
        high_impact_flags=("settlement_batch_decision",),
        precondition_snapshot=PreconditionSnapshot(
            entity_type="SettlementBatch",
            entity_id=batch.id,
            expected_version=batch.version,
            target_scopes=(LedgerTargetScope(client_id=batch.client_id, site_id=batch.site_id),),
            facts={
                "batch_code": batch.batch_code,
                "batch_status": batch.batch_status,
                "contract_signed": batch.contract_signed,
                "fulfillment_records_complete": batch.fulfillment_records_complete,
                "fund_flow_matched": batch.fund_flow_matched,
                "active_employee_overlap_count": overlap_count,
                "total_amount_cny": str(batch.total_amount_cny),
            },
        ),
        preview={"decision": args.decision},
    )


async def _decide_batch(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> ToolInvocationResult:
    args = cast(DecideSettlementBatchInput, raw_args)
    batch = await _load_batch(session, args)
    assert batch is not None
    before = {
        "batch_status": batch.batch_status,
        "version": batch.version,
    }
    batch.batch_status = args.decision
    batch.version += 1
    batch.updated_at = ctx.as_of or datetime.now(UTC)
    after = {
        "batch_status": batch.batch_status,
        "version": batch.version,
    }
    return ToolInvocationResult(
        ok=True,
        tool_name="decide_settlement_batch",
        data={
            "batch_id": batch.id,
            "batch_code": batch.batch_code,
            "decision": args.decision,
            "batch_status": batch.batch_status,
            "version": batch.version,
        },
        ledger_change=LedgerChange(before=before, after=after),
    )


DECIDE_SETTLEMENT_BATCH_TOOL = ToolSpec(
    name="decide_settlement_batch",
    action_title="结算批次放行与拦截",
    description=(
        "对未结清的结算批次执行放行（approved）或拦截（blocked）决策。"
        "放行前强制校验合同已签、履约记录完整、资金流匹配且无在册员工重叠。"
    ),
    input_schema=DecideSettlementBatchInput,
    handler=_decide_batch,
    side_effect=ToolSideEffect.CONTROLLED_WRITE,
    allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF, CallerTrustScope.SYSTEM_PIPELINE}),
    subject_bound_fields=("client_id",),
    editable_fields=frozenset({"decision", "reason"}),
    required_permission=PermissionCode.LEDGER_READ.value,
    tags=frozenset({"ledger_write", "compliance_ledger_write"}),
    preflight_evaluator=_preflight_decide_batch,
    lock_target=_lock_batch,
)
