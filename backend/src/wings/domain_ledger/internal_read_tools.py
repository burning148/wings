"""仅限已认证内部员工账号（StaffAccount）Copilot 使用的跨主体 100% 只读查询工具。

依据 ADR-0007 扩展 ADR-0004 边界：
- 外部服务工单（Ticket）/ 合规预审单（ComplianceReview）流程仍严格保持主体绑定
  （`WorkerLedgerTools` / `ClientLedgerTools` 保持不变）。
- 已认证的内部员工 Copilot 可跨零工、班次记录、结算明细、结算批次与待审人工审批单
  执行只读查询。
- 所有输出均严格返回掩码身份，并通过 `_scrub_envelope` / `PiiRedactor` 清洗脱敏。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.adjustment_queries import (
    adjustment_to_evidence,
    load_adjustments_by_targets,
    load_adjustments_by_workers,
    load_adjustments_for_batch,
    summarize_adjustments,
)
from wings.domain_ledger.data_scope import (
    build_data_scope_clause,
    build_worker_data_scope_clause,
)
from wings.domain_ledger.models import (
    Client,
    ClientEmployeeDirectory,
    ComplianceReview,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
    Site,
    Ticket,
    Worker,
)
from wings.domain_ledger.tools import (
    EvidenceIndexItem,
    ToolEnvelope,
    VerifiedFactValue,
    dec_to_float,
    iso_dt,
    scrub_envelope,
)
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.shared import (
    ActorRole,
    DataScope,
    EvidenceSourceType,
    EvidenceVerificationStatus,
    resolve_required_permission_for_risk,
)

_APPROVED_INVOICE_KEYWORDS: tuple[str, ...] = ("灵活用工", "人力", "外包服务")
_RISK_SORT_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2}


# ---------------------------------------------------------------------------
# 严格只读的 Copilot 工具 Schema（零写操作参数）
# ---------------------------------------------------------------------------


class InternalSearchWorkersInput(BaseModel):
    """`search_workers_read_only` 的入参 Schema。"""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(default="", description="Worker name, worker_code, or site keyword")


class InternalWorkerRecentShiftsInput(BaseModel):
    """`get_worker_recent_shifts_and_payouts` 的入参 Schema。"""

    model_config = ConfigDict(extra="forbid")

    worker_query: str = Field(min_length=1, description="Worker name, worker_code, or site hint")
    days: int = Field(default=7, ge=1, le=90)


class InternalSettlementBatchSummaryInput(BaseModel):
    """`get_settlement_batch_summary` 的入参 Schema。"""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(default="", description="Batch code, client name/code, or site keyword")


class InternalHighRiskPendingOverviewInput(BaseModel):
    """`get_high_risk_pending_overview` 的入参 Schema（staff_role 由运行时注入）。"""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# 内部匹配辅助函数（100% 只读）
# ---------------------------------------------------------------------------


def _escape_ilike_pattern(value: str) -> str:
    """转义 ILIKE 通配符，避免用户输入 `%`、`_` 或 `\\` 误放大匹配范围。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _find_matching_workers(
    session: AsyncSession,
    query: str,
    *,
    limit: int = 10,
    data_scope: DataScope | None = None,
) -> list[tuple[Worker, Site | None]]:
    stmt = (
        select(Worker, Site)
        .outerjoin(Site, Worker.primary_site_id == Site.id)
        .order_by(Worker.worker_code.asc())
        .limit(200)
    )
    worker_scope = build_worker_data_scope_clause(data_scope)
    if worker_scope is not None:
        if data_scope is not None and data_scope.is_empty:
            return []
        stmt = stmt.where(worker_scope)

    cleaned = query.strip()
    if cleaned:
        q_lower = cleaned.lower()
        like_pattern = f"%{_escape_ilike_pattern(cleaned)}%"
        lower_query_lit = func.lower(literal(cleaned))
        district_short = func.rtrim(Site.district, "区")
        predicates: list[Any] = [
            Worker.worker_code.ilike(like_pattern, escape="\\"),
            Worker.id.ilike(like_pattern, escape="\\"),
            Worker.real_name.ilike(like_pattern, escape="\\"),
            Worker.masked_name.ilike(like_pattern, escape="\\"),
            Worker.primary_city_code.ilike(like_pattern, escape="\\"),
            Site.site_code.ilike(like_pattern, escape="\\"),
            Site.name.ilike(like_pattern, escape="\\"),
            Site.district.ilike(like_pattern, escape="\\"),
            Site.city_name.ilike(like_pattern, escape="\\"),
            func.strpos(lower_query_lit, func.lower(Worker.worker_code)) > 0,
            func.strpos(lower_query_lit, func.lower(Worker.id)) > 0,
            func.strpos(lower_query_lit, func.lower(Worker.real_name)) > 0,
            func.strpos(lower_query_lit, func.lower(Site.site_code)) > 0,
            func.strpos(lower_query_lit, func.lower(Site.name)) > 0,
            func.strpos(lower_query_lit, func.lower(Site.city_name)) > 0,
            and_(
                func.char_length(district_short) >= 2,
                func.strpos(lower_query_lit, func.lower(district_short)) > 0,
            ),
        ]
        if "上海" in q_lower or q_lower == "sh":
            predicates.append(Worker.primary_city_code == "SH")
            predicates.append(Site.city_code == "SH")
        if "深圳" in q_lower or q_lower == "sz":
            predicates.append(Worker.primary_city_code == "SZ")
            predicates.append(Site.city_code == "SZ")
        stmt = stmt.where(or_(*predicates))

    rows = (await session.execute(stmt)).all()

    if not cleaned:
        return [(w, s) for w, s in rows[:limit]]

    q_lower = cleaned.lower()
    scored: list[tuple[int, Worker, Site | None]] = []

    for worker, site in rows:
        score = 0
        w_code = worker.worker_code.lower()
        w_id = worker.id.lower()
        w_real = worker.real_name.lower()
        w_masked = worker.masked_name.lower()

        site_opt = cast(Site | None, site)
        if q_lower in (w_code, w_id):
            score = 100
        elif w_code in q_lower or w_id in q_lower:
            score = 95
        elif q_lower in (w_real, w_masked):
            score = 90
        elif w_real in q_lower:
            score = 85
        elif q_lower in w_real or q_lower in w_code:
            score = 75

        if score == 0 and site_opt is not None:
            s_code = site_opt.site_code.lower()
            s_name = site_opt.name.lower()
            s_dist = site_opt.district.lower()
            s_dist_short = s_dist.rstrip("区")
            if q_lower == s_code or s_code in q_lower:
                score = 65
            elif q_lower in s_name or s_name in q_lower:
                score = 60
            elif (len(s_dist_short) >= 2 and s_dist_short in q_lower) or (
                len(q_lower) >= 2 and q_lower in s_dist
            ):
                score = 55

        # 独立判定城市匹配，避免被存在主站点的 elif 分支遮蔽
        if score == 0:
            w_city = worker.primary_city_code.lower()
            s_city = site_opt.city_code.lower() if site_opt is not None else ""
            s_city_name = site_opt.city_name.lower() if site_opt is not None else ""
            if (
                q_lower in (w_city, s_city)
                or (s_city_name and (q_lower in s_city_name or s_city_name in q_lower))
                or (
                    ("上海" in q_lower or q_lower == "sh")
                    and (w_city == "sh" or s_city == "sh")
                )
                or (
                    ("深圳" in q_lower or q_lower == "sz")
                    and (w_city == "sz" or s_city == "sz")
                )
            ):
                score = 40

        if score > 0:
            scored.append((score, worker, site))

    scored.sort(key=lambda item: (-item[0], item[1].worker_code))
    return [(w, s) for _, w, s in scored[:limit]]


