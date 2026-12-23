"""进程内多会话后台运行管理器（兼容旧导出；规范切缝见 `ThreadRunRuntime`，ADR-0016）。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from wings.platform.workspace.schemas import TraceFinishReason
from wings.platform.workspace.trace_codec import (
    TraceStepCollector,
    sanitize_trace_for_persistence,
)
from wings.shared import (
    AuthorizationError,
    EntityNotFoundError,
    IdempotencyConflictError,
    PiiRedactor,
    TooManyRequestsError,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONCURRENT_RUNS_PER_STAFF = 3
_MAX_PLAIN_PROGRESS_EVENTS = 50


def _empty_progress_events() -> list[dict[str, Any]]:
    return []


def _empty_subscribers() -> set[asyncio.Queue[dict[str, Any] | None]]:
    return set()


@dataclass
class ActiveThreadRun:
    """单条工作会话（WorkThread）的活跃后台执行上下文与订阅缓冲状态。"""

    thread_id: str
    staff_id: str
    user_message_id: str
    started_at: datetime
    trace_collector: TraceStepCollector = field(default_factory=TraceStepCollector)
    redactor: PiiRedactor = field(default_factory=PiiRedactor)
    known_names: tuple[str, ...] = ()
    initial_event: dict[str, Any] | None = None
    partial_text: str = ""
    plain_progress_events: list[dict[str, Any]] = field(default_factory=_empty_progress_events)
    subscribers: set[asyncio.Queue[dict[str, Any] | None]] = field(
        default_factory=_empty_subscribers
    )
    task: asyncio.Task[None] | None = None
    finished: bool = False
    stop_requested: bool = False
    completed_event: asyncio.Event = field(default_factory=asyncio.Event)

    def broadcast(self, event: dict[str, Any] | None) -> None:
        """向当前所有活跃订阅队列无阻塞推送事件帧。"""
        for queue in list(self.subscribers):
            queue.put_nowait(event)

    def emit_progress(self, text: str) -> None:
        """记录纯文本进度帧并广播至全部订阅者。"""
        cleaned = text.strip()
        if not cleaned:
            return
        event: dict[str, Any] = {"type": "progress", "text": cleaned}
        if not self.plain_progress_events or self.plain_progress_events[-1].get("text") != cleaned:
            if len(self.plain_progress_events) >= _MAX_PLAIN_PROGRESS_EVENTS:
                self.plain_progress_events.pop(0)
            self.plain_progress_events.append(event)
        self.broadcast(event)

    def emit_step(self, event: dict[str, Any]) -> None:
        """聚合结构化执行步骤至 `TraceStepCollector` 并广播至全部订阅者。"""
        self.trace_collector.record(event)
        self.broadcast(event)

    def emit_delta(self, text: str) -> None:
        """累计增量回复文本并广播至全部订阅者。"""
        if not text:
            return
        self.partial_text += text
        self.broadcast({"type": "delta", "text": text})

    def set_known_names(self, known_names: tuple[str, ...] | list[str]) -> None:
        """更新脱敏时使用的已知人名列表。"""
        merged: list[str] = list(self.known_names)
        for name in known_names:
            cleaned = name.strip()
            if cleaned and cleaned not in merged:
                merged.append(cleaned)
        self.known_names = tuple(merged)

    def redacted_partial_text(self) -> str:
        """返回经 PII 脱敏的已累计部分回复文本。"""
        if not self.partial_text:
            return ""
        return self.redactor.redact_text(self.partial_text, known_names=self.known_names).strip()

    def build_replay_events(self) -> list[dict[str, Any]]:
        """构造新订阅者重连时需先回放的初始帧、步骤快照与已输出部分文本。"""
        replay: list[dict[str, Any]] = []
        if self.initial_event is not None:
            replay.append(dict(self.initial_event))

        steps = self.trace_collector.steps
        step_labels = {
            str(step.get("label") or "").strip() for step in steps if step.get("label")
        }
        for plain_evt in self.plain_progress_events:
            txt = str(plain_evt.get("text") or "").strip()
            if txt and txt not in step_labels:
                replay.append(dict(plain_evt))

        for step in steps:
            evt: dict[str, Any] = {
                "type": "progress",
                "text": step["label"],
                "step_id": step["id"],
                "status": step["status"],
                "kind": step["kind"],
            }
            if step.get("detail") is not None:
                evt["detail"] = step["detail"]
            replay.append(evt)

        if self.partial_text:
            replay.append({"type": "delta", "text": self.partial_text})
        return replay

    def build_trace_json(
        self,
        *,
        finish_reason: TraceFinishReason,
    ) -> dict[str, Any] | None:
        """将当前已采集步骤脱敏序列化为可落盘的 `trace_json`。"""
        steps = self.trace_collector.steps
        if finish_reason != "completed" and not steps:
            label_map: dict[str, str] = {
                "stopped": "已停止生成",
                "interrupted_by_restart": "服务更新重启，已暂停生成",
                "worker_crashed": "后台处理意外中断",
            }
            steps = [
                {
                    "id": finish_reason,
                    "label": label_map.get(finish_reason, "已停止生成"),
                    "status": "done",
                    "kind": "thinking",
                    "detail": None,
                }
            ]
        return sanitize_trace_for_persistence(
            steps,
            duration_seconds=self.trace_collector.elapsed_seconds(),
            finish_reason=finish_reason,
            redactor=self.redactor,
            known_names=self.known_names,
        )


class ActiveThreadRunManager:
    """管理进程内所有活跃工作会话（WorkThread）后台任务的生命周期、互斥与多订阅广播。"""

    def __init__(
        self,
        *,
        max_concurrent_per_staff: int = DEFAULT_MAX_CONCURRENT_RUNS_PER_STAFF,
    ) -> None:
        self._max_concurrent_per_staff = max(1, max_concurrent_per_staff)
        self._runs: dict[str, ActiveThreadRun] = {}
        self._reserved_slots: dict[str, str] = {}

    @property
    def max_concurrent_per_staff(self) -> int:
        """返回单员工账号允许的最大并行活跃运行数。"""
        return self._max_concurrent_per_staff

    def is_running(self, thread_id: str, staff_id: str | None = None) -> bool:
        """判断指定工作会话当前是否存在活跃后台任务（可按发起员工过滤）。"""
        run = self._runs.get(thread_id)
        return (
            run is not None
            and not run.finished
            and (staff_id is None or run.staff_id == staff_id)
        )

    def running_thread_ids(self, staff_id: str | None = None) -> set[str]:
        """返回当前所有活跃运行的工作会话 ID 集合（可按发起员工过滤）。"""
        return {
            thread_id
            for thread_id, run in self._runs.items()
            if not run.finished and (staff_id is None or run.staff_id == staff_id)
        }

    def active_count_for_staff(self, staff_id: str) -> int:
        """统计指定员工账号当前活跃并行运行数（含已预占未绑定任务的槽位）。"""
        active_ids = {
            thread_id
            for thread_id, run in self._runs.items()
            if not run.finished and run.staff_id == staff_id
        }
        reserved_ids = {
            thread_id
            for thread_id, owner_id in self._reserved_slots.items()
            if owner_id == staff_id
        }
        return len(active_ids | reserved_ids)

    def check_staff_capacity(self, *, staff_id: str) -> None:
        """校验指定员工账号尚未达到并行运行上限。"""
        if self.active_count_for_staff(staff_id) >= self._max_concurrent_per_staff:
            raise TooManyRequestsError(
                f"当前并行执行的会话数已达上限（最多 {self._max_concurrent_per_staff} 个），"
                "请等待已有任务完成或停止后再试"
            )

    def check_can_start(self, *, thread_id: str, staff_id: str) -> None:
        """校验单会话互斥与单账号并行上限；不满足时抛出清晰领域异常。"""
        if self.is_running(thread_id) or thread_id in self._reserved_slots:
            raise IdempotencyConflictError("该工作会话已有正在执行的任务，请稍候或先停止生成")
        self.check_staff_capacity(staff_id=staff_id)

    def reserve_slot(self, *, thread_id: str, staff_id: str) -> None:
        """在异步落盘前原子预占运行槽位，防止并发请求触发 TOCTOU 竞态超限。"""
        self.check_can_start(thread_id=thread_id, staff_id=staff_id)
        self._reserved_slots[thread_id] = staff_id

    def release_slot(self, *, thread_id: str, staff_id: str) -> None:
        """释放指定员工持有的预占槽位（幂等，不影响已启动任务或其他员工）。"""
        if self._reserved_slots.get(thread_id) == staff_id:
            self._reserved_slots.pop(thread_id, None)

    def start_run(
        self,
        *,
        thread_id: str,
        staff_id: str,
        user_message_id: str,
        coro_factory: Callable[[ActiveThreadRun], Coroutine[Any, Any, None]],
        known_names: tuple[str, ...] = (),
        initial_event: dict[str, Any] | None = None,
    ) -> tuple[ActiveThreadRun, asyncio.Queue[dict[str, Any] | None]]:
        """注册并启动解耦的后台运行任务，同时返回初始 SSE 订阅队列。"""
        if self.is_running(thread_id):
            raise IdempotencyConflictError("该工作会话已有正在执行的任务，请稍候或先停止生成")
        reserved_owner = self._reserved_slots.get(thread_id)
        if reserved_owner is not None:
            if reserved_owner != staff_id:
                raise IdempotencyConflictError("该工作会话已有正在执行的任务，请稍候或先停止生成")
        else:
            self.check_staff_capacity(staff_id=staff_id)

        run = ActiveThreadRun(
            thread_id=thread_id,
            staff_id=staff_id,
            user_message_id=user_message_id,
            started_at=datetime.now(tz=UTC),
            known_names=known_names,
            initial_event=dict(initial_event) if initial_event is not None else None,
        )
        initial_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        if run.initial_event is not None:
            initial_queue.put_nowait(dict(run.initial_event))
        run.subscribers.add(initial_queue)
        self._reserved_slots.pop(thread_id, None)
        self._runs[thread_id] = run

        async def _guarded_runner() -> None:
            try:
                await coro_factory(run)
            finally:
                self.finish_run(run)

        try:
            run.task = asyncio.create_task(_guarded_runner(), name=f"workspace-run-{thread_id}")
        except BaseException:
            self._runs.pop(thread_id, None)
            raise
        return run, initial_queue

    def subscribe(
        self,
        *,
        thread_id: str,
        staff_id: str,
    ) -> tuple[ActiveThreadRun, asyncio.Queue[dict[str, Any] | None]]:
        """订阅指定活跃运行：同步回放快照并无缝挂载后续实时帧队列。"""
        run = self._runs.get(thread_id)
        if run is None or run.finished:
            raise EntityNotFoundError("当前会话没有正在运行的后台任务")
        if run.staff_id != staff_id:
            raise AuthorizationError("无权订阅其他员工的后台运行任务")

        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        for evt in run.build_replay_events():
            queue.put_nowait(evt)
        run.subscribers.add(queue)
        return run, queue

    def unsubscribe(
        self,
        thread_id: str,
        queue: asyncio.Queue[dict[str, Any] | None],
    ) -> None:
        """解除单个 SSE 连接订阅，绝不取消对应的后台运行任务。"""
        run = self._runs.get(thread_id)
        if run is not None:
            run.subscribers.discard(queue)

    def finish_run(self, run: ActiveThreadRun) -> None:
        """标记运行结束、移除注册表项并通知全部订阅者优雅收流。"""
        if run.finished:
            return
        run.finished = True
        if self._runs.get(run.thread_id) is run:
            self._runs.pop(run.thread_id, None)
        run.broadcast(None)
        run.subscribers.clear()
        run.completed_event.set()

    async def request_stop(
        self,
        *,
        thread_id: str,
        staff_id: str,
        timeout_seconds: float = 10.0,
    ) -> bool:
        """显式中止指定会话的活跃后台任务，并等待停止收尾落盘完成。"""
        run = self._runs.get(thread_id)
        if run is None or run.finished:
            return False
        if run.staff_id != staff_id:
            raise AuthorizationError("无权停止其他员工的后台运行任务")

        run.stop_requested = True
        if run.task is not None and not run.task.done():
            run.task.cancel()
        try:
            await asyncio.wait_for(run.completed_event.wait(), timeout=timeout_seconds)
        except TimeoutError:
            logger.warning(
                "Timed out waiting %.1fs for stopped run %s to finish persisting",
                timeout_seconds,
                thread_id,
            )
            self.finish_run(run)
        return True

    async def drain_or_cancel(self, *, timeout_seconds: float = 5.0) -> None:
        """在应用关闭阶段优雅取消并回收全部未完成的后台运行任务。"""
        active_runs = list(self._runs.values())
        if not active_runs:
            return
        pending_tasks: list[asyncio.Task[None]] = []
        for run in active_runs:
            run.stop_requested = False
            if run.task is not None and not run.task.done():
                run.task.cancel()
                pending_tasks.append(run.task)
        if pending_tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending_tasks, return_exceptions=True),
                    timeout=timeout_seconds,
                )
            except TimeoutError:
                logger.warning(
                    "Timed out draining %d workspace background runs",
                    len(pending_tasks),
                )
        for run in active_runs:
            self.finish_run(run)
