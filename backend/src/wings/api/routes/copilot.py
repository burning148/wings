"""Internal free Copilot HTTP route protected strictly by StaffAccount session."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import (
    DEFAULT_KEEPALIVE_SECONDS,
    CopilotDraftPayload,
    CopilotTurnResult,
    TicketWorkflowDependencies,
    run_internal_copilot_turn,
    stream_ag_ui_sse,
)
from wings.api.auth import AuthenticatedStaff
from wings.api.services.workspace import WorkspaceService, WorkThreadDetail
from wings.domain_ledger import WorkThread, WorkThreadMessage


class CopilotMessageRequest(BaseModel):
    """User message submitted inside a Copilot WorkThread."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=6000)


class CopilotMessageResponse(BaseModel):
    """Updated WorkThreadDetail plus optional copyable ad-hoc compliance draft."""

    model_config = ConfigDict(extra="forbid")

    thread: WorkThreadDetail
    copilot_draft: CopilotDraftPayload | None = None


def build_copilot_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    get_workflow_deps: Callable[[], TicketWorkflowDependencies],
    require_staff: Callable[[Request], Awaitable[AuthenticatedStaff]],
) -> APIRouter:
    """Create StaffAccount-authenticated internal Copilot conversation endpoints."""
    router = APIRouter(prefix="/api/v1/workspace/copilot", tags=["workspace"])

    async def _load_validated_copilot_history(
        session_factory: async_sessionmaker[AsyncSession],
        *,
        thread_id: str,
        raw_content: str,
        staff: AuthenticatedStaff,
    ) -> tuple[str, list[dict[str, str]]]:
        cleaned_content = raw_content.strip()
        if not cleaned_content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="消息内容不能为空",
            )

        async with session_factory() as session:
            thread = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()
            if thread is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"WorkThread '{thread_id}' not found",
                )
            if thread.category != "Copilot":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="仅自由 Copilot 工作会话支持此对话接口",
                )
            if thread.owner_staff_id != staff.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="无权访问其他员工的工作会话",
                )

            history_rows = (
                (
                    await session.execute(
                        select(WorkThreadMessage)
                        .where(WorkThreadMessage.thread_id == thread.id)
                        .order_by(
                            WorkThreadMessage.created_at.asc(),
                            WorkThreadMessage.id.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            history = [
                {"sender_type": row.sender_type, "content": row.content} for row in history_rows
            ]
        return cleaned_content, history

    async def _persist_copilot_turn(
        session_factory: async_sessionmaker[AsyncSession],
        *,
        thread_id: str,
        staff: AuthenticatedStaff,
        turn_result: CopilotTurnResult,
    ) -> CopilotMessageResponse:
        now = datetime.now(tz=UTC)
        ai_created_at = now + timedelta(milliseconds=1)

        async with session_factory() as session, session.begin():
            locked_thread = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == thread_id).with_for_update()
                )
            ).scalar_one_or_none()
            if locked_thread is None or locked_thread.owner_staff_id != staff.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="无权更新此工作会话",
                )

            if not locked_thread.title.strip() or locked_thread.title == "新对话":
                locked_thread.title = turn_result.suggested_title
            locked_thread.subtitle = turn_result.subtitle[:240]
            locked_thread.updated_at = ai_created_at

            session.add(
                WorkThreadMessage(
                    id=f"WTM-{uuid.uuid4().hex[:12]}",
                    thread_id=thread_id,
                    sender_type="user",
                    sender_name=staff.display_name,
                    content=turn_result.redacted_user_message,
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    created_at=now,
                )
            )
            fact_card_payload: dict[str, Any] | None = (
                turn_result.fact_summary_card.model_dump(mode="json")
                if turn_result.fact_summary_card is not None
                else None
            )
            if turn_result.copilot_draft is not None:
                fact_card_payload = dict(fact_card_payload or {})
                fact_card_payload["_copilot_draft"] = turn_result.copilot_draft.model_dump(
                    mode="json"
                )

            session.add(
                WorkThreadMessage(
                    id=f"WTM-{uuid.uuid4().hex[:12]}",
                    thread_id=thread_id,
                    sender_type="ai",
                    sender_name="Wings 助手",
                    content=turn_result.reply_text,
                    fact_card_json=fact_card_payload,
                    evidence_json=(
                        [ev.model_dump(mode="json") for ev in turn_result.evidence_items]
                        if turn_result.evidence_items
                        else None
                    ),
                    action_confirm_json=None,
                    created_at=ai_created_at,
                )
            )

        detail = await WorkspaceService(session_factory=session_factory).get_thread_detail(
            staff=staff,
            thread_id=thread_id,
        )
        return CopilotMessageResponse(
            thread=detail,
            copilot_draft=turn_result.copilot_draft,
        )

    @router.post(
        "/{thread_id}/messages",
        response_model=CopilotMessageResponse,
        operation_id="sendCopilotMessage",
        summary="Send a read-only lookup or ad-hoc compliance check message in Copilot",
    )
    async def send_copilot_message(
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> CopilotMessageResponse:
        session_factory = get_session_factory()
        cleaned_content, history = await _load_validated_copilot_history(
            session_factory,
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        deps = get_workflow_deps()
        turn_result = await run_internal_copilot_turn(
            session_factory=session_factory,
            model_gateway=deps.model_gateway,
            prompt_registry=deps.prompt_registry,
            staff_role=staff.role,
            user_message=cleaned_content,
            history=history,
            thread_id=thread_id,
            telemetry_exporter=deps.telemetry_exporter,
            git_sha=deps.git_sha,
            audit_repo=deps.audit_repo,
        )
        return await _persist_copilot_turn(
            session_factory,
            thread_id=thread_id,
            staff=staff,
            turn_result=turn_result,
        )

    @router.post(
        "/{thread_id}/messages/stream",
        operation_id="streamCopilotMessage",
        summary="Stream real-time progress, reply deltas, and final WorkThreadDetail via SSE",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "SSE stream of progress, delta, and done frames.",
            },
        },
    )
    async def stream_copilot_message(
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> StreamingResponse:
        session_factory = get_session_factory()
        cleaned_content, history = await _load_validated_copilot_history(
            session_factory,
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        deps = get_workflow_deps()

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
                    turn_result = await run_internal_copilot_turn(
                        session_factory=session_factory,
                        model_gateway=deps.model_gateway,
                        prompt_registry=deps.prompt_registry,
                        staff_role=staff.role,
                        user_message=cleaned_content,
                        history=history,
                        thread_id=thread_id,
                        telemetry_exporter=deps.telemetry_exporter,
                        git_sha=deps.git_sha,
                        audit_repo=deps.audit_repo,
                        on_progress=_on_progress,
                        on_delta=_on_delta,
                        on_step=_on_step,
                    )
                    response_obj = await _persist_copilot_turn(
                        session_factory,
                        thread_id=thread_id,
                        staff=staff,
                        turn_result=turn_result,
                    )
                    await queue.put(
                        {
                            "type": "done",
                            "thread": response_obj.thread.model_dump(mode="json"),
                            "copilot_draft": (
                                response_obj.copilot_draft.model_dump(mode="json")
                                if response_obj.copilot_draft is not None
                                else None
                            ),
                        }
                    )
                except HTTPException as exc:
                    await queue.put({"type": "error", "message": str(exc.detail)})
                except Exception:
                    await queue.put({"type": "error", "message": "对话处理中断，请稍后重试"})
                finally:
                    await queue.put(None)

            task = asyncio.create_task(_runner())
            try:
                async for chunk in stream_ag_ui_sse(
                    queue, keepalive_seconds=DEFAULT_KEEPALIVE_SECONDS
                ):
                    yield chunk
            finally:
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "Content-Encoding": "identity",
                "X-Accel-Buffering": "no",
            },
        )

    return router
