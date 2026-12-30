"""失败发薪重发（requeue_failed_payout）的预检、行锁与状态重置。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import PayoutItem, SettlementBatch, Worker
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


class RequeueFailedPayoutInput(BaseModel):
    """申请重发打款失败的结算明细（严格禁止传入任何金额字段）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    payout_item_id: str = Field(min_length=1, max_length=64)
    worker_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=256)


async def _load_payout_and_worker(
    session: AsyncSession, args: RequeueFailedPayoutInput, *, lock: bool = False
) -> tuple[PayoutItem, Worker] | None:
    query = (
        select(PayoutItem, Worker)
        .join(Worker, Worker.id == PayoutItem.worker_id)
        .where(PayoutItem.id == args.payout_item_id, PayoutItem.worker_id == args.worker_id)
        .execution_options(populate_existing=True)
    )
    row = (await session.execute(query.with_for_update() if lock else query)).first()
    if row is None:
        return None
    return (row[0], row[1])


async def _lock_failed_payout(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> int | None:
    del ctx
    args = cast(RequeueFailedPayoutInput, raw_args)
    loaded = await _load_payout_and_worker(session, args, lock=True)
    if loaded is None:
        return None
    payout, _ = loaded
    if payout.settlement_batch_id:
        await session.execute(
            select(SettlementBatch.id)
            .where(SettlementBatch.id == payout.settlement_batch_id)
            .with_for_update()
        )
    return payout.version


async def _preflight_requeue_failed_payout(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> PreflightOutcome:
    args = cast(RequeueFailedPayoutInput, raw_args)
    loaded = await _load_payout_and_worker(session, args)
    if loaded is None or (ctx.worker_id and loaded[0].worker_id != ctx.worker_id):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="结算明细不存在或不属于绑定零工")
    payout, worker = loaded
    if payout.settlement_batch_id:
        batch_status = await session.scalar(
            select(SettlementBatch.batch_status).where(
                SettlementBatch.id == payout.settlement_batch_id
            )
        )
        if batch_status == "settled":
            return PreflightOutcome(
                PolicyDecision.DENY,
                denial_reason="已结清批次的结算明细不能发起失败重发",
            )
    if payout.payout_status != "failed":
        return PreflightOutcome(
            PolicyDecision.DENY,
            denial_reason="仅打款失败状态的结算明细允许发起重发",
        )
    if worker.bank_card_status != "verified":
        return PreflightOutcome(
            PolicyDecision.DENY,
            denial_reason="零工银行卡未核验，请先更新并核验银行卡后再发起重发",
        )

    return PreflightOutcome(
        PolicyDecision.REQUIRE_APPROVAL,
        required_permission=PermissionCode.APPROVAL_TICKET_STANDARD.value,
        high_impact_flags=(),
        precondition_snapshot=PreconditionSnapshot(
            entity_type="PayoutItem",
            entity_id=payout.id,
            worker_id=payout.worker_id,
            expected_version=payout.version,
            target_scopes=(LedgerTargetScope(client_id=payout.client_id, site_id=payout.site_id),),
            facts={
                "payout_status": payout.payout_status,
                "failure_reason_code": payout.failure_reason_code or "",
                "bank_card_status": worker.bank_card_status,
                "net_amount_cny": str(payout.net_amount_cny),
            },
        ),
        preview={"next_payout_status": "pending_retry"},
    )


async def _requeue_failed_payout(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> ToolInvocationResult:
    args = cast(RequeueFailedPayoutInput, raw_args)
    loaded = await _load_payout_and_worker(session, args)
    assert loaded is not None
    payout, _ = loaded
    before = {
        "payout_status": payout.payout_status,
        "failure_reason_code": payout.failure_reason_code,
        "failure_reason_detail": payout.failure_reason_detail,
        "version": payout.version,
    }
    payout.payout_status = "pending_retry"
    payout.failure_reason_code = None
    payout.failure_reason_detail = None
    payout.version += 1
    payout.updated_at = ctx.as_of or datetime.now(UTC)
    after = {
        "payout_status": payout.payout_status,
        "failure_reason_code": payout.failure_reason_code,
        "failure_reason_detail": payout.failure_reason_detail,
        "version": payout.version,
    }
    return ToolInvocationResult(
        ok=True,
        tool_name="requeue_failed_payout",
        data={
            "payout_item_id": payout.id,
            "payout_status": payout.payout_status,
            "net_amount_cny": str(payout.net_amount_cny),
            "version": payout.version,
        },
        ledger_change=LedgerChange(before=before, after=after),
    )


REQUEUE_FAILED_PAYOUT_TOOL = ToolSpec(
    name="requeue_failed_payout",
    action_title="失败发薪重发",
    description=(
        "将打款失败且收款银行卡已核验、批次未结清的结算明细置为待重发态并清除旧失败码；"
        "严禁修改任何金额字段。"
    ),
    input_schema=RequeueFailedPayoutInput,
    handler=_requeue_failed_payout,
    side_effect=ToolSideEffect.CONTROLLED_WRITE,
    allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF, CallerTrustScope.SYSTEM_PIPELINE}),
    subject_bound_fields=("worker_id",),
    editable_fields=frozenset({"reason"}),
    required_permission=PermissionCode.LEDGER_READ.value,
    tags=frozenset({"ledger_write", "ticket_ledger_write"}),
    preflight_evaluator=_preflight_requeue_failed_payout,
    lock_target=_lock_failed_payout,
)
