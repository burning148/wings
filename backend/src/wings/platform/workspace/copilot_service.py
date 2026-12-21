"""平台 Copilot 工作会话（WorkThread）管理与 SSE 流式服务（ADR-0008）。"""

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
from wings.platform.workspace.projection import truncate_text
from wings.platform.workspace.schemas import (
    CopilotMessageRequest,
    CopilotMessageResponse,
    CopilotTurnResult,
    SendThreadMessageRequest,
)
from wings.platform.workspace.service import WorkspaceService
from wings.platform.workspace.title_service import ThreadTitleService
from wings.platform.workspace.trace_codec import (
    TraceStepCollector,
    sanitize_trace_for_persistence,
)
from wings.shared import (
    AuthorizationError,
    DomainValidationError,
    EntityNotFoundError,
    InvalidOperationError,
    PiiRedactor,
    WingsError,
)

_PLACEHOLDER_TITLE_LIMIT = 24


def _build_placeholder_title(raw_content: str) -> str:
    """生成首帧即返回的脱敏精简占位标题。"""
    redacted = PiiRedactor().redact_text(raw_content)
    return truncate_text(redacted, limit=_PLACEHOLDER_TITLE_LIMIT) or "新对话"


class CopilotSessionService:
    """面向内部自由 Copilot 工作会话的平台编排服务。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
        get_workflow_deps: Callable[[], WorkflowDependencies],
        copilot_runner: CopilotTurnRunner,
        title_service: ThreadTitleService | None = None,
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry
        self._get_workflow_deps = get_workflow_deps
        self._copilot_runner = copilot_runner
        self._title_service = title_service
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
        is_first_turn: bool = False,
        raw_user_message: str = "",
        skip_auto_title: bool = False,
        trace_json: dict[str, Any] | None = None,
    ) -> CopilotMessageResponse:
        now = datetime.now(tz=UTC)
        ai_created_at = now + timedelta(milliseconds=1)
        should_auto_title = False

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
                should_auto_title = is_first_turn and not skip_auto_title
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
                    trace_json=trace_json,
                    created_at=ai_created_at,
                )
            )

        if should_auto_title and self._title_service is not None and raw_user_message.strip():
            self._title_service.schedule_auto_title(
                thread_id=thread_id,
                owner_staff_id=staff.id,
                first_user_message=raw_user_message,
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
        """执行同步只读 Copilot 轮次并持久化用户与 AI 消息。"""
        cleaned_content, history = await self._load_validated_copilot_history(
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        deps = self._get_workflow_deps()
        trace_collector = TraceStepCollector()
        turn_result = await self._copilot_runner(
            deps=deps,
            staff_role=staff.role,
            user_message=cleaned_content,
            history=history,
            thread_id=thread_id,
            on_step=trace_collector.record_async,
        )
        trace_json = sanitize_trace_for_persistence(
            trace_collector.steps,
            duration_seconds=trace_collector.elapsed_seconds(),
            finish_reason="completed",
            redactor=PiiRedactor(),
        )
        return await self._persist_copilot_turn(
            thread_id=thread_id,
            staff=staff,
            turn_result=turn_result,
            is_first_turn=len(history) == 0,
            raw_user_message=cleaned_content,
            trace_json=trace_json,
        )

    def _build_copilot_stream_iterator(
        self,
        *,
        thread_id: str,
        cleaned_content: str,
        history: list[dict[str, str]],
        staff: StaffPrincipal,
        deps: WorkflowDependencies,
        initial_event: dict[str, Any] | None = None,
        skip_auto_title: bool = False,
    ) -> AsyncIterator[str]:
        async def _event_stream() -> AsyncIterator[str]:
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            if initial_event is not None:
                await queue.put(initial_event)

            trace_collector = TraceStepCollector()

            async def _on_progress(text: str) -> None:
                await queue.put({"type": "progress", "text": text})

            async def _on_step(event: dict[str, Any]) -> None:
                trace_collector.record(event)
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
                    trace_json = sanitize_trace_for_persistence(
                        trace_collector.steps,
                        duration_seconds=trace_collector.elapsed_seconds(),
                        finish_reason="completed",
                        redactor=PiiRedactor(),
                    )
                    response_obj = await self._persist_copilot_turn(
                        thread_id=thread_id,
                        staff=staff,
                        turn_result=turn_result,
                        is_first_turn=len(history) == 0,
                        raw_user_message=cleaned_content,
                        skip_auto_title=skip_auto_title,
                        trace_json=trace_json,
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

    async def prepare_message_stream(
        self,
        *,
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: StaffPrincipal,
    ) -> AsyncIterator[str]:
        """校验历史记录并返回产出 progress、delta 与 done 帧的 SSE 流。"""
        cleaned_content, history = await self._load_validated_copilot_history(
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        deps = self._get_workflow_deps()
        return self._build_copilot_stream_iterator(
            thread_id=thread_id,
            cleaned_content=cleaned_content,
            history=history,
            staff=staff,
            deps=deps,
        )

    async def prepare_lazy_message_stream(
        self,
        *,
        payload: SendThreadMessageRequest | CopilotMessageRequest,
        staff: StaffPrincipal,
    ) -> AsyncIterator[str]:
        """基于首条消息原子创建 Copilot 工作会话，首帧发出 thread_created 后进入流式生成。"""
        cleaned_content = payload.content.strip()
        if not cleaned_content:
            raise DomainValidationError("消息内容不能为空")

        placeholder_title = _build_placeholder_title(cleaned_content)
        created = await WorkspaceService(
            session_factory=self._session_factory,
            work_item_registry=self._work_item_registry,
        ).create_copilot_thread(staff=staff, title=placeholder_title)
        if self._title_service is not None:
            # 与主对话流并行调度 FAST 档后台标题提炼，不阻塞首帧 thread_created 与首字输出
            self._title_service.schedule_auto_title(
                thread_id=created.id,
                owner_staff_id=staff.id,
                first_user_message=cleaned_content,
            )
        deps = self._get_workflow_deps()
        return self._build_copilot_stream_iterator(
            thread_id=created.id,
            cleaned_content=cleaned_content,
            history=[],
            staff=staff,
            deps=deps,
            initial_event={
                "type": "thread_created",
                "thread_id": created.id,
                "title": created.title,
            },
            skip_auto_title=True,
        )