def _resolve_activity_window(
    *,
    dates: list[date],
    days: int,
    as_of: date | None = None,
) -> tuple[date, date]:
    """若近期存在记录则以 `today` 为回溯窗口锚点，否则锚定至最新记录日期。"""
    if as_of is not None:
        return as_of - timedelta(days=days), as_of
    today = datetime.now(tz=UTC).date()
    default_start = today - timedelta(days=days)
    if any(default_start <= d <= today + timedelta(days=1) for d in dates):
        return default_start, today + timedelta(days=1)
    if dates:
        latest = max(dates)
        return latest - timedelta(days=days), latest
    return default_start, today


# ---------------------------------------------------------------------------
# 4 个公共跨主体只读查询函数
# ---------------------------------------------------------------------------


async def search_workers_read_only(
    session: AsyncSession,
    query: str,
    *,
    data_scope: DataScope | None = None,
) -> ToolEnvelope:
    """跨用工站点/城市检索零工（Worker），在 SQL 层强制注入 DataScope 过滤。"""
    as_of = datetime.now(tz=UTC)
    matched = await _find_matching_workers(session, query, limit=10, data_scope=data_scope)
    if not matched:
        return ToolEnvelope(
            tool="search_workers_read_only",
            as_of=as_of,
            data=[],
            empty_reason="no_records_in_range",
            evidence_index=[],
        )

    worker_ids = [w.id for w, _ in matched]
    shifts_stmt = (
        select(ShiftRecord, Site)
        .join(Site, Site.id == ShiftRecord.site_id)
        .where(ShiftRecord.worker_id.in_(worker_ids))
        .order_by(ShiftRecord.shift_date.desc())
    )
    shift_scope = build_data_scope_clause(
        data_scope,
        client_col=ShiftRecord.client_id,
        site_col=ShiftRecord.site_id,
    )
    if shift_scope is not None:
        shifts_stmt = shifts_stmt.where(shift_scope)
    shift_rows = (await session.execute(shifts_stmt)).all()
    shifts = [shift for shift, _ in shift_rows]
    sites_by_shift_id = {shift.id: site for shift, site in shift_rows}

    payouts_stmt = (
        select(PayoutItem)
        .where(PayoutItem.worker_id.in_(worker_ids))
        .order_by(PayoutItem.period_end.desc())
    )
    payout_scope = build_data_scope_clause(
        data_scope,
        client_col=PayoutItem.client_id,
        site_col=PayoutItem.site_id,
    )
    if payout_scope is not None:
        payouts_stmt = payouts_stmt.where(payout_scope)
    payouts = list((await session.execute(payouts_stmt)).scalars().all())

    shifts_by_w: dict[str, list[ShiftRecord]] = {}
    for s in shifts:
        shifts_by_w.setdefault(s.worker_id, []).append(s)
    payouts_by_w: dict[str, list[PayoutItem]] = {}
    for p in payouts:
        payouts_by_w.setdefault(p.worker_id, []).append(p)
    adjs_by_w = await load_adjustments_by_workers(
        session, worker_ids=worker_ids, data_scope=data_scope
    )

    results: list[dict[str, Any]] = []
    evidence_index: list[EvidenceIndexItem] = []
    known_names: list[str] = []

    for worker, site in matched:
        known_names.append(worker.real_name)
        w_shifts = shifts_by_w.get(worker.id, [])
        w_payouts = payouts_by_w.get(worker.id, [])

        approved_hours = sum((s.approved_hours for s in w_shifts), Decimal("0.00"))
        overtime_hours = sum((s.overtime_hours for s in w_shifts), Decimal("0.00"))
        anomaly_shifts = sum(1 for s in w_shifts if s.attendance_status != "normal")
        paid_total = sum(
            (p.net_amount_cny for p in w_payouts if p.payout_status == "paid"),
            Decimal("0.00"),
        )
        pending_total = sum(
            (p.net_amount_cny for p in w_payouts if p.payout_status != "paid"),
            Decimal("0.00"),
        )
        failed_count = sum(1 for p in w_payouts if p.payout_status == "failed")
        latest_shift = w_shifts[0] if w_shifts else None
        latest_payout = w_payouts[0] if w_payouts else None
        latest_shift_site = (
            sites_by_shift_id.get(latest_shift.id) if latest_shift is not None else None
        )
        latest_shift_site_visible = latest_shift_site is not None and (
            data_scope is None
            or data_scope.covers(latest_shift_site.client_id, latest_shift_site.id)
        )

        primary_site_visible = site is not None and (
            data_scope is None or data_scope.covers(site.client_id, site.id)
        )
        w_adjs = adjs_by_w.get(worker.id, [])
        _, w_delta_h, w_delta_amt = summarize_adjustments(w_adjs)
        results.append(
            {
                "worker_code": worker.worker_code,
                "masked_name": worker.masked_name,
                "masked_phone": worker.masked_phone,
                "masked_bank_card": worker.masked_bank_card,
                "bank_card_status": worker.bank_card_status,
                "engagement_status": worker.engagement_status,
                "primary_city_code": worker.primary_city_code,
                "primary_site_code": site.site_code if site and primary_site_visible else None,
                "primary_site_name": site.name if site and primary_site_visible else None,
                "recent_shift_count": len(w_shifts),
                "anomaly_shift_count": anomaly_shifts,
                "total_approved_hours": dec_to_float(approved_hours),
                "total_overtime_hours": dec_to_float(overtime_hours),
                "payout_count": len(w_payouts),
                "failed_payout_count": failed_count,
                "total_paid_amount_cny": dec_to_float(paid_total),
                "total_pending_or_failed_amount_cny": dec_to_float(pending_total),
                "ledger_adjustment_count": len(w_adjs),
                "adjustment_delta_hours": dec_to_float(w_delta_h),
                "adjustment_delta_amount_cny": dec_to_float(w_delta_amt),
                "adjusted_paid_amount_cny": dec_to_float(paid_total + w_delta_amt),
                "latest_shift_date": latest_shift.shift_date.isoformat() if latest_shift else None,
                "latest_payout_status": latest_payout.payout_status if latest_payout else None,
            }
        )

        if latest_shift is not None and len(evidence_index) < 5:
            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.SHIFT_RECORD,
                    record_id=latest_shift.id,
                    verified_facts={
                        "worker_code": worker.worker_code,
                        "site_code": (
                            latest_shift_site.site_code
                            if latest_shift_site and latest_shift_site_visible
                            else ""
                        ),
                        "shift_date": latest_shift.shift_date.isoformat(),
                        "scheduled_hours": dec_to_float(latest_shift.scheduled_hours),
                        "approved_hours": dec_to_float(latest_shift.approved_hours),
                        "overtime_hours": dec_to_float(latest_shift.overtime_hours),
                        "attendance_status": latest_shift.attendance_status,
                        "hourly_rate_cny": dec_to_float(latest_shift.hourly_rate_cny),
                    },
                )
            )
        if latest_payout is not None and len(evidence_index) < 8:
            evidence_index.append(
                EvidenceIndexItem(
                    source_type=EvidenceSourceType.PAYOUT_ITEM,
                    record_id=latest_payout.id,
                    verified_facts={
                        "worker_code": worker.worker_code,
                        "period_start": latest_payout.period_start.isoformat(),
                        "period_end": latest_payout.period_end.isoformat(),
                        "net_amount_cny": dec_to_float(latest_payout.net_amount_cny),
                        "deduction_amount_cny": dec_to_float(latest_payout.deduction_amount_cny),
                        "payout_status": latest_payout.payout_status,
                    },
                )
            )
        if w_adjs and len(evidence_index) < 10:
            evidence_index.append(adjustment_to_evidence(w_adjs[-1]))

    return scrub_envelope(
        tool="search_workers_read_only",
        as_of=as_of,
        data=results,
        empty_reason=None,
        evidence_index=evidence_index,
        known_names=known_names,
    )


