"""Read-only Workbench query service for Approval Queue, Cases List, and 4-piece Cockpit Detail."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.api.services.entity_adapter import (
    CanonicalEntityType,
    get_compliance_review_model,
    normalize_entity_type,
)
from wings.delivery_and_audit import (
    GUARDRAIL_FAILURE_REASONS,
    AgentRunTraceRecord,
    AuditEventRecord,
    DeliveryAuditRepository,
    HighSignalCategory,
    PostgresSpendReader,
    compute_failure_mode_key,
)
from wings.domain_ledger import (
    ApprovalRequest,
    Client,
    DispositionPlan,
    Site,
    Ticket,
    TicketMessage,
    Worker,
)
from wings.model_gateway import SpendReader
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    EvidenceCitation,
    OutboundOrigin,
    RiskLevel,
)

_RISK_SORT_RANK: dict[str, int] = {
    RiskLevel.HIGH.value: 0,
    RiskLevel.MEDIUM.value: 1,
    RiskLevel.LOW.value: 2,
}


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _compute_sla_metrics(
    *,
    approval_status: str,
    due_at: datetime,
    now: datetime,
) -> tuple[bool, int, int]:
    """Compute real-time overdue flag, overdue_minutes, and remaining SLA minutes."""
    due_utc = _to_utc(due_at)
    now_utc = _to_utc(now)
    if approval_status != ApprovalStatus.PENDING.value:
        return False, 0, 0
    delta_seconds = (due_utc - now_utc).total_seconds()
    if delta_seconds < 0:
        return True, max(int((-delta_seconds) // 60), 1), 0
    return False, 0, max(int(delta_seconds // 60), 0)


def _empty_str_list() -> list[str]:
    return []


def _empty_dict_list() -> list[dict[str, Any]]:
    return []


def _empty_citations() -> list[EvidenceCitation]:
    return []


class ApprovalQueueItem(BaseModel):
    """Single row in the pending/historical approval inbox queue."""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    entity_type: CanonicalEntityType
    entity_id: str
    turn_no: int
    disposition_plan_id: str
    status: ApprovalStatus
    risk_level: RiskLevel
    assigned_role: ActorRole
    due_at: datetime
    overdue: bool
    overdue_minutes: int
    sla_remaining_minutes: int
    has_new_pending_message: bool
    guardrail_reasons: list[str] = Field(default_factory=_empty_str_list)
    summary: str
    intent: str
    entity_status: str
    subject_label: str
    created_at: datetime
    updated_at: datetime
    decided_by_role: ActorRole | None = None
    decided_at: datetime | None = None


class ApprovalQueueResponse(BaseModel):
    """Sorted approval inbox response with real-time SLA overdue summary."""

    model_config = ConfigDict(extra="forbid")

    total: int
    overdue_count: int
    items: list[ApprovalQueueItem]
    as_of: datetime


class BudgetStatusSummary(BaseModel):
    """Global daily & monthly LLM budget status for workbench top banner."""

    model_config = ConfigDict(extra="forbid")

    daily_spend_cny: Decimal
    daily_budget_cny: Decimal
    daily_utilization_pct: float
    monthly_spend_cny: Decimal
    monthly_budget_cny: Decimal
    monthly_utilization_pct: float
    warning_active: bool
    circuit_open: bool


class FailureModeSummaryItem(BaseModel):
    """Deduplicated failure-mode bucket for high-signal feedback pool."""

    model_config = ConfigDict(extra="forbid")

    failure_mode_key: str
    category: str
    reason: str
    count: int
    representative_entity_type: CanonicalEntityType
    representative_entity_id: str


class CaseListItem(BaseModel):
    """Unified summary row for Tickets and ComplianceReviews."""

    model_config = ConfigDict(extra="forbid")

    entity_type: CanonicalEntityType
    entity_id: str
    status: str
    risk_level: RiskLevel
    turn_no: int
    city_code: str | None = None
    subject_code: str
    subject_masked_name: str
    site_code: str | None = None
    latest_approval_id: str | None = None
    latest_approval_status: ApprovalStatus | None = None
    assigned_role: ActorRole | None = None
    due_at: datetime | None = None
    overdue: bool = False
    has_new_pending_message: bool = False
    latest_prompt_version: str | None = None
    latest_summary: str | None = None
    guardrail_reasons: list[str] = Field(default_factory=_empty_str_list)
    is_high_signal: bool = False
    high_signal_categories: list[str] = Field(default_factory=_empty_str_list)
    high_signal_reason: str | None = None
    failure_mode_key: str | None = None
    cumulative_cost_cny: Decimal
    created_at: datetime
    updated_at: datetime


class CaseListResponse(BaseModel):
    """Unified cases listing with high-signal deduplication metadata & budget banner."""

    model_config = ConfigDict(extra="forbid")

    total: int
    high_signal_total: int
    high_signal_category_counts: dict[str, int] = Field(default_factory=dict)
    items: list[CaseListItem]
    failure_mode_summary: list[FailureModeSummaryItem]
    budget_status: BudgetStatusSummary
    as_of: datetime


class MaskedSubjectDetail(BaseModel):
    """Irreversibly masked subject metadata (ZERO raw PII)."""

    model_config = ConfigDict(extra="forbid")

    subject_code: str
    masked_name: str
    masked_phone: str | None = None
    site_code: str | None = None
    site_name: str | None = None
    client_code: str | None = None


class TimelineMessageItem(BaseModel):
    """Single redacted message in the entity conversation timeline."""

    model_config = ConfigDict(extra="forbid")

    id: str
    turn_no: int
    role: str
    content_redacted: str
    event_id: str | None = None
    occurred_at: datetime
    created_at: datetime


class RiskBreakdownDetail(BaseModel):
    """Risk tier & deterministic vs model guardrail provenance breakdown."""

    model_config = ConfigDict(extra="forbid")

    prescreen_risk_level: RiskLevel
    effective_risk_level: RiskLevel
    guardrail_reasons: list[str] = Field(default_factory=_empty_str_list)
    prescreen_matched_rules: list[dict[str, Any]] = Field(default_factory=_empty_dict_list)
    injection_suspected: bool = False
    is_overlength: bool = False
    claims_missing_record: bool = False


class DispositionPlanDetail(BaseModel):
    """Structured AI DispositionPlan presented in the editable approval cockpit."""

    model_config = ConfigDict(extra="forbid")

    id: str
    turn_no: int
    risk_level: RiskLevel
    intent: str
    summary: str
    proposed_reply: str
    reconcile_action: dict[str, Any] | None = None
    guardrail_reasons: list[str] = Field(default_factory=_empty_str_list)
    auto_closable: bool
    created_at: datetime


class ApprovalDetail(BaseModel):
    """Detailed view of a current or historical ApprovalRequest."""

    model_config = ConfigDict(extra="forbid")

    id: str
    turn_no: int
    disposition_plan_id: str
    status: ApprovalStatus
    risk_level: RiskLevel
    assigned_role: ActorRole
    due_at: datetime
    overdue: bool
    overdue_minutes: int
    sla_remaining_minutes: int
    has_new_pending_message: bool
    guardrail_reasons: list[str] = Field(default_factory=_empty_str_list)
    edited_disposition: dict[str, Any] | None = None
    decided_by_role: ActorRole | None = None
    decision_note: str | None = None
    decided_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OutboundMessageDetail(BaseModel):
    """Append-Only formal OutboundMessage history item."""

    model_config = ConfigDict(extra="forbid")

    id: str
    turn_no: int
    origin: OutboundOrigin
    ai_label: str
    content: str
    amended_from_message_id: str | None = None
    created_at: datetime


class AgentRunTraceDetail(BaseModel):
    """Append-Only single-turn trace with redacted spans and 5-tuple attribution."""

    model_config = ConfigDict(extra="forbid")

    id: str
    thread_id: str
    session_id: str
    turn_no: int
    status: str
    failure_reason: str | None = None
    step_spans: list[dict[str, Any]] = Field(default_factory=_empty_dict_list)
    ttft_ms: int
    total_ms: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    estimated_cost_cny: Decimal
    git_sha: str
    prompt_version: str
    rule_set_version: str
    model_provider: str
    model_id: str
    created_at: datetime


class AuditEventDetail(BaseModel):
    """Append-Only compliance and HITL decision AuditEvent item."""

    model_config = ConfigDict(extra="forbid")

    id: str
    turn_no: int
    event_type: str
    actor_role: str | None = None
    high_signal_tag: str | None = None
    payload: dict[str, Any]
    created_at: datetime


class CaseDetailResponse(BaseModel):
    """Full 4-piece HITL approval cockpit payload for Ticket or ComplianceReview."""

    model_config = ConfigDict(extra="forbid")

    entity_type: CanonicalEntityType
    entity_id: str
    status: str
    turn_no: int
    thread_id: str | None = None
    risk_level: RiskLevel
    prescreen_risk_level: RiskLevel
    city_code: str | None = None
    subject: MaskedSubjectDetail
    prompt_version: str | None = None
    rule_set_version: str | None = None
    cumulative_cost_cny: Decimal
    is_high_signal: bool
    high_signal_categories: list[str] = Field(default_factory=_empty_str_list)
    high_signal_reason: str | None = None
    failure_mode_key: str | None = None
    has_new_pending_message: bool = False
    # 4-piece approval cockpit
    timeline: list[TimelineMessageItem]
    risk_breakdown: RiskBreakdownDetail
    latest_disposition_plan: DispositionPlanDetail | None = None
    current_approval: ApprovalDetail | None = None
    approval_history: list[ApprovalDetail]
    evidence_citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    outbound_messages: list[OutboundMessageDetail]
    traces: list[AgentRunTraceDetail]
    audit_events: list[AuditEventDetail]
    created_at: datetime
    updated_at: datetime


class WorkbenchQueryService:
    """Read-only aggregation service for Workbench inbox, case list, and 4-piece detail."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        daily_budget_cny: Decimal,
        monthly_budget_cny: Decimal,
        spend_reader: SpendReader | None = None,
        audit_repo: DeliveryAuditRepository | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._daily_budget_cny = daily_budget_cny
        self._monthly_budget_cny = monthly_budget_cny
        self._spend_reader = spend_reader or PostgresSpendReader(session_factory=session_factory)
        self._audit_repo = audit_repo or DeliveryAuditRepository()

    async def _compute_budget_status(self, now: datetime) -> BudgetStatusSummary:
        daily_spend = await self._spend_reader.get_daily_spend_cny(now)
        monthly_spend = await self._spend_reader.get_monthly_spend_cny(now)
        daily_pct = round(
            float((daily_spend / self._daily_budget_cny) * Decimal("100"))
            if self._daily_budget_cny > Decimal("0")
            else 0.0,
            2,
        )
        monthly_pct = round(
            float((monthly_spend / self._monthly_budget_cny) * Decimal("100"))
            if self._monthly_budget_cny > Decimal("0")
            else 0.0,
            2,
        )
        warning_active = daily_pct >= 80.0 or monthly_pct >= 80.0
        circuit_open = (
            daily_spend >= self._daily_budget_cny or monthly_spend >= self._monthly_budget_cny
        )
        return BudgetStatusSummary(
            daily_spend_cny=daily_spend,
            daily_budget_cny=self._daily_budget_cny,
            daily_utilization_pct=daily_pct,
            monthly_spend_cny=monthly_spend,
            monthly_budget_cny=self._monthly_budget_cny,
            monthly_utilization_pct=monthly_pct,
            warning_active=warning_active,
            circuit_open=circuit_open,
        )

    async def list_approvals(
        self,
        *,
        assigned_role: ActorRole | None = None,
        approval_status: ApprovalStatus | Literal["all"] = ApprovalStatus.PENDING,
        risk_level: RiskLevel | None = None,
        overdue_only: bool = False,
        entity_type: str | None = None,
    ) -> ApprovalQueueResponse:
        """Query ApprovalRequests with real-time SLA overdue calculation and priority sorting."""
        now = datetime.now(tz=UTC)
        norm_entity_type = normalize_entity_type(entity_type) if entity_type else None

        async with self._session_factory() as session:
            stmt = select(ApprovalRequest, DispositionPlan).join(
                DispositionPlan, ApprovalRequest.disposition_plan_id == DispositionPlan.id
            )
            if approval_status != "all":
                stmt = stmt.where(ApprovalRequest.status == approval_status.value)
            if assigned_role is not None:
                stmt = stmt.where(ApprovalRequest.assigned_role == assigned_role.value)
            if risk_level is not None:
                stmt = stmt.where(ApprovalRequest.risk_level == risk_level.value)
            if norm_entity_type is not None:
                stmt = stmt.where(ApprovalRequest.entity_type == norm_entity_type)

            rows = (await session.execute(stmt)).all()

            ticket_ids = [appr.entity_id for appr, _ in rows if appr.entity_type == "Ticket"]
            ticket_meta: dict[str, tuple[str, str]] = {}
            if ticket_ids:
                t_rows = (
                    await session.execute(
                        select(
                            Ticket.id,
                            Ticket.status,
                            Worker.worker_code,
                            Worker.masked_name,
                            Site.site_code,
                        )
                        .join(Worker, Ticket.worker_id == Worker.id)
                        .outerjoin(Site, Ticket.site_id == Site.id)
                        .where(Ticket.id.in_(ticket_ids))
                    )
                ).all()
                for tid, tstatus, wcode, mname, scode in t_rows:
                    label = f"{mname} ({wcode})" + (f" · {scode}" if scode else "")
                    ticket_meta[tid] = (tstatus, label)

            cr_ids = [appr.entity_id for appr, _ in rows if appr.entity_type == "ComplianceReview"]
            cr_meta: dict[str, tuple[str, str]] = {}
            cr_model = get_compliance_review_model()
            if cr_ids and cr_model is not None:
                c_rows = (
                    await session.execute(
                        select(
                            cr_model.id,
                            cr_model.status,
                            cr_model.review_type,
                            Client.client_code,
                            Client.name,
                            Site.site_code,
                        )
                        .join(Client, cr_model.client_id == Client.id)
                        .outerjoin(Site, cr_model.site_id == Site.id)
                        .where(cr_model.id.in_(cr_ids))
                    )
                ).all()
                for cid, cstatus, rtype, ccode, cname, scode in c_rows:
                    label = f"{cname} ({ccode}) · {rtype}" + (f" · {scode}" if scode else "")
                    cr_meta[str(cid)] = (str(cstatus), label)

            items: list[ApprovalQueueItem] = []
            for appr, plan in rows:
                overdue, overdue_minutes, sla_remaining = _compute_sla_metrics(
                    approval_status=appr.status,
                    due_at=appr.due_at,
                    now=now,
                )
                if overdue_only and not overdue:
                    continue

                ent_type = normalize_entity_type(appr.entity_type)
                if ent_type == "Ticket":
                    ent_status, subject_label = ticket_meta.get(
                        appr.entity_id, ("pending_approval", appr.entity_id)
                    )
                else:
                    ent_status, subject_label = cr_meta.get(
                        appr.entity_id, ("pending_approval", appr.entity_id)
                    )
                items.append(
                    ApprovalQueueItem(
                        approval_id=appr.id,
                        entity_type=ent_type,
                        entity_id=appr.entity_id,
                        turn_no=appr.turn_no,
                        disposition_plan_id=appr.disposition_plan_id,
                        status=ApprovalStatus(appr.status),
                        risk_level=RiskLevel(appr.risk_level),
                        assigned_role=ActorRole(appr.assigned_role),
                        due_at=appr.due_at,
                        overdue=overdue,
                        overdue_minutes=overdue_minutes,
                        sla_remaining_minutes=sla_remaining,
                        has_new_pending_message=bool(appr.has_new_pending_message),
                        guardrail_reasons=list(appr.guardrail_reasons or []),
                        summary=plan.summary,
                        intent=plan.intent,
                        entity_status=ent_status,
                        subject_label=subject_label,
                        created_at=appr.created_at,
                        updated_at=appr.updated_at,
                        decided_by_role=(
                            ActorRole(appr.decided_by_role) if appr.decided_by_role else None
                        ),
                        decided_at=appr.decided_at,
                    )
                )

        # Deterministic queue sort: overdue -> risk high>medium>low -> new pending msg -> oldest
        items.sort(
            key=lambda item: (
                0 if item.overdue else 1,
                _RISK_SORT_RANK.get(item.risk_level.value, 9),
                0 if item.has_new_pending_message else 1,
                _to_utc(item.created_at),
                item.approval_id,
            )
        )
        overdue_count = sum(1 for item in items if item.overdue)
        return ApprovalQueueResponse(
            total=len(items),
            overdue_count=overdue_count,
            items=items,
            as_of=now,
        )

    async def list_cases(
        self,
        *,
        entity_type: str | None = None,
        entity_status: str | None = None,
        risk_level: RiskLevel | None = None,
        assigned_role: ActorRole | None = None,
        high_signal_only: bool = False,
        high_signal_category: HighSignalCategory | None = None,
    ) -> CaseListResponse:
        """List entities with high-signal 4-category filters, dedup metadata, & budget status."""
        now = datetime.now(tz=UTC)
        norm_entity_type = normalize_entity_type(entity_type) if entity_type else None
        budget_status = await self._compute_budget_status(now)

        items: list[CaseListItem] = []

        async with self._session_factory() as session:
            # 1. Load Tickets (unless filtered exclusively to ComplianceReview)
            if norm_entity_type in (None, "Ticket"):
                t_stmt = (
                    select(Ticket, Worker, Site)
                    .join(Worker, Ticket.worker_id == Worker.id)
                    .outerjoin(Site, Ticket.site_id == Site.id)
                    .order_by(Ticket.updated_at.desc(), Ticket.created_at.desc())
                )
                if entity_status:
                    t_stmt = t_stmt.where(Ticket.status == entity_status.strip())
                if risk_level is not None:
                    t_stmt = t_stmt.where(Ticket.risk_level == risk_level.value)

                t_rows = (await session.execute(t_stmt)).all()
                ticket_ids = [t.id for t, _, _ in t_rows]

                latest_approvals: dict[str, ApprovalRequest] = {}
                latest_plans: dict[str, DispositionPlan] = {}
                latest_prompts: dict[str, str] = {}
                trace_failure_by_entity: dict[str, str] = {}
                hs_tags_by_entity: dict[str, list[str]] = {}

                if ticket_ids:
                    apprs = (
                        (
                            await session.execute(
                                select(ApprovalRequest)
                                .where(
                                    ApprovalRequest.entity_type == "Ticket",
                                    ApprovalRequest.entity_id.in_(ticket_ids),
                                )
                                .order_by(
                                    ApprovalRequest.turn_no.desc(),
                                    ApprovalRequest.created_at.desc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for appr in apprs:
                        latest_approvals.setdefault(appr.entity_id, appr)

                    plans = (
                        (
                            await session.execute(
                                select(DispositionPlan)
                                .where(
                                    DispositionPlan.entity_type == "Ticket",
                                    DispositionPlan.entity_id.in_(ticket_ids),
                                )
                                .order_by(
                                    DispositionPlan.turn_no.desc(),
                                    DispositionPlan.created_at.desc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for plan in plans:
                        latest_plans.setdefault(plan.entity_id, plan)

                    traces = (
                        (
                            await session.execute(
                                select(AgentRunTraceRecord)
                                .where(
                                    AgentRunTraceRecord.entity_type == "Ticket",
                                    AgentRunTraceRecord.entity_id.in_(ticket_ids),
                                )
                                .order_by(
                                    AgentRunTraceRecord.turn_no.desc(),
                                    AgentRunTraceRecord.created_at.desc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for tr in traces:
                        latest_prompts.setdefault(tr.entity_id, tr.prompt_version)
                        if tr.failure_reason:
                            trace_failure_by_entity.setdefault(tr.entity_id, tr.failure_reason)

                    hs_events = (
                        await session.execute(
                            select(AuditEventRecord.entity_id, AuditEventRecord.high_signal_tag)
                            .where(
                                AuditEventRecord.entity_type == "Ticket",
                                AuditEventRecord.entity_id.in_(ticket_ids),
                                AuditEventRecord.high_signal_tag.is_not(None),
                            )
                            .order_by(AuditEventRecord.created_at.asc())
                        )
                    ).all()
                    for eid, tag in hs_events:
                        if tag:
                            bucket = hs_tags_by_entity.setdefault(eid, [])
                            if tag not in bucket:
                                bucket.append(tag)

                for ticket, worker, site_raw in t_rows:
                    site = cast(Site | None, site_raw)
                    appr = latest_approvals.get(ticket.id)
                    if assigned_role is not None and (
                        appr is None or appr.assigned_role != assigned_role.value
                    ):
                        continue

                    categories = list(hs_tags_by_entity.get(ticket.id, []))
                    guard_hit = next(
                        (
                            r
                            for r in (ticket.guardrail_reasons or [])
                            if r in GUARDRAIL_FAILURE_REASONS
                        ),
                        None,
                    )
                    trace_fail = trace_failure_by_entity.get(ticket.id)
                    if (
                        (ticket.is_high_signal or guard_hit or trace_fail)
                        and HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value not in categories
                        and (guard_hit or trace_fail or not categories)
                    ):
                        categories.append(HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value)
                    is_hs = bool(ticket.is_high_signal or categories)

                    primary_category = categories[0] if categories else None
                    hs_reason = (
                        ticket.high_signal_reason or trace_fail or guard_hit or primary_category
                    )
                    failure_mode_key = (
                        compute_failure_mode_key(
                            category=primary_category,
                            reason=hs_reason,
                            entity_type="Ticket",
                        )
                        if primary_category is not None
                        else None
                    )

                    overdue = False
                    if appr is not None:
                        overdue, _, _ = _compute_sla_metrics(
                            approval_status=appr.status,
                            due_at=appr.due_at,
                            now=now,
                        )

                    plan = latest_plans.get(ticket.id)
                    items.append(
                        CaseListItem(
                            entity_type="Ticket",
                            entity_id=ticket.id,
                            status=ticket.status,
                            risk_level=RiskLevel(ticket.risk_level),
                            turn_no=ticket.turn_no,
                            city_code=ticket.city_code,
                            subject_code=worker.worker_code,
                            subject_masked_name=worker.masked_name,
                            site_code=site.site_code if site is not None else None,
                            latest_approval_id=appr.id if appr is not None else None,
                            latest_approval_status=(
                                ApprovalStatus(appr.status) if appr is not None else None
                            ),
                            assigned_role=(
                                ActorRole(appr.assigned_role) if appr is not None else None
                            ),
                            due_at=appr.due_at if appr is not None else None,
                            overdue=overdue,
                            has_new_pending_message=(
                                bool(appr.has_new_pending_message) if appr is not None else False
                            ),
                            latest_prompt_version=latest_prompts.get(ticket.id),
                            latest_summary=plan.summary if plan is not None else None,
                            guardrail_reasons=list(ticket.guardrail_reasons or []),
                            is_high_signal=is_hs,
                            high_signal_categories=categories,
                            high_signal_reason=hs_reason if is_hs else None,
                            failure_mode_key=failure_mode_key,
                            cumulative_cost_cny=Decimal(ticket.cumulative_cost_cny),
                            created_at=ticket.created_at,
                            updated_at=ticket.updated_at,
                        )
                    )

            # 2. ComplianceReview seamless integration
            cr_model = get_compliance_review_model()
            if cr_model is not None and norm_entity_type in (None, "ComplianceReview"):
                cr_stmt = (
                    select(cr_model, Client, Site)
                    .join(Client, cr_model.client_id == Client.id)
                    .outerjoin(Site, cr_model.site_id == Site.id)
                    .order_by(cr_model.updated_at.desc(), cr_model.created_at.desc())
                )
                if entity_status:
                    cr_stmt = cr_stmt.where(cr_model.status == entity_status.strip())
                if risk_level is not None:
                    cr_stmt = cr_stmt.where(cr_model.risk_level == risk_level.value)
                cr_rows = (await session.execute(cr_stmt)).all()
                cr_ids_list = [str(cr.id) for cr, _, _ in cr_rows]

                cr_latest_approvals: dict[str, ApprovalRequest] = {}
                cr_latest_plans: dict[str, DispositionPlan] = {}
                cr_latest_prompts: dict[str, str] = {}
                cr_trace_failures: dict[str, str] = {}
                cr_hs_tags: dict[str, list[str]] = {}

                if cr_ids_list:
                    cr_apprs = (
                        (
                            await session.execute(
                                select(ApprovalRequest)
                                .where(
                                    ApprovalRequest.entity_type == "ComplianceReview",
                                    ApprovalRequest.entity_id.in_(cr_ids_list),
                                )
                                .order_by(
                                    ApprovalRequest.turn_no.desc(),
                                    ApprovalRequest.created_at.desc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for appr in cr_apprs:
                        cr_latest_approvals.setdefault(appr.entity_id, appr)

                    cr_plans = (
                        (
                            await session.execute(
                                select(DispositionPlan)
                                .where(
                                    DispositionPlan.entity_type == "ComplianceReview",
                                    DispositionPlan.entity_id.in_(cr_ids_list),
                                )
                                .order_by(
                                    DispositionPlan.turn_no.desc(),
                                    DispositionPlan.created_at.desc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for plan in cr_plans:
                        cr_latest_plans.setdefault(plan.entity_id, plan)

                    cr_traces = (
                        (
                            await session.execute(
                                select(AgentRunTraceRecord)
                                .where(
                                    AgentRunTraceRecord.entity_type == "ComplianceReview",
                                    AgentRunTraceRecord.entity_id.in_(cr_ids_list),
                                )
                                .order_by(
                                    AgentRunTraceRecord.turn_no.desc(),
                                    AgentRunTraceRecord.created_at.desc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for tr in cr_traces:
                        cr_latest_prompts.setdefault(tr.entity_id, tr.prompt_version)
                        if tr.failure_reason:
                            cr_trace_failures.setdefault(tr.entity_id, tr.failure_reason)

                    cr_hs_events = (
                        await session.execute(
                            select(AuditEventRecord.entity_id, AuditEventRecord.high_signal_tag)
                            .where(
                                AuditEventRecord.entity_type == "ComplianceReview",
                                AuditEventRecord.entity_id.in_(cr_ids_list),
                                AuditEventRecord.high_signal_tag.is_not(None),
                            )
                            .order_by(AuditEventRecord.created_at.asc())
                        )
                    ).all()
                    for eid, tag in cr_hs_events:
                        if tag:
                            bucket = cr_hs_tags.setdefault(eid, [])
                            if tag not in bucket:
                                bucket.append(tag)

                for cr, client_obj, site_raw in cr_rows:
                    site_obj = cast(Site | None, site_raw)
                    cr_id = str(cr.id)
                    appr = cr_latest_approvals.get(cr_id)
                    if assigned_role is not None and (
                        appr is None or appr.assigned_role != assigned_role.value
                    ):
                        continue

                    cr_cats = list(cr_hs_tags.get(cr_id, []))
                    cr_flag = bool(getattr(cr, "is_high_signal", False))
                    cr_guard_reasons = list(getattr(cr, "guardrail_reasons", []) or [])
                    cr_guard_hit = next(
                        (r for r in cr_guard_reasons if r in GUARDRAIL_FAILURE_REASONS),
                        None,
                    )
                    cr_trace_fail = cr_trace_failures.get(cr_id)
                    if (
                        (cr_flag or cr_guard_hit or cr_trace_fail)
                        and HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value not in cr_cats
                        and (cr_guard_hit or cr_trace_fail or not cr_cats)
                    ):
                        cr_cats.append(HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value)
                    cr_is_hs = bool(cr_flag or cr_cats)

                    primary_cat = cr_cats[0] if cr_cats else None
                    cr_reason = (
                        getattr(cr, "high_signal_reason", None)
                        or cr_trace_fail
                        or cr_guard_hit
                        or primary_cat
                    )
                    cr_overdue = False
                    if appr is not None:
                        cr_overdue, _, _ = _compute_sla_metrics(
                            approval_status=appr.status,
                            due_at=appr.due_at,
                            now=now,
                        )
                    cr_plan = cr_latest_plans.get(cr_id)
                    items.append(
                        CaseListItem(
                            entity_type="ComplianceReview",
                            entity_id=cr_id,
                            status=str(cr.status),
                            risk_level=RiskLevel(str(cr.risk_level)),
                            turn_no=int(getattr(cr, "turn_no", 1)),
                            city_code=getattr(cr, "city_code", None),
                            subject_code=client_obj.client_code,
                            subject_masked_name=client_obj.name,
                            site_code=site_obj.site_code if site_obj is not None else None,
                            latest_approval_id=appr.id if appr is not None else None,
                            latest_approval_status=(
                                ApprovalStatus(appr.status) if appr is not None else None
                            ),
                            assigned_role=(
                                ActorRole(appr.assigned_role) if appr is not None else None
                            ),
                            due_at=appr.due_at if appr is not None else None,
                            overdue=cr_overdue,
                            has_new_pending_message=(
                                bool(appr.has_new_pending_message) if appr is not None else False
                            ),
                            latest_prompt_version=cr_latest_prompts.get(cr_id),
                            latest_summary=cr_plan.summary if cr_plan is not None else None,
                            guardrail_reasons=list(getattr(cr, "guardrail_reasons", []) or []),
                            is_high_signal=cr_is_hs,
                            high_signal_categories=cr_cats,
                            high_signal_reason=cr_reason if cr_is_hs else None,
                            failure_mode_key=(
                                compute_failure_mode_key(
                                    category=primary_cat,
                                    reason=cr_reason,
                                    entity_type="ComplianceReview",
                                )
                                if primary_cat is not None
                                else None
                            ),
                            cumulative_cost_cny=Decimal(
                                getattr(cr, "cumulative_cost_cny", Decimal("0"))
                            ),
                            created_at=cr.created_at,
                            updated_at=cr.updated_at,
                        )
                    )

        # Compute 4-category high-signal counts and deduplicated failure-mode summary
        # across all matched entities BEFORE applying high_signal_only / category filter
        category_counts: dict[str, int] = {cat.value: 0 for cat in HighSignalCategory}
        dedup_map: dict[str, FailureModeSummaryItem] = {}
        for item in items:
            if not item.is_high_signal:
                continue
            for cat in item.high_signal_categories:
                if cat in category_counts:
                    category_counts[cat] += 1
            if not item.failure_mode_key:
                continue
            existing = dedup_map.get(item.failure_mode_key)
            if existing is None:
                dedup_map[item.failure_mode_key] = FailureModeSummaryItem(
                    failure_mode_key=item.failure_mode_key,
                    category=(
                        item.high_signal_categories[0]
                        if item.high_signal_categories
                        else HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value
                    ),
                    reason=item.high_signal_reason or "unspecified",
                    count=1,
                    representative_entity_type=item.entity_type,
                    representative_entity_id=item.entity_id,
                )
            else:
                dedup_map[item.failure_mode_key] = existing.model_copy(
                    update={"count": existing.count + 1}
                )

        failure_mode_summary = sorted(
            dedup_map.values(),
            key=lambda bucket: (-bucket.count, bucket.failure_mode_key),
        )
        high_signal_total = sum(1 for item in items if item.is_high_signal)

        filtered_items = items
        if high_signal_only:
            filtered_items = [item for item in filtered_items if item.is_high_signal]
        if high_signal_category is not None:
            filtered_items = [
                item
                for item in filtered_items
                if high_signal_category.value in item.high_signal_categories
            ]

        return CaseListResponse(
            total=len(filtered_items),
            high_signal_total=high_signal_total,
            high_signal_category_counts=category_counts,
            items=filtered_items,
            failure_mode_summary=failure_mode_summary,
            budget_status=budget_status,
            as_of=now,
        )

    async def get_case_detail(
        self,
        *,
        raw_entity_type: str,
        entity_id: str,
    ) -> CaseDetailResponse:
        """Assemble the complete 4-piece HITL approval cockpit payload for an entity."""
        entity_type = normalize_entity_type(raw_entity_type)
        now = datetime.now(tz=UTC)

        async with self._session_factory() as session:
            if entity_type == "Ticket":
                return await self._build_ticket_detail(session, ticket_id=entity_id, now=now)

            cr_model = get_compliance_review_model()
            if cr_model is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"ComplianceReview '{entity_id}' not found",
                )
            return await self._build_compliance_review_detail(
                session, cr_model=cr_model, review_id=entity_id, now=now
            )

    async def _build_ticket_detail(
        self,
        session: AsyncSession,
        *,
        ticket_id: str,
        now: datetime,
    ) -> CaseDetailResponse:
        row = (
            await session.execute(
                select(Ticket, Worker, Site, Client)
                .join(Worker, Ticket.worker_id == Worker.id)
                .outerjoin(Site, Ticket.site_id == Site.id)
                .outerjoin(Client, Ticket.client_id == Client.id)
                .where(Ticket.id == ticket_id)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Ticket '{ticket_id}' not found",
            )
        ticket, worker, site_raw, client_raw = row
        site = cast(Site | None, site_raw)
        client = cast(Client | None, client_raw)

        messages = (
            (
                await session.execute(
                    select(TicketMessage)
                    .where(TicketMessage.ticket_id == ticket.id)
                    .order_by(TicketMessage.created_at.asc(), TicketMessage.id.asc())
                )
            )
            .scalars()
            .all()
        )

        plans = (
            (
                await session.execute(
                    select(DispositionPlan)
                    .where(
                        DispositionPlan.entity_type == "Ticket",
                        DispositionPlan.entity_id == ticket.id,
                    )
                    .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_plan = plans[0] if plans else None

        approvals = (
            (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == "Ticket",
                        ApprovalRequest.entity_id == ticket.id,
                    )
                    .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                )
            )
            .scalars()
            .all()
        )

        outbounds = await self._audit_repo.list_outbound_messages(
            session, entity_type="Ticket", entity_id=ticket.id
        )
        audits = await self._audit_repo.list_audit_events(
            session, entity_type="Ticket", entity_id=ticket.id
        )
        traces = await self._audit_repo.list_traces(
            session, entity_type="Ticket", entity_id=ticket.id
        )

        approval_details: list[ApprovalDetail] = []
        for appr in approvals:
            overdue, overdue_min, sla_rem = _compute_sla_metrics(
                approval_status=appr.status,
                due_at=appr.due_at,
                now=now,
            )
            approval_details.append(
                ApprovalDetail(
                    id=appr.id,
                    turn_no=appr.turn_no,
                    disposition_plan_id=appr.disposition_plan_id,
                    status=ApprovalStatus(appr.status),
                    risk_level=RiskLevel(appr.risk_level),
                    assigned_role=ActorRole(appr.assigned_role),
                    due_at=appr.due_at,
                    overdue=overdue,
                    overdue_minutes=overdue_min,
                    sla_remaining_minutes=sla_rem,
                    has_new_pending_message=bool(appr.has_new_pending_message),
                    guardrail_reasons=list(appr.guardrail_reasons or []),
                    edited_disposition=(
                        dict(appr.edited_disposition)
                        if isinstance(appr.edited_disposition, dict)
                        else None
                    ),
                    decided_by_role=(
                        ActorRole(appr.decided_by_role) if appr.decided_by_role else None
                    ),
                    decision_note=appr.decision_note,
                    decided_at=appr.decided_at,
                    created_at=appr.created_at,
                    updated_at=appr.updated_at,
                )
            )

        current_approval = next(
            (a for a in approval_details if a.status == ApprovalStatus.PENDING),
            approval_details[0] if approval_details else None,
        )

        prescreen_payload = dict(ticket.latest_prescreen_payload or {})
        matched_rules_raw: Any = prescreen_payload.get("matched_rules")
        matched_rules_list: list[dict[str, Any]] = (
            [
                dict(cast(dict[str, Any], item))
                for item in cast(list[Any], matched_rules_raw)
                if isinstance(item, dict)
            ]
            if isinstance(matched_rules_raw, list)
            else []
        )

        citations: list[EvidenceCitation] = []
        if latest_plan is not None:
            for raw_cit in latest_plan.evidence_citations or []:
                citations.append(EvidenceCitation.model_validate(raw_cit))

        hs_categories: list[str] = []
        for ev in audits:
            if ev.high_signal_tag and ev.high_signal_tag not in hs_categories:
                hs_categories.append(ev.high_signal_tag)
        guard_hit = next(
            (r for r in (ticket.guardrail_reasons or []) if r in GUARDRAIL_FAILURE_REASONS),
            None,
        )
        trace_fail = next((tr.failure_reason for tr in reversed(traces) if tr.failure_reason), None)
        if (
            (ticket.is_high_signal or guard_hit or trace_fail)
            and HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value not in hs_categories
            and (guard_hit or trace_fail or not hs_categories)
        ):
            hs_categories.append(HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value)
        is_hs = bool(ticket.is_high_signal or hs_categories)
        hs_reason = (
            ticket.high_signal_reason
            or trace_fail
            or guard_hit
            or (hs_categories[0] if hs_categories else None)
        )
        failure_mode_key = (
            compute_failure_mode_key(
                category=hs_categories[0],
                reason=hs_reason,
                entity_type="Ticket",
            )
            if hs_categories
            else None
        )

        latest_trace = traces[-1] if traces else None

        return CaseDetailResponse(
            entity_type="Ticket",
            entity_id=ticket.id,
            status=ticket.status,
            turn_no=ticket.turn_no,
            thread_id=ticket.thread_id,
            risk_level=RiskLevel(ticket.risk_level),
            prescreen_risk_level=RiskLevel(ticket.prescreen_risk_level),
            city_code=ticket.city_code,
            subject=MaskedSubjectDetail(
                subject_code=worker.worker_code,
                masked_name=worker.masked_name,
                masked_phone=worker.masked_phone,
                site_code=site.site_code if site is not None else None,
                site_name=site.name if site is not None else None,
                client_code=client.client_code if client is not None else None,
            ),
            prompt_version=latest_trace.prompt_version if latest_trace is not None else None,
            rule_set_version=(
                latest_trace.rule_set_version
                if latest_trace is not None
                else prescreen_payload.get("rule_set_version")
            ),
            cumulative_cost_cny=Decimal(ticket.cumulative_cost_cny),
            is_high_signal=is_hs,
            high_signal_categories=hs_categories,
            high_signal_reason=hs_reason if is_hs else None,
            failure_mode_key=failure_mode_key,
            has_new_pending_message=(
                current_approval.has_new_pending_message if current_approval is not None else False
            ),
            timeline=[
                TimelineMessageItem(
                    id=m.id,
                    turn_no=m.turn_no,
                    role=m.role,
                    content_redacted=m.content_redacted,
                    event_id=m.event_id,
                    occurred_at=m.occurred_at,
                    created_at=m.created_at,
                )
                for m in messages
            ],
            risk_breakdown=RiskBreakdownDetail(
                prescreen_risk_level=RiskLevel(ticket.prescreen_risk_level),
                effective_risk_level=RiskLevel(ticket.risk_level),
                guardrail_reasons=list(ticket.guardrail_reasons or []),
                prescreen_matched_rules=matched_rules_list,
                injection_suspected=bool(prescreen_payload.get("injection_suspected", False)),
                is_overlength=bool(prescreen_payload.get("is_overlength", False)),
                claims_missing_record=bool(prescreen_payload.get("claims_missing_record", False)),
            ),
            latest_disposition_plan=(
                DispositionPlanDetail(
                    id=latest_plan.id,
                    turn_no=latest_plan.turn_no,
                    risk_level=RiskLevel(latest_plan.risk_level),
                    intent=latest_plan.intent,
                    summary=latest_plan.summary,
                    proposed_reply=latest_plan.proposed_reply,
                    reconcile_action=(
                        dict(latest_plan.reconcile_action)
                        if isinstance(latest_plan.reconcile_action, dict)
                        else None
                    ),
                    guardrail_reasons=list(latest_plan.guardrail_reasons or []),
                    auto_closable=bool(latest_plan.auto_closable),
                    created_at=latest_plan.created_at,
                )
                if latest_plan is not None
                else None
            ),
            current_approval=current_approval,
            approval_history=approval_details,
            evidence_citations=citations,
            outbound_messages=[
                OutboundMessageDetail(
                    id=o.id,
                    turn_no=o.turn_no,
                    origin=OutboundOrigin(o.origin),
                    ai_label=o.ai_label,
                    content=o.content,
                    amended_from_message_id=o.amended_from_message_id,
                    created_at=o.created_at,
                )
                for o in outbounds
            ],
            traces=[
                AgentRunTraceDetail(
                    id=tr.id,
                    thread_id=tr.thread_id,
                    session_id=tr.session_id,
                    turn_no=tr.turn_no,
                    status=tr.status,
                    failure_reason=tr.failure_reason,
                    step_spans=list(tr.step_spans or []),
                    ttft_ms=tr.ttft_ms,
                    total_ms=tr.total_ms,
                    input_tokens=tr.input_tokens,
                    output_tokens=tr.output_tokens,
                    cached_input_tokens=tr.cached_input_tokens,
                    estimated_cost_cny=Decimal(tr.estimated_cost_cny),
                    git_sha=tr.git_sha,
                    prompt_version=tr.prompt_version,
                    rule_set_version=tr.rule_set_version,
                    model_provider=tr.model_provider,
                    model_id=tr.model_id,
                    created_at=tr.created_at,
                )
                for tr in traces
            ],
            audit_events=[
                AuditEventDetail(
                    id=ev.id,
                    turn_no=ev.turn_no,
                    event_type=ev.event_type,
                    actor_role=ev.actor_role,
                    high_signal_tag=ev.high_signal_tag,
                    payload=dict(ev.payload or {}),
                    created_at=ev.created_at,
                )
                for ev in audits
            ],
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
        )

    async def _build_compliance_review_detail(
        self,
        session: AsyncSession,
        *,
        cr_model: type[Any],
        review_id: str,
        now: datetime,
    ) -> CaseDetailResponse:
        row = (
            await session.execute(
                select(cr_model, Client, Site)
                .join(Client, cr_model.client_id == Client.id)
                .outerjoin(Site, cr_model.site_id == Site.id)
                .where(cr_model.id == review_id)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"ComplianceReview '{review_id}' not found",
            )
        cr, client_obj, site_raw = row
        site_obj = cast(Site | None, site_raw)

        outbounds = await self._audit_repo.list_outbound_messages(
            session, entity_type="ComplianceReview", entity_id=review_id
        )
        audits = await self._audit_repo.list_audit_events(
            session, entity_type="ComplianceReview", entity_id=review_id
        )
        traces = await self._audit_repo.list_traces(
            session, entity_type="ComplianceReview", entity_id=review_id
        )
        plans = (
            (
                await session.execute(
                    select(DispositionPlan)
                    .where(
                        DispositionPlan.entity_type == "ComplianceReview",
                        DispositionPlan.entity_id == review_id,
                    )
                    .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_plan = plans[0] if plans else None

        approvals = (
            (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == "ComplianceReview",
                        ApprovalRequest.entity_id == review_id,
                    )
                    .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        approval_details = [
            ApprovalDetail(
                id=a.id,
                turn_no=a.turn_no,
                disposition_plan_id=a.disposition_plan_id,
                status=ApprovalStatus(a.status),
                risk_level=RiskLevel(a.risk_level),
                assigned_role=ActorRole(a.assigned_role),
                due_at=a.due_at,
                overdue=_compute_sla_metrics(approval_status=a.status, due_at=a.due_at, now=now)[0],
                overdue_minutes=_compute_sla_metrics(
                    approval_status=a.status, due_at=a.due_at, now=now
                )[1],
                sla_remaining_minutes=_compute_sla_metrics(
                    approval_status=a.status, due_at=a.due_at, now=now
                )[2],
                has_new_pending_message=bool(a.has_new_pending_message),
                guardrail_reasons=list(a.guardrail_reasons or []),
                edited_disposition=(
                    dict(a.edited_disposition) if isinstance(a.edited_disposition, dict) else None
                ),
                decided_by_role=ActorRole(a.decided_by_role) if a.decided_by_role else None,
                decision_note=a.decision_note,
                decided_at=a.decided_at,
                created_at=a.created_at,
                updated_at=a.updated_at,
            )
            for a in approvals
        ]
        current_approval = next(
            (a for a in approval_details if a.status == ApprovalStatus.PENDING),
            approval_details[0] if approval_details else None,
        )
        citations = (
            [EvidenceCitation.model_validate(c) for c in latest_plan.evidence_citations or []]
            if latest_plan is not None
            else []
        )
        latest_trace = traces[-1] if traces else None
        hs_categories: list[str] = []
        for ev in audits:
            if ev.high_signal_tag and ev.high_signal_tag not in hs_categories:
                hs_categories.append(ev.high_signal_tag)
        cr_flag = bool(getattr(cr, "is_high_signal", False))
        cr_guard_reasons = list(getattr(cr, "guardrail_reasons", []) or [])
        cr_guard_hit = next(
            (r for r in cr_guard_reasons if r in GUARDRAIL_FAILURE_REASONS),
            None,
        )
        cr_trace_fail = next(
            (tr.failure_reason for tr in reversed(traces) if tr.failure_reason), None
        )
        if (
            (cr_flag or cr_guard_hit or cr_trace_fail)
            and HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value not in hs_categories
            and (cr_guard_hit or cr_trace_fail or not hs_categories)
        ):
            hs_categories.append(HighSignalCategory.GUARDRAIL_OR_CIRCUIT_FAILURE.value)
        is_hs = bool(cr_flag or hs_categories)
        hs_reason = (
            getattr(cr, "high_signal_reason", None)
            or cr_trace_fail
            or cr_guard_hit
            or (hs_categories[0] if hs_categories else None)
        )

        prescreen_payload = dict(getattr(cr, "latest_prescreen_payload", None) or {})
        matched_rules_raw: Any = prescreen_payload.get("matched_rules")
        matched_rules_list: list[dict[str, Any]] = (
            [
                dict(cast(dict[str, Any], item))
                for item in cast(list[Any], matched_rules_raw)
                if isinstance(item, dict)
            ]
            if isinstance(matched_rules_raw, list)
            else []
        )

        submission_parts: list[str] = []
        review_type_val = str(getattr(cr, "review_type", "job_posting"))
        batch_code_val = getattr(cr, "settlement_batch_code", None)
        target_text_val = getattr(cr, "target_text_redacted", None)
        if batch_code_val:
            submission_parts.append(f"【结算批次预审 · {batch_code_val}】")
        else:
            submission_parts.append(f"【用工企业合规预审 · {review_type_val}】")
        if target_text_val:
            submission_parts.append(str(target_text_val))
        timeline_items: list[TimelineMessageItem] = [
            TimelineMessageItem(
                id=f"CR-SUB-{review_id}",
                turn_no=1,
                role="client",
                content_redacted="\n".join(submission_parts),
                event_id=None,
                occurred_at=cr.created_at,
                created_at=cr.created_at,
            )
        ]

        return CaseDetailResponse(
            entity_type="ComplianceReview",
            entity_id=review_id,
            status=str(cr.status),
            turn_no=int(getattr(cr, "turn_no", 1)),
            thread_id=getattr(cr, "thread_id", None),
            risk_level=RiskLevel(str(cr.risk_level)),
            prescreen_risk_level=RiskLevel(str(getattr(cr, "prescreen_risk_level", cr.risk_level))),
            city_code=getattr(cr, "city_code", None),
            subject=MaskedSubjectDetail(
                subject_code=client_obj.client_code,
                masked_name=client_obj.name,
                masked_phone=None,
                site_code=site_obj.site_code if site_obj is not None else None,
                site_name=site_obj.name if site_obj is not None else None,
                client_code=client_obj.client_code,
            ),
            prompt_version=latest_trace.prompt_version if latest_trace is not None else None,
            rule_set_version=(
                latest_trace.rule_set_version
                if latest_trace is not None
                else prescreen_payload.get("rule_set_version")
            ),
            cumulative_cost_cny=Decimal(getattr(cr, "cumulative_cost_cny", Decimal("0"))),
            is_high_signal=is_hs,
            high_signal_categories=hs_categories,
            high_signal_reason=hs_reason if is_hs else None,
            failure_mode_key=(
                compute_failure_mode_key(
                    category=hs_categories[0],
                    reason=hs_reason,
                    entity_type="ComplianceReview",
                )
                if hs_categories
                else None
            ),
            has_new_pending_message=(
                current_approval.has_new_pending_message if current_approval is not None else False
            ),
            timeline=timeline_items,
            risk_breakdown=RiskBreakdownDetail(
                prescreen_risk_level=RiskLevel(
                    str(getattr(cr, "prescreen_risk_level", cr.risk_level))
                ),
                effective_risk_level=RiskLevel(str(cr.risk_level)),
                guardrail_reasons=list(getattr(cr, "guardrail_reasons", []) or []),
                prescreen_matched_rules=matched_rules_list,
                injection_suspected=bool(prescreen_payload.get("injection_suspected", False)),
                is_overlength=bool(prescreen_payload.get("is_overlength", False)),
                claims_missing_record=bool(prescreen_payload.get("claims_missing_record", False)),
            ),
            latest_disposition_plan=(
                DispositionPlanDetail(
                    id=latest_plan.id,
                    turn_no=latest_plan.turn_no,
                    risk_level=RiskLevel(latest_plan.risk_level),
                    intent=latest_plan.intent,
                    summary=latest_plan.summary,
                    proposed_reply=latest_plan.proposed_reply,
                    reconcile_action=(
                        dict(latest_plan.reconcile_action)
                        if isinstance(latest_plan.reconcile_action, dict)
                        else None
                    ),
                    guardrail_reasons=list(latest_plan.guardrail_reasons or []),
                    auto_closable=bool(latest_plan.auto_closable),
                    created_at=latest_plan.created_at,
                )
                if latest_plan is not None
                else None
            ),
            current_approval=current_approval,
            approval_history=approval_details,
            evidence_citations=citations,
            outbound_messages=[
                OutboundMessageDetail(
                    id=o.id,
                    turn_no=o.turn_no,
                    origin=OutboundOrigin(o.origin),
                    ai_label=o.ai_label,
                    content=o.content,
                    amended_from_message_id=o.amended_from_message_id,
                    created_at=o.created_at,
                )
                for o in outbounds
            ],
            traces=[
                AgentRunTraceDetail(
                    id=tr.id,
                    thread_id=tr.thread_id,
                    session_id=tr.session_id,
                    turn_no=tr.turn_no,
                    status=tr.status,
                    failure_reason=tr.failure_reason,
                    step_spans=list(tr.step_spans or []),
                    ttft_ms=tr.ttft_ms,
                    total_ms=tr.total_ms,
                    input_tokens=tr.input_tokens,
                    output_tokens=tr.output_tokens,
                    cached_input_tokens=tr.cached_input_tokens,
                    estimated_cost_cny=Decimal(tr.estimated_cost_cny),
                    git_sha=tr.git_sha,
                    prompt_version=tr.prompt_version,
                    rule_set_version=tr.rule_set_version,
                    model_provider=tr.model_provider,
                    model_id=tr.model_id,
                    created_at=tr.created_at,
                )
                for tr in traces
            ],
            audit_events=[
                AuditEventDetail(
                    id=ev.id,
                    turn_no=ev.turn_no,
                    event_type=ev.event_type,
                    actor_role=ev.actor_role,
                    high_signal_tag=ev.high_signal_tag,
                    payload=dict(ev.payload or {}),
                    created_at=ev.created_at,
                )
                for ev in audits
            ],
            created_at=cr.created_at,
            updated_at=cr.updated_at,
        )
