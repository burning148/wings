"""结算明细（PayoutItem）调账的预检、目标锁定、原地重算与追加式账本写入。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import LedgerAdjustment, PayoutItem, SettlementBatch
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

AdjustmentTypeLiteral = Literal[
    "base_pay_supplement",
    "overtime_supplement",
    "bonus_supplement",
    "deduction",
    "deduction_refund",
    "other_adjustment",
]

_MAX_ABS_DELTA_CNY = Decimal("5000.00")
_HIGH_IMPACT_ABS_DELTA_CNY = Decimal("500.00")
_TWO_PLACES = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


class AdjustPayoutItemInput(BaseModel):
    """以确定性差额调整零工结算明细（禁止直接传入应发总额或实发净额）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    payout_item_id: str = Field(min_length=1, max_length=64)
    worker_id: str = Field(min_length=1, max_length=64)
    adjustment_type: AdjustmentTypeLiteral
    delta_amount_cny: Decimal = Field(max_digits=12, decimal_places=2)
    deduction_category: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _validate_deduction_sign(self) -> AdjustPayoutItemInput:
        if self.adjustment_type == "deduction" and self.delta_amount_cny >= 0:
            raise ValueError("扣款类型调账的差额金额必须为负数")
        if self.adjustment_type != "deduction" and self.delta_amount_cny <= 0:
            raise ValueError("补差、退扣款及其他正向调账金额必须为正数，扣款请选用 deduction 类型")
        return self


