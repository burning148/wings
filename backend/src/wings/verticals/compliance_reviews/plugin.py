"""合规预审单垂直领域 WorkItemPlugin 与 WorkItemWorkspacePlugin 实现（ADR-0008）。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Literal, cast

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit import AuditEventRecord, OutboundMessageRecord
from wings.domain_ledger import (
    Client,
    ComplianceReview,
    SettlementBatch,
    Site,
    Worker,
    build_data_scope_clause,
)
from wings.platform.agent_runtime import AgUiEventCallback, WorkflowDependencies
from wings.platform.hitl import (
    ApprovalRequest,
    DispositionPlan,
    WorkItemHandle,
    WorkItemSummaryProjection,
)
from wings.platform.workspace import (
    UNCOVERED_SCOPE_WARNING_MESSAGE,
    BatchMetricsSnapshot,
    ClaimedRunTarget,
    DraftKind,
    UncoveredScopeIndex,
    WorkItemCommandContext,
    WorkspaceDraftView,
    WorkspaceEvidenceItem,
    WorkThread,
    WorkThreadDetail,
    WorkThreadMessage,
    WorkThreadMessageView,
    WorkThreadSummary,
    build_batch_metrics,
    build_fact_summary_card,
    build_guardrail_note,
    build_match_snippet,
    escape_ilike_pattern,
    extract_diffs,
    format_hhmm,
    humanize_evidence,
    load_entity_aux,
    make_entity_thread_id,
    message_from_row,
    resolve_entity_lifecycle,
    resolve_risk_label,
    truncate_text,
)
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    AuthorizationError,
    ComplianceReviewStatus,
    ComplianceReviewType,
    ComplianceVerdict,
    DataScope,
    EntityNotFoundError,
    EvidenceCitation,
    EvidenceSourceType,
    IdempotencyConflictError,
    RiskLevel,
    resolve_required_permission_for_role,
)
from wings.verticals.compliance_reviews.workflow import (
    ComplianceReviewRunInput,
    run_compliance_review_turn,
)

_REVIEW_TYPE_LABELS: dict[str, str] = {
    "job_posting": "招聘文案合规预审",
    "management_script": "管理话术合规预审",
    "settlement_batch": "结算批次合规预审",
}


class ComplianceReviewWorkItemHandle:
    """基于 ComplianceReview ORM 记录的行锁 WorkItemHandle。"""

    def __init__(
        self,
        *,
        record: ComplianceReview,
        known_names: list[str],
        subject_code: str,
        subject_masked_name: str,
        site_code: str | None,
        site_name: str | None,
        client_code: str | None,
    ) -> None:
        self._record = record
        self._known_names = known_names
        self._subject_code = subject_code
        self._subject_masked_name = subject_masked_name
        self._site_code = site_code
        self._site_name = site_name
        self._client_code = client_code

    @property
    def record(self) -> ComplianceReview:
        return self._record

    @property
    def work_item_type(self) -> str:
        return "ComplianceReview"

    @property
    def work_item_id(self) -> str:
        return self._record.id

    @property
    def status(self) -> str:
        return str(self._record.status)

    @property
    def risk_level(self) -> RiskLevel:
        return RiskLevel(str(self._record.risk_level))

    @property
    def turn_no(self) -> int:
        return 1

    @property
    def known_names(self) -> list[str]:
        return self._known_names

    @property
    def subject_code(self) -> str:
        return self._subject_code

    @property
    def subject_masked_name(self) -> str:
        return self._subject_masked_name

    @property
    def site_code(self) -> str | None:
        return self._site_code

    @property
    def site_name(self) -> str | None:
        return self._site_name

    @property
    def client_id(self) -> str | None:
        return self._record.client_id

    @property
    def site_id(self) -> str | None:
        return self._record.site_id

    @property
    def client_code(self) -> str | None:
        return self._client_code

    @property
    def verdict(self) -> str | None:
        return self._record.verdict

    @property
    def updated_at(self) -> datetime:
        return self._record.updated_at

    @property
    def resolved_status_value(self) -> str:
        return ComplianceReviewStatus.COMPLETED.value

    @property
    def human_takeover_status_value(self) -> str:
        return ComplianceReviewStatus.HUMAN_TAKEOVER.value

    @property
    def is_closed(self) -> bool:
        return self.status == ComplianceReviewStatus.COMPLETED.value

    def mark_resolved(
        self,
        *,
        now: datetime,
        risk_level: RiskLevel | None = None,
        verdict: ComplianceVerdict | None = None,
        is_high_signal: bool = False,
        high_signal_reason: str | None = None,
    ) -> None:
        self._record.status = ComplianceReviewStatus.COMPLETED.value
        if risk_level is not None:
            self._record.risk_level = risk_level.value
        if verdict is not None:
            self._record.verdict = verdict.value
        if is_high_signal:
            self._record.is_high_signal = True
            if high_signal_reason and not self._record.high_signal_reason:
                self._record.high_signal_reason = high_signal_reason
        self._record.updated_at = now

    def mark_human_takeover(
        self,
        *,
        now: datetime,
        high_signal_reason: str | None = None,
    ) -> None:
        self._record.status = ComplianceReviewStatus.HUMAN_TAKEOVER.value
        self._record.is_high_signal = True
        if high_signal_reason and not self._record.high_signal_reason:
            self._record.high_signal_reason = high_signal_reason
        self._record.updated_at = now

    def escalate_risk(
        self,
        *,
        risk_level: RiskLevel,
        now: datetime,
    ) -> None:
        self._record.risk_level = risk_level.value
        self._record.updated_at = now

    def append_timeline_message(
        self,
        session: AsyncSession,
        *,
        role: Literal["assistant", "operator"],
        content_redacted: str,
        now: datetime,
    ) -> None:
        del session, role, content_redacted, now


class ComplianceReviewWorkItemPlugin:
    """面向 B 端用工企业合规预审单的垂直领域 WorkItemPlugin 与 WorkItemWorkspacePlugin。"""

    @property
    def work_item_type(self) -> str:
        return "ComplianceReview"

    @property
    def aliases(self) -> tuple[str, ...]:
        return (
            "compliance_review",
            "compliancereview",
            "compliance-review",
            "compliance_reviews",
        )

    async def load_for_update(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> ComplianceReviewWorkItemHandle:
        cr_row = (
            await session.execute(
                select(ComplianceReview)
                .where(ComplianceReview.id == work_item_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if cr_row is None:
            raise EntityNotFoundError(
                f"ComplianceReview '{work_item_id}' not found",
                details={
                    "work_item_type": "ComplianceReview",
                    "work_item_id": work_item_id,
                },
            )

        client_obj = (
            await session.execute(select(Client).where(Client.id == cr_row.client_id))
        ).scalar_one_or_none()
        site_obj: Site | None = None
        if cr_row.site_id is not None:
            site_obj = (
                await session.execute(select(Site).where(Site.id == cr_row.site_id))
            ).scalar_one_or_none()

        worker_name_rows = (
            (
                await session.execute(
                    select(Worker.real_name)
                    .join(Site, Worker.primary_site_id == Site.id)
                    .where(Site.client_id == cr_row.client_id)
                )
            )
            .scalars()
            .all()
        )
        known_names = list(dict.fromkeys(name for name in worker_name_rows if name))

        return ComplianceReviewWorkItemHandle(
            record=cr_row,
            known_names=known_names,
            subject_code=client_obj.client_code if client_obj is not None else cr_row.id,
            subject_masked_name=client_obj.name if client_obj is not None else "Client",
            site_code=site_obj.site_code if site_obj is not None else None,
            site_name=site_obj.name if site_obj is not None else None,
            client_code=client_obj.client_code if client_obj is not None else None,
        )

    def project_summary(self, handle: WorkItemHandle) -> WorkItemSummaryProjection:
        cr_handle = cast(ComplianceReviewWorkItemHandle, handle)
        return WorkItemSummaryProjection(
            work_item_type="ComplianceReview",
            work_item_id=handle.work_item_id,
            title=f"{handle.subject_masked_name} · 合规预审",
            subtitle=cr_handle.record.review_code,
            status=handle.status,
            risk_level=handle.risk_level,
            subject_code=handle.subject_code,
            subject_masked_name=handle.subject_masked_name,
            updated_at=cr_handle.updated_at,
            metadata={"review_type": cr_handle.record.review_type},
        )

    async def list_workspace_summaries(
        self,
        session: AsyncSession,
        *,
        staff_role: ActorRole | None,
        explicit_by_id: Mapping[str, WorkThread],
        staff_permissions: frozenset[str] | None = None,
        data_scope: DataScope | None = None,
        uncovered_index: UncoveredScopeIndex | None = None,
    ) -> list[WorkThreadSummary]:
        stmt = (
            select(ComplianceReview, Client, Site)
            .join(Client, ComplianceReview.client_id == Client.id)
            .outerjoin(Site, ComplianceReview.site_id == Site.id)
            .order_by(ComplianceReview.updated_at.desc())
        )
        scope_clause = build_data_scope_clause(
            data_scope,
            client_col=ComplianceReview.client_id,
            site_col=ComplianceReview.site_id,
        )
        if scope_clause is not None:
            stmt = stmt.where(scope_clause)
        cr_rows = (await session.execute(stmt)).all()
        cr_ids = [str(cr.id) for cr, _, _ in cr_rows]
        cr_apprs, cr_plans, cr_audits = await load_entity_aux(
            session, entity_type="ComplianceReview", entity_ids=cr_ids
        )

        summaries: list[WorkThreadSummary] = []
        for cr, client_obj, site_raw in cr_rows:
            site_obj = cast(Site | None, site_raw)
            cr_id = str(cr.id)
            explicit = explicit_by_id.get(cr_id)
            latest_appr = cr_apprs.get(cr_id)
            audits = cr_audits.get(cr_id, [])
            is_uncovered = False
            has_scoped_staff_for_perm = False
            if (
                str(cr.status) == "pending_approval"
                and latest_appr is not None
                and latest_appr.status == ApprovalStatus.PENDING.value
                and uncovered_index is not None
            ):
                req_perm = (
                    latest_appr.required_permission
                    or resolve_required_permission_for_role(latest_appr.assigned_role).value
                )
                has_scoped_staff_for_perm = uncovered_index.has_scoped_staff(req_perm)
                is_uncovered = uncovered_index.is_uncovered(
                    client_id=cr.client_id,
                    site_id=cr.site_id,
                    required_permission=req_perm,
                )
            thread_status, risk_val, assigned_role, _, include = resolve_entity_lifecycle(
                raw_status=str(cr.status),
                raw_risk=str(cr.risk_level),
                latest_appr=latest_appr,
                audits=audits,
                staff_role=staff_role,
                explicit_thread=explicit,
                staff_permissions=staff_permissions,
                staff_data_scope=data_scope,
                client_id=cr.client_id,
                site_id=cr.site_id,
                is_uncovered=is_uncovered,
                has_scoped_staff_for_permission=has_scoped_staff_for_perm,
            )
            if not include:
                continue

            show_uncovered = (
                is_uncovered
                and thread_status == "pending"
                and data_scope is not None
                and data_scope.is_all
            )

            plan = cr_plans.get(cr_id)
            type_label = _REVIEW_TYPE_LABELS.get(str(cr.review_type), "合规预审")
            site_suffix = f" · {site_obj.name}" if site_obj is not None else ""
            title = (
                explicit.title
                if explicit is not None
                else f"{client_obj.name}{site_suffix} · {type_label}"
            )
            subtitle_src = (
                explicit.subtitle
                if explicit is not None
                else (
                    (plan.summary if plan is not None else None)
                    or cr.target_text_redacted
                    or cr.settlement_batch_code
                    or type_label
                )
            )
            summaries.append(
                WorkThreadSummary(
                    id=explicit.id
                    if explicit is not None
                    else make_entity_thread_id("ComplianceReview", cr_id),
                    category="ComplianceReview",
                    entity_type="ComplianceReview",
                    entity_id=cr_id,
                    assigned_role=assigned_role,
                    title=title,
                    subtitle=truncate_text(subtitle_src),
                    status=thread_status,
                    risk_level=risk_val,
                    risk_label=resolve_risk_label(thread_status, risk_val),
                    updated_at=cr.updated_at,
                    updated_at_label=format_hhmm(cr.updated_at),
                    uncovered_scope_warning=show_uncovered,
                    uncovered_scope_message=(
                        UNCOVERED_SCOPE_WARNING_MESSAGE if show_uncovered else None
                    ),
                )
            )
        return summaries

    async def build_workspace_detail(
        self,
        session: AsyncSession,
        *,
        work_item_id: str,
        staff_role: ActorRole | None,
        explicit_thread: WorkThread | None,
        staff_permissions: frozenset[str] | None = None,
        data_scope: DataScope | None = None,
        uncovered_index: UncoveredScopeIndex | None = None,
    ) -> WorkThreadDetail:
        row = (
            await session.execute(
                select(ComplianceReview, Client, Site)
                .join(Client, ComplianceReview.client_id == Client.id)
                .outerjoin(Site, ComplianceReview.site_id == Site.id)
                .where(ComplianceReview.id == work_item_id)
            )
        ).first()
        if row is None:
            raise EntityNotFoundError(
                f"WorkThread for ComplianceReview '{work_item_id}' not found"
            )
        cr, client_obj, site_raw = row
        if data_scope is not None and not data_scope.covers(cr.client_id, cr.site_id):
            raise AuthorizationError(
                f"数据域范围未覆盖合规预审单 '{work_item_id}' "
                f"(client_id={cr.client_id}, site_id={cr.site_id})",
                code="data_scope_denied",
            )
        site_obj = cast(Site | None, site_raw)

        plans = (
            (
                await session.execute(
                    select(DispositionPlan)
                    .where(
                        DispositionPlan.entity_type == "ComplianceReview",
                        DispositionPlan.entity_id == work_item_id,
                    )
                    .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_plan = plans[0] if plans else None

        apprs = (
            (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == "ComplianceReview",
                        ApprovalRequest.entity_id == work_item_id,
                    )
                    .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_appr = apprs[0] if apprs else None

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.entity_type == "ComplianceReview",
                        AuditEventRecord.entity_id == work_item_id,
                    )
                    .order_by(AuditEventRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        outbounds = (
            (
                await session.execute(
                    select(OutboundMessageRecord)
                    .where(
                        OutboundMessageRecord.entity_type == "ComplianceReview",
                        OutboundMessageRecord.entity_id == work_item_id,
                    )
                    .order_by(
                        OutboundMessageRecord.created_at.asc(),
                        OutboundMessageRecord.turn_no.asc(),
                        OutboundMessageRecord.id.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )

        is_uncovered = False
        has_scoped_staff_for_perm = False
        if (
            str(cr.status) == "pending_approval"
            and latest_appr is not None
            and latest_appr.status == ApprovalStatus.PENDING.value
            and uncovered_index is not None
        ):
            req_perm = (
                latest_appr.required_permission
                or resolve_required_permission_for_role(latest_appr.assigned_role).value
            )
            has_scoped_staff_for_perm = uncovered_index.has_scoped_staff(req_perm)
            is_uncovered = uncovered_index.is_uncovered(
                client_id=cr.client_id,
                site_id=cr.site_id,
                required_permission=req_perm,
            )

        thread_status, risk_val, assigned_role, read_only_reason, _ = resolve_entity_lifecycle(
            raw_status=str(cr.status),
            raw_risk=str(cr.risk_level),
            latest_appr=latest_appr,
            audits=audits,
            staff_role=staff_role,
            explicit_thread=explicit_thread,
            staff_permissions=staff_permissions,
            staff_data_scope=data_scope,
            client_id=cr.client_id,
            site_id=cr.site_id,
            is_uncovered=is_uncovered,
            has_scoped_staff_for_permission=has_scoped_staff_for_perm,
        )
        show_uncovered = (
            is_uncovered
            and thread_status == "pending"
            and data_scope is not None
            and data_scope.is_all
        )

        citations = (
            [EvidenceCitation.model_validate(c) for c in latest_plan.evidence_citations or []]
            if latest_plan is not None
            else []
        )
        review_type_val = str(cr.review_type)
        is_batch = review_type_val == ComplianceReviewType.SETTLEMENT_BATCH
        if not is_batch:
            citations = [
                citation for citation in citations
                if citation.source_type not in (
                    EvidenceSourceType.SETTLEMENT_BATCH,
                    EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY,
                )
            ]
        evidence_summary, evidence_items = humanize_evidence(citations)

        type_label = _REVIEW_TYPE_LABELS.get(review_type_val, "合规预审")
        incoming_text = (
            cr.target_text_redacted
            or (
                f"请求预审结算批次 {cr.settlement_batch_code}"
                if cr.settlement_batch_code
                else f"提交{type_label}请求"
            )
        )
        messages: list[WorkThreadMessageView] = [
            WorkThreadMessageView(
                id=f"cr-in-{work_item_id}",
                sender="incoming",
                sender_name=f"{client_obj.name}（用工企业）",
                timestamp=format_hhmm(cr.created_at),
                text=incoming_text,
                created_at=cr.created_at,
            )
        ]

        batch_snapshot: BatchMetricsSnapshot | None = None
        if is_batch and cr.settlement_batch_code:
            batch_obj = (
                await session.execute(
                    select(SettlementBatch).where(
                        SettlementBatch.batch_code == cr.settlement_batch_code
                    )
                )
            ).scalar_one_or_none()
            if batch_obj is not None:
                batch_snapshot = BatchMetricsSnapshot(
                    worker_count=int(batch_obj.worker_count),
                    total_amount_cny=Decimal(batch_obj.total_amount_cny),
                    contract_signed=bool(batch_obj.contract_signed),
                    fulfillment_records_complete=bool(batch_obj.fulfillment_records_complete),
                    fund_flow_matched=bool(batch_obj.fund_flow_matched),
                )

        diffs_preview = (
            None
            if is_batch
            else extract_diffs(cr_violations=list(cr.violations_json or []), plan=latest_plan)
        )

        if latest_plan is not None:
            ai_text = latest_plan.summary
            if thread_status == "pending":
                ai_text = f"{ai_text}\n\n已为你拟好对用工企业的合规建议，请把关确认后发出。"
            fact_card = build_fact_summary_card(
                citations=citations,
                batch=batch_snapshot,
                diffs=diffs_preview,
            )
            messages.append(
                WorkThreadMessageView(
                    id=f"ai-{latest_plan.id}",
                    sender="ai",
                    sender_name="Wings 助手",
                    timestamp=format_hhmm(latest_plan.created_at),
                    text=ai_text,
                    fact_summary_card=fact_card,
                    created_at=latest_plan.created_at,
                )
            )

        if explicit_thread is not None:
            wt_msgs = (
                (
                    await session.execute(
                        select(WorkThreadMessage)
                        .where(WorkThreadMessage.thread_id == explicit_thread.id)
                        .order_by(
                            WorkThreadMessage.created_at.asc(), WorkThreadMessage.id.asc()
                        )
                    )
                )
                .scalars()
                .all()
            )
            seen_ev_keys = {(ev.label, ev.title, ev.detail) for ev in evidence_items}
            extra_ev_count = 0
            for m in wt_msgs:
                messages.append(message_from_row(m))
                if isinstance(m.evidence_json, list):
                    for raw_ev in m.evidence_json:
                        ev_item = WorkspaceEvidenceItem.model_validate(raw_ev)
                        ev_key = (ev_item.label, ev_item.title, ev_item.detail)
                        if ev_key not in seen_ev_keys:
                            seen_ev_keys.add(ev_key)
                            evidence_items.append(ev_item)
                            extra_ev_count += 1
            if extra_ev_count > 0 and not evidence_summary:
                evidence_summary = f"已核对 {len(evidence_items)} 条业务与合规依据"
            elif extra_ev_count > 0:
                evidence_summary = f"{evidence_summary}（含 {extra_ev_count} 条补充查证）"

        if thread_status in ("auto_closed", "resolved") and outbounds:
            sys_id = f"sys-{outbounds[-1].id}"
            if not any(m.id == sys_id for m in messages):
                messages.append(
                    WorkThreadMessageView(
                        id=sys_id,
                        sender="system",
                        sender_name="系统",
                        timestamp=format_hhmm(outbounds[-1].created_at),
                        text=(
                            "已由 AI 自动闭环并留档"
                            if thread_status == "auto_closed"
                            else "已确认发出合规建议并完成存证留痕"
                        ),
                        created_at=outbounds[-1].created_at,
                    )
                )

        draft: WorkspaceDraftView | None = None
        can_approve_pending = (
            latest_appr is not None
            and latest_appr.status == ApprovalStatus.PENDING.value
            and (
                (
                    (
                        latest_appr.required_permission
                        or resolve_required_permission_for_role(latest_appr.assigned_role).value
                    )
                    in staff_permissions
                )
                if staff_permissions is not None
                else (staff_role is not None and latest_appr.assigned_role == staff_role.value)
            )
        )
        if (
            thread_status == "pending"
            and can_approve_pending
            and latest_appr is not None
            and latest_plan is not None
        ):
            draft_kind: DraftKind = "settlement_block" if is_batch else "compliance_rewrite"
            action_label = "确认发出拦截通知" if is_batch else "确认发出合规建议"
            diffs = None if is_batch else extract_diffs(
                cr_violations=list(cr.violations_json or []),
                plan=latest_plan,
            )
            batch_metrics = (
                build_batch_metrics(batch=batch_snapshot, citations=citations)
                if is_batch
                else None
            )
            edited_content: str | None = None
            edited_by_human = False
            if isinstance(latest_appr.edited_disposition, dict):
                raw_ed = latest_appr.edited_disposition.get("proposed_reply")
                if isinstance(raw_ed, str) and raw_ed.strip():
                    edited_content = raw_ed
                    edited_by_human = not bool(
                        latest_appr.edited_disposition.get("rewritten_by_command")
                    )

            draft = WorkspaceDraftView(
                kind=draft_kind,
                recipient_label=f"拟发送给用工企业（{client_obj.name}）",
                primary_action_label=action_label,
                content=edited_content or latest_plan.proposed_reply,
                approval_id=latest_appr.id,
                guardrail_note=build_guardrail_note(list(latest_appr.guardrail_reasons or [])),
                diffs=diffs,
                batch_metrics=batch_metrics,
                edited_by_human=edited_by_human,
            )

        sent_messages = [out.content for out in outbounds] if draft is None and outbounds else []
        sent_summary = sent_messages[-1] if sent_messages else None
        site_suffix = f" · {site_obj.name}" if site_obj is not None else ""
        title = (
            explicit_thread.title
            if explicit_thread is not None
            else f"{client_obj.name}{site_suffix} · {type_label}"
        )
        subtitle_src = (
            explicit_thread.subtitle
            if explicit_thread is not None
            else (
                (latest_plan.summary if latest_plan is not None else None)
                or cr.target_text_redacted
                or cr.settlement_batch_code
                or type_label
            )
        )
        return WorkThreadDetail(
            id=explicit_thread.id
            if explicit_thread is not None
            else make_entity_thread_id("ComplianceReview", work_item_id),
            category="ComplianceReview",
            entity_type="ComplianceReview",
            entity_id=work_item_id,
            owner_staff_id=explicit_thread.owner_staff_id if explicit_thread is not None else None,
            assigned_role=assigned_role,
            title=title,
            subtitle=truncate_text(subtitle_src),
            status=thread_status,
            risk_level=risk_val,
            risk_label=resolve_risk_label(thread_status, risk_val),
            created_at=cr.created_at,
            updated_at=cr.updated_at,
            updated_at_label=format_hhmm(cr.updated_at),
            messages=messages,
            evidence_summary=evidence_summary,
            evidence_items=evidence_items,
            draft=draft,
            sent_messages=sent_messages,
            sent_summary=sent_summary,
            read_only_reason=read_only_reason,
            uncovered_scope_warning=show_uncovered,
            uncovered_scope_message=(
                UNCOVERED_SCOPE_WARNING_MESSAGE if show_uncovered else None
            ),
        )

    async def load_summary_hints(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> tuple[str, str]:
        row = (
            await session.execute(
                select(ComplianceReview, Client, Site)
                .join(Client, ComplianceReview.client_id == Client.id)
                .outerjoin(Site, ComplianceReview.site_id == Site.id)
                .where(ComplianceReview.id == work_item_id)
            )
        ).first()
        if row is None:
            raise EntityNotFoundError(f"ComplianceReview '{work_item_id}' not found")
        cr, client_obj, site_raw = row
        site_opt = cast(Site | None, site_raw)
        site_suffix = f" · {site_opt.name}" if site_opt is not None else ""
        return (
            f"{client_obj.name}{site_suffix} · 合规预审",
            cr.target_text_redacted or "合规预审",
        )

    async def load_command_context(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> WorkItemCommandContext:
        title_hint, subtitle_hint = await self.load_summary_hints(session, work_item_id)
        cr_row = (
            await session.execute(
                select(ComplianceReview).where(ComplianceReview.id == work_item_id)
            )
        ).scalar_one_or_none()
        client_id: str | None = None
        city_code: str | None = None
        settlement_batch_code: str | None = None
        is_closed = False
        if cr_row is not None:
            client_id = cr_row.client_id
            city_code = cr_row.city_code
            settlement_batch_code = cr_row.settlement_batch_code
            is_closed = str(cr_row.status) == ComplianceReviewStatus.COMPLETED.value
        return WorkItemCommandContext(
            entity_type="ComplianceReview",
            entity_id=work_item_id,
            worker_id=None,
            client_id=client_id,
            city_code=city_code,
            settlement_batch_code=settlement_batch_code,
            known_names=[],
            existing_citations=[],
            is_closed=is_closed,
            has_pending_approval=False,
            current_draft=None,
            sent_summary=None,
            title_hint=title_hint,
            subtitle_hint=subtitle_hint,
        )

    async def claim_turn_for_run(
        self,
        session: AsyncSession,
        *,
        work_item_id: str,
        turn_no: int | None = None,
        strict_ag_ui: bool = False,
    ) -> ClaimedRunTarget | None:
        review = (
            await session.execute(
                select(ComplianceReview).where(ComplianceReview.id == work_item_id)
            )
        ).scalar_one_or_none()
        if review is None:
            if strict_ag_ui:
                raise EntityNotFoundError(f"ComplianceReview '{work_item_id}' not found")
            return None

        target_turn = turn_no if turn_no is not None else 1
        if strict_ag_ui and target_turn != 1:
            raise IdempotencyConflictError(
                f"ComplianceReview '{work_item_id}' only supports turn 1",
                details={
                    "structured_detail": {
                        "code": "invalid_compliance_review_turn",
                        "message": (
                            f"ComplianceReview '{work_item_id}' is immutable and only "
                            "supports turn 1; submit a new revision with previous_review_id."
                        ),
                        "entity_type": "ComplianceReview",
                        "entity_id": work_item_id,
                        "turn_no": target_turn,
                        "status": str(review.status),
                    }
                },
            )
        if not strict_ag_ui and str(review.status) != ComplianceReviewStatus.PROCESSING.value:
            return None

        claim_cr_stmt = (
            update(ComplianceReview)
            .where(
                ComplianceReview.id == work_item_id,
                ComplianceReview.run_claimed_turn_no < target_turn,
            )
            .values(run_claimed_turn_no=target_turn)
            .returning(ComplianceReview.id)
        )
        claimed_cr_id = (await session.execute(claim_cr_stmt)).scalar_one_or_none()
        if claimed_cr_id is None:
            if strict_ag_ui:
                raise IdempotencyConflictError(
                    f"ComplianceReview '{work_item_id}' turn {target_turn} "
                    "is already running or completed",
                    details={
                        "structured_detail": {
                            "code": "turn_already_claimed",
                            "message": (
                                f"ComplianceReview '{work_item_id}' turn {target_turn} "
                                "is already running or completed; recover UI from domain tables."
                            ),
                            "entity_type": "ComplianceReview",
                            "entity_id": work_item_id,
                            "turn_no": target_turn,
                            "status": str(review.status),
                        }
                    },
                )
            return None
        return ClaimedRunTarget(
            entity_type="ComplianceReview",
            entity_id=work_item_id,
            turn_no=target_turn,
            thread_id=review.thread_id,
        )

    async def is_processing(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> bool:
        row_status = (
            await session.execute(
                select(ComplianceReview.status).where(ComplianceReview.id == work_item_id)
            )
        ).scalar_one_or_none()
        return str(row_status) == ComplianceReviewStatus.PROCESSING.value

    async def execute_turn(
        self,
        *,
        deps: WorkflowDependencies,
        work_item_id: str,
        turn_no: int,
        on_ag_ui_event: AgUiEventCallback | None = None,
    ) -> object:
        return await run_compliance_review_turn(
            deps=deps,
            run_input=ComplianceReviewRunInput(review_id=work_item_id, turn_no=turn_no),
            on_ag_ui_event=on_ag_ui_event,
        )

    def confirm_success_message(self, *, edited: bool) -> str:
        return (
            "已确认微调并发送合规建议，完成存证留痕"
            if edited
            else "已确认发出合规建议并完成存证留痕"
        )

    async def search_workspace_matches(
        self,
        session: AsyncSession,
        *,
        query: str,
        data_scope: DataScope | None = None,
    ) -> dict[str, str]:
        """基于合规预审单原文与结算批次号执行 pg_trgm 检索（注入 DataScope 过滤）。"""
        q_clean = query.strip()
        if not q_clean:
            return {}
        pattern = f"%{escape_ilike_pattern(q_clean)}%"
        stmt = (
            select(
                ComplianceReview.id,
                ComplianceReview.target_text_redacted,
                ComplianceReview.settlement_batch_code,
            )
            .where(
                or_(
                    ComplianceReview.target_text_redacted.ilike(pattern, escape="\\"),
                    ComplianceReview.settlement_batch_code.ilike(pattern, escape="\\"),
                )
            )
            .order_by(ComplianceReview.updated_at.desc(), ComplianceReview.id.desc())
        )
        scope_clause = build_data_scope_clause(
            data_scope,
            client_col=ComplianceReview.client_id,
            site_col=ComplianceReview.site_id,
        )
        if scope_clause is not None:
            stmt = stmt.where(scope_clause)
        rows = (await session.execute(stmt)).all()
        matches: dict[str, str] = {}
        for cr_id, target_text, batch_code in rows:
            cr_id_str = str(cr_id)
            if cr_id_str in matches:
                continue
            snippet = build_match_snippet(target_text, q_clean) or build_match_snippet(
                batch_code, q_clean
            )
            if snippet is not None:
                matches[cr_id_str] = snippet
        return matches
