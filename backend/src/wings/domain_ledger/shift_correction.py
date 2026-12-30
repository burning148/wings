"""班次记录更正的预检、目标锁定和台账更新。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, cast

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import SettlementBatch, ShiftRecord
from wings.platform.agent_runtime import (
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

_CORRECTABLE_FIELDS = frozenset(
    {
        "actual_clock_in_at",
        "actual_clock_out_at",
        "approved_hours",
        "overtime_hours",
        "attendance_status",
    }
)
_SHIFT_LOCAL_TIME = timezone(timedelta(hours=8))


class CorrectShiftRecordInput(BaseModel):
    """以白名单字段更正零工的班次记录。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    shift_record_id: str = Field(min_length=1, max_length=64)
    worker_id: str = Field(min_length=1, max_length=64)
    actual_clock_in_at: AwareDatetime | None = None
    actual_clock_out_at: AwareDatetime | None = None
    approved_hours: Decimal | None = Field(default=None, ge=0, max_digits=5, decimal_places=2)
    overtime_hours: Decimal | None = Field(default=None, ge=0, max_digits=5, decimal_places=2)
    attendance_status: (
        Literal["normal", "late", "early_leave", "missing_clock", "absent", "pending_verification"]
        | None
    ) = None
    reason: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_correction(self) -> CorrectShiftRecordInput:
        if not self.model_fields_set & _CORRECTABLE_FIELDS:
            raise ValueError("至少填写一项班次更正内容")
        for name in ("approved_hours", "overtime_hours", "attendance_status"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("核定工时、加班工时和考勤状态不能清空")
        return self


async def _load_shift(
    session: AsyncSession, args: CorrectShiftRecordInput, *, lock: bool = False
) -> ShiftRecord | None:
    query = (
        select(ShiftRecord)
        .where(ShiftRecord.id == args.shift_record_id, ShiftRecord.worker_id == args.worker_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()


async def _lock_shift(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> int | None:
    args = cast(CorrectShiftRecordInput, raw_args)
    shift = await _load_shift(session, args, lock=True)
    if shift is None:
        return None
    if shift.settlement_batch_id:
        await session.execute(
            select(SettlementBatch.id)
            .where(SettlementBatch.id == shift.settlement_batch_id)
            .with_for_update()
        )
    return shift.version


def _shift_values(shift: ShiftRecord) -> dict[str, Any]:
    return {field: getattr(shift, field) for field in sorted(_CORRECTABLE_FIELDS)}


def _proposed_values(shift: ShiftRecord, args: CorrectShiftRecordInput) -> dict[str, Any]:
    return _shift_values(shift) | args.model_dump(
        include=set(_CORRECTABLE_FIELDS), exclude_unset=True
    )


def _format_shift_values(values: dict[str, Any]) -> dict[str, Any]:
    return {
        field: (
            value.isoformat()
            if isinstance(value, datetime)
            else format(value, ".2f")
            if isinstance(value, Decimal)
            else value
        )
        for field, value in values.items()
    }


def _shift_delta(
    shift: ShiftRecord,
    proposed: dict[str, Any],
) -> tuple[Decimal, Decimal, Decimal]:
    approved_delta = cast(Decimal, proposed["approved_hours"]) - shift.approved_hours
    overtime_delta = cast(Decimal, proposed["overtime_hours"]) - shift.overtime_hours
    total_hours = cast(Decimal, proposed["approved_hours"]) + proposed["overtime_hours"]
    payout_delta = shift.hourly_rate_cny * (
        approved_delta * shift.rate_multiplier + overtime_delta * shift.overtime_multiplier
    )
    return (
        approved_delta + overtime_delta,
        total_hours,
        payout_delta.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    )


async def _preflight_shift(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> PreflightOutcome:
    args = cast(CorrectShiftRecordInput, raw_args)
    shift = await _load_shift(session, args)
    if shift is None or (ctx.worker_id and shift.worker_id != ctx.worker_id):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="班次不存在或不属于绑定零工")
    if shift.settlement_batch_id:
        batch_status = await session.scalar(
            select(SettlementBatch.batch_status).where(
                SettlementBatch.id == shift.settlement_batch_id
            )
        )
        if batch_status == "settled":
            return PreflightOutcome(PolicyDecision.DENY, denial_reason="已结清批次的班次无法更正")

    proposed = _proposed_values(shift, args)
    clock_in = proposed["actual_clock_in_at"]
    clock_out = proposed["actual_clock_out_at"]
    if clock_in is not None and clock_out is not None and clock_out <= clock_in:
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="下班打卡必须晚于上班打卡")
    if proposed == _shift_values(shift):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="拟议更正没有改变班次事实")

    delta_hours, total_hours, payout_delta = _shift_delta(shift, proposed)
    age_days = (
        (ctx.as_of or datetime.now(UTC)).astimezone(_SHIFT_LOCAL_TIME).date() - shift.shift_date
    ).days
    flags = tuple(
        flag
        for flag, threshold_exceeded in (
            ("hours_increase_over_4", delta_hours > 4),
            ("total_hours_over_16", total_hours > 16),
            ("backdated_over_7_days", age_days > 7),
        )
        if threshold_exceeded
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
            entity_type="ShiftRecord",
            entity_id=shift.id,
            worker_id=shift.worker_id,
            expected_version=shift.version,
            target_scopes=(LedgerTargetScope(client_id=shift.client_id, site_id=shift.site_id),),
            facts={
                **_format_shift_values(_shift_values(shift)),
                "shift_date": shift.shift_date.isoformat(),
                "hourly_rate_cny": str(shift.hourly_rate_cny),
                "rate_multiplier": str(shift.rate_multiplier),
                "overtime_multiplier": str(shift.overtime_multiplier),
            },
        ),
        preview={"suggested_payout_delta_cny": str(payout_delta)},
    )


async def _correct_shift(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> ToolInvocationResult:
    args = cast(CorrectShiftRecordInput, raw_args)
    shift = await _load_shift(session, args)
    assert shift is not None
    proposed = _proposed_values(shift, args)
    delta_hours, _, payout_delta = _shift_delta(shift, proposed)
    before = _format_shift_values(_shift_values(shift)) | {"version": shift.version}
    for field in _CORRECTABLE_FIELDS & args.model_fields_set:
        setattr(shift, field, proposed[field])
    shift.version += 1
    shift.updated_at = ctx.as_of or datetime.now(UTC)
    return ToolInvocationResult(
        ok=True,
        tool_name="correct_shift_record",
        data={
            "shift_record_id": shift.id,
            "version": shift.version,
            "suggested_payout_delta_cny": str(payout_delta),
        },
        ledger_change=LedgerChange(
            before=before,
            after=_format_shift_values(_shift_values(shift)) | {"version": shift.version},
            delta_hours=str(delta_hours),
            delta_amount_cny=str(payout_delta),
        ),
    )


CORRECT_SHIFT_RECORD_TOOL = ToolSpec(
    name="correct_shift_record",
    action_title="考勤更正",
    description="提出核定工时、加班、考勤状态或打卡时间更正。根据核查证据填写班次记录标识和更正原因。",
    input_schema=CorrectShiftRecordInput,
    handler=_correct_shift,
    side_effect=ToolSideEffect.CONTROLLED_WRITE,
    subject_bound_fields=("worker_id",),
    editable_fields=_CORRECTABLE_FIELDS | {"reason"},
    required_permission=PermissionCode.LEDGER_READ.value,
    tags=frozenset({"ledger_write", "ticket_ledger_write"}),
    preflight_evaluator=_preflight_shift,
    lock_target=_lock_shift,
)
