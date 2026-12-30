"""平台 Copilot 工作会话（WorkThread）管理与 SSE 流式服务（ADR-0008）。"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.agent_runtime.ag_ui import DEFAULT_KEEPALIVE_SECONDS
from wings.platform.agent_runtime.deps import WorkflowDependencies
from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.models import WorkThread, WorkThreadMessage
from wings.platform.workspace.plugin import CopilotTurnRunner
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.projection import truncate_text
from wings.platform.workspace.run_runtime import (
    InMemoryThreadRunRuntime,
    ThreadRunHandle,
    ThreadRunRuntime,
    placeholder_for_finish_reason,
    stream_run_envelopes_sse,
)
from wings.platform.workspace.schemas import (
    CopilotMessageRequest,
    CopilotMessageResponse,
    CopilotTurnResult,
    SendThreadMessageRequest,
    TraceFinishReason,
    build_ledger_action_card,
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
    PermissionCode,
    PiiRedactor,
    WingsError,
)

_PLACEHOLDER_TITLE_LIMIT = 24
_STOPPED_EMPTY_PLACEHOLDER = "（已停止生成）"
logger = logging.getLogger(__name__)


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
        run_runtime: ThreadRunRuntime | None = None,
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry
        self._get_workflow_deps = get_workflow_deps
        self._copilot_runner = copilot_runner
        self._title_service = title_service
        self._run_runtime = run_runtime or InMemoryThreadRunRuntime()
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
        if not staff.has_permission(PermissionCode.WORKSPACE_USE):
            raise AuthorizationError(
                "当前账号缺少 workspace:use 权限，无法访问工作空间",
                code="workspace_role_required",
            )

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

    async def _persist_user_message_for_run(
        self,
        *,
        thread_id: str,
        staff: StaffPrincipal,
        raw_content: str,
    ) -> str:
        """在启动后台执行任务前，以独立短事务先行持久化脱敏用户提问。"""
        now = datetime.now(tz=UTC)
        user_msg_id = f"WTM-{uuid.uuid4().hex[:12]}"
        redacted_content = PiiRedactor().redact_text(raw_content)

        async with self._session_factory() as session, session.begin():
            locked_thread = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == thread_id).with_for_update()
                )
            ).scalar_one_or_none()
            if locked_thread is None or locked_thread.owner_staff_id != staff.id:
                raise AuthorizationError("无权更新此工作会话")
            locked_thread.updated_at = now
            session.add(
                WorkThreadMessage(
                    id=user_msg_id,
                    thread_id=thread_id,
                    sender_type="user",
                    sender_name=staff.display_name,
                    content=redacted_content,
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    created_at=now,
                )
            )
        return user_msg_id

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
        existing_user_message_id: str | None = None,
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

            if existing_user_message_id is not None:
                # 同步回写最终含 known_names 脱敏的用户消息内容，避免重复落盘
                locked_user_msg = (
                    await session.execute(
                        select(WorkThreadMessage).where(
                            WorkThreadMessage.id == existing_user_message_id
                        )
                    )
                ).scalar_one_or_none()
                if locked_user_msg is not None:
                    locked_user_msg.content = turn_result.redacted_user_message
            else:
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
                    action_confirm_json=(
                        build_ledger_action_card(turn_result.pending_proposal, staff.id)
                        if turn_result.pending_proposal is not None
                        else None
                    ),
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

    async def _persist_copilot_interrupted_turn(
        self,
        *,
        thread_id: str,
        staff: StaffPrincipal,
        run: ThreadRunHandle,
        finish_reason: TraceFinishReason = "stopped",
    ) -> dict[str, Any]:
        """停止或重启排水中断时以独立短事务持久化脱敏半截回复与终态执行轨迹。"""
        now = datetime.now(tz=UTC)
        placeholder = placeholder_for_finish_reason(finish_reason)
        partial_text = run.redacted_partial_text() or placeholder
        trace_json = run.build_trace_json(finish_reason=finish_reason)

        async with self._session_factory() as session, session.begin():
            locked_thread = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == thread_id).with_for_update()
                )
            ).scalar_one_or_none()
            if locked_thread is not None and locked_thread.owner_staff_id == staff.id:
                locked_thread.updated_at = now
                session.add(
                    WorkThreadMessage(
                        id=f"WTM-{uuid.uuid4().hex[:12]}",
                        thread_id=thread_id,
                        sender_type="ai",
                        sender_name="Wings 助手",
                        content=partial_text,
                        fact_card_json=None,
                        evidence_json=None,
                        action_confirm_json=None,
                        trace_json=trace_json,
                        created_at=now,
                    )
                )

        detail = await WorkspaceService(
            session_factory=self._session_factory,
            work_item_registry=self._work_item_registry,
        ).get_thread_detail(staff=staff, thread_id=thread_id)
        is_stopped = finish_reason == "stopped"
        event: dict[str, Any] = {
            "type": "done",
            "stopped": is_stopped,
            "finish_reason": finish_reason,
            "thread": detail.model_dump(mode="json"),
        }
        if not is_stopped:
            event["interrupted"] = True
        return event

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
            staff_account_id=staff.id,
            staff_permissions=staff.permissions,
            data_scope=staff.data_scope,
            actor_role_label=staff.display_role_code,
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

    async def _build_copilot_stream_iterator(
        self,
        *,
        thread_id: str,
        cleaned_content: str,
        history: list[dict[str, str]],
        staff: StaffPrincipal,
        deps: WorkflowDependencies,
        user_message_id: str,
        initial_event: dict[str, Any] | None = None,
        skip_auto_title: bool = False,
        sse_slot_held: bool = False,
    ) -> AsyncIterator[str]:
        async def _runner(run: ThreadRunHandle) -> None:
            async def _on_progress(text: str) -> None:
                await run.emit_progress(text)

            async def _on_step(event: dict[str, Any]) -> None:
                await run.emit_step(event)

            async def _on_delta(text: str) -> None:
                await run.emit_delta(text)

            try:
                turn_result = await self._copilot_runner(
                    deps=deps,
                    staff_role=staff.role,
                    user_message=cleaned_content,
                    history=history,
                    thread_id=thread_id,
                    staff_account_id=staff.id,
                    staff_permissions=staff.permissions,
                    data_scope=staff.data_scope,
                    actor_role_label=staff.display_role_code,
                    on_progress=_on_progress,
                    on_delta=_on_delta,
                    on_step=_on_step,
                )
                trace_json = run.build_trace_json(finish_reason="completed")
                response_obj = await self._persist_copilot_turn(
                    thread_id=thread_id,
                    staff=staff,
                    turn_result=turn_result,
                    is_first_turn=len(history) == 0,
                    raw_user_message=cleaned_content,
                    skip_auto_title=skip_auto_title,
                    trace_json=trace_json,
                    existing_user_message_id=user_message_id,
                )
                run.terminal_status = "completed"
                await run.emit_event(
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
            except asyncio.CancelledError:
                if run.stop_requested or run.draining_cancelled:
                    interrupt_reason: TraceFinishReason = (
                        "stopped" if run.stop_requested else "interrupted_by_restart"
                    )
                    run.terminal_status = interrupt_reason
                    try:
                        await asyncio.shield(run.flush_deltas())
                        interrupted_evt = await asyncio.shield(
                            self._persist_copilot_interrupted_turn(
                                thread_id=thread_id,
                                staff=staff,
                                run=run,
                                finish_reason=interrupt_reason,
                            )
                        )
                        await asyncio.shield(run.emit_event(interrupted_evt))
                    except Exception:
                        logger.exception(
                            "Failed to persist %s Copilot turn for thread %s",
                            interrupt_reason,
                            thread_id,
                        )
                        err_msg = (
                            "停止生成后保存进度失败，请刷新确认"
                            if interrupt_reason == "stopped"
                            else "服务更新重启时保存进度失败，请刷新确认"
                        )
                        await asyncio.shield(run.emit_event({"type": "error", "message": err_msg}))
                raise
            except WingsError as exc:
                run.terminal_status = "failed"
                await run.emit_event({"type": "error", "message": exc.message})
            except Exception:
                run.terminal_status = "failed"
                logger.exception("Copilot background run failed for thread %s", thread_id)
                await run.emit_event({"type": "error", "message": "对话处理中断，请稍后重试"})

        _run, subscription = await self._run_runtime.start_run(
            thread_id=thread_id,
            staff_id=staff.id,
            user_message_id=user_message_id,
            coro_factory=_runner,
            initial_event=initial_event,
        )

        return stream_run_envelopes_sse(
            subscription,
            keepalive_seconds=self._keepalive_seconds,
            on_close=self._run_runtime.release_sse_slot if sse_slot_held else None,
        )

    async def prepare_message_stream(
        self,
        *,
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: StaffPrincipal,
    ) -> AsyncIterator[str]:
        """校验历史与并发上限、先行落盘提问，并返回解耦的 SSE 订阅流。"""
        cleaned_content, history = await self._load_validated_copilot_history(
            thread_id=thread_id,
            raw_content=payload.content,
            staff=staff,
        )
        self._run_runtime.acquire_sse_slot()
        slot_reserved = False
        try:
            await self._run_runtime.reserve_slot(thread_id=thread_id, staff_id=staff.id)
            slot_reserved = True
            user_message_id = await self._persist_user_message_for_run(
                thread_id=thread_id,
                staff=staff,
                raw_content=cleaned_content,
            )
            deps = self._get_workflow_deps()
            return await self._build_copilot_stream_iterator(
                thread_id=thread_id,
                cleaned_content=cleaned_content,
                history=history,
                staff=staff,
                deps=deps,
                user_message_id=user_message_id,
                sse_slot_held=True,
            )
        except BaseException:
            if slot_reserved:
                await self._run_runtime.release_slot(thread_id=thread_id, staff_id=staff.id)
            self._run_runtime.release_sse_slot()
            raise

    async def prepare_lazy_message_stream(
        self,
        *,
        payload: SendThreadMessageRequest | CopilotMessageRequest,
        staff: StaffPrincipal,
    ) -> AsyncIterator[str]:
        """基于首条消息原子创建 Copilot 会话与提问，首帧发出 thread_created 后进入后台流式生成。"""
        cleaned_content = payload.content.strip()
        if not cleaned_content:
            raise DomainValidationError("消息内容不能为空")
        if not staff.has_permission(PermissionCode.WORKSPACE_USE):
            raise AuthorizationError(
                "当前账号缺少 workspace:use 权限，无法访问工作空间",
                code="workspace_role_required",
            )
        new_thread_id = f"WT-{uuid.uuid4().hex[:12]}"
        self._run_runtime.acquire_sse_slot()
        slot_reserved = False
        try:
            await self._run_runtime.reserve_slot(thread_id=new_thread_id, staff_id=staff.id)
            slot_reserved = True
            placeholder_title = _build_placeholder_title(cleaned_content)
            now = datetime.now(tz=UTC)
            user_message_id = f"WTM-{uuid.uuid4().hex[:12]}"
            redacted_content = PiiRedactor().redact_text(cleaned_content)

            async with self._session_factory() as session, session.begin():
                session.add(
                    WorkThread(
                        id=new_thread_id,
                        category="Copilot",
                        entity_type=None,
                        entity_id=None,
                        owner_staff_id=staff.id,
                        assigned_role=staff.role.value if staff.role is not None else None,
                        title=placeholder_title,
                        subtitle="随时查证班次结算或检查文案合规",
                        status="chatting",
                        risk_level="neutral",
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()
                session.add(
                    WorkThreadMessage(
                        id=user_message_id,
                        thread_id=new_thread_id,
                        sender_type="user",
                        sender_name=staff.display_name,
                        content=redacted_content,
                        fact_card_json=None,
                        evidence_json=None,
                        action_confirm_json=None,
                        created_at=now,
                    )
                )

            deps = self._get_workflow_deps()
            event_stream = await self._build_copilot_stream_iterator(
                thread_id=new_thread_id,
                cleaned_content=cleaned_content,
                history=[],
                staff=staff,
                deps=deps,
                user_message_id=user_message_id,
                initial_event={
                    "type": "thread_created",
                    "thread_id": new_thread_id,
                    "title": placeholder_title,
                },
                skip_auto_title=True,
                sse_slot_held=True,
            )
        except BaseException:
            if slot_reserved:
                await self._run_runtime.release_slot(thread_id=new_thread_id, staff_id=staff.id)
            self._run_runtime.release_sse_slot()
            raise

        if self._title_service is not None:
            # 与主对话流并行调度 FAST 档后台标题提炼，不阻塞首帧 thread_created 与首字输出
            self._title_service.schedule_auto_title(
                thread_id=new_thread_id,
                owner_staff_id=staff.id,
                first_user_message=cleaned_content,
            )
        return event_stream
