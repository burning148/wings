"""Workspace WorkThread human-readable SSE progress translator & single-CTA confirmation."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import (
    DEFAULT_KEEPALIVE_SECONDS,
    ComplianceReviewRunInput,
    TicketTurnInput,
    TicketWorkflowDependencies,
    format_sse_frame,
    run_compliance_review_turn,
    run_ticket_turn,
    stream_ag_ui_sse,
)
from wings.api.auth import AuthenticatedStaff
from wings.api.services.hitl import ApprovalActionRequest, HitlApprovalService
from wings.api.services.workspace import (
    WorkspaceService,
    WorkThreadDetail,
    _make_entity_thread_id,
    _parse_entity_thread_id,
    _truncate,
)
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
                parsed = _parse_entity_thread_id(thread_id)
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
            explicit.id if explicit is not None else _make_entity_thread_id(entity_type, entity_id)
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
                    subtitle=_truncate(plan.summary or subtitle_hint),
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
            site_label = site_raw.name if isinstance(site_raw, Site) else "服务工单"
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
        site_suffix = f" · {site_raw.name}" if isinstance(site_raw, Site) else ""
        return f"{client_obj.name}{site_suffix} · 合规预审", cr.target_text_redacted or "合规预审"
