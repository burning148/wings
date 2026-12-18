"""Platform Copilot WorkThread session management & SSE streaming service (ADR-0008)."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.agent_runtime.ag_ui import (
    DEFAULT_KEEPALIVE_SECONDS,
    stream_ag_ui_sse,
)
from wings.platform.agent_runtime.deps import WorkflowDependencies
from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.models import WorkThread, WorkThreadMessage
from wings.platform.workspace.plugin import CopilotTurnRunner
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.schemas import (
    CopilotMessageRequest,
    CopilotMessageResponse,
    CopilotTurnResult,
)
from wings.platform.workspace.service import WorkspaceService
from wings.shared import (
    AuthorizationError,
    DomainValidationError,
    EntityNotFoundError,
    InvalidOperationError,
    WingsError,
)


class CopilotSessionService:
    """Platform orchestration for free internal Copilot WorkThreads."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
        get_workflow_deps: Callable[[], WorkflowDependencies],
        copilot_runner: CopilotTurnRunner,
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry
        self._get_workflow_deps = get_workflow_deps
        self._copilot_runner = copilot_runner
        self._keepalive_seconds = keepalive_seconds

    async def _load_validated_copilot_history(
        self,
        *,
        thread_id: str,
        raw_content: str,
        staff: StaffPrincipal,
    ) -> tuple[str, list[dict[str, str]]]:
        cleaned_content = raw_content.strip()
        if not cleaned_content:
            raise DomainValidationError("消息内容不能为空")

        async with self._session_factory() as session:
            thread = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()
            if thread is None:
                raise EntityNotFoundError(f"WorkThread '{thread_id}' not found")
            if thread.category != "Copilot":
                raise InvalidOperationError("仅自由 Copilot 工作会话支持此对话接口")
            if thread.owner_staff_id != staff.id:
                raise AuthorizationError("无权访问其他员工的工作会话")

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
        self,
        *,
        thread_id: str,
        staff: StaffPrincipal,
        turn_result: CopilotTurnResult,
    ) -> CopilotMessageResponse:
        now = datetime.now(tz=UTC)
        ai_created_at = now + timedelta(milliseconds=1)

        async with self._session_factory() as session, session.begin():
            locked_thread = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == thread_id).with_for_update()
                )
            ).scalar_one_or_none()
            if locked_thread is None or locked_thread.owner_staff_id != staff.id:
                raise AuthorizationError("无权更新此工作会话")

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

        detail = await WorkspaceService(
            session_factory=self._session_factory,
            work_item_registry=self._work_item_registry,
        ).get_thread_detail(
            staff=staff,
            thread_id=thread_id,
        )
        return CopilotMessageResponse(
            thread=detail,
            copilot_draft=turn_result.copilot_draft,
        )

    async def send_message(
        self,
        *,
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: StaffPrincipal,
    ) -> CopilotMessageResponse:
        """Execute a synchronous read-only Copilot turn and persist user/AI messages."""
        cleaned_content, history = await self._load_validated_copilot_history(
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        deps = self._get_workflow_deps()
        turn_result = await self._copilot_runner(
            deps=deps,
            staff_role=staff.role,
            user_message=cleaned_content,
            history=history,
            thread_id=thread_id,
        )
        return await self._persist_copilot_turn(
            thread_id=thread_id,
            staff=staff,
            turn_result=turn_result,
        )

    async def prepare_message_stream(
        self,
        *,
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: StaffPrincipal,
    ) -> AsyncIterator[str]:
        """Validate history and return an SSE stream yielding progress, delta, and done frames."""
        cleaned_content, history = await self._load_validated_copilot_history(
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        deps = self._get_workflow_deps()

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
                    turn_result = await self._copilot_runner(
                        deps=deps,
                        staff_role=staff.role,
                        user_message=cleaned_content,
                        history=history,
                        thread_id=thread_id,
                        on_progress=_on_progress,
                        on_delta=_on_delta,
                        on_step=_on_step,
                    )
                    response_obj = await self._persist_copilot_turn(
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
                except WingsError as exc:
                    await queue.put({"type": "error", "message": exc.message})
                except Exception:
                    await queue.put({"type": "error", "message": "对话处理中断，请稍后重试"})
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
