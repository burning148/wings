"""5 个粗粒度、100% 只读且主体绑定的 domain_ledger 查询工具（ADR-0004）。

通过结构设计强制保证以下安全不变量：
1. 绑定上下文（`WorkerBoundContext`、`ClientBoundContext`）确定性注入 `worker_id` /
   `client_id`，LLM 工具 Schema 与方法签名绝不接收主体标识符。
2. 每个工具均返回携带 `evidence_index` 的统一 `ToolEnvelope`，空查询时显式返回
   `empty_reason="no_records_in_range"`。
3. 工具输出仅暴露严格掩码后的身份字段（`worker_code`、`masked_name`、
   `masked_phone`、`masked_bank_card`），并经过 `PiiRedactor` 纵深脱敏清洗。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.data_scope import build_data_scope_clause
from wings.domain_ledger.models import (
    Client,
    ClientEmployeeDirectory,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
    Site,
    Worker,
)
from wings.shared import DataScope, DomainValidationError, EvidenceSourceType, PiiRedactor

PayoutStatusFilter = Literal[
    "pending_settlement", "processing", "pending_retry", "paid", "failed"
]
VerifiedFactValue = str | int | float | bool

_APPROVED_INVOICE_KEYWORDS: tuple[str, ...] = ("灵活用工", "人力", "外包服务")


def _dec_to_float(value: Decimal) -> float:
    return float(value)


dec_to_float = _dec_to_float


def _iso_dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


iso_dt = _iso_dt


@dataclass(frozen=True)
class WorkerBoundContext:
    """面向服务工单（Ticket）流只读工具的确定性运行时主体上下文。"""

    worker_id: str
    as_of: datetime | None = None
    data_scope: DataScope | None = None

    def __post_init__(self) -> None:
        if not self.worker_id.strip():
            raise DomainValidationError(
                "WorkerBoundContext.worker_id must be a non-empty string",
                code="invalid_worker_context",
            )

    def resolve_as_of(self) -> datetime:
        return self.as_of or datetime.now(tz=UTC)


@dataclass(frozen=True)
class ClientBoundContext:
    """面向合规预审单（ComplianceReview）流只读工具的确定性运行时主体上下文。"""

    client_id: str
    as_of: datetime | None = None
    data_scope: DataScope | None = None

    def __post_init__(self) -> None:
        if not self.client_id.strip():
            raise DomainValidationError(
                "ClientBoundContext.client_id must be a non-empty string",
                code="invalid_client_context",
            )

    def resolve_as_of(self) -> datetime:
        return self.as_of or datetime.now(tz=UTC)


# ---------------------------------------------------------------------------
# 对 LLM 可见的严格入参 Schema（绝不包含 worker_id 或 client_id）
# ---------------------------------------------------------------------------


class WorkerShiftAttendanceInput(BaseModel):
    """`get_worker_shift_attendance` 的 LLM 侧参数 Schema。"""

    model_config = ConfigDict(extra="forbid")

    date_from: date
    date_to: date
    site_id: str | None = None

    @model_validator(mode="after")
    def _validate_range(self) -> WorkerShiftAttendanceInput:
        if self.date_from > self.date_to:
            raise ValueError("date_from must be less than or equal to date_to")
        return self


class WorkerPayoutBreakdownInput(BaseModel):
    """`get_worker_payout_breakdown` 的 LLM 侧参数 Schema。"""

    model_config = ConfigDict(extra="forbid")

    date_from: date
    date_to: date
    payout_status: PayoutStatusFilter | None = None

    @model_validator(mode="after")
    def _validate_range(self) -> WorkerPayoutBreakdownInput:
        if self.date_from > self.date_to:
            raise ValueError("date_from must be less than or equal to date_to")
        return self


class WorkerEngagementSummaryInput(BaseModel):
    """`get_worker_engagement_summary` 的 LLM 侧参数 Schema（无参数）。"""

    model_config = ConfigDict(extra="forbid")


class SettlementBatchAuditInput(BaseModel):
    """`get_settlement_batch_audit` 的 LLM 侧参数 Schema。"""

    model_config = ConfigDict(extra="forbid")

    batch_id: str | None = None


class ClientComplianceProfileInput(BaseModel):
    """`get_client_compliance_profile` 的 LLM 侧参数 Schema（无参数）。"""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# 统一证据封套
# ---------------------------------------------------------------------------


class EvidenceIndexItem(BaseModel):
    """每个只读工具返回的确定性可追溯引证锚点。"""

    model_config = ConfigDict(extra="forbid")

    source_type: EvidenceSourceType
    record_id: str
    verified_facts: dict[str, VerifiedFactValue]


class ToolEnvelope(BaseModel):
    """供 Agent 与后置护栏核验消费的统一只读工具返回封套。"""

    model_config = ConfigDict(extra="forbid")

    tool: str
    as_of: datetime
    data: Any
    empty_reason: Literal["no_records_in_range"] | None = None
    evidence_index: list[EvidenceIndexItem]


def _scrub_envelope(
    *,
    tool: str,
    as_of: datetime,
    data: Any,
    empty_reason: Literal["no_records_in_range"] | None,
    evidence_index: list[EvidenceIndexItem],
    known_names: Sequence[str],
) -> ToolEnvelope:
    redactor = PiiRedactor()
    clean_data = redactor.redact_payload(data, known_names=known_names)
    clean_evidence: list[EvidenceIndexItem] = []
    for item in evidence_index:
        scrubbed_facts = cast(
            dict[str, VerifiedFactValue],
            redactor.redact_payload(item.verified_facts, known_names=known_names),
        )
        clean_evidence.append(
            EvidenceIndexItem(
                source_type=item.source_type,
                record_id=item.record_id,
                verified_facts=scrubbed_facts,
            )
        )
    return ToolEnvelope(
        tool=tool,
        as_of=as_of,
        data=clean_data,
        empty_reason=empty_reason,
        evidence_index=clean_evidence,
    )


scrub_envelope = _scrub_envelope


# ---------------------------------------------------------------------------
# 服务工单（Ticket）流工具（绑定至 WorkerBoundContext）
# ---------------------------------------------------------------------------


class WorkerLedgerTools:
    """面向 C 端服务工单（`Ticket`）查证的主体绑定只读查询工具集。"""

    def __init__(self, session: AsyncSession, context: WorkerBoundContext) -> None:
        self._session = session
        self._context = context

    async def get_worker_shift_attendance(
        self,
        *,
        date_from: date,
        date_to: date,
        site_id: str | None = None,
    ) -> ToolEnvelope:
        """查询绑定零工（Worker）在 `[date_from, date_to]` 区间内的班次记录（ShiftRecord）。"""
        if date_from > date_to:
            raise DomainValidationError(
                "date_from must be less than or equal to date_to",
                code="invalid_date_range",
                details={"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
            )

        as_of = self._context.resolve_as_of()
        stmt = (
            select(ShiftRecord, Site, Worker)
            .join(Site, ShiftRecord.site_id == Site.id)
            .join(Worker, ShiftRecord.worker_id == Worker.id)
            .where(
                ShiftRecord.worker_id == self._context.worker_id,
                ShiftRecord.shift_date >= date_from,
                ShiftRecord.shift_date <= date_to,
            )
            .order_by(ShiftRecord.shift_date.asc(), ShiftRecord.scheduled_start_at.asc())
        )
        if site_id is not None and site_id.strip():
            site_filter = site_id.strip()
            stmt = stmt.where(or_(Site.id == site_filter, Site.site_code == site_filter))
        scope_clause = build_data_scope_clause(
            self._context.data_scope,
            client_col=ShiftRecord.client_id,
            site_col=ShiftRecord.site_id,
        )
        if scope_clause is not None:
            stmt = stmt.where(scope_clause)

        rows = (await self._session.execute(stmt)).all()
        if not rows:
            return ToolEnvelope(
                tool="get_worker_shift_attendance",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        from wings.domain_ledger.adjustment_queries import (
            adjustment_to_evidence,
            load_adjustments_by_targets,
            summarize_adjustments,
        )

        shift_adjustments = await load_adjustments_by_targets(
            self._session,
            target_entity_type="ShiftRecord",
            target_entity_ids=[shift.id for shift, _, _ in rows],
            data_scope=self._context.data_scope,
        )

        items: list[dict[str, Any]] = []
        evidence_index: list[EvidenceIndexItem] = []
        known_names: list[str] = []

        for shift, site, worker in rows:
            known_names.append(worker.real_name)
            adjs = shift_adjustments.get(shift.id, [])
            serialized_adjs, delta_h, delta_amt = summarize_adjustments(adjs)
            items.append(
                {
                    "shift_id": shift.id,
                    "worker_code": worker.worker_code,
                    "masked_name": worker.masked_name,
                    "site_id": site.id,
                    "site_code": site.site_code,
                    "site_name": site.name,
                    "city_code": site.city_code,
                    "city_name": site.city_name,
                    "shift_date": shift.shift_date.isoformat(),
                    "scheduled_start_at": shift.scheduled_start_at.isoformat(),
                    "scheduled_end_at": shift.scheduled_end_at.isoformat(),
                    "actual_clock_in_at": _iso_dt(shift.actual_clock_in_at),
                    "actual_clock_out_at": _iso_dt(shift.actual_clock_out_at),
                    "scheduled_hours": _dec_to_float(shift.scheduled_hours),
                    "approved_hours": _dec_to_float(shift.approved_hours),
                    "overtime_hours": _dec_to_float(shift.overtime_hours),
                    "attendance_status": shift.attendance_status,
                    "anomaly_reason": shift.anomaly_reason,
                    "hourly_rate_cny": _dec_to_float(shift.hourly_rate_cny),
                    "rate_multiplier": _dec_to_float(shift.rate_multiplier),
                    "overtime_multiplier": _dec_to_float(shift.overtime_multiplier),
                    "ledger_adjustments": serialized_adjs,
                    "adjustment_delta_hours": _dec_to_float(delta_h),
                    "adjustment_delta_amount_cny": _dec_to_float(delta_amt),
                    "adjusted_total_hours": _dec_to_float(
                        shift.approved_hours + shift.overtime_hours + delta_h
                    ),
                }
            )
            facts: dict[str, VerifiedFactValue] = {
                "worker_code": worker.worker_code,
                "site_code": site.site_code,
                "city_code": site.city_code,
                "shift_date": shift.shift_date.isoformat(),
                "scheduled_hours": _dec_to_float(shift.scheduled_hours),
                "approved_hours": _dec_to_float(shift.approved_hours),
                "overtime_hours": _dec_to_float(shift.overtime_hours),
                "attendance_status": shift.attendance_status,
                "hourly_rate_cny": _dec_to_float(shift.hourly_rate_cny),
                "rate_multiplier": _dec_to_float(shift.rate_multiplier),
                "overtime_multiplier": _dec_to_float(shift.overtime_multiplier),
            }
            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.SHIFT_RECORD,
                    record_id=shift.id,
                    verified_facts=facts,
                )
            )
            evidence_index.extend(adjustment_to_evidence(adj) for adj in adjs)

        return _scrub_envelope(
            tool="get_worker_shift_attendance",
            as_of=as_of,
            data=items,
            empty_reason=None,
            evidence_index=evidence_index,
            known_names=known_names,
        )

    async def get_worker_payout_breakdown(
        self,
        *,
        date_from: date,
        date_to: date,
        payout_status: PayoutStatusFilter | None = None,
    ) -> ToolEnvelope:
        """查询绑定零工（Worker）的结算明细（PayoutItem）及结构化扣款原因码。"""
        if date_from > date_to:
            raise DomainValidationError(
                "date_from must be less than or equal to date_to",
                code="invalid_date_range",
                details={"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
            )

        as_of = self._context.resolve_as_of()
        stmt = (
            select(PayoutItem, Site, Worker)
            .join(Site, PayoutItem.site_id == Site.id)
            .join(Worker, PayoutItem.worker_id == Worker.id)
            .where(
                PayoutItem.worker_id == self._context.worker_id,
                PayoutItem.period_end >= date_from,
                PayoutItem.period_start <= date_to,
            )
            .order_by(PayoutItem.period_start.asc(), PayoutItem.id.asc())
        )
        if payout_status is not None:
            stmt = stmt.where(PayoutItem.payout_status == payout_status)
        scope_clause = build_data_scope_clause(
            self._context.data_scope,
            client_col=PayoutItem.client_id,
            site_col=PayoutItem.site_id,
        )
        if scope_clause is not None:
            stmt = stmt.where(scope_clause)

        rows = (await self._session.execute(stmt)).all()
        if not rows:
            return ToolEnvelope(
                tool="get_worker_payout_breakdown",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        from wings.domain_ledger.adjustment_queries import (
            adjustment_to_evidence,
            load_adjustments_by_targets,
            summarize_adjustments,
        )

        payout_adjustments = await load_adjustments_by_targets(
            self._session,
            target_entity_type="PayoutItem",
            target_entity_ids=[payout.id for payout, _, _ in rows],
            data_scope=self._context.data_scope,
        )

        items: list[dict[str, Any]] = []
        evidence_index: list[EvidenceIndexItem] = []
        known_names: list[str] = []

        for payout, site, worker in rows:
            known_names.append(worker.real_name)
            adjs = payout_adjustments.get(payout.id, [])
            serialized_adjs, _, delta_amt = summarize_adjustments(adjs)
            deduction_details = list(payout.deduction_details or [])
            has_unlawful = any(
                not bool(entry.get("is_compliant_category", True)) for entry in deduction_details
            )
            reason_codes = [
                str(entry["reason_code"]) for entry in deduction_details if "reason_code" in entry
            ]

            items.append(
                {
                    "payout_id": payout.id,
                    "worker_code": worker.worker_code,
                    "masked_name": worker.masked_name,
                    "masked_bank_card": worker.masked_bank_card,
                    "bank_card_status": worker.bank_card_status,
                    "site_id": site.id,
                    "site_code": site.site_code,
                    "site_name": site.name,
                    "city_code": site.city_code,
                    "period_start": payout.period_start.isoformat(),
                    "period_end": payout.period_end.isoformat(),
                    "base_pay_cny": _dec_to_float(payout.base_pay_cny),
                    "overtime_pay_cny": _dec_to_float(payout.overtime_pay_cny),
                    "gross_amount_cny": _dec_to_float(payout.gross_amount_cny),
                    "deduction_amount_cny": _dec_to_float(payout.deduction_amount_cny),
                    "deduction_details": deduction_details,
                    "has_unlawful_deduction": has_unlawful,
                    "net_amount_cny": _dec_to_float(payout.net_amount_cny),
                    "payout_status": payout.payout_status,
                    "failure_reason_code": payout.failure_reason_code,
                    "failure_reason_detail": payout.failure_reason_detail,
                    "masked_payout_receipt": payout.masked_payout_receipt,
                    "paid_at": _iso_dt(payout.paid_at),
                    "ledger_adjustments": serialized_adjs,
                    "adjustment_delta_amount_cny": _dec_to_float(delta_amt),
                    "adjusted_net_amount_cny": _dec_to_float(payout.net_amount_cny + delta_amt),
                }
            )
            facts: dict[str, VerifiedFactValue] = {
                "worker_code": worker.worker_code,
                "period_start": payout.period_start.isoformat(),
                "period_end": payout.period_end.isoformat(),
                "base_pay_cny": _dec_to_float(payout.base_pay_cny),
                "overtime_pay_cny": _dec_to_float(payout.overtime_pay_cny),
                "gross_amount_cny": _dec_to_float(payout.gross_amount_cny),
                "deduction_amount_cny": _dec_to_float(payout.deduction_amount_cny),
                "net_amount_cny": _dec_to_float(payout.net_amount_cny),
                "payout_status": payout.payout_status,
                "has_unlawful_deduction": has_unlawful,
            }
            if reason_codes:
                facts["deduction_reason_codes"] = ",".join(reason_codes)
            if payout.failure_reason_code:
                facts["failure_reason_code"] = payout.failure_reason_code

            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.PAYOUT_ITEM,
                    record_id=payout.id,
                    verified_facts=facts,
                )
            )
            evidence_index.extend(adjustment_to_evidence(adj) for adj in adjs)

        return _scrub_envelope(
            tool="get_worker_payout_breakdown",
            as_of=as_of,
            data=items,
            empty_reason=None,
            evidence_index=evidence_index,
            known_names=known_names,
        )

    async def get_worker_engagement_summary(self) -> ToolEnvelope:
        """查询绑定零工（Worker）的脱敏履约摘要及班次/结算聚合指标。"""
        as_of = self._context.resolve_as_of()
        worker_row = (
            await self._session.execute(
                select(Worker, Site)
                .outerjoin(Site, Worker.primary_site_id == Site.id)
                .where(Worker.id == self._context.worker_id)
            )
        ).first()
        if worker_row is None:
            return ToolEnvelope(
                tool="get_worker_engagement_summary",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        worker, primary_site_raw = worker_row
        primary_site = cast(Site | None, primary_site_raw)
        primary_site_visible = primary_site is not None and (
            self._context.data_scope is None
            or self._context.data_scope.covers(primary_site.client_id, primary_site.id)
        )

        shift_stmt = (
            select(ShiftRecord)
            .where(ShiftRecord.worker_id == worker.id)
            .order_by(ShiftRecord.shift_date.desc(), ShiftRecord.id.desc())
        )
        shift_scope = build_data_scope_clause(
            self._context.data_scope,
            client_col=ShiftRecord.client_id,
            site_col=ShiftRecord.site_id,
        )
        if shift_scope is not None:
            shift_stmt = shift_stmt.where(shift_scope)
        shifts = (await self._session.execute(shift_stmt)).scalars().all()

        payout_stmt = (
            select(PayoutItem)
            .where(PayoutItem.worker_id == worker.id)
            .order_by(PayoutItem.period_end.desc(), PayoutItem.id.desc())
        )
        payout_scope = build_data_scope_clause(
            self._context.data_scope,
            client_col=PayoutItem.client_id,
            site_col=PayoutItem.site_id,
        )
        if payout_scope is not None:
            payout_stmt = payout_stmt.where(payout_scope)
        payouts = (await self._session.execute(payout_stmt)).scalars().all()

        if (
            self._context.data_scope is not None
            and not self._context.data_scope.is_all
            and not shifts
            and not payouts
            and not primary_site_visible
        ):
            return ToolEnvelope(
                tool="get_worker_engagement_summary",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        total_approved_hours = sum((s.approved_hours for s in shifts), Decimal("0.00"))
        total_overtime_hours = sum((s.overtime_hours for s in shifts), Decimal("0.00"))
        anomaly_shift_count = sum(1 for s in shifts if s.attendance_status != "normal")
        failed_payout_count = sum(1 for p in payouts if p.payout_status == "failed")
        total_paid_amount = sum(
            (p.net_amount_cny for p in payouts if p.payout_status == "paid"),
            Decimal("0.00"),
        )
        latest_shift = shifts[0] if shifts else None
        latest_payout = payouts[0] if payouts else None

        from wings.domain_ledger.adjustment_queries import (
            adjustment_to_evidence,
            load_adjustments_by_workers,
            summarize_adjustments,
        )

        worker_adjs = (
            await load_adjustments_by_workers(
                self._session,
                worker_ids=[worker.id],
                data_scope=self._context.data_scope,
            )
        ).get(worker.id, [])
        serialized_w_adjs, w_delta_h, w_delta_amt = summarize_adjustments(worker_adjs)

        summary: dict[str, Any] = {
            "worker_code": worker.worker_code,
            "masked_name": worker.masked_name,
            "masked_phone": worker.masked_phone,
            "masked_bank_card": worker.masked_bank_card,
            "bank_name": worker.bank_name,
            "bank_card_status": worker.bank_card_status,
            "engagement_status": worker.engagement_status,
            "primary_city_code": worker.primary_city_code,
            "primary_site_code": (
                primary_site.site_code if primary_site and primary_site_visible else None
            ),
            "primary_site_name": (
                primary_site.name if primary_site and primary_site_visible else None
            ),
            "onboarded_at": worker.onboarded_at.isoformat(),
            "total_shift_count": len(shifts),
            "anomaly_shift_count": anomaly_shift_count,
            "total_approved_hours": _dec_to_float(total_approved_hours),
            "total_overtime_hours": _dec_to_float(total_overtime_hours),
            "total_payout_count": len(payouts),
            "failed_payout_count": failed_payout_count,
            "total_paid_amount_cny": _dec_to_float(total_paid_amount),
            "ledger_adjustment_count": len(worker_adjs),
            "adjustment_delta_hours": _dec_to_float(w_delta_h),
            "adjustment_delta_amount_cny": _dec_to_float(w_delta_amt),
            "adjusted_paid_amount_cny": _dec_to_float(total_paid_amount + w_delta_amt),
            "ledger_adjustments": serialized_w_adjs,
            "latest_shift_date": latest_shift.shift_date.isoformat() if latest_shift else None,
            "latest_payout_status": latest_payout.payout_status if latest_payout else None,
        }

        evidence_index: list[EvidenceIndexItem] = []
        if latest_shift is not None:
            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.SHIFT_RECORD,
                    record_id=latest_shift.id,
                    verified_facts={
                        "worker_code": worker.worker_code,
                        "shift_date": latest_shift.shift_date.isoformat(),
                        "attendance_status": latest_shift.attendance_status,
                        "approved_hours": _dec_to_float(latest_shift.approved_hours),
                    },
                )
            )
        if latest_payout is not None:
            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.PAYOUT_ITEM,
                    record_id=latest_payout.id,
                    verified_facts={
                        "worker_code": worker.worker_code,
                        "payout_status": latest_payout.payout_status,
                        "net_amount_cny": _dec_to_float(latest_payout.net_amount_cny),
                    },
                )
            )
        evidence_index.extend(adjustment_to_evidence(adj) for adj in worker_adjs)

        return _scrub_envelope(
            tool="get_worker_engagement_summary",
            as_of=as_of,
            data=summary,
            empty_reason=None,
            evidence_index=evidence_index,
            known_names=[worker.real_name],
        )


# ---------------------------------------------------------------------------
# 合规预审单（ComplianceReview）流工具（绑定至 ClientBoundContext）
# ---------------------------------------------------------------------------


class ClientLedgerTools:
    """面向 B 端合规预审单（`ComplianceReview`）的主体绑定只读查询工具集。"""

    def __init__(self, session: AsyncSession, context: ClientBoundContext) -> None:
        self._session = session
        self._context = context

    async def get_settlement_batch_audit(
        self,
        *,
        batch_id: str | None = None,
    ) -> ToolEnvelope:
        """确定性核验“四流合一”一致性与 ClientEmployeeDirectory 员工重叠情况。"""
        as_of = self._context.resolve_as_of()
        client = (
            await self._session.execute(select(Client).where(Client.id == self._context.client_id))
        ).scalar_one_or_none()
        if client is None:
            return ToolEnvelope(
                tool="get_settlement_batch_audit",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        stmt = (
            select(SettlementBatch)
            .where(SettlementBatch.client_id == client.id)
            .order_by(SettlementBatch.period_end.desc(), SettlementBatch.id.asc())
        )
        if batch_id is not None and batch_id.strip():
            key = batch_id.strip()
            stmt = stmt.where(or_(SettlementBatch.id == key, SettlementBatch.batch_code == key))
        batch_scope = build_data_scope_clause(
            self._context.data_scope,
            client_col=SettlementBatch.client_id,
            site_col=SettlementBatch.site_id,
        )
        if batch_scope is not None:
            stmt = stmt.where(batch_scope)

        batches = (await self._session.execute(stmt)).scalars().all()
        if not batches:
            return ToolEnvelope(
                tool="get_settlement_batch_audit",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        audit_items: list[dict[str, Any]] = []
        evidence_index: list[EvidenceIndexItem] = []
        known_names: list[str] = []

        for batch in batches:
            # 1. 确定性“四流合一”核验
            contract_flow_ok = (
                batch.contract_signed
                and bool(batch.contract_no)
                and batch.contract_entity_name == client.legal_entity_name
            )
            fulfillment_flow_ok = (
                batch.fulfillment_records_complete
                and batch.fulfillment_shift_count > 0
                and batch.fulfillment_verified_amount_cny == batch.total_amount_cny
            )
            fund_flow_ok = (
                batch.fund_flow_matched and batch.payer_entity_name == client.legal_entity_name
            )
            invoice_category = batch.invoice_category or ""
            invoice_flow_ok = (
                batch.invoice_entity_name == client.legal_entity_name
                and batch.invoice_tax_id == client.tax_id
                and any(kw in invoice_category for kw in _APPROVED_INVOICE_KEYWORDS)
            )

            four_flow_gaps: list[str] = []
            if not contract_flow_ok:
                four_flow_gaps.append("CONTRACT_UNSIGNED_OR_ENTITY_MISMATCH")
            if not fulfillment_flow_ok:
                four_flow_gaps.append("FULFILLMENT_RECORDS_INCOMPLETE_OR_AMOUNT_MISMATCH")
            if not fund_flow_ok:
                four_flow_gaps.append("FUND_PAYER_ENTITY_MISMATCH")
            if not invoice_flow_ok:
                four_flow_gaps.append("INVOICE_ENTITY_OR_CATEGORY_MISMATCH")

            four_flow_passed = len(four_flow_gaps) == 0

            # 2. 针对当前结算批次内的零工执行确定性 ClientEmployeeDirectory 重叠校验
            # （子查询同步注入 DataScope 过滤，防止 site 级账号看到同企业其他站点重叠明细）
            payout_stmt = select(PayoutItem.worker_id).where(
                PayoutItem.settlement_batch_id == batch.id,
                PayoutItem.client_id == client.id,
            )
            payout_scope = build_data_scope_clause(
                self._context.data_scope,
                client_col=PayoutItem.client_id,
                site_col=PayoutItem.site_id,
            )
            if payout_scope is not None:
                payout_stmt = payout_stmt.where(payout_scope)
            payout_worker_ids = set(
                (await self._session.execute(payout_stmt.distinct())).scalars().all()
            )

            shift_stmt = select(ShiftRecord.worker_id).where(
                ShiftRecord.settlement_batch_id == batch.id,
                ShiftRecord.client_id == client.id,
            )
            shift_scope = build_data_scope_clause(
                self._context.data_scope,
                client_col=ShiftRecord.client_id,
                site_col=ShiftRecord.site_id,
            )
            if shift_scope is not None:
                shift_stmt = shift_stmt.where(shift_scope)
            shift_worker_ids = set(
                (await self._session.execute(shift_stmt.distinct())).scalars().all()
            )
            batch_worker_ids = sorted(payout_worker_ids | shift_worker_ids)

            active_overlaps: list[dict[str, Any]] = []
            resigned_matches: list[dict[str, Any]] = []

            if batch_worker_ids:
                overlap_rows = (
                    await self._session.execute(
                        select(Worker, ClientEmployeeDirectory)
                        .join(
                            ClientEmployeeDirectory,
                            ClientEmployeeDirectory.identity_match_key == Worker.identity_match_key,
                        )
                        .where(
                            ClientEmployeeDirectory.client_id == client.id,
                            Worker.id.in_(batch_worker_ids),
                        )
                        .order_by(Worker.worker_code.asc())
                    )
                ).all()

                for worker, directory_entry in overlap_rows:
                    known_names.append(worker.real_name)
                    masked_match = {
                        "directory_record_id": directory_entry.id,
                        "employee_ref_code": directory_entry.employee_ref_code,
                        "worker_code": worker.worker_code,
                        "masked_name": worker.masked_name,
                        "masked_phone": worker.masked_phone,
                        "employment_status": directory_entry.employment_status,
                        "department_tag": directory_entry.department_tag,
                        "effective_from": directory_entry.effective_from.isoformat(),
                        "effective_to": (
                            directory_entry.effective_to.isoformat()
                            if directory_entry.effective_to is not None
                            else None
                        ),
                    }
                    if directory_entry.employment_status == "active":
                        active_overlaps.append(masked_match)
                        evidence_index.append(
                            EvidenceIndexItem(
                                source_type=EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY,
                                record_id=directory_entry.id,
                                verified_facts={
                                    "batch_code": batch.batch_code,
                                    "employee_ref_code": directory_entry.employee_ref_code,
                                    "worker_code": worker.worker_code,
                                    "masked_name": worker.masked_name,
                                    "employment_status": directory_entry.employment_status,
                                    "department_tag": directory_entry.department_tag,
                                },
                            )
                        )
                    else:
                        resigned_matches.append(masked_match)

            from wings.domain_ledger.adjustment_queries import (
                adjustment_to_evidence,
                load_adjustments_for_batch,
                summarize_adjustments,
            )

            batch_adjs = await load_adjustments_for_batch(
                self._session,
                batch_id=batch.id,
                data_scope=self._context.data_scope,
            )
            serialized_b_adjs, b_delta_h, b_delta_amt = summarize_adjustments(batch_adjs)

            audit_passed = four_flow_passed and len(active_overlaps) == 0

            audit_items.append(
                {
                    "batch_id": batch.id,
                    "batch_code": batch.batch_code,
                    "client_code": client.client_code,
                    "period_start": batch.period_start.isoformat(),
                    "period_end": batch.period_end.isoformat(),
                    "total_amount_cny": _dec_to_float(batch.total_amount_cny),
                    "ledger_adjustments": serialized_b_adjs,
                    "adjustment_delta_hours": _dec_to_float(b_delta_h),
                    "adjustment_delta_amount_cny": _dec_to_float(b_delta_amt),
                    "adjusted_total_amount_cny": _dec_to_float(
                        batch.total_amount_cny + b_delta_amt
                    ),
                    "worker_count": batch.worker_count,
                    "batch_status": batch.batch_status,
                    "four_flow_passed": four_flow_passed,
                    "four_flow_checks": {
                        "contract_flow_ok": contract_flow_ok,
                        "contract_no": batch.contract_no,
                        "contract_signed": batch.contract_signed,
                        "contract_entity_name": batch.contract_entity_name,
                        "fulfillment_flow_ok": fulfillment_flow_ok,
                        "fulfillment_records_complete": batch.fulfillment_records_complete,
                        "fulfillment_shift_count": batch.fulfillment_shift_count,
                        "fulfillment_verified_amount_cny": _dec_to_float(
                            batch.fulfillment_verified_amount_cny
                        ),
                        "fund_flow_ok": fund_flow_ok,
                        "payer_entity_name": batch.payer_entity_name,
                        "fund_flow_matched": batch.fund_flow_matched,
                        "invoice_flow_ok": invoice_flow_ok,
                        "invoice_entity_name": batch.invoice_entity_name,
                        "invoice_category": batch.invoice_category,
                        "invoice_tax_id": batch.invoice_tax_id,
                    },
                    "four_flow_gaps": four_flow_gaps,
                    "active_employee_overlap_count": len(active_overlaps),
                    "active_employee_overlaps": active_overlaps,
                    "resigned_employee_match_count": len(resigned_matches),
                    "resigned_employee_matches": resigned_matches,
                    "audit_passed": audit_passed,
                }
            )

            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.SETTLEMENT_BATCH,
                    record_id=batch.id,
                    verified_facts={
                        "batch_code": batch.batch_code,
                        "total_amount_cny": _dec_to_float(batch.total_amount_cny),
                        "worker_count": batch.worker_count,
                        "four_flow_passed": four_flow_passed,
                        "contract_flow_ok": contract_flow_ok,
                        "fulfillment_flow_ok": fulfillment_flow_ok,
                        "fund_flow_ok": fund_flow_ok,
                        "invoice_flow_ok": invoice_flow_ok,
                        "active_employee_overlap_count": len(active_overlaps),
                        "audit_passed": audit_passed,
                    },
                )
            )
            evidence_index.extend(adjustment_to_evidence(adj) for adj in batch_adjs)

        return _scrub_envelope(
            tool="get_settlement_batch_audit",
            as_of=as_of,
            data=audit_items,
            empty_reason=None,
            evidence_index=evidence_index,
            known_names=known_names,
        )

    async def get_client_compliance_profile(
        self, *, include_recent_batches: bool = True
    ) -> ToolEnvelope:
        """查询绑定用工企业（Client）的合规画像、用工站点与近期结算批次概览。"""
        as_of = self._context.resolve_as_of()
        client = (
            await self._session.execute(select(Client).where(Client.id == self._context.client_id))
        ).scalar_one_or_none()
        if client is None:
            return ToolEnvelope(
                tool="get_client_compliance_profile",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        sites_stmt = select(Site).where(Site.client_id == client.id).order_by(Site.site_code.asc())
        site_scope = build_data_scope_clause(
            self._context.data_scope,
            client_col=Site.client_id,
            site_col=Site.id,
        )
        if site_scope is not None:
            sites_stmt = sites_stmt.where(site_scope)
        sites = (await self._session.execute(sites_stmt)).scalars().all()

        has_client_level_scope = (
            self._context.data_scope is None
            or self._context.data_scope.covers(client.id, None)
        )
        if not has_client_level_scope and not sites:
            return ToolEnvelope(
                tool="get_client_compliance_profile",
                as_of=as_of,
                data=[],
                empty_reason="no_records_in_range",
                evidence_index=[],
            )

        # ClientEmployeeDirectory 仅挂 client_id（无 site_id），仅向企业级/全局视野账号返回该统计
        active_directory_count: int | None = None
        if has_client_level_scope:
            active_directory_count = int(
                (
                    await self._session.execute(
                        select(func.count(ClientEmployeeDirectory.id)).where(
                            ClientEmployeeDirectory.client_id == client.id,
                            ClientEmployeeDirectory.employment_status == "active",
                        )
                    )
                ).scalar_one()
            )

        recent_batches: list[SettlementBatch] = []
        if include_recent_batches:
            recent_batches_stmt = (
                select(SettlementBatch)
                .where(SettlementBatch.client_id == client.id)
                .order_by(SettlementBatch.period_end.desc(), SettlementBatch.id.asc())
                .limit(5)
            )
            batch_scope = build_data_scope_clause(
                self._context.data_scope,
                client_col=SettlementBatch.client_id,
                site_col=SettlementBatch.site_id,
            )
            if batch_scope is not None:
                recent_batches_stmt = recent_batches_stmt.where(batch_scope)
            recent_batches = list((await self._session.execute(recent_batches_stmt)).scalars())

        from wings.domain_ledger.adjustment_queries import (
            adjustment_to_evidence,
            load_adjustments_for_batch,
            summarize_adjustments,
        )

        recent_batch_entries: list[dict[str, Any]] = []
        recent_batch_ev_adjs: list[EvidenceIndexItem] = []
        for b in recent_batches:
            b_adjs = await load_adjustments_for_batch(
                self._session,
                batch_id=b.id,
                data_scope=self._context.data_scope,
            )
            serialized_b_adjs, b_delta_h, b_delta_amt = summarize_adjustments(b_adjs)
            recent_batch_entries.append(
                {
                    "batch_id": b.id,
                    "batch_code": b.batch_code,
                    "period_start": b.period_start.isoformat(),
                    "period_end": b.period_end.isoformat(),
                    "total_amount_cny": _dec_to_float(b.total_amount_cny),
                    "worker_count": b.worker_count,
                    "batch_status": b.batch_status,
                    "ledger_adjustment_count": len(b_adjs),
                    "adjustment_delta_hours": _dec_to_float(b_delta_h),
                    "adjustment_delta_amount_cny": _dec_to_float(b_delta_amt),
                    "adjusted_total_amount_cny": _dec_to_float(b.total_amount_cny + b_delta_amt),
                    "ledger_adjustments": serialized_b_adjs,
                }
            )
            recent_batch_ev_adjs.extend(adjustment_to_evidence(adj) for adj in b_adjs)

        profile: dict[str, Any] = {
            "client_id": client.id,
            "client_code": client.client_code,
            "client_name": client.name,
            "industry": client.industry,
            "city_code": client.city_code,
            "city_name": client.city_name,
            "legal_entity_name": client.legal_entity_name,
            "tax_id": client.tax_id,
            "service_agreement_no": client.service_agreement_no,
            "contract_status": client.contract_status,
            "settlement_cycle": client.settlement_cycle,
            "risk_tier": client.risk_tier,
            "historical_violation_count": client.historical_violation_count,
            "compliance_notes": client.compliance_notes,
            "active_formal_employee_directory_count": active_directory_count,
            "sites": [
                {
                    "site_id": s.id,
                    "site_code": s.site_code,
                    "site_name": s.name,
                    "city_code": s.city_code,
                    "city_name": s.city_name,
                    "district": s.district,
                    "hourly_rate_cny": _dec_to_float(s.hourly_rate_cny),
                    "overtime_multiplier": _dec_to_float(s.overtime_multiplier),
                    "status": s.status,
                }
                for s in sites
            ],
            "recent_settlement_batches": recent_batch_entries,
        }

        evidence_index = [
            EvidenceIndexItem(
                source_type=EvidenceSourceType.SETTLEMENT_BATCH,
                record_id=batch.id,
                verified_facts={
                    "batch_code": batch.batch_code,
                    "batch_status": batch.batch_status,
                    "total_amount_cny": _dec_to_float(batch.total_amount_cny),
                    "worker_count": batch.worker_count,
                },
            )
            for batch in recent_batches
        ]
        evidence_index.extend(recent_batch_ev_adjs)

        return _scrub_envelope(
            tool="get_client_compliance_profile",
            as_of=as_of,
            data=profile,
            empty_reason=None,
            evidence_index=evidence_index,
            known_names=[],
        )
