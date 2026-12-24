"""服务工单垂直领域 WorkItemPlugin 与 WorkItemWorkspacePlugin 实现（ADR-0008）。"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Literal, cast

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit import AuditEventRecord, OutboundMessageRecord
from wings.domain_ledger import Client, Site, Ticket, TicketMessage, Worker, build_data_scope_clause
from wings.platform.agent_runtime import AgUiEventCallback, WorkflowDependencies
from wings.platform.hitl import (
    ApprovalRequest,
    DispositionPlan,
    WorkItemHandle,
    WorkItemSummaryProjection,
)
from wings.platform.workspace import (
    UNCOVERED_SCOPE_WARNING_MESSAGE,
    ClaimedRunTarget,
    UncoveredScopeIndex,
    WorkItemCommandContext,
    WorkspaceDraftView,
    WorkspaceEvidenceItem,
    WorkThread,
    WorkThreadDetail,
    WorkThreadMessage,
    WorkThreadMessageView,
    WorkThreadSummary,
    build_fact_summary_card,
    build_guardrail_note,
    build_match_snippet,
    escape_ilike_pattern,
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
    ComplianceVerdict,
    DataScope,
    EntityNotFoundError,
    EvidenceCitation,
    IdempotencyConflictError,
    RiskLevel,
    TicketStatus,
    resolve_required_permission_for_role,
)
from wings.verticals.tickets.workflow import TicketTurnInput, run_ticket_turn


class TicketWorkItemHandle:
    """基于 Ticket ORM 记录的行锁 WorkItemHandle。"""

    def __init__(
        self,
        *,
        record: Ticket,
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
    def record(self) -> Ticket:
        return self._record

    @property
    def work_item_type(self) -> str:
        return "Ticket"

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
        return int(self._record.turn_no)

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
        return None

    @property
    def updated_at(self) -> datetime:
        return self._record.updated_at

    @property
    def resolved_status_value(self) -> str:
        return TicketStatus.RESOLVED.value

    @property
    def human_takeover_status_value(self) -> str:
        return TicketStatus.HUMAN_TAKEOVER.value

    @property
    def is_closed(self) -> bool:
        return self.status == TicketStatus.RESOLVED.value

    def mark_resolved(
        self,
        *,
        now: datetime,
        risk_level: RiskLevel | None = None,
        verdict: ComplianceVerdict | None = None,
        is_high_signal: bool = False,
        high_signal_reason: str | None = None,
    ) -> None:
        del verdict
        self._record.status = TicketStatus.RESOLVED.value
        if risk_level is not None:
            self._record.risk_level = risk_level.value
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
        self._record.status = TicketStatus.HUMAN_TAKEOVER.value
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
        session.add(
            TicketMessage(
                id=f"MSG-{uuid.uuid4().hex[:12]}",
                ticket_id=self._record.id,
                turn_no=self.turn_no,
                role=role,
                content_redacted=content_redacted,
                event_id=None,
                occurred_at=now,
                created_at=now,
            )
        )


class TicketWorkItemPlugin:
    """面向 C 端零工服务工单的垂直领域 WorkItemPlugin 与 WorkItemWorkspacePlugin。"""

    @property
    def work_item_type(self) -> str:
        return "Ticket"

    @property
    def aliases(self) -> tuple[str, ...]:
        return ("ticket", "tickets")

    async def load_for_update(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> TicketWorkItemHandle:
        row = (
            await session.execute(
                select(Ticket, Worker, Site, Client)
                .join(Worker, Ticket.worker_id == Worker.id)
                .outerjoin(Site, Ticket.site_id == Site.id)
                .outerjoin(Client, Ticket.client_id == Client.id)
                .where(Ticket.id == work_item_id)
                .with_for_update(of=Ticket)
            )
        ).first()
        if row is None:
            raise EntityNotFoundError(
                f"Ticket '{work_item_id}' not found",
                details={"work_item_type": "Ticket", "work_item_id": work_item_id},
            )
        ticket, worker, site_raw, client_raw = row
        site = cast(Site | None, site_raw)
        client = cast(Client | None, client_raw)
        return TicketWorkItemHandle(
            record=ticket,
            known_names=[worker.real_name],
            subject_code=worker.worker_code,
            subject_masked_name=worker.masked_name,
            site_code=site.site_code if site is not None else None,
            site_name=site.name if site is not None else None,
            client_code=client.client_code if client is not None else None,
        )

    def project_summary(self, handle: WorkItemHandle) -> WorkItemSummaryProjection:
        ticket_handle = cast(TicketWorkItemHandle, handle)
        return WorkItemSummaryProjection(
            work_item_type="Ticket",
            work_item_id=handle.work_item_id,
            title=f"{handle.subject_masked_name} · 服务工单",
            subtitle=handle.site_name or handle.subject_code,
            status=handle.status,
            risk_level=handle.risk_level,
            subject_code=handle.subject_code,
            subject_masked_name=handle.subject_masked_name,
            updated_at=ticket_handle.updated_at,
            metadata={"turn_no": handle.turn_no},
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
            select(Ticket, Worker, Site)
            .join(Worker, Ticket.worker_id == Worker.id)
            .outerjoin(Site, Ticket.site_id == Site.id)
            .order_by(Ticket.updated_at.desc())
        )
        scope_clause = build_data_scope_clause(
            data_scope,
            client_col=Ticket.client_id,
            site_col=Ticket.site_id,
        )
        if scope_clause is not None:
            stmt = stmt.where(scope_clause)
        ticket_rows = (await session.execute(stmt)).all()
        ticket_ids = [t.id for t, _, _ in ticket_rows]
        t_apprs, t_plans, t_audits = await load_entity_aux(
            session, entity_type="Ticket", entity_ids=ticket_ids
        )
        t_first_msgs: dict[str, str] = {}
        if ticket_ids:
            msg_rows = (
                (
                    await session.execute(
                        select(TicketMessage)
                        .where(
                            TicketMessage.ticket_id.in_(ticket_ids),
                            TicketMessage.role == "worker",
                        )
                        .order_by(TicketMessage.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            for tm in msg_rows:
                t_first_msgs.setdefault(tm.ticket_id, tm.content_redacted)

        summaries: list[WorkThreadSummary] = []
        for ticket, worker, site_raw in ticket_rows:
            site = cast(Site | None, site_raw)
            explicit = explicit_by_id.get(ticket.id)
            latest_appr = t_apprs.get(ticket.id)
            audits = t_audits.get(ticket.id, [])
            is_uncovered = False
            has_scoped_staff_for_perm = False
            if (
                ticket.status == "pending_approval"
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
                    client_id=ticket.client_id,
                    site_id=ticket.site_id,
                    required_permission=req_perm,
                )
            thread_status, risk_val, assigned_role, _, include = resolve_entity_lifecycle(
                raw_status=ticket.status,
                raw_risk=ticket.risk_level,
                latest_appr=latest_appr,
                audits=audits,
                staff_role=staff_role,
                explicit_thread=explicit,
                staff_permissions=staff_permissions,
                staff_data_scope=data_scope,
                client_id=ticket.client_id,
                site_id=ticket.site_id,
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

            plan = t_plans.get(ticket.id)
            site_label = site.name if site is not None else "服务工单"
            title = (
                explicit.title
                if explicit is not None
                else f"{worker.masked_name} · {site_label}"
            )
            subtitle_src = (
                explicit.subtitle
                if explicit is not None
                else (
                    (plan.summary if plan is not None else None)
                    or t_first_msgs.get(ticket.id)
                    or "零工咨询"
                )
            )
            summaries.append(
                WorkThreadSummary(
                    id=explicit.id
                    if explicit is not None
                    else make_entity_thread_id("Ticket", ticket.id),
                    category="Ticket",
                    entity_type="Ticket",
                    entity_id=ticket.id,
                    assigned_role=assigned_role,
                    title=title,
                    subtitle=truncate_text(subtitle_src),
                    status=thread_status,
                    risk_level=risk_val,
                    risk_label=resolve_risk_label(thread_status, risk_val),
                    updated_at=ticket.updated_at,
                    updated_at_label=format_hhmm(ticket.updated_at),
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
                select(Ticket, Worker, Site)
                .join(Worker, Ticket.worker_id == Worker.id)
                .outerjoin(Site, Ticket.site_id == Site.id)
                .where(Ticket.id == work_item_id)
            )
        ).first()
        if row is None:
            raise EntityNotFoundError(f"WorkThread for Ticket '{work_item_id}' not found")
        ticket, worker, site_raw = row
        if data_scope is not None and not data_scope.covers(ticket.client_id, ticket.site_id):
            raise AuthorizationError(
                f"数据域范围未覆盖服务工单 '{work_item_id}' "
                f"(client_id={ticket.client_id}, site_id={ticket.site_id})",
                code="data_scope_denied",
            )
        site = cast(Site | None, site_raw)

        ticket_msgs = (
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

        apprs = (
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
        latest_appr = apprs[0] if apprs else None

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.entity_type == "Ticket",
                        AuditEventRecord.entity_id == ticket.id,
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
                        OutboundMessageRecord.entity_type == "Ticket",
                        OutboundMessageRecord.entity_id == ticket.id,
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
            ticket.status == "pending_approval"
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
                client_id=ticket.client_id,
                site_id=ticket.site_id,
                required_permission=req_perm,
            )

        thread_status, risk_val, assigned_role, read_only_reason, _ = resolve_entity_lifecycle(
            raw_status=ticket.status,
            raw_risk=ticket.risk_level,
            latest_appr=latest_appr,
            audits=audits,
            staff_role=staff_role,
            explicit_thread=explicit_thread,
            staff_permissions=staff_permissions,
            staff_data_scope=data_scope,
            client_id=ticket.client_id,
            site_id=ticket.site_id,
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
        evidence_summary, evidence_items = humanize_evidence(citations)

        messages: list[WorkThreadMessageView] = []
        for tm in ticket_msgs:
            if tm.role == "worker":
                messages.append(
                    WorkThreadMessageView(
                        id=tm.id,
                        sender="incoming",
                        sender_name=f"{worker.masked_name}（零工）",
                        timestamp=format_hhmm(tm.occurred_at),
                        text=tm.content_redacted,
                        created_at=tm.occurred_at,
                    )
                )

        if latest_plan is not None:
            ai_text = latest_plan.summary
            if thread_status == "pending":
                ai_text = f"{ai_text}\n\n已为你拟好对外答复，确认内容妥当后点击确认按钮即可发出。"
            fact_card = build_fact_summary_card(citations=citations)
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

        if thread_status == "auto_closed" and outbounds:
            sys_id = f"sys-{outbounds[-1].id}"
            if not any(m.id == sys_id for m in messages):
                messages.append(
                    WorkThreadMessageView(
                        id=sys_id,
                        sender="system",
                        sender_name="系统",
                        timestamp=format_hhmm(outbounds[-1].created_at),
                        text="已由 AI 自动闭环并发送答复",
                        created_at=outbounds[-1].created_at,
                    )
                )
        elif thread_status == "resolved" and outbounds:
            sys_id = f"sys-{outbounds[-1].id}"
            if not any(m.id == sys_id for m in messages):
                messages.append(
                    WorkThreadMessageView(
                        id=sys_id,
                        sender="system",
                        sender_name="系统",
                        timestamp=format_hhmm(outbounds[-1].created_at),
                        text="已确认发出对外答复并完成存证留痕",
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
                kind="outbound_reply",
                recipient_label=f"拟发送给零工（{worker.masked_name}）",
                primary_action_label="确认发送给零工",
                content=edited_content or latest_plan.proposed_reply,
                approval_id=latest_appr.id,
                guardrail_note=build_guardrail_note(list(latest_appr.guardrail_reasons or [])),
                edited_by_human=edited_by_human,
            )

        sent_messages = [out.content for out in outbounds] if draft is None and outbounds else []
        sent_summary = sent_messages[-1] if sent_messages else None
        site_label = site.name if site is not None else "服务工单"
        title = (
            explicit_thread.title
            if explicit_thread is not None
            else f"{worker.masked_name} · {site_label}"
        )
        subtitle_src = (
            explicit_thread.subtitle
            if explicit_thread is not None
            else (latest_plan.summary if latest_plan is not None else "零工咨询")
        )
        return WorkThreadDetail(
            id=explicit_thread.id
            if explicit_thread is not None
            else make_entity_thread_id("Ticket", ticket.id),
            category="Ticket",
            entity_type="Ticket",
            entity_id=ticket.id,
            owner_staff_id=explicit_thread.owner_staff_id if explicit_thread is not None else None,
            assigned_role=assigned_role,
            title=title,
            subtitle=truncate_text(subtitle_src),
            status=thread_status,
            risk_level=risk_val,
            risk_label=resolve_risk_label(thread_status, risk_val),
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
            updated_at_label=format_hhmm(ticket.updated_at),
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
                select(Ticket, Worker, Site)
                .join(Worker, Ticket.worker_id == Worker.id)
                .outerjoin(Site, Ticket.site_id == Site.id)
                .where(Ticket.id == work_item_id)
            )
        ).first()
        if row is None:
            raise EntityNotFoundError(f"Ticket '{work_item_id}' not found")
        _, worker, site_raw = row
        site_opt = cast(Site | None, site_raw)
        site_label = site_opt.name if site_opt is not None else "服务工单"
        return f"{worker.masked_name} · {site_label}", "零工咨询"

    async def load_command_context(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> WorkItemCommandContext:
        title_hint, subtitle_hint = await self.load_summary_hints(session, work_item_id)
        t_row = (
            await session.execute(
                select(Ticket, Worker)
                .join(Worker, Ticket.worker_id == Worker.id)
                .where(Ticket.id == work_item_id)
            )
        ).first()
        worker_id: str | None = None
        client_id: str | None = None
        city_code: str | None = None
        known_names: list[str] = []
        is_closed = False
        if t_row is not None:
            tkt, worker = t_row
            worker_id = tkt.worker_id
            client_id = tkt.client_id
            city_code = tkt.city_code
            known_names.append(worker.real_name)
            is_closed = tkt.status == TicketStatus.RESOLVED.value
        return WorkItemCommandContext(
            entity_type="Ticket",
            entity_id=work_item_id,
            worker_id=worker_id,
            client_id=client_id,
            city_code=city_code,
            settlement_batch_code=None,
            known_names=known_names,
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
        ticket = (
            await session.execute(select(Ticket).where(Ticket.id == work_item_id))
        ).scalar_one_or_none()
        if ticket is None:
            if strict_ag_ui:
                raise EntityNotFoundError(f"Ticket '{work_item_id}' not found")
            return None

        target_turn = turn_no if turn_no is not None else ticket.turn_no
        if not strict_ag_ui and ticket.status != TicketStatus.PROCESSING.value:
            return None

        claim_stmt = (
            update(Ticket)
            .where(
                Ticket.id == work_item_id,
                Ticket.turn_no == target_turn,
                Ticket.run_claimed_turn_no < target_turn,
            )
            .values(run_claimed_turn_no=target_turn)
            .returning(Ticket.id)
        )
        claimed_id = (await session.execute(claim_stmt)).scalar_one_or_none()
        if claimed_id is None:
            if strict_ag_ui:
                raise IdempotencyConflictError(
                    f"Ticket '{work_item_id}' turn {target_turn} is already running or completed",
                    details={
                        "structured_detail": {
                            "code": "turn_already_claimed",
                            "message": (
                                f"Ticket '{work_item_id}' turn {target_turn} "
                                "is already running or completed; recover UI from domain tables."
                            ),
                            "entity_type": "Ticket",
                            "entity_id": work_item_id,
                            "turn_no": target_turn,
                            "status": ticket.status,
                        }
                    },
                )
            return None
        return ClaimedRunTarget(
            entity_type="Ticket",
            entity_id=work_item_id,
            turn_no=target_turn,
            thread_id=ticket.thread_id,
        )

    async def is_processing(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> bool:
        row_status = (
            await session.execute(select(Ticket.status).where(Ticket.id == work_item_id))
        ).scalar_one_or_none()
        return row_status == TicketStatus.PROCESSING.value

    async def execute_turn(
        self,
        *,
        deps: WorkflowDependencies,
        work_item_id: str,
        turn_no: int,
        on_ag_ui_event: AgUiEventCallback | None = None,
    ) -> object:
        return await run_ticket_turn(
            deps=deps,
            turn_input=TicketTurnInput(ticket_id=work_item_id, turn_no=turn_no),
            on_ag_ui_event=on_ag_ui_event,
        )

    def confirm_success_message(self, *, edited: bool) -> str:
        return (
            "已确认微调并发送对外答复，完成存证留痕"
            if edited
            else "已确认发出对外答复并完成存证留痕"
        )

    async def search_workspace_matches(
        self,
        session: AsyncSession,
        *,
        query: str,
        data_scope: DataScope | None = None,
    ) -> dict[str, str]:
        """基于 `ticket_messages.content_redacted` 的 pg_trgm 索引检索（注入 DataScope 过滤）。"""
        q_clean = query.strip()
        if not q_clean:
            return {}
        pattern = f"%{escape_ilike_pattern(q_clean)}%"
        stmt = (
            select(TicketMessage.ticket_id, TicketMessage.content_redacted)
            .join(Ticket, TicketMessage.ticket_id == Ticket.id)
            .where(TicketMessage.content_redacted.ilike(pattern, escape="\\"))
            .order_by(TicketMessage.created_at.desc(), TicketMessage.id.desc())
        )
        scope_clause = build_data_scope_clause(
            data_scope,
            client_col=Ticket.client_id,
            site_col=Ticket.site_id,
        )
        if scope_clause is not None:
            stmt = stmt.where(scope_clause)
        rows = (await session.execute(stmt)).all()
        matches: dict[str, str] = {}
        for ticket_id, content_redacted in rows:
            if ticket_id in matches:
                continue
            snippet = build_match_snippet(content_redacted, q_clean)
            if snippet is not None:
                matches[str(ticket_id)] = snippet
        return matches