async def get_worker_recent_shifts_and_payouts(
    session: AsyncSession,
    worker_query: str,
    days: int = 7,
    *,
    data_scope: DataScope | None = None,
) -> ToolEnvelope:
    """返回指定零工（Worker）在授权 DataScope 内的近期班次与结算明细（已脱敏）。"""
    as_of = datetime.now(tz=UTC)
    matched = await _find_matching_workers(session, worker_query, limit=1, data_scope=data_scope)
    if not matched:
        return ToolEnvelope(
            tool="get_worker_recent_shifts_and_payouts",
            as_of=as_of,
            data=None,
            empty_reason="no_records_in_range",
            evidence_index=[],
        )

    worker, primary_site = matched[0]
    primary_site_visible = primary_site is not None and (
        data_scope is None or data_scope.covers(primary_site.client_id, primary_site.id)
    )
    known_names = [worker.real_name]

    shift_stmt = (
        select(ShiftRecord, Site)
        .join(Site, ShiftRecord.site_id == Site.id)
        .where(ShiftRecord.worker_id == worker.id)
        .order_by(ShiftRecord.shift_date.desc(), ShiftRecord.scheduled_start_at.desc())
    )
    shift_scope = build_data_scope_clause(
        data_scope,
        client_col=ShiftRecord.client_id,
        site_col=ShiftRecord.site_id,
    )
    if shift_scope is not None:
        shift_stmt = shift_stmt.where(shift_scope)
    all_shift_rows = (await session.execute(shift_stmt)).all()

    payout_stmt = (
        select(PayoutItem, Site)
        .join(Site, PayoutItem.site_id == Site.id)
        .where(PayoutItem.worker_id == worker.id)
        .order_by(PayoutItem.period_end.desc(), PayoutItem.id.desc())
    )
    payout_scope = build_data_scope_clause(
        data_scope,
        client_col=PayoutItem.client_id,
        site_col=PayoutItem.site_id,
    )
    if payout_scope is not None:
        payout_stmt = payout_stmt.where(payout_scope)
    all_payout_rows = (await session.execute(payout_stmt)).all()

    activity_dates = [s.shift_date for s, _ in all_shift_rows] + [
        p.period_end for p, _ in all_payout_rows
    ]
    win_start, win_end = _resolve_activity_window(dates=activity_dates, days=days)

    shift_rows = [(s, st) for s, st in all_shift_rows if win_start <= s.shift_date <= win_end]
    payout_rows = [
        (p, st)
        for p, st in all_payout_rows
        if p.period_end >= win_start and p.period_start <= win_end
    ]

    if not shift_rows and not payout_rows:
        return scrub_envelope(
            tool="get_worker_recent_shifts_and_payouts",
            as_of=as_of,
            data={
                "worker": {
                    "worker_code": worker.worker_code,
                    "masked_name": worker.masked_name,
                    "masked_phone": worker.masked_phone,
                    "masked_bank_card": worker.masked_bank_card,
                    "primary_city_code": worker.primary_city_code,
                    "primary_site_name": (
                        primary_site.name if primary_site and primary_site_visible else None
                    ),
                },
                "window_start": win_start.isoformat(),
                "window_end": win_end.isoformat(),
                "shifts": [],
                "payouts": [],
                "anomaly_flags": [],
            },
            empty_reason="no_records_in_range",
            evidence_index=[],
            known_names=known_names,
        )

    shifts_data: list[dict[str, Any]] = []
    payouts_data: list[dict[str, Any]] = []
    evidence_index: list[EvidenceIndexItem] = []
    anomaly_flags: list[str] = []

    def _add_flag(flag: str) -> None:
        if flag not in anomaly_flags:
            anomaly_flags.append(flag)

    has_shift_overtime = False
    has_paid_overtime = False
    shift_adjs_map = await load_adjustments_by_targets(
        session,
        target_entity_type="ShiftRecord",
        target_entity_ids=[shift.id for shift, _ in shift_rows],
        data_scope=data_scope,
    )
    payout_adjs_map = await load_adjustments_by_targets(
        session,
        target_entity_type="PayoutItem",
        target_entity_ids=[payout.id for payout, _ in payout_rows],
        data_scope=data_scope,
    )

    for shift, site in shift_rows:
        if shift.overtime_hours > 0:
            has_shift_overtime = True
        if shift.attendance_status in ("missing_clock", "missing_clock_out") or (
            shift.actual_clock_in_at is not None and shift.actual_clock_out_at is None
        ):
            _add_flag("missing_clock_out")
        if shift.attendance_status == "overtime_unpaid":
            _add_flag("overtime_unpaid")
        if shift.attendance_status in ("late", "pending_verification", "missing_clock_in"):
            _add_flag("attendance_anomaly")
        s_adjs = shift_adjs_map.get(shift.id, [])
        ser_s_adjs, s_delta_h, s_delta_amt = summarize_adjustments(s_adjs)

        shifts_data.append(
            {
                "shift_id": shift.id,
                "site_code": site.site_code,
                "site_name": site.name,
                "shift_date": shift.shift_date.isoformat(),
                "actual_clock_in_at": iso_dt(shift.actual_clock_in_at),
                "actual_clock_out_at": iso_dt(shift.actual_clock_out_at),
                "scheduled_hours": dec_to_float(shift.scheduled_hours),
                "approved_hours": dec_to_float(shift.approved_hours),
                "overtime_hours": dec_to_float(shift.overtime_hours),
                "attendance_status": shift.attendance_status,
                "anomaly_reason": shift.anomaly_reason,
                "hourly_rate_cny": dec_to_float(shift.hourly_rate_cny),
                "ledger_adjustments": ser_s_adjs,
                "adjustment_delta_hours": dec_to_float(s_delta_h),
                "adjustment_delta_amount_cny": dec_to_float(s_delta_amt),
                "adjusted_total_hours": dec_to_float(
                    shift.approved_hours + shift.overtime_hours + s_delta_h
                ),
            }
        )
        evidence_index.append(
            EvidenceIndexItem(
                source_type=EvidenceSourceType.SHIFT_RECORD,
                record_id=shift.id,
                verified_facts={
                    "worker_code": worker.worker_code,
                    "site_code": site.site_code,
                    "site_name": site.name,
                    "shift_date": shift.shift_date.isoformat(),
                    "scheduled_hours": dec_to_float(shift.scheduled_hours),
                    "approved_hours": dec_to_float(shift.approved_hours),
                    "overtime_hours": dec_to_float(shift.overtime_hours),
                    "attendance_status": shift.attendance_status,
                    "hourly_rate_cny": dec_to_float(shift.hourly_rate_cny),
                },
            )
        )
        evidence_index.extend(adjustment_to_evidence(adj) for adj in s_adjs)

    for payout, site in payout_rows:
        if payout.overtime_pay_cny > 0:
            has_paid_overtime = True
        deduction_details = list(payout.deduction_details or [])
        has_unlawful = any(
            not bool(entry.get("is_compliant_category", True)) for entry in deduction_details
        )
        if has_unlawful:
            _add_flag("unlawful_deduction")
        if payout.deduction_amount_cny < 0:
            _add_flag("negative_deduction")
        elif payout.deduction_amount_cny > 0:
            _add_flag("deduction_present")
        if payout.payout_status == "failed":
            _add_flag("payout_failed")
        p_adjs = payout_adjs_map.get(payout.id, [])
        ser_p_adjs, _, p_delta_amt = summarize_adjustments(p_adjs)

        payouts_data.append(
            {
                "payout_id": payout.id,
                "site_code": site.site_code,
                "site_name": site.name,
                "period_start": payout.period_start.isoformat(),
                "period_end": payout.period_end.isoformat(),
                "base_pay_cny": dec_to_float(payout.base_pay_cny),
                "overtime_pay_cny": dec_to_float(payout.overtime_pay_cny),
                "gross_amount_cny": dec_to_float(payout.gross_amount_cny),
                "deduction_amount_cny": dec_to_float(payout.deduction_amount_cny),
                "deduction_details": deduction_details,
                "has_unlawful_deduction": has_unlawful,
                "net_amount_cny": dec_to_float(payout.net_amount_cny),
                "payout_status": payout.payout_status,
                "failure_reason_code": payout.failure_reason_code,
                "failure_reason_detail": payout.failure_reason_detail,
                "ledger_adjustments": ser_p_adjs,
                "adjustment_delta_amount_cny": dec_to_float(p_delta_amt),
                "adjusted_net_amount_cny": dec_to_float(payout.net_amount_cny + p_delta_amt),
            }
        )
        facts: dict[str, VerifiedFactValue] = {
            "worker_code": worker.worker_code,
            "period_start": payout.period_start.isoformat(),
            "period_end": payout.period_end.isoformat(),
            "net_amount_cny": dec_to_float(payout.net_amount_cny),
            "deduction_amount_cny": dec_to_float(payout.deduction_amount_cny),
            "payout_status": payout.payout_status,
            "has_unlawful_deduction": has_unlawful,
        }
        if payout.failure_reason_code:
            facts["failure_reason_code"] = payout.failure_reason_code
        evidence_index.append(
            EvidenceIndexItem(
                source_type=EvidenceSourceType.PAYOUT_ITEM,
                record_id=payout.id,
                verified_facts=facts,
            )
        )
        evidence_index.extend(adjustment_to_evidence(adj) for adj in p_adjs)

    if has_shift_overtime and not has_paid_overtime:
        _add_flag("overtime_unpaid")

    payload = {
        "worker": {
            "worker_code": worker.worker_code,
            "masked_name": worker.masked_name,
            "masked_phone": worker.masked_phone,
            "masked_bank_card": worker.masked_bank_card,
            "bank_card_status": worker.bank_card_status,
            "engagement_status": worker.engagement_status,
            "primary_city_code": worker.primary_city_code,
            "primary_site_code": (
                primary_site.site_code if primary_site and primary_site_visible else None
            ),
            "primary_site_name": (
                primary_site.name if primary_site and primary_site_visible else None
            ),
        },
        "window_start": win_start.isoformat(),
        "window_end": win_end.isoformat(),
        "shifts": shifts_data,
        "payouts": payouts_data,
        "anomaly_flags": anomaly_flags,
    }
    return scrub_envelope(
        tool="get_worker_recent_shifts_and_payouts",
        as_of=as_of,
        data=payload,
        empty_reason=None,
        evidence_index=evidence_index,
        known_names=known_names,
    )


