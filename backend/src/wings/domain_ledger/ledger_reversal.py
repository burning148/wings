"""历史台账变更冲正（reverse_ledger_adjustment）的预检、行锁、还原与反向红字写入。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import (
    LedgerAdjustment,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
)
from wings.platform.agent_runtime import (
    CallerTrustScope,
    LedgerAuditRecordView,
    LedgerChange,
    LedgerTargetScope,
    PolicyDecision,
    PreconditionSnapshot,
    PreflightOutcome,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolSideEffect,
    ToolSpec,
    find_ledger_write_audit_event,
    has_audit_event_reversal,
)
from wings.shared import IdempotencyConflictError, PermissionCode

_REVERSIBLE_ENTITIES = frozenset({"ShiftRecord", "PayoutItem"})
_SHIFT_DECIMAL_FIELDS = frozenset({"approved_hours", "overtime_hours"})
_SHIFT_DATETIME_FIELDS = frozenset({"actual_clock_in_at", "actual_clock_out_at"})
_PAYOUT_DECIMAL_FIELDS = frozenset(
    {
        "base_pay_cny",
        "overtime_pay_cny",
        "gross_amount_cny",
        "deduction_amount_cny",
        "net_amount_cny",
    }
)


class ReverseLedgerAdjustmentInput(BaseModel):
    """按原审计事件 ID 或原台账调整记录 ID 发起历史变更冲正（仅限内部员工）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    original_audit_event_id: str | None = Field(default=None, max_length=64)
    original_adjustment_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _require_target(self) -> ReverseLedgerAdjustmentInput:
        if not (self.original_audit_event_id or "").strip() and not (
            self.original_adjustment_id or ""
        ).strip():
            raise ValueError("必须提供 original_audit_event_id 或 original_adjustment_id 之一")
        return self


def _to_decimal_or_none(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))


async def _load_entity(
    session: AsyncSession,
    entity_type: str,
    entity_id: str,
    *,
    lock: bool = False,
) -> ShiftRecord | PayoutItem | None:
    if entity_type == "ShiftRecord":
        q_shift = (
            select(ShiftRecord)
            .where(ShiftRecord.id == entity_id)
            .execution_options(populate_existing=True)
        )
        return (
            await session.execute(q_shift.with_for_update() if lock else q_shift)
        ).scalar_one_or_none()
    if entity_type == "PayoutItem":
        q_payout = (
            select(PayoutItem)
            .where(PayoutItem.id == entity_id)
            .execution_options(populate_existing=True)
        )
        return (
            await session.execute(q_payout.with_for_update() if lock else q_payout)
        ).scalar_one_or_none()
    return None


async def _resolve_targets(
    session: AsyncSession,
    args: ReverseLedgerAdjustmentInput,
    *,
    lock: bool = False,
) -> tuple[
    LedgerAuditRecordView | None,
    LedgerAdjustment | None,
    ShiftRecord | PayoutItem | None,
    str | None,
]:
    """统一解析冲正目标对应的原审计事件、原调整记录与底层台账实体。"""
    orig_audit: LedgerAuditRecordView | None = None
    orig_adj: LedgerAdjustment | None = None

    if args.original_audit_event_id:
        orig_audit = await find_ledger_write_audit_event(
            session, args.original_audit_event_id, lock=lock
        )
        if orig_audit is None:
            return None, None, None, "未找到对应的原台账写入审计事件"
        if orig_audit.entity_type not in _REVERSIBLE_ENTITIES:
            return (
                orig_audit,
                None,
                None,
                "结算批次与用工企业变更不支持红字冲正，请使用对应正向工具纠偏",
            )
        audit_adj_id = orig_audit.payload.get("adjustment_id")
        if (
            args.original_adjustment_id
            and isinstance(audit_adj_id, str)
            and audit_adj_id != args.original_adjustment_id
        ):
            return None, None, None, "原审计事件与原台账调整记录不匹配"
        lookup_adj_id = args.original_adjustment_id or (
            audit_adj_id if isinstance(audit_adj_id, str) and audit_adj_id else None
        )
        if lookup_adj_id:
            q_adj = (
                select(LedgerAdjustment)
                .where(LedgerAdjustment.id == lookup_adj_id)
                .execution_options(populate_existing=True)
            )
            orig_adj = (
                await session.execute(q_adj.with_for_update() if lock else q_adj)
            ).scalar_one_or_none()
            if orig_adj is None:
                return orig_audit, None, None, "未找到对应的原台账调整记录"
            if (
                orig_adj.target_entity_type != orig_audit.entity_type
                or orig_adj.target_entity_id != orig_audit.entity_id
            ):
                return None, None, None, "原审计事件与原台账调整记录不匹配"
    elif args.original_adjustment_id:
        q_adj = (
            select(LedgerAdjustment)
            .where(LedgerAdjustment.id == args.original_adjustment_id)
            .execution_options(populate_existing=True)
        )
        orig_adj = (
            await session.execute(q_adj.with_for_update() if lock else q_adj)
        ).scalar_one_or_none()
        if orig_adj is None:
            return None, None, None, "未找到对应的原台账调整记录"
        if orig_adj.audit_event_id:
            orig_audit = await find_ledger_write_audit_event(
                session, orig_adj.audit_event_id, lock=lock
            )

    if orig_adj is not None:
        entity_type = orig_adj.target_entity_type
        entity_id = orig_adj.target_entity_id
    elif orig_audit is not None:
        entity_type = orig_audit.entity_type
        entity_id = orig_audit.entity_id
    else:
        return None, None, None, "未找到可冲正的原记录"

    entity = await _load_entity(session, entity_type, entity_id, lock=lock)
    if entity is None:
        return orig_audit, orig_adj, None, "原台账实体记录不存在"
    if lock and entity.settlement_batch_id:
        await session.execute(
            select(SettlementBatch.id)
            .where(SettlementBatch.id == entity.settlement_batch_id)
            .with_for_update()
        )
    return orig_audit, orig_adj, entity, None