async def _load_payout(
    session: AsyncSession, args: AdjustPayoutItemInput, *, lock: bool = False
) -> PayoutItem | None:
    query = (
        select(PayoutItem)
        .where(PayoutItem.id == args.payout_item_id, PayoutItem.worker_id == args.worker_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()


async def _lock_payout(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> int | None:
    del ctx
    args = cast(AdjustPayoutItemInput, raw_args)
    payout = await _load_payout(session, args, lock=True)
    if payout is None:
        return None
    if payout.settlement_batch_id:
        await session.execute(
            select(SettlementBatch.id)
            .where(SettlementBatch.id == payout.settlement_batch_id)
            .with_for_update()
        )
    return payout.version


async def _load_batch_status(session: AsyncSession, payout: PayoutItem) -> str | None:
    if not payout.settlement_batch_id:
        return None
    return await session.scalar(
        select(SettlementBatch.batch_status).where(
            SettlementBatch.id == payout.settlement_batch_id
        )
    )


async def _sum_existing_adjustments(session: AsyncSession, payout_id: str) -> Decimal:
    total = await session.scalar(
        select(func.coalesce(func.sum(LedgerAdjustment.delta_amount_cny), Decimal("0.00"))).where(
            LedgerAdjustment.target_entity_type == "PayoutItem",
            LedgerAdjustment.target_entity_id == payout_id,
        )
    )
    return _q2(Decimal(total or 0))


def compute_in_place_payout_amounts(
    payout: PayoutItem,
    *,
    adjustment_type: AdjustmentTypeLiteral,
    delta_amount_cny: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """按确定性公式计算原地调账后的基础/加班/应发/扣款/实发金额。"""
    delta = _q2(delta_amount_cny)
    new_base = _q2(payout.base_pay_cny)
    new_overtime = _q2(payout.overtime_pay_cny)
    new_deduction = _q2(payout.deduction_amount_cny)

    if delta > 0:
        if adjustment_type == "overtime_supplement":
            new_overtime = _q2(new_overtime + delta)
        elif adjustment_type == "deduction_refund":
            refund_from_ded = min(new_deduction, delta)
            new_deduction = _q2(new_deduction - refund_from_ded)
            remainder = _q2(delta - refund_from_ded)
            if remainder > 0:
                new_base = _q2(new_base + remainder)
        else:
            new_base = _q2(new_base + delta)
    else:
        new_deduction = _q2(new_deduction + abs(delta))

    new_gross = _q2(new_base + new_overtime)
    new_net = _q2(new_gross - new_deduction)
    return new_base, new_overtime, new_gross, new_deduction, new_net


def _payout_amounts_dict(payout: PayoutItem) -> dict[str, Any]:
    return {
        "base_pay_cny": str(_q2(payout.base_pay_cny)),
        "overtime_pay_cny": str(_q2(payout.overtime_pay_cny)),
        "gross_amount_cny": str(_q2(payout.gross_amount_cny)),
        "deduction_amount_cny": str(_q2(payout.deduction_amount_cny)),
        "net_amount_cny": str(_q2(payout.net_amount_cny)),
        "payout_status": payout.payout_status,
        "version": payout.version,
    }


async def _preflight_adjust_payout(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> PreflightOutcome:
    args = cast(AdjustPayoutItemInput, raw_args)
    payout = await _load_payout(session, args)
    if payout is None or (ctx.worker_id and payout.worker_id != ctx.worker_id):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="结算明细不存在或不属于绑定零工")

    delta = _q2(args.delta_amount_cny)
    if delta == Decimal("0.00"):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="调账金额不能为 0")
    if abs(delta) > _MAX_ABS_DELTA_CNY:
        return PreflightOutcome(
            PolicyDecision.DENY,
            denial_reason="单笔调账绝对金额超过 ¥5,000 上限，请转人工接管",
        )

    batch_status = await _load_batch_status(session, payout)
    is_append_only = payout.payout_status == "paid" or batch_status == "settled"
    write_mode = "append_only" if is_append_only else "in_place"

    if is_append_only:
        existing_delta_sum = await _sum_existing_adjustments(session, payout.id)
        projected_net = _q2(payout.net_amount_cny + existing_delta_sum + delta)
        if projected_net < Decimal("0.00"):
            return PreflightOutcome(
                PolicyDecision.DENY,
                denial_reason="调账后累计实发净额不能为负",
            )
    else:
        _, _, _, _, projected_net = compute_in_place_payout_amounts(
            payout,
            adjustment_type=args.adjustment_type,
            delta_amount_cny=delta,
        )
        if projected_net < Decimal("0.00"):
            return PreflightOutcome(
                PolicyDecision.DENY,
                denial_reason="调账后实发净额不能为负",
            )

    flags = tuple(
        flag
        for flag, hit in (
            ("amount_over_500", abs(delta) > _HIGH_IMPACT_ABS_DELTA_CNY),
            ("paid_or_settled_adjustment", is_append_only),
            ("negative_deduction_adjustment", delta < Decimal("0.00")),
        )
        if hit
    )
    return PreflightOutcome(
        PolicyDecision.REQUIRE_APPROVAL,
        required_permission=(
            PermissionCode.APPROVAL_LEDGER_WRITE.value
            if flags
            else PermissionCode.APPROVAL_TICKET_STANDARD.value
        ),
        high_impact_flags=flags,
        precondition_snapshot=PreconditionSnapshot(
            entity_type="PayoutItem",
            entity_id=payout.id,
            worker_id=payout.worker_id,
            expected_version=payout.version,
            target_scopes=(LedgerTargetScope(client_id=payout.client_id, site_id=payout.site_id),),
            facts={
                "base_pay_cny": str(_q2(payout.base_pay_cny)),
                "overtime_pay_cny": str(_q2(payout.overtime_pay_cny)),
                "gross_amount_cny": str(_q2(payout.gross_amount_cny)),
                "deduction_amount_cny": str(_q2(payout.deduction_amount_cny)),
                "net_amount_cny": str(_q2(payout.net_amount_cny)),
                "payout_status": payout.payout_status,
                "batch_status": batch_status or "unbatched",
                "write_mode": write_mode,
            },
        ),
        preview={
            "write_mode": write_mode,
            "projected_net_amount_cny": str(projected_net),
        },
    )


async def _adjust_payout(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> ToolInvocationResult:
    args = cast(AdjustPayoutItemInput, raw_args)
    payout = await _load_payout(session, args)
    assert payout is not None
    assert ctx.proposal_id is not None

    delta = _q2(args.delta_amount_cny)
    batch_status = await _load_batch_status(session, payout)
    is_append_only = payout.payout_status == "paid" or batch_status == "settled"
    now = ctx.as_of or datetime.now(UTC)

    if is_append_only:
        existing_delta_sum = await _sum_existing_adjustments(session, payout.id)
        projected_net = _q2(payout.net_amount_cny + existing_delta_sum + delta)
        adjustment = LedgerAdjustment(
            id=f"ADJ-{uuid.uuid4().hex[:12]}",
            target_entity_type="PayoutItem",
            target_entity_id=payout.id,
            worker_id=payout.worker_id,
            client_id=payout.client_id,
            site_id=payout.site_id,
            settlement_batch_id=payout.settlement_batch_id,
            adjustment_type=args.adjustment_type,
            delta_hours=None,
            delta_amount_cny=delta,
            deduction_category=args.deduction_category,
            reason=args.reason,
            proposal_id=ctx.proposal_id,
            approval_request_id=ctx.approval_request_id,
            source_work_item_type=ctx.work_item_type,
            source_work_item_id=ctx.work_item_id,
            source_thread_id=ctx.thread_id,
            audit_event_id=ctx.audit_event_id,
            created_by_staff_id=ctx.staff_account_id,
            created_at=now,
        )
        session.add(adjustment)
        await session.flush()
        before_snapshot = _payout_amounts_dict(payout) | {"write_mode": "append_only"}
        after_snapshot = before_snapshot | {
            "adjustment_id": adjustment.id,
            "delta_amount_cny": str(delta),
            "projected_net_amount_cny": str(projected_net),
        }
        return ToolInvocationResult(
            ok=True,
            tool_name="adjust_payout_item",
            data={
                "payout_item_id": payout.id,
                "write_mode": "append_only",
                "adjustment_id": adjustment.id,
                "delta_amount_cny": str(delta),
                "version": payout.version,
                "projected_net_amount_cny": str(projected_net),
            },
            ledger_change=LedgerChange(
                before=before_snapshot,
                after=after_snapshot,
                delta_amount_cny=str(delta),
                adjustment_id=adjustment.id,
            ),
        )

    before_snapshot = _payout_amounts_dict(payout) | {"write_mode": "in_place"}
    new_base, new_overtime, new_gross, new_deduction, new_net = compute_in_place_payout_amounts(
        payout,
        adjustment_type=args.adjustment_type,
        delta_amount_cny=delta,
    )
    payout.base_pay_cny = new_base
    payout.overtime_pay_cny = new_overtime
    payout.gross_amount_cny = new_gross
    payout.deduction_amount_cny = new_deduction
    payout.net_amount_cny = new_net
    if delta < Decimal("0.00"):
        details = list(payout.deduction_details or [])
        details.append(
            {
                "reason_code": args.deduction_category or "CONTROLLED_DEDUCTION",
                "category": args.deduction_category or "other",
                "amount_cny": float(abs(delta)),
                "reason": args.reason,
                "proposal_id": ctx.proposal_id,
                "is_compliant_category": True,
            }
        )
        payout.deduction_details = details
    payout.version += 1
    payout.updated_at = now
    after_snapshot = _payout_amounts_dict(payout) | {"write_mode": "in_place"}
    return ToolInvocationResult(
        ok=True,
        tool_name="adjust_payout_item",
        data={
            "payout_item_id": payout.id,
            "write_mode": "in_place",
            "delta_amount_cny": str(delta),
            "version": payout.version,
            "base_pay_cny": str(new_base),
            "overtime_pay_cny": str(new_overtime),
            "gross_amount_cny": str(new_gross),
            "deduction_amount_cny": str(new_deduction),
            "net_amount_cny": str(new_net),
            "projected_net_amount_cny": str(new_net),
        },
        ledger_change=LedgerChange(
            before=before_snapshot,
            after=after_snapshot,
            delta_amount_cny=str(delta),
        ),
    )


ADJUST_PAYOUT_ITEM_TOOL = ToolSpec(
    name="adjust_payout_item",
    action_title="结算明细调账",
    description=(
        "对零工结算明细执行补差、退扣款或合规扣款调账。"
        "未发薪且未结清记录按确定性公式原地重算；已发薪或已结清记录保留原行并追加台账调整记录。"
    ),
    input_schema=AdjustPayoutItemInput,
    handler=_adjust_payout,
    side_effect=ToolSideEffect.CONTROLLED_WRITE,
    allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF, CallerTrustScope.SYSTEM_PIPELINE}),
    subject_bound_fields=("worker_id",),
    editable_fields=frozenset(
        {"adjustment_type", "delta_amount_cny", "deduction_category", "reason"}
    ),
    required_permission=PermissionCode.LEDGER_READ.value,
    tags=frozenset({"ledger_write", "ticket_ledger_write"}),
    preflight_evaluator=_preflight_adjust_payout,
    lock_target=_lock_payout,
)
