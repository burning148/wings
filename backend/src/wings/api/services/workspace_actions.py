"""Workspace WorkThread human-readable SSE progress translator & single-CTA confirmation."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import (
    DEFAULT_KEEPALIVE_SECONDS,
    ComplianceReviewRunInput,
    DeltaCallback,
    ProgressCallback,
    StepEventCallback,
    ThreadCommandGuardError,
    TicketTurnInput,
    TicketWorkflowDependencies,
    format_sse_frame,
    run_compliance_review_turn,
    run_thread_command,
    run_ticket_turn,
    stream_ag_ui_sse,
)
from wings.api.auth import AuthenticatedStaff
from wings.api.services.hitl import (
    ApprovalActionRequest,
    HitlApprovalService,
    ReopenAmendRequest,
)
from wings.api.services.workspace import (
    WorkspaceService,
    WorkThreadDetail,
    make_entity_thread_id,
    parse_entity_thread_id,
    truncate_text,
)
from wings.delivery_and_audit import OutboundMessageRecord
from wings.domain_ledger import (
    ApprovalRequest,
    Client,
    ComplianceReview,
    DispositionPlan,
    Site,
    Ticket,
    Worker,
    WorkThread,
    WorkThreadMessage,
)
from wings.shared import (
    ApprovalAction,
    ApprovalStatus,
    ComplianceReviewStatus,
    EvidenceCitation,
    RiskLevel,
    TicketStatus,
)

_STEP_PROGRESS_LABELS: dict[str, str] = {
    "prescreen": "正在进行前置合规风险快筛…",
    "reason_and_act": "正在检索业务台账与合规规则…",
    "post_guardrail": "正在复核合规护栏与引证一致性…",
    "persist_outcome": "正在整理核查结果并生成拟议方案…",
}

_TOOL_START_LABELS: dict[str, str] = {
    "get_worker_shift_attendance": "正在核对近 7 天班次与考勤记录…",
    "get_worker_payout_breakdown": "正在核对结算明细与扣款记录…",
    "get_worker_engagement_summary": "正在查询零工在岗与站点履约概况…",
    "search_compliance_rules": "正在对照合规规则条款…",
    "get_settlement_batch_audit": "正在核验结算批次四流合一与在册人员重叠…",
    "get_client_compliance_profile": "正在查阅用工企业合规档案与历史记录…",
}


class ConfirmWorkThreadRequest(BaseModel):
    """Payload for single primary CTA confirmation on a pending WorkThread."""

    model_config = ConfigDict(extra="forbid")

    edited_content: str | None = Field(default=None)
    decision_note: str | None = Field(default=None, max_length=1000)


class SendThreadMessageRequest(BaseModel):
    """Natural-language conversational action command on a Ticket or ComplianceReview thread."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=6000)


class WorkspaceThreadMutationResponse(BaseModel):
    """Unified thread mutation response returning refreshed WorkThreadDetail."""

    model_config = ConfigDict(extra="forbid")

    thread: WorkThreadDetail


def translate_ag_ui_event_to_progress(
    event: Mapping[str, Any],
    *,
    entity_type: str | None = None,
) -> str | None:
    """Translate raw AG-UI telemetry frames into calm business-readable Chinese progress lines.

    Strictly allowlists step and tool names; NEVER passes through model IDs, token counts,
    latency metrics, prompt hashes, tool arguments, or raw JSON payloads.
    """
    evt_type = str(event.get("type") or "")

    if evt_type == "RUN_STARTED":
        if entity_type == "ComplianceReview":
            return "正在受理合规预审请求…"
        if entity_type == "Ticket":
            return "正在了解零工来信与历史沟通上下文…"
        return "正在受理核查请求…"

    if evt_type == "STEP_STARTED":
        step_name = str(event.get("stepName") or "")
        return _STEP_PROGRESS_LABELS.get(step_name)

    if evt_type == "TOOL_CALL_START":
        tool_name = str(event.get("toolCallName") or "")
        return _TOOL_START_LABELS.get(tool_name, "正在核查相关业务事实…")

    if evt_type == "TOOL_CALL_RESULT":
        tool_name = str(event.get("toolCallName") or "")
        raw_count = event.get("evidenceCount")
        count = raw_count if isinstance(raw_count, int) and raw_count > 0 else 0
        if tool_name == "get_worker_shift_attendance":
            return f"已核对 {count} 条班次考勤记录" if count else "已核对近期班次考勤记录"
        if tool_name == "get_worker_payout_breakdown":
            return f"已核对 {count} 条结算明细" if count else "已核对近期结算明细"
        if tool_name == "get_worker_engagement_summary":
            return "已核实零工履约概况"
        if tool_name == "search_compliance_rules":
            return f"已对照 {count} 条合规规则条款" if count else "已完成合规规则对照"
        if tool_name == "get_settlement_batch_audit":
            return "已完成结算批次四流合一核验"
        if tool_name == "get_client_compliance_profile":
            return "已查阅用工企业合规档案"
        return "已完成相关业务事实核查"

    if evt_type == "RUN_ERROR":
        return "AI 核查暂时中断，已转入人工处理视野。"

    return None