async def _is_already_reversed(
    session: AsyncSession,
    *,
    orig_audit: LedgerAuditRecordView | None,
    orig_adj: LedgerAdjustment | None,
) -> bool:
    if orig_adj is not None:
        existing_adj = await session.scalar(
            select(LedgerAdjustment.id)
            .where(LedgerAdjustment.reversal_of_adjustment_id == orig_adj.id)
            .limit(1)
        )
        if existing_adj is not None:
            return True
    if orig_audit is not None:
        existing_audit_adj = await session.scalar(
            select(LedgerAdjustment.id)
            .where(LedgerAdjustment.reversal_of_audit_event_id == orig_audit.id)
            .limit(1)
        )
        if existing_audit_adj is not None:
            return True
        if await has_audit_event_reversal(session, orig_audit.id):
            return True
    if orig_adj is not None and orig_adj.audit_event_id:
        existing_linked = await session.scalar(
            select(LedgerAdjustment.id)
            .where(LedgerAdjustment.reversal_of_audit_event_id == orig_adj.audit_event_id)
            .limit(1)
        )
        if existing_linked is not None:
            return True
        if await has_audit_event_reversal(session, orig_adj.audit_event_id):
            return True
    return False


async def _determine_mode(
    session: AsyncSession,
    *,
    orig_audit: LedgerAuditRecordView | None,
    orig_adj: LedgerAdjustment | None,
    entity: ShiftRecord | PayoutItem,
) -> Literal["in_place_restore", "append_only"]:
    if orig_adj is not None or orig_audit is None:
        return "append_only"
    batch_status: str | None = None
    if entity.settlement_batch_id:
        batch_status = await session.scalar(
            select(SettlementBatch.batch_status).where(
                SettlementBatch.id == entity.settlement_batch_id
            )
        )
    if batch_status == "settled":
        return "append_only"
    if isinstance(entity, PayoutItem) and entity.payout_status == "paid":
        return "append_only"

    field_diff = orig_audit.payload.get("field_diff")
    if not isinstance(field_diff, dict):
        return "append_only"
    diff_map = cast(dict[str, Any], field_diff)
    ver_diff = diff_map.get("version")
    after_version = (
        cast(dict[str, Any], ver_diff).get("after") if isinstance(ver_diff, dict) else None
    )
    if isinstance(after_version, int) and entity.version == after_version:
        return "in_place_restore"
    return "append_only"