async def get_settlement_batch_summary(
    session: AsyncSession,
    query: str,
    *,
    data_scope: DataScope | None = None,
) -> ToolEnvelope:
    """查询授权 DataScope 内的结算批次（SettlementBatch）记录，附带四流合一与重叠标记。"""
    as_of = datetime.now(tz=UTC)
    stmt = (
        select(SettlementBatch, Client, Site)
        .join(Client, SettlementBatch.client_id == Client.id)
        .outerjoin(Site, SettlementBatch.site_id == Site.id)
        .order_by(SettlementBatch.period_end.desc(), SettlementBatch.batch_code.asc())
    )
    scope_clause = build_data_scope_clause(
        data_scope,
        client_col=SettlementBatch.client_id,
        site_col=SettlementBatch.site_id,
    )
    if scope_clause is not None:
        stmt = stmt.where(scope_clause)
    rows = (await session.execute(stmt)).all()

    cleaned = query.strip()
    q_lower = cleaned.lower()
    is_generic = not cleaned or (
        any(tok in q_lower for tok in ("全部", "所有", "批次", "四流", "异常"))
        and not any(
            b.batch_code.lower() in q_lower or b.id.lower() in q_lower for b, _, _ in rows
        )
    )

    matched_rows: list[tuple[SettlementBatch, Client, Site | None]] = []
    for batch, client, site in rows:
        if not cleaned or is_generic:
            matched_rows.append((batch, client, site))
            continue
        haystack = " ".join(
            [
                batch.id,
                batch.batch_code,
                client.client_code,
                client.name,
                client.city_name,
                site.site_code if site else "",
                site.name if site else "",
                site.district if site else "",
            ]
        ).lower()
        if (
            q_lower in haystack
            or batch.batch_code.lower() in q_lower
            or batch.id.lower() in q_lower
            or client.client_code.lower() in q_lower
            or client.name.lower() in q_lower
        ):
            matched_rows.append((batch, client, site))

    if not matched_rows:
        return ToolEnvelope(
            tool="get_settlement_batch_summary",
            as_of=as_of,
            data=[],
            empty_reason="no_records_in_range",
            evidence_index=[],
        )

    summaries: list[dict[str, Any]] = []
    evidence_index: list[EvidenceIndexItem] = []
    known_names: list[str] = []

    for batch, client, site in matched_rows[:10]:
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

        payout_w_stmt = (
            select(PayoutItem.worker_id)
            .where(
                PayoutItem.settlement_batch_id == batch.id,
                PayoutItem.client_id == client.id,
            )
            .distinct()
        )
        p_scope = build_data_scope_clause(
            data_scope,
            client_col=PayoutItem.client_id,
            site_col=PayoutItem.site_id,
        )
        if p_scope is not None:
            payout_w_stmt = payout_w_stmt.where(p_scope)
        payout_worker_ids = set((await session.execute(payout_w_stmt)).scalars().all())

        shift_w_stmt = (
            select(ShiftRecord.worker_id)
            .where(
                ShiftRecord.settlement_batch_id == batch.id,
                ShiftRecord.client_id == client.id,
            )
            .distinct()
        )
        s_scope = build_data_scope_clause(
            data_scope,
            client_col=ShiftRecord.client_id,
            site_col=ShiftRecord.site_id,
        )
        if s_scope is not None:
            shift_w_stmt = shift_w_stmt.where(s_scope)
        shift_worker_ids = set((await session.execute(shift_w_stmt)).scalars().all())
        batch_worker_ids = sorted(payout_worker_ids | shift_worker_ids)

        active_overlaps: list[dict[str, str]] = []
        if batch_worker_ids:
            overlap_rows = (
                await session.execute(
                    select(Worker, ClientEmployeeDirectory)
                    .join(
                        ClientEmployeeDirectory,
                        ClientEmployeeDirectory.identity_match_key == Worker.identity_match_key,
                    )
                    .where(
                        ClientEmployeeDirectory.client_id == client.id,
                        ClientEmployeeDirectory.employment_status == "active",
                        Worker.id.in_(batch_worker_ids),
                    )
                    .order_by(Worker.worker_code.asc())
                )
            ).all()
            for worker, dir_entry in overlap_rows:
                known_names.append(worker.real_name)
                active_overlaps.append(
                    {
                        "worker_code": worker.worker_code,
                        "masked_name": worker.masked_name,
                        "employee_ref_code": dir_entry.employee_ref_code,
                        "department_tag": dir_entry.department_tag,
                    }
                )
                evidence_index.append(
                    EvidenceIndexItem(
                        source_type=EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY,
                        record_id=dir_entry.id,
                        verified_facts={
                            "batch_code": batch.batch_code,
                            "employee_ref_code": dir_entry.employee_ref_code,
                            "worker_code": worker.worker_code,
                            "masked_name": worker.masked_name,
                            "employment_status": dir_entry.employment_status,
                            "department_tag": dir_entry.department_tag,
                        },
                    )
                )

        b_adjs = await load_adjustments_for_batch(
            session, batch_id=batch.id, data_scope=data_scope
        )
        ser_b_adjs, b_delta_h, b_delta_amt = summarize_adjustments(b_adjs)

        summaries.append(
            {
                "batch_id": batch.id,
                "batch_code": batch.batch_code,
                "client_code": client.client_code,
                "client_name": client.name,
                "site_code": site.site_code if site else None,
                "site_name": site.name if site else None,
                "period_start": batch.period_start.isoformat(),
                "period_end": batch.period_end.isoformat(),
                "total_amount_cny": dec_to_float(batch.total_amount_cny),
                "ledger_adjustments": ser_b_adjs,
                "adjustment_delta_hours": dec_to_float(b_delta_h),
                "adjustment_delta_amount_cny": dec_to_float(b_delta_amt),
                "adjusted_total_amount_cny": dec_to_float(batch.total_amount_cny + b_delta_amt),
                "worker_count": batch.worker_count,
                "batch_status": batch.batch_status,
                "four_flow_passed": four_flow_passed,
                "four_flow_gaps": four_flow_gaps,
                "active_employee_overlap_count": len(active_overlaps),
                "active_employee_overlaps": active_overlaps,
                "audit_passed": four_flow_passed and len(active_overlaps) == 0,
            }
        )
        evidence_index.append(
            EvidenceIndexItem(
                source_type=EvidenceSourceType.SETTLEMENT_BATCH,
                record_id=batch.id,
                verified_facts={
                    "batch_code": batch.batch_code,
                    "total_amount_cny": dec_to_float(batch.total_amount_cny),
                    "worker_count": batch.worker_count,
                    "four_flow_passed": four_flow_passed,
                    "active_employee_overlap_count": len(active_overlaps),
                    "audit_passed": four_flow_passed and len(active_overlaps) == 0,
                },
            )
        )
        evidence_index.extend(adjustment_to_evidence(adj) for adj in b_adjs)

    return scrub_envelope(
        tool="get_settlement_batch_summary",
        as_of=as_of,
        data=summaries,
        empty_reason=None,
        evidence_index=evidence_index,
        known_names=known_names,
    )