class WorkspaceActionService:
    """Thread confirmation (HITL delegation) and human-readable SSE progress streaming."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        get_workflow_deps: Callable[[], TicketWorkflowDependencies] | None = None,
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._get_workflow_deps = get_workflow_deps
        self._keepalive_seconds = keepalive_seconds

    async def confirm_thread(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
        payload: ConfirmWorkThreadRequest | None = None,
    ) -> WorkThreadDetail:
        """Confirm a pending Ticket or ComplianceReview draft via HitlApprovalService."""
        edited_content = payload.edited_content if payload is not None else None
        decision_note = payload.decision_note if payload is not None else None

        if edited_content is not None and not edited_content.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="确认发送内容不能为空",
            )

        async with self._session_factory() as session:
            explicit = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()

            entity_type: Literal["Ticket", "ComplianceReview"]
            entity_id: str
            if explicit is not None:
                if (
                    explicit.category == "Copilot"
                    or explicit.entity_type not in ("Ticket", "ComplianceReview")
                    or not explicit.entity_id
                ):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="自由对话没有可确认的审批草稿",
                    )
                entity_type = (
                    "Ticket" if explicit.entity_type == "Ticket" else "ComplianceReview"
                )
                entity_id = explicit.entity_id
            else:
                parsed = parse_entity_thread_id(thread_id)
                if parsed is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"WorkThread '{thread_id}' not found",
                    )
                entity_type, entity_id = parsed

            title_hint, subtitle_hint = await self._load_entity_summary_hints(
                session,
                entity_type=entity_type,
                entity_id=entity_id,
            )

            latest_appr = (
                (
                    await session.execute(
                        select(ApprovalRequest)
                        .where(
                            ApprovalRequest.entity_type == entity_type,
                            ApprovalRequest.entity_id == entity_id,
                        )
                        .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            if latest_appr is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="当前事项没有待确认的人工审批单",
                )
            if latest_appr.assigned_role != staff.role.value:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="当前岗位无权确认此待办事项",
                )
            if latest_appr.status != ApprovalStatus.PENDING.value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="该事项已完成确认，请勿重复提交",
                )

            plan = (
                await session.execute(
                    select(DispositionPlan).where(
                        DispositionPlan.id == latest_appr.disposition_plan_id
                    )
                )
            ).scalar_one()

        original_plan_reply = plan.proposed_reply.strip()
        prior_edited_reply: str | None = None
        if isinstance(latest_appr.edited_disposition, dict):
            raw_prior = latest_appr.edited_disposition.get("proposed_reply")
            if isinstance(raw_prior, str) and raw_prior.strip():
                prior_edited_reply = raw_prior.strip()

        if edited_content is not None:
            trimmed_edited = edited_content.strip()
            if trimmed_edited != original_plan_reply:
                action = ApprovalAction.EDIT_AND_APPROVE
                proposed_reply: str | None = trimmed_edited
            else:
                action = ApprovalAction.APPROVE
                proposed_reply = None
        elif prior_edited_reply is not None and prior_edited_reply != original_plan_reply:
            action = ApprovalAction.EDIT_AND_APPROVE
            proposed_reply = prior_edited_reply
        else:
            action = ApprovalAction.APPROVE
            proposed_reply = None

        hitl_service = HitlApprovalService(session_factory=self._session_factory)
        approval_resp = await hitl_service.execute_approval_action(
            approval_id=latest_appr.id,
            actor_role=staff.role,
            payload=ApprovalActionRequest(
                action=action,
                proposed_reply=proposed_reply,
                decision_note=decision_note,
            ),
        )

        now = approval_resp.decided_at or datetime.now(tz=UTC)
        canonical_thread_id = (
            explicit.id if explicit is not None else make_entity_thread_id(entity_type, entity_id)
        )
        confirm_msg_text = (
            (
                "已确认微调并发送对外答复，完成存证留痕"
                if action == ApprovalAction.EDIT_AND_APPROVE
                else "已确认发出对外答复并完成存证留痕"
            )
            if entity_type == "Ticket"
            else (
                "已确认微调并发送合规建议，完成存证留痕"
                if action == ApprovalAction.EDIT_AND_APPROVE
                else "已确认发出合规建议并完成存证留痕"
            )
        )
        sys_msg_id = (
            f"sys-{approval_resp.outbound_message_id}"
            if approval_resp.outbound_message_id
            else f"sys-{uuid.uuid4().hex[:12]}"
        )

        async with self._session_factory() as session, session.begin():
            wt = (
                await session.execute(
                    select(WorkThread).where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                )
            ).scalar_one_or_none()
            if wt is None:
                wt = WorkThread(
                    id=canonical_thread_id,
                    category=entity_type,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    owner_staff_id=None,
                    assigned_role=approval_resp.assigned_role.value,
                    title=title_hint,
                    subtitle=truncate_text(plan.summary or subtitle_hint),
                    status="resolved",
                    risk_level=approval_resp.risk_level.value,
                    created_at=now,
                    updated_at=now,
                )
                session.add(wt)
                await session.flush()
            else:
                wt.status = "resolved"
                wt.risk_level = approval_resp.risk_level.value
                wt.updated_at = now

            existing_sys = (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.id == sys_msg_id)
                )
            ).scalar_one_or_none()
            if existing_sys is None:
                session.add(
                    WorkThreadMessage(
                        id=sys_msg_id,
                        thread_id=wt.id,
                        sender_type="system",
                        sender_name="系统",
                        content=confirm_msg_text,
                        created_at=now,
                    )
                )

        return await WorkspaceService(session_factory=self._session_factory).get_thread_detail(
            staff=staff,
            thread_id=canonical_thread_id,
        )

    async def send_thread_message(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
        payload: SendThreadMessageRequest,
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_step: StepEventCallback | None = None,
    ) -> WorkspaceThreadMutationResponse:
        """Orchestrate natural-language chat-as-action commands on Ticket/ComplianceReview."""
        cleaned_content = payload.content.strip()
        if not cleaned_content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="消息内容不能为空",
            )
        if self._get_workflow_deps is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workflow dependencies unavailable",
            )

        workspace_service = WorkspaceService(session_factory=self._session_factory)
        current_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        if (
            current_detail.category == "Copilot"
            or current_detail.entity_type not in ("Ticket", "ComplianceReview")
            or not current_detail.entity_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="仅服务工单或合规预审会话支持对话操作指令",
            )

        entity_type: Literal["Ticket", "ComplianceReview"] = (
            "Ticket" if current_detail.entity_type == "Ticket" else "ComplianceReview"
        )
        entity_id = current_detail.entity_id
        canonical_thread_id = current_detail.id

        async with self._session_factory() as session:
            title_hint, subtitle_hint = await self._load_entity_summary_hints(
                session,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            worker_id: str | None = None
            client_id: str | None = None
            city_code: str | None = None
            settlement_batch_code: str | None = None
            known_names: list[str] = []

            if entity_type == "Ticket":
                t_row = (
                    await session.execute(
                        select(Ticket, Worker)
                        .join(Worker, Ticket.worker_id == Worker.id)
                        .where(Ticket.id == entity_id)
                    )
                ).first()
                if t_row is not None:
                    tkt, worker = t_row
                    worker_id = tkt.worker_id
                    client_id = tkt.client_id
                    city_code = tkt.city_code
                    known_names.append(worker.real_name)
            else:
                cr_row = (
                    await session.execute(
                        select(ComplianceReview).where(ComplianceReview.id == entity_id)
                    )
                ).scalar_one_or_none()
                if cr_row is not None:
                    client_id = cr_row.client_id
                    city_code = cr_row.city_code
                    settlement_batch_code = cr_row.settlement_batch_code

            latest_appr = (
                (
                    await session.execute(
                        select(ApprovalRequest)
                        .where(
                            ApprovalRequest.entity_type == entity_type,
                            ApprovalRequest.entity_id == entity_id,
                        )
                        .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            latest_plan = (
                (
                    await session.execute(
                        select(DispositionPlan)
                        .where(
                            DispositionPlan.entity_type == entity_type,
                            DispositionPlan.entity_id == entity_id,
                        )
                        .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            latest_outbound = (
                (
                    await session.execute(
                        select(OutboundMessageRecord)
                        .where(
                            OutboundMessageRecord.entity_type == entity_type,
                            OutboundMessageRecord.entity_id == entity_id,
                        )
                        .order_by(OutboundMessageRecord.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )

        has_pending_approval = (
            current_detail.status == "pending"
            and latest_appr is not None
            and latest_appr.status == ApprovalStatus.PENDING.value
            and latest_appr.assigned_role == staff.role.value
        )
        is_closed = current_detail.status in ("resolved", "auto_closed")
        current_draft = current_detail.draft.content if current_detail.draft is not None else None
        existing_citations = (
            [EvidenceCitation.model_validate(c) for c in latest_plan.evidence_citations or []]
            if latest_plan is not None
            else []
        )
        history = [
            {"sender_type": m.sender, "content": m.text}
            for m in current_detail.messages
            if m.sender in ("user", "ai", "incoming")
        ]

        deps = self._get_workflow_deps()
        try:
            cmd_result = await run_thread_command(
                session_factory=self._session_factory,
                model_gateway=deps.model_gateway,
                prompt_registry=deps.prompt_registry,
                staff_role=staff.role,
                entity_type=entity_type,
                entity_id=entity_id,
                thread_status=current_detail.status,
                risk_level=RiskLevel(
                    current_detail.risk_level
                    if current_detail.risk_level in ("low", "medium", "high")
                    else "medium"
                ),
                is_read_only=bool(current_detail.read_only_reason),
                read_only_reason=current_detail.read_only_reason,
                has_pending_approval=has_pending_approval,
                is_closed=is_closed,
                current_draft=current_draft,
                existing_citations=existing_citations,
                known_names=known_names,
                user_message=cleaned_content,
                history=history,
                worker_id=worker_id,
                client_id=client_id,
                city_code=city_code,
                settlement_batch_code=settlement_batch_code,
                sent_summary=(
                    latest_outbound.content if latest_outbound else current_detail.sent_summary
                ),
                thread_id=canonical_thread_id,
                telemetry_exporter=deps.telemetry_exporter,
                git_sha=deps.git_sha,
                audit_repo=deps.audit_repo,
                on_progress=on_progress,
                on_delta=on_delta,
                on_step=on_step,
            )
        except ThreadCommandGuardError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        now = datetime.now(tz=UTC)
        ai_created_at = now + timedelta(milliseconds=1)

        async with self._session_factory() as session, session.begin():
            wt = (
                await session.execute(
                    select(WorkThread)
                    .where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if wt is None:
                wt = WorkThread(
                    id=canonical_thread_id,
                    category=entity_type,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    owner_staff_id=None,
                    assigned_role=(
                        current_detail.assigned_role.value
                        if current_detail.assigned_role is not None
                        else staff.role.value
                    ),
                    title=current_detail.title or title_hint,
                    subtitle=truncate_text(current_detail.subtitle or subtitle_hint),
                    status=current_detail.status,
                    risk_level=(
                        current_detail.risk_level
                        if current_detail.risk_level in ("low", "medium", "high", "neutral")
                        else "medium"
                    ),
                    created_at=now,
                    updated_at=ai_created_at,
                )
                session.add(wt)
                await session.flush()
            else:
                wt.updated_at = ai_created_at

            if cmd_result.intent == "rewrite_draft" and cmd_result.rewritten_draft:
                locked_appr = (
                    (
                        await session.execute(
                            select(ApprovalRequest)
                            .where(
                                ApprovalRequest.entity_type == entity_type,
                                ApprovalRequest.entity_id == entity_id,
                            )
                            .order_by(
                                ApprovalRequest.turn_no.desc(),
                                ApprovalRequest.created_at.desc(),
                            )
                            .limit(1)
                            .with_for_update()
                        )
                    )
                    .scalars()
                    .first()
                )
                if (
                    locked_appr is None
                    or locked_appr.status != ApprovalStatus.PENDING.value
                    or locked_appr.assigned_role != staff.role.value
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="审批单状态已变化，无法更新草稿",
                    )
                next_ed = (
                    dict(locked_appr.edited_disposition)
                    if isinstance(locked_appr.edited_disposition, dict)
                    else {}
                )
                next_ed["proposed_reply"] = cmd_result.rewritten_draft
                next_ed["rewritten_by_command"] = True
                locked_appr.edited_disposition = next_ed
                if cmd_result.pii_redacted:
                    reasons = list(locked_appr.guardrail_reasons or [])
                    if "outbound_pii_redacted" not in reasons:
                        reasons.append("outbound_pii_redacted")
                    locked_appr.guardrail_reasons = reasons
                locked_appr.updated_at = ai_created_at

            confirm_payload: dict[str, Any] | None = None
            if cmd_result.action_confirm is not None:
                confirm_payload = {
                    "id": cmd_result.action_confirm.id,
                    "kind": cmd_result.action_confirm.kind,
                    "title": cmd_result.action_confirm.title,
                    "description": cmd_result.action_confirm.description,
                    "confirm_label": cmd_result.action_confirm.confirm_label,
                    "resolved": False,
                    "_meta": dict(cmd_result.action_confirm.meta),
                }

            session.add(
                WorkThreadMessage(
                    id=f"WTM-{uuid.uuid4().hex[:12]}",
                    thread_id=wt.id,
                    sender_type="user",
                    sender_name=staff.display_name,
                    content=cmd_result.redacted_user_message,
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    created_at=now,
                )
            )
            session.add(
                WorkThreadMessage(
                    id=f"WTM-{uuid.uuid4().hex[:12]}",
                    thread_id=wt.id,
                    sender_type="ai",
                    sender_name="Wings 助手",
                    content=cmd_result.reply_text,
                    fact_card_json=(
                        cmd_result.fact_summary_card.model_dump(mode="json")
                        if cmd_result.fact_summary_card is not None
                        else None
                    ),
                    evidence_json=(
                        [ev.model_dump(mode="json") for ev in cmd_result.evidence_items]
                        if cmd_result.evidence_items
                        else None
                    ),
                    action_confirm_json=confirm_payload,
                    created_at=ai_created_at,
                )
            )

        refreshed = await workspace_service.get_thread_detail(
            staff=staff, thread_id=canonical_thread_id
        )
        return WorkspaceThreadMutationResponse(thread=refreshed)

    async def prepare_thread_message_stream(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
        payload: SendThreadMessageRequest,
    ) -> AsyncIterator[str]:
        """Validate thread command upfront and stream progress, delta, and done SSE frames."""
        cleaned_content = payload.content.strip()
        if not cleaned_content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="消息内容不能为空",
            )
        if self._get_workflow_deps is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workflow dependencies unavailable",
            )

        workspace_service = WorkspaceService(session_factory=self._session_factory)
        current_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        if (
            current_detail.category == "Copilot"
            or current_detail.entity_type not in ("Ticket", "ComplianceReview")
            or not current_detail.entity_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="仅服务工单或合规预审会话支持对话操作指令",
            )

        async def _event_stream() -> AsyncIterator[str]:
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

            async def _on_progress(text: str) -> None:
                await queue.put({"type": "progress", "text": text})

            async def _on_step(event: dict[str, Any]) -> None:
                await queue.put(event)

            async def _on_delta(text: str) -> None:
                await queue.put({"type": "delta", "text": text})

            async def _runner() -> None:
                try:
                    resp = await self.send_thread_message(
                        staff=staff,
                        thread_id=thread_id,
                        payload=payload,
                        on_progress=_on_progress,
                        on_delta=_on_delta,
                        on_step=_on_step,
                    )
                    await queue.put(
                        {
                            "type": "done",
                            "thread": resp.thread.model_dump(mode="json"),
                        }
                    )
                except HTTPException as exc:
                    await queue.put({"type": "error", "message": str(exc.detail)})
                except Exception:
                    await queue.put({"type": "error", "message": "处理指令中断，请稍后重试"})
                finally:
                    await queue.put(None)

            task = asyncio.create_task(_runner())
            try:
                async for chunk in stream_ag_ui_sse(
                    queue, keepalive_seconds=self._keepalive_seconds
                ):
                    yield chunk
            finally:
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

        return _event_stream()

    async def confirm_thread_action(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
        confirm_id: str,
    ) -> WorkspaceThreadMutationResponse:
        """Execute a pending escalate / takeover / amend confirmation card deterministically."""
        workspace_service = WorkspaceService(session_factory=self._session_factory)
        current_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        if (
            current_detail.category == "Copilot"
            or current_detail.entity_type not in ("Ticket", "ComplianceReview")
            or not current_detail.entity_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="自由对话不支持确认卡片操作",
            )
        if current_detail.read_only_reason:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=current_detail.read_only_reason,
            )

        entity_type: Literal["Ticket", "ComplianceReview"] = (
            "Ticket" if current_detail.entity_type == "Ticket" else "ComplianceReview"
        )
        entity_id = current_detail.entity_id
        canonical_thread_id = current_detail.id

        async with self._session_factory() as session:
            wt = (
                await session.execute(
                    select(WorkThread).where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                )
            ).scalar_one_or_none()
            if wt is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Confirmation action '{confirm_id}' not found",
                )
            wt_msgs = (
                (
                    await session.execute(
                        select(WorkThreadMessage).where(WorkThreadMessage.thread_id == wt.id)
                    )
                )
                .scalars()
                .all()
            )
            target_msg: WorkThreadMessage | None = None
            for msg in wt_msgs:
                if (
                    isinstance(msg.action_confirm_json, dict)
                    and msg.action_confirm_json.get("id") == confirm_id
                ):
                    target_msg = msg
                    break

            if target_msg is None or not isinstance(target_msg.action_confirm_json, dict):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Confirmation action '{confirm_id}' not found",
                )
            if bool(target_msg.action_confirm_json.get("resolved")):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="该操作已确认执行，请勿重复提交",
                )

            confirm_data = dict(target_msg.action_confirm_json)
            kind = str(confirm_data.get("kind") or "")
            meta = cast(
                dict[str, Any],
                confirm_data.get("_meta") if isinstance(confirm_data.get("_meta"), dict) else {},
            )

            latest_appr = (
                (
                    await session.execute(
                        select(ApprovalRequest)
                        .where(
                            ApprovalRequest.entity_type == entity_type,
                            ApprovalRequest.entity_id == entity_id,
                        )
                        .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )

        hitl_service = HitlApprovalService(session_factory=self._session_factory)
        now = datetime.now(tz=UTC)
        sys_msg_id: str
        sys_msg_text: str
        next_wt_status: str
        next_assigned_role: str | None = None
        next_risk_level: str | None = None

        if kind == "escalate":
            if latest_appr is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="当前事项没有待确认的人工审批单",
                )
            appr_resp = await hitl_service.execute_approval_action(
                approval_id=latest_appr.id,
                actor_role=staff.role,
                payload=ApprovalActionRequest(
                    action=ApprovalAction.ESCALATE,
                    risk_level=RiskLevel.HIGH,
                    decision_note=str(meta.get("decision_note") or "对话指令升级转交风控审核员"),
                ),
            )
            now = appr_resp.decided_at or now
            sys_msg_id = f"sys-{appr_resp.audit_event_id}"
            sys_msg_text = "已升级转交风控审核员处理，专员侧已切换为只读跟进"
            next_wt_status = "pending"
            next_assigned_role = appr_resp.assigned_role.value
            next_risk_level = appr_resp.risk_level.value
        elif kind == "takeover":
            if latest_appr is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="当前事项没有待确认的人工审批单",
                )
            appr_resp = await hitl_service.execute_approval_action(
                approval_id=latest_appr.id,
                actor_role=staff.role,
                payload=ApprovalActionRequest(
                    action=ApprovalAction.REJECT_AND_TAKEOVER,
                    decision_note=str(meta.get("decision_note") or "对话指令触发人工接管"),
                    finalize_takeover=False,
                ),
            )
            now = appr_resp.decided_at or now
            sys_msg_id = f"sys-{appr_resp.audit_event_id}"
            sys_msg_text = "已确认人工接管，AI 拟议草稿已终止，请由人工专员继续跟进"
            next_wt_status = "human_takeover"
            next_assigned_role = appr_resp.assigned_role.value
            next_risk_level = appr_resp.risk_level.value
        elif kind == "amend":
            amended_reply = str(meta.get("amended_reply") or "").strip()
            reason = str(meta.get("reason") or "对话指令追加更正说明").strip()
            if not amended_reply:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="追加更正内容不能为空",
                )
            amend_resp = await hitl_service.reopen_and_amend(
                raw_entity_type=entity_type,
                entity_id=entity_id,
                actor_role=staff.role,
                payload=ReopenAmendRequest(
                    reason=reason,
                    amended_reply=amended_reply,
                    finalize_after_amend=True,
                ),
            )
            sys_msg_id = (
                f"sys-{amend_resp.outbound_message_id}"
                if amend_resp.outbound_message_id
                else f"sys-{amend_resp.audit_event_id}"
            )
            sys_msg_text = "已追加发出更正说明并完成 Append-Only 存证留痕"
            next_wt_status = "resolved"
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"不支持的确认动作类型: '{kind}'",
            )

        async with self._session_factory() as session, session.begin():
            locked_wt = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == wt.id).with_for_update()
                )
            ).scalar_one()
            locked_msg = (
                await session.execute(
                    select(WorkThreadMessage)
                    .where(WorkThreadMessage.id == target_msg.id)
                    .with_for_update()
                )
            ).scalar_one()

            updated_confirm = dict(locked_msg.action_confirm_json or {})
            updated_confirm["resolved"] = True
            locked_msg.action_confirm_json = updated_confirm

            locked_wt.status = next_wt_status
            if next_assigned_role is not None:
                locked_wt.assigned_role = next_assigned_role
            if next_risk_level is not None:
                locked_wt.risk_level = next_risk_level
            locked_wt.updated_at = now

            existing_sys = (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.id == sys_msg_id)
                )
            ).scalar_one_or_none()
            if existing_sys is None:
                session.add(
                    WorkThreadMessage(
                        id=sys_msg_id,
                        thread_id=locked_wt.id,
                        sender_type="system",
                        sender_name="系统",
                        content=sys_msg_text,
                        created_at=now,
                    )
                )

        refreshed = await workspace_service.get_thread_detail(
            staff=staff, thread_id=canonical_thread_id
        )
        return WorkspaceThreadMutationResponse(thread=refreshed)

    async def prepare_stream(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
    ) -> AsyncIterator[str]:
        """Validate permissions and return an SSE stream yielding clean progress + final detail."""
        workspace_service = WorkspaceService(session_factory=self._session_factory)
        initial_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)

        entity_type = initial_detail.entity_type
        entity_id = initial_detail.entity_id
        if entity_type not in ("Ticket", "ComplianceReview") or not entity_id:
            return self._stream_completed(initial_detail)

        async with self._session_factory() as session, session.begin():
            if entity_type == "Ticket":
                ticket = (
                    await session.execute(select(Ticket).where(Ticket.id == entity_id))
                ).scalar_one_or_none()
                if ticket is None or ticket.status != TicketStatus.PROCESSING.value:
                    return self._stream_completed(initial_detail)
                turn_no = ticket.turn_no
                claimed = (
                    await session.execute(
                        update(Ticket)
                        .where(
                            Ticket.id == entity_id,
                            Ticket.turn_no == turn_no,
                            Ticket.run_claimed_turn_no < turn_no,
                        )
                        .values(run_claimed_turn_no=turn_no)
                        .returning(Ticket.id)
                    )
                ).scalar_one_or_none()
                should_drive = claimed is not None and self._get_workflow_deps is not None
            else:
                review = (
                    await session.execute(
                        select(ComplianceReview).where(ComplianceReview.id == entity_id)
                    )
                ).scalar_one_or_none()
                if review is None or str(review.status) != ComplianceReviewStatus.PROCESSING.value:
                    return self._stream_completed(initial_detail)
                turn_no = 1
                claimed = (
                    await session.execute(
                        update(ComplianceReview)
                        .where(
                            ComplianceReview.id == entity_id,
                            ComplianceReview.run_claimed_turn_no < turn_no,
                        )
                        .values(run_claimed_turn_no=turn_no)
                        .returning(ComplianceReview.id)
                    )
                ).scalar_one_or_none()
                should_drive = claimed is not None and self._get_workflow_deps is not None

        if should_drive:
            return self._stream_driven_run(
                staff=staff,
                thread_id=initial_detail.id,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=turn_no,
            )
        return self._stream_poll_until_settled(
            staff=staff,
            thread_id=initial_detail.id,
            entity_type=entity_type,
            entity_id=entity_id,
        )

    async def _stream_completed(self, detail: WorkThreadDetail) -> AsyncIterator[str]:
        yield format_sse_frame({"type": "done", "thread": detail.model_dump(mode="json")})

    async def _stream_driven_run(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
        entity_type: Literal["Ticket", "ComplianceReview"],
        entity_id: str,
        turn_no: int,
    ) -> AsyncIterator[str]:
        assert self._get_workflow_deps is not None
        deps = self._get_workflow_deps()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        last_line: str | None = None

        async def _on_ag_ui_event(raw_event: dict[str, Any]) -> None:
            nonlocal last_line
            line = translate_ag_ui_event_to_progress(raw_event, entity_type=entity_type)
            if line and line != last_line:
                last_line = line
                await queue.put({"type": "progress", "text": line})

        async def _drive() -> None:
            try:
                if entity_type == "Ticket":
                    await run_ticket_turn(
                        deps=deps,
                        turn_input=TicketTurnInput(ticket_id=entity_id, turn_no=turn_no),
                        on_ag_ui_event=_on_ag_ui_event,
                    )
                else:
                    await run_compliance_review_turn(
                        deps=deps,
                        run_input=ComplianceReviewRunInput(review_id=entity_id, turn_no=turn_no),
                        on_ag_ui_event=_on_ag_ui_event,
                    )
                refreshed = await WorkspaceService(
                    session_factory=self._session_factory
                ).get_thread_detail(staff=staff, thread_id=thread_id)
                await queue.put({"type": "done", "thread": refreshed.model_dump(mode="json")})
            except Exception:
                await queue.put({"type": "error", "message": "核查进度获取失败，请刷新重试。"})
            finally:
                await queue.put(None)

        task = asyncio.create_task(_drive())
        try:
            async for chunk in stream_ag_ui_sse(queue, keepalive_seconds=self._keepalive_seconds):
                yield chunk
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            elif not task.cancelled():
                task.exception()

    async def _stream_poll_until_settled(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
        entity_type: Literal["Ticket", "ComplianceReview"],
        entity_id: str,
    ) -> AsyncIterator[str]:
        yield format_sse_frame({"type": "progress", "text": "正在核查业务台账与合规规则…"})
        workspace_service = WorkspaceService(session_factory=self._session_factory)
        for _ in range(120):
            async with self._session_factory() as session:
                if entity_type == "Ticket":
                    row_status = (
                        await session.execute(select(Ticket.status).where(Ticket.id == entity_id))
                    ).scalar_one_or_none()
                    settled = row_status != TicketStatus.PROCESSING.value
                else:
                    row_status = (
                        await session.execute(
                            select(ComplianceReview.status).where(ComplianceReview.id == entity_id)
                        )
                    ).scalar_one_or_none()
                    settled = str(row_status) != ComplianceReviewStatus.PROCESSING.value
            if settled:
                break
            await asyncio.sleep(0.25)

        refreshed = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        yield format_sse_frame({"type": "done", "thread": refreshed.model_dump(mode="json")})

    async def _load_entity_summary_hints(
        self,
        session: AsyncSession,
        *,
        entity_type: Literal["Ticket", "ComplianceReview"],
        entity_id: str,
    ) -> tuple[str, str]:
        if entity_type == "Ticket":
            row = (
                await session.execute(
                    select(Ticket, Worker, Site)
                    .join(Worker, Ticket.worker_id == Worker.id)
                    .outerjoin(Site, Ticket.site_id == Site.id)
                    .where(Ticket.id == entity_id)
                )
            ).first()
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Ticket '{entity_id}' not found",
                )
            _, worker, site_raw = row
            site_opt = cast(Site | None, site_raw)
            site_label = site_opt.name if site_opt is not None else "服务工单"
            return f"{worker.masked_name} · {site_label}", "零工咨询"

        row = (
            await session.execute(
                select(ComplianceReview, Client, Site)
                .join(Client, ComplianceReview.client_id == Client.id)
                .outerjoin(Site, ComplianceReview.site_id == Site.id)
                .where(ComplianceReview.id == entity_id)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"ComplianceReview '{entity_id}' not found",
            )
        cr, client_obj, site_raw = row
        site_opt = cast(Site | None, site_raw)
        site_suffix = f" · {site_opt.name}" if site_opt is not None else ""
        return f"{client_obj.name}{site_suffix} · 合规预审", cr.target_text_redacted or "合规预审"