async def _lock_reversal_target(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> int | None:
    del ctx
    args = cast(ReverseLedgerAdjustmentInput, raw_args)
    _, _, entity, err = await _resolve_targets(session, args, lock=True)
    if err is not None or entity is None:
        return None
    return entity.version


async def _preflight_reverse_ledger(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> PreflightOutcome:
    del ctx
    args = cast(ReverseLedgerAdjustmentInput, raw_args)
    orig_audit, orig_adj, entity, err = await _resolve_targets(session, args, lock=False)
    if err is not None or entity is None:
        return PreflightOutcome(PolicyDecision.DENY, denial_reason=err or "原台账记录不存在")

    if orig_audit is not None and (
        orig_audit.payload.get("reversal_of_audit_event_id")
        or orig_audit.payload.get("reversal_of_adjustment_id")
    ):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="冲正记录本身不支持再次冲正")
    if orig_adj is not None and (
        orig_adj.reversal_of_audit_event_id or orig_adj.reversal_of_adjustment_id
    ):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="冲正记录本身不支持再次冲正")

    if await _is_already_reversed(session, orig_audit=orig_audit, orig_adj=orig_adj):
        return PreflightOutcome(
            PolicyDecision.DENY, denial_reason="原台账变更已被冲正，不可重复冲正"
        )

    mode = await _determine_mode(session, orig_audit=orig_audit, orig_adj=orig_adj, entity=entity)
    entity_type = "ShiftRecord" if isinstance(entity, ShiftRecord) else "PayoutItem"
    return PreflightOutcome(
        PolicyDecision.REQUIRE_APPROVAL,
        required_permission=PermissionCode.APPROVAL_LEDGER_WRITE.value,
        high_impact_flags=("ledger_reversal",),
        precondition_snapshot=PreconditionSnapshot(
            entity_type=entity_type,
            entity_id=entity.id,
            worker_id=entity.worker_id,
            expected_version=entity.version,
            target_scopes=(LedgerTargetScope(client_id=entity.client_id, site_id=entity.site_id),),
            facts={
                "target_entity_type": entity_type,
                "target_entity_id": entity.id,
                "original_audit_event_id": orig_audit.id if orig_audit is not None else "",
                "original_adjustment_id": orig_adj.id if orig_adj is not None else "",
                "reversal_mode": mode,
                "current_version": entity.version,
            },
        ),
        preview={"reversal_mode": mode},
    )