async def get_high_risk_pending_overview(
    session: AsyncSession,
    staff_role: str,
    *,
    staff_permissions: frozenset[str] | None = None,
    data_scope: DataScope | None = None,
) -> ToolEnvelope:
    """按风险等级优先汇总授权 DataScope 内的待审人工审批单。"""
    as_of = datetime.now(tz=UTC)
    pending_rows = (
        await session.execute(
            select(ApprovalRequest, DispositionPlan)
            .join(DispositionPlan, ApprovalRequest.disposition_plan_id == DispositionPlan.id)
            .where(ApprovalRequest.status == "pending")
            .order_by(ApprovalRequest.due_at.asc(), ApprovalRequest.created_at.asc())
        )
    ).all()

    if not pending_rows:
        return ToolEnvelope(
            tool="get_high_risk_pending_overview",
            as_of=as_of,
            data={
                "staff_role": staff_role,
                "total_pending_count": 0,
                "role_pending_count": 0,
                "high_risk_pending_count": 0,
                "medium_risk_pending_count": 0,
                "low_risk_pending_count": 0,
                "by_role": {ActorRole.OPERATOR.value: 0},
                "items": [],
            },
            empty_reason="no_records_in_range",
            evidence_index=[],
        )

    ticket_ids = [appr.entity_id for appr, _ in pending_rows if appr.entity_type == "Ticket"]
    cr_ids = [appr.entity_id for appr, _ in pending_rows if appr.entity_type == "ComplianceReview"]

    ticket_labels: dict[str, str] = {}
    ticket_worker_ids: dict[str, str] = {}
    visible_ticket_ids: set[str] = set()
    known_names: list[str] = []
    if ticket_ids:
        t_stmt = (
            select(Ticket, Worker, Site)
            .join(Worker, Ticket.worker_id == Worker.id)
            .outerjoin(Site, Ticket.site_id == Site.id)
            .where(Ticket.id.in_(ticket_ids))
        )
        t_scope = build_data_scope_clause(
            data_scope,
            client_col=Ticket.client_id,
            site_col=Ticket.site_id,
        )
        if t_scope is not None:
            t_stmt = t_stmt.where(t_scope)
        t_rows = (await session.execute(t_stmt)).all()
        for ticket, worker, site in t_rows:
            visible_ticket_ids.add(ticket.id)
            ticket_worker_ids[ticket.id] = worker.id
            known_names.append(worker.real_name)
            site_label = site.name if site else "服务工单"
            ticket_labels[ticket.id] = f"{worker.masked_name}（{worker.worker_code}）· {site_label}"

    cr_labels: dict[str, str] = {}
    visible_cr_ids: set[str] = set()
    if cr_ids:
        cr_stmt = (
            select(ComplianceReview, Client, Site)
            .join(Client, ComplianceReview.client_id == Client.id)
            .outerjoin(Site, ComplianceReview.site_id == Site.id)
            .where(ComplianceReview.id.in_(cr_ids))
        )
        cr_scope = build_data_scope_clause(
            data_scope,
            client_col=ComplianceReview.client_id,
            site_col=ComplianceReview.site_id,
        )
        if cr_scope is not None:
            cr_stmt = cr_stmt.where(cr_scope)
        cr_rows = (await session.execute(cr_stmt)).all()
        for cr, client, site in cr_rows:
            visible_cr_ids.add(cr.id)
            site_suffix = f" · {site.name}" if site else ""
            cr_labels[cr.id] = f"{client.name}{site_suffix}（{cr.review_code}）"

    filtered_pending_rows = [
        (appr, plan)
        for appr, plan in pending_rows
        if (appr.entity_type == "Ticket" and appr.entity_id in visible_ticket_ids)
        or (appr.entity_type == "ComplianceReview" and appr.entity_id in visible_cr_ids)
    ]
    if not filtered_pending_rows:
        return ToolEnvelope(
            tool="get_high_risk_pending_overview",
            as_of=as_of,
            data={
                "staff_role": staff_role,
                "total_pending_count": 0,
                "role_pending_count": 0,
                "high_risk_pending_count": 0,
                "medium_risk_pending_count": 0,
                "low_risk_pending_count": 0,
                "by_role": {ActorRole.OPERATOR.value: 0},
                "items": [],
            },
            empty_reason="no_records_in_range",
            evidence_index=[],
        )

    items: list[dict[str, Any]] = []
    high_cnt = 0
    med_cnt = 0
    low_cnt = 0
    role_cnt = 0
    by_role: dict[str, int] = {ActorRole.OPERATOR.value: 0}
    evidence_index: list[EvidenceIndexItem] = []

    sorted_rows = sorted(
        filtered_pending_rows,
        key=lambda pair: (
            _RISK_SORT_ORDER.get(pair[0].risk_level, 9),
            pair[0].due_at,
            pair[0].id,
        ),
    )

    pending_worker_adjs = await load_adjustments_by_workers(
        session,
        worker_ids=list(ticket_worker_ids.values()),
        data_scope=data_scope,
    )

    for appr, plan in sorted_rows:
        if appr.risk_level == "high":
            high_cnt += 1
        elif appr.risk_level == "medium":
            med_cnt += 1
        else:
            low_cnt += 1

        by_role[appr.assigned_role] = by_role.get(appr.assigned_role, 0) + 1
        required_perm = (
            appr.required_permission or resolve_required_permission_for_risk(appr.risk_level).value
        )
        belongs_to_role = (
            (required_perm in staff_permissions)
            if staff_permissions is not None
            else (appr.assigned_role == staff_role)
        )
        if belongs_to_role:
            role_cnt += 1

        subject_label = (
            ticket_labels.get(appr.entity_id, appr.entity_id)
            if appr.entity_type == "Ticket"
            else cr_labels.get(appr.entity_id, appr.entity_id)
        )
        linked_worker_adjs = (
            pending_worker_adjs.get(ticket_worker_ids.get(appr.entity_id, ""), [])
            if appr.entity_type == "Ticket"
            else []
        )
        items.append(
            {
                "approval_id": appr.id,
                "entity_type": appr.entity_type,
                "entity_id": appr.entity_id,
                "subject_label": subject_label,
                "risk_level": appr.risk_level,
                "assigned_role": appr.assigned_role,
                "belongs_to_current_role": belongs_to_role,
                "due_at": appr.due_at.isoformat(),
                "has_new_pending_message": appr.has_new_pending_message,
                "guardrail_reasons": list(appr.guardrail_reasons or []),
                "ledger_adjustment_count": len(linked_worker_adjs),
                "summary": plan.summary,
            }
        )
        if linked_worker_adjs and len(evidence_index) < 6:
            evidence_index.append(adjustment_to_evidence(linked_worker_adjs[-1]))

        # 透传待审拟议处置方案中已核验通过（verified）的既有证据引证（最多 6 条）
        raw_cits: Any = plan.evidence_citations
        if len(evidence_index) < 6 and isinstance(raw_cits, list):
            for raw_cit in cast(list[Any], raw_cits):
                if not isinstance(raw_cit, dict) or len(evidence_index) >= 6:
                    continue
                cit_dict = cast(dict[str, Any], raw_cit)
                if cit_dict.get("verification_status") != EvidenceVerificationStatus.VERIFIED.value:
                    continue
                src = cit_dict.get("source_type")
                rec_id = cit_dict.get("record_id")
                facts = cit_dict.get("verified_facts")
                if isinstance(src, str) and isinstance(rec_id, str) and isinstance(facts, dict):
                    try:
                        evidence_index.append(
                            EvidenceIndexItem(
                                source_type=EvidenceSourceType(src),
                                record_id=rec_id,
                                verified_facts=cast(dict[str, VerifiedFactValue], facts),
                            )
                        )
                    except Exception:
                        continue

    overview = {
        "staff_role": staff_role,
        "total_pending_count": len(items),
        "role_pending_count": role_cnt,
        "high_risk_pending_count": high_cnt,
        "medium_risk_pending_count": med_cnt,
        "low_risk_pending_count": low_cnt,
        "by_role": by_role,
        "items": items[:15],
    }

    return scrub_envelope(
        tool="get_high_risk_pending_overview",
        as_of=as_of,
        data=overview,
        empty_reason=None,
        evidence_index=evidence_index,
        known_names=known_names,
    )