def _restore_entity_from_diff(
    entity: ShiftRecord | PayoutItem,
    field_diff: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    before_state: dict[str, Any] = {"version": entity.version}
    after_state: dict[str, Any] = {}
    for field_name, raw_pair in field_diff.items():
        if field_name in ("version", "write_mode", "adjustment_id", "projected_net_amount_cny"):
            continue
        if not isinstance(raw_pair, dict) or "before" not in raw_pair:
            continue
        pair = cast(dict[str, Any], raw_pair)
        old_val = pair["before"]
        before_state[field_name] = getattr(entity, field_name, None)
        if isinstance(entity, ShiftRecord):
            if field_name in _SHIFT_DECIMAL_FIELDS:
                dec = _to_decimal_or_none(old_val)
                if dec is not None:
                    setattr(entity, field_name, dec)
            elif field_name in _SHIFT_DATETIME_FIELDS:
                setattr(entity, field_name, _parse_iso_datetime(old_val))
            elif hasattr(entity, field_name):
                setattr(entity, field_name, old_val)
        else:
            if field_name in _PAYOUT_DECIMAL_FIELDS:
                dec = _to_decimal_or_none(old_val)
                if dec is not None:
                    setattr(entity, field_name, dec)
            elif hasattr(entity, field_name):
                setattr(entity, field_name, old_val)
        cur = getattr(entity, field_name, None)
        after_state[field_name] = (
            cur.isoformat()
            if isinstance(cur, datetime)
            else str(cur)
            if isinstance(cur, Decimal)
            else cur
        )
        prev = before_state[field_name]
        before_state[field_name] = (
            prev.isoformat()
            if isinstance(prev, datetime)
            else str(prev)
            if isinstance(prev, Decimal)
            else prev
        )
    return before_state, after_state


async def _reverse_ledger(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> ToolInvocationResult:
    args = cast(ReverseLedgerAdjustmentInput, raw_args)
    assert ctx.proposal_id is not None
    orig_audit, orig_adj, entity, err = await _resolve_targets(session, args, lock=False)
    assert err is None and entity is not None

    mode = await _determine_mode(session, orig_audit=orig_audit, orig_adj=orig_adj, entity=entity)
    entity_type = "ShiftRecord" if isinstance(entity, ShiftRecord) else "PayoutItem"
    now = ctx.as_of or datetime.now(UTC)
    rev_audit_id = orig_audit.id if orig_audit is not None else (
        orig_adj.audit_event_id if orig_adj is not None else None
    )
    rev_adj_id = orig_adj.id if orig_adj is not None else None

    if mode == "in_place_restore":
        assert orig_audit is not None
        field_diff = cast(dict[str, Any], orig_audit.payload.get("field_diff") or {})
        before_state, after_state = _restore_entity_from_diff(entity, field_diff)
        entity.version += 1
        entity.updated_at = now
        after_state["version"] = entity.version
        return ToolInvocationResult(
            ok=True,
            tool_name="reverse_ledger_adjustment",
            data={
                "target_entity_type": entity_type,
                "target_entity_id": entity.id,
                "reversal_mode": "in_place_restore",
                "version": entity.version,
                "reversal_of_audit_event_id": rev_audit_id,
                "reversal_of_adjustment_id": rev_adj_id,
            },
            ledger_change=LedgerChange(
                before=before_state,
                after=after_state,
                reversal_of_audit_event_id=rev_audit_id,
                reversal_of_adjustment_id=rev_adj_id,
            ),
        )

    if orig_adj is not None:
        delta_hours = -orig_adj.delta_hours if orig_adj.delta_hours is not None else None
        delta_amount = -orig_adj.delta_amount_cny
    else:
        assert orig_audit is not None
        raw_dh = _to_decimal_or_none(orig_audit.payload.get("delta_hours"))
        raw_da = _to_decimal_or_none(orig_audit.payload.get("delta_amount_cny"))
        delta_hours = -raw_dh if raw_dh is not None else None
        delta_amount = -raw_da if raw_da is not None else Decimal("0.00")

    reversal_adj = LedgerAdjustment(
        id=f"ADJ-{uuid.uuid4().hex[:12]}",
        target_entity_type=entity_type,
        target_entity_id=entity.id,
        worker_id=entity.worker_id,
        client_id=entity.client_id,
        site_id=entity.site_id,
        settlement_batch_id=entity.settlement_batch_id,
        adjustment_type="reversal",
        delta_hours=delta_hours,
        delta_amount_cny=delta_amount,
        deduction_category=None,
        reason=args.reason,
        proposal_id=ctx.proposal_id,
        approval_request_id=ctx.approval_request_id,
        source_work_item_type=ctx.work_item_type,
        source_work_item_id=ctx.work_item_id,
        source_thread_id=ctx.thread_id,
        audit_event_id=ctx.audit_event_id,
        reversal_of_audit_event_id=rev_audit_id,
        reversal_of_adjustment_id=rev_adj_id,
        created_by_staff_id=ctx.staff_account_id,
        created_at=now,
    )
    try:
        async with session.begin_nested():
            session.add(reversal_adj)
            await session.flush()
    except IntegrityError as exc:
        raise IdempotencyConflictError("原台账变更已被冲正，不可重复冲正") from exc

    before_state = {"version": entity.version, "reversal_mode": "append_only"}
    after_state = before_state | {
        "adjustment_id": reversal_adj.id,
        "delta_hours": str(delta_hours) if delta_hours is not None else None,
        "delta_amount_cny": str(delta_amount),
    }
    return ToolInvocationResult(
        ok=True,
        tool_name="reverse_ledger_adjustment",
        data={
            "target_entity_type": entity_type,
            "target_entity_id": entity.id,
            "reversal_mode": "append_only",
            "adjustment_id": reversal_adj.id,
            "delta_hours": str(delta_hours) if delta_hours is not None else None,
            "delta_amount_cny": str(delta_amount),
            "version": entity.version,
            "reversal_of_audit_event_id": rev_audit_id,
            "reversal_of_adjustment_id": rev_adj_id,
        },
        ledger_change=LedgerChange(
            before=before_state,
            after=after_state,
            delta_hours=str(delta_hours) if delta_hours is not None else None,
            delta_amount_cny=str(delta_amount),
            adjustment_id=reversal_adj.id,
            reversal_of_audit_event_id=rev_audit_id,
            reversal_of_adjustment_id=rev_adj_id,
        ),
    )


REVERSE_LEDGER_ADJUSTMENT_TOOL = ToolSpec(
    name="reverse_ledger_adjustment",
    action_title="历史台账变更冲正",
    description=(
        "对班次记录或结算明细的历史变更或台账调整记录执行冲正。"
        "未结清且版本连续的原地变更恢复原快照；已结清、叠改或调整记录则追加反向红字。"
    ),
    input_schema=ReverseLedgerAdjustmentInput,
    handler=_reverse_ledger,
    side_effect=ToolSideEffect.CONTROLLED_WRITE,
    allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF}),
    editable_fields=frozenset({"reason"}),
    required_permission=PermissionCode.LEDGER_READ.value,
    tags=frozenset({"ledger_write"}),
    preflight_evaluator=_preflight_reverse_ledger,
    lock_target=_lock_reversal_target,
)
