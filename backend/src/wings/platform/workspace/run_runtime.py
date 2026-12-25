"""跨 Worker 运行态协调与持久化事件总线深模块（ADR-0016）。

本模块确立 `ThreadRunRuntime` 深模块切缝，提供两套可互换实现：
- `PostgresThreadRunRuntime`：生产多 Worker 实现，基于 `public.active_thread_runs`、
  `public.run_stream_events` 与每 Worker 1 条常驻 `LISTEN/NOTIFY` 门铃连接。
- `InMemoryThreadRunRuntime`：离线单测适配器，严格遵循同一套运行时契约。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, cast, runtime_checkable

import psycopg
from sqlalchemy import and_, case, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import DeliveryAuditRepository
from wings.platform.agent_runtime.ag_ui import DEFAULT_KEEPALIVE_SECONDS, format_sse_frame
from wings.platform.agent_runtime.checkpointer import to_libpq_dsn
from wings.platform.workspace.models import (
    ActiveThreadRunRecord,
    RunStreamEventRecord,
    WorkThread,
    WorkThreadMessage,
)
from wings.platform.workspace.schemas import TraceFinishReason, WorkThreadRunStatus
from wings.platform.workspace.trace_codec import (
    TraceStepCollector,
    sanitize_trace_for_persistence,
)
from wings.shared import (
    AuthorizationError,
    EntityNotFoundError,
    IdempotencyConflictError,
    IdempotencyKey,
    PiiRedactor,
    TooManyRequestsError,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONCURRENT_RUNS_PER_STAFF = 3
DEFAULT_MAX_ACTIVE_SSE_PER_WORKER = 64
DEFAULT_RESERVED_TTL_SECONDS = 30.0
DEFAULT_DELTA_FLUSH_INTERVAL_SECONDS = 0.2
DEFAULT_DELTA_FLUSH_MIN_CHARS = 128
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 10.0
DEFAULT_HEARTBEAT_TIMEOUT_SECONDS = 45.0
DEFAULT_DRAIN_GRACE_SECONDS = 25.0
DEFAULT_ORPHAN_SWEEP_INTERVAL_SECONDS = 15.0
DEFAULT_EVENT_RETENTION_SECONDS = 24 * 3600.0
DEFAULT_STOP_WAIT_TIMEOUT_SECONDS = 10.0
DEFAULT_LISTEN_POLL_INTERVAL_SECONDS = 0.5
_DRAIN_CANCEL_CLEANUP_SECONDS = 5.0
LISTEN_BACKOFF_SCHEDULE_SECONDS: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0)
STOPPED_EMPTY_PLACEHOLDER = "（已停止生成）"
RESTART_INTERRUPTED_EMPTY_PLACEHOLDER = (
    "（服务更新重启，本次回复已暂停，可点击「重试 / 继续」恢复推进对话）"
)
WORKER_CRASHED_EMPTY_PLACEHOLDER = (
    "（后台处理意外中断，已保留当前进度，可点击「重试 / 继续」恢复推进对话）"
)


def placeholder_for_finish_reason(finish_reason: TraceFinishReason) -> str:
    """返回指定中断终态在无已输出正文时的柔和中文占位文案。"""
    if finish_reason == "interrupted_by_restart":
        return RESTART_INTERRUPTED_EMPTY_PLACEHOLDER
    if finish_reason == "worker_crashed":
        return WORKER_CRASHED_EMPTY_PLACEHOLDER
    return STOPPED_EMPTY_PLACEHOLDER


def fallback_step_for_finish_reason(finish_reason: TraceFinishReason) -> dict[str, Any] | None:
    """返回中断终态尚无任何步骤记录时的业务可读兜底轨迹步骤。"""
    if finish_reason == "stopped":
        return {
            "id": "stopped",
            "label": "已停止生成",
            "status": "done",
            "kind": "thinking",
            "detail": None,
        }
    if finish_reason == "interrupted_by_restart":
        return {
            "id": "interrupted_by_restart",
            "label": "服务更新重启，已暂停生成",
            "status": "done",
            "kind": "thinking",
            "detail": None,
        }
    if finish_reason == "worker_crashed":
        return {
            "id": "worker_crashed",
            "label": "后台处理意外中断",
            "status": "done",
            "kind": "thinking",
            "detail": None,
        }
    return None

RUN_EVENTS_NOTIFY_CHANNEL = "wings_run_events"
RUN_CANCEL_NOTIFY_CHANNEL = "wings_run_cancel"

ACTIVE_RUN_STATUSES: tuple[str, ...] = ("reserved", "running", "cancelling")
TERMINAL_EVENT_TYPES: frozenset[str] = frozenset({"done", "error"})
VALID_EVENT_TYPES: frozenset[str] = frozenset(
    {"thread_created", "progress", "interrupt", "delta", "done", "error"}
)
_MAX_PLAIN_PROGRESS_EVENTS = 50

RunStatus = Literal[
    "reserved",
    "running",
    "cancelling",
    "completed",
    "stopped",
    "interrupted_by_restart",
    "worker_crashed",
    "failed",
]
RunStreamEventType = Literal[
    "thread_created",
    "progress",
    "interrupt",
    "delta",
    "done",
    "error",
]
ClockFn = Callable[[], datetime]
EventSinkFn = Callable[
    ["ThreadRunHandle", RunStreamEventType, dict[str, Any]],
    Awaitable["RunStreamEnvelope"],
]


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def default_worker_id() -> str:
    """生成当前 Worker 进程的可读唯一标识。"""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


def _classify_event_type(event: Mapping[str, Any]) -> RunStreamEventType:
    raw = str(event.get("type") or "").strip()
    if raw in VALID_EVENT_TYPES:
        return raw  # type: ignore[return-value]
    return "progress"


def build_notify_payload(run_id: str, seq: int) -> str:
    """构造小于 100B 的紧凑 `pg_notify` 门铃载荷。"""
    return json.dumps({"run_id": run_id, "seq": seq}, separators=(",", ":"))


def build_cancel_notify_payload(run_id: str) -> str:
    """构造小于 100B 的跨进程停止通知载荷。"""
    return json.dumps({"run_id": run_id}, separators=(",", ":"))


def _derive_run_status(status: str, cancel_requested: bool) -> Literal["running", "stopping"]:
    """将租约表状态与取消标记映射为面向前端的运行态枚举。"""
    if status == "cancelling" or cancel_requested:
        return "stopping"
    return "running"


def parse_sse_event_id(raw: str | None) -> tuple[str | None, int] | None:
    """解析标准 SSE `Last-Event-ID`（`{run_id}:{seq}` 或纯非负整数序号）。

    格式异常或序号为负时返回 `None`，调用方可安全兜底至 `?after_seq=` 或从头回放。
    """
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if ":" in cleaned:
        run_id, seq_text = cleaned.rsplit(":", 1)
        run_id = run_id.strip()
        seq_text = seq_text.strip()
        if not run_id or not seq_text.isdigit():
            return None
        return run_id, int(seq_text)
    if cleaned.isdigit():
        return None, int(cleaned)
    return None


def _resolve_cursor_state(
    *,
    target_run_id: str,
    last_event_id: str | None = None,
    after_seq_param: int | None = None,
) -> tuple[int, bool]:
    """返回 `(after_seq, has_explicit_cursor)`，保证 `Last-Event-ID` 优先且跨 `run_id` 归零。"""
    parsed = parse_sse_event_id(last_event_id)
    if parsed is not None:
        cursor_run_id, cursor_seq = parsed
        if cursor_run_id is not None and cursor_run_id != target_run_id:
            return 0, False
        return max(0, cursor_seq), True
    if after_seq_param is not None and after_seq_param >= 0:
        return after_seq_param, True
    return 0, False


def resolve_run_stream_after_seq(
    *,
    target_run_id: str,
    last_event_id: str | None = None,
    after_seq_param: int | None = None,
) -> int:
    """解析 `GET /run/stream` 有效起始游标序号（`Last-Event-ID` 优先于 `?after_seq=`）。"""
    cursor, _has_explicit = _resolve_cursor_state(
        target_run_id=target_run_id,
        last_event_id=last_event_id,
        after_seq_param=after_seq_param,
    )
    return cursor


def extract_progress_from_events(
    envelopes: list[RunStreamEnvelope],
    *,
    started_at: datetime,
    finished_at: datetime,
    finish_reason: TraceFinishReason = "stopped",
    redactor: PiiRedactor | None = None,
    known_names: tuple[str, ...] | list[str] = (),
) -> tuple[str, dict[str, Any] | None]:
    """从持久化事件流提取脱敏半截文本与可落盘轨迹（供死宿主回收与 T5 巡检复用）。"""
    active_redactor = redactor or PiiRedactor()
    collector = TraceStepCollector()
    delta_parts: list[str] = []

    for env in envelopes:
        payload = env.payload
        if env.event_type == "delta":
            text_chunk = payload.get("text")
            if isinstance(text_chunk, str) and text_chunk:
                delta_parts.append(text_chunk)
        elif env.event_type == "progress":
            collector.record(payload)

    raw_text = "".join(delta_parts).strip()
    redacted_text = (
        active_redactor.redact_text(raw_text, known_names=tuple(known_names)).strip()
        if raw_text
        else ""
    )
    if not redacted_text and finish_reason != "completed":
        redacted_text = placeholder_for_finish_reason(finish_reason)

    steps = collector.steps
    if finish_reason != "completed" and not steps:
        fallback_step = fallback_step_for_finish_reason(finish_reason)
        if fallback_step is not None:
            steps = [fallback_step]
    duration = max(0.0, (finished_at - started_at).total_seconds())
    trace_json = sanitize_trace_for_persistence(
        steps,
        duration_seconds=duration,
        finish_reason=finish_reason,
        redactor=active_redactor,
        known_names=tuple(known_names),
    )
    return redacted_text, trace_json


@dataclass(frozen=True)
class RunStreamEnvelope:
    """带单调序号与标准 SSE `id:` 标识的持久化事件信封。"""

    run_id: str
    seq: int
    event_type: RunStreamEventType
    payload: dict[str, Any]

    @property
    def event_id(self) -> str:
        """返回标准 SSE `id:` 游标格式 `{run_id}:{seq}`。"""
        return f"{self.run_id}:{self.seq}"


@dataclass(frozen=True)
class RunLeaseSnapshot:
    """单次后台运行租约的只读快照，供跨进程停止与孤儿巡检复用。"""

    run_id: str
    thread_id: str
    staff_id: str
    worker_id: str
    status: RunStatus
    cancel_requested: bool
    heartbeat_at: datetime
    reserved_until: datetime | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class OrphanSweepReport:
    """单次孤儿运行巡检回收的统计报告。"""

    expired_reserved: int
    reclaimed_crashed: int
    reclaimed_stopped: int
    reclaimed_run_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class EventBusStatus:
    """运行事件总线连接健康状态，供 `/readyz` 汇报 `event_bus` 检查项。"""

    ok: bool
    degraded: bool
    mode: Literal["listen", "polling", "in_memory", "stopped"]
    detail: str


class RunSubscription:
    """单条 SSE 订阅句柄；关闭仅解除当前订阅，绝不取消宿主后台任务。"""

    def __init__(
        self,
        *,
        run_id: str,
        thread_id: str,
        stream: AsyncIterator[RunStreamEnvelope],
        on_close: Callable[[], Awaitable[None]],
    ) -> None:
        self.run_id = run_id
        self.thread_id = thread_id
        self.stream = stream
        self._on_close = on_close
        self._closed = False

    async def close(self) -> None:
        """幂等释放订阅资源。"""
        if self._closed:
            return
        self._closed = True
        await self._on_close()


async def stream_run_envelopes_sse(
    subscription: RunSubscription,
    *,
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    on_close: Callable[[], None] | None = None,
) -> AsyncIterator[str]:
    """将 `RunSubscription` 事件信封流编码为带 `id: {run_id}:{seq}` 的 SSE 文本帧。"""
    iterator = subscription.stream.__aiter__()
    pending_next: asyncio.Task[RunStreamEnvelope] | None = None

    async def _next_envelope() -> RunStreamEnvelope:
        return await iterator.__anext__()

    try:
        while True:
            if pending_next is None:
                pending_next = asyncio.create_task(_next_envelope())
            try:
                done, _ = await asyncio.wait({pending_next}, timeout=keepalive_seconds)
            except asyncio.CancelledError:
                pending_next.cancel()
                await asyncio.gather(pending_next, return_exceptions=True)
                raise
            if not done:
                yield ": keepalive\n\n"
                continue
            task = pending_next
            pending_next = None
            try:
                envelope = task.result()
            except StopAsyncIteration:
                break
            yield format_sse_frame(envelope.payload, event_id=envelope.event_id)
    finally:
        if pending_next is not None and not pending_next.done():
            pending_next.cancel()
            await asyncio.gather(pending_next, return_exceptions=True)
        await subscription.close()
        if on_close is not None:
            on_close()


@dataclass
class ThreadRunHandle:
    """宿主 Worker 上的活跃运行句柄，负责微批脱敏 `delta` 与结构化事件落盘。"""

    run_id: str
    thread_id: str
    staff_id: str
    user_message_id: str
    started_at: datetime
    _event_sink: EventSinkFn
    delta_flush_interval_seconds: float = DEFAULT_DELTA_FLUSH_INTERVAL_SECONDS
    delta_flush_min_chars: int = DEFAULT_DELTA_FLUSH_MIN_CHARS
    trace_collector: TraceStepCollector = field(default_factory=TraceStepCollector)
    redactor: PiiRedactor = field(default_factory=PiiRedactor)
    known_names: tuple[str, ...] = ()
    initial_event: dict[str, Any] | None = None
    partial_text: str = ""
    plain_progress_events: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    task: asyncio.Task[None] | None = None
    heartbeat_task: asyncio.Task[None] | None = None
    finished: bool = False
    stop_requested: bool = False
    draining_cancelled: bool = False
    terminal_status: RunStatus = "completed"
    completed_event: asyncio.Event = field(default_factory=asyncio.Event)
    _delta_buffer: list[str] = field(default_factory=list[str], repr=False)
    _delta_buffer_chars: int = field(default=0, repr=False)
    _flush_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    _flush_timer: asyncio.Task[None] | None = field(default=None, repr=False)
    _last_plain_progress: str | None = field(default=None, repr=False)

    def set_known_names(self, known_names: tuple[str, ...] | list[str]) -> None:
        """更新脱敏时使用的已知人名列表。"""
        merged: list[str] = list(self.known_names)
        for name in known_names:
            cleaned = name.strip()
            if cleaned and cleaned not in merged:
                merged.append(cleaned)
        self.known_names = tuple(merged)

    def _redact_text(self, text: str) -> str:
        if not text:
            return ""
        return self.redactor.redact_text(text, known_names=self.known_names)

    def _redact_event_payload(self, event: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(event)
        evt_type = str(payload.get("type") or "")
        if evt_type == "delta" and isinstance(payload.get("text"), str):
            payload["text"] = self._redact_text(payload["text"])
        elif evt_type == "progress":
            if isinstance(payload.get("text"), str):
                payload["text"] = self._redact_text(payload["text"])
            if isinstance(payload.get("detail"), str):
                payload["detail"] = self._redact_text(payload["detail"])
        elif evt_type == "error" and isinstance(payload.get("message"), str):
            payload["message"] = self._redact_text(payload["message"])
        return payload

    def _cancel_flush_timer(self) -> None:
        timer = self._flush_timer
        if timer is not None and timer is not asyncio.current_task() and not timer.done():
            timer.cancel()
        if timer is not asyncio.current_task():
            self._flush_timer = None

    async def _delayed_flush(self) -> None:
        try:
            await asyncio.sleep(self.delta_flush_interval_seconds)
            await self.flush_deltas()
        except asyncio.CancelledError:
            pass
        finally:
            if self._flush_timer is asyncio.current_task():
                self._flush_timer = None

    async def flush_deltas(self) -> None:
        """将微批缓冲中的增量文本脱敏并强制刷盘至事件总线。"""
        async with self._flush_lock:
            self._cancel_flush_timer()
            if not self._delta_buffer:
                return
            raw_batch = "".join(self._delta_buffer)
            self._delta_buffer.clear()
            self._delta_buffer_chars = 0
            redacted = self._redact_text(raw_batch)
            if not redacted:
                return
            await self._event_sink(self, "delta", {"type": "delta", "text": redacted})

    async def emit_delta(self, text: str) -> None:
        """累计文本 `delta`，按 200ms 或 ≥ 128 字符微批合并并在落盘前脱敏。"""
        if not text:
            return
        self.partial_text += text
        should_flush = False
        async with self._flush_lock:
            self._delta_buffer.append(text)
            self._delta_buffer_chars += len(text)
            if self._delta_buffer_chars >= self.delta_flush_min_chars:
                should_flush = True
            elif self._flush_timer is None or self._flush_timer.done():
                self._flush_timer = asyncio.create_task(
                    self._delayed_flush(),
                    name=f"run-delta-flush-{self.run_id}",
                )
        if should_flush:
            await self.flush_deltas()

    async def emit_progress(self, text: str) -> None:
        """记录纯文本进度帧（先刷盘未落盘的 `delta` 保持严格时序）。"""
        cleaned = text.strip()
        if not cleaned:
            return
        await self.flush_deltas()
        event: dict[str, Any] = {"type": "progress", "text": self._redact_text(cleaned)}
        if self._last_plain_progress != cleaned:
            self._last_plain_progress = cleaned
            if len(self.plain_progress_events) >= _MAX_PLAIN_PROGRESS_EVENTS:
                self.plain_progress_events.pop(0)
            self.plain_progress_events.append(event)
        await self._event_sink(self, "progress", event)

    async def emit_step(self, event: dict[str, Any]) -> None:
        """聚合结构化执行步骤至 `TraceStepCollector` 并落盘广播。"""
        await self.flush_deltas()
        self.trace_collector.record(event)
        redacted = self._redact_event_payload(event)
        await self._event_sink(self, _classify_event_type(redacted), redacted)

    async def emit_interrupt(self, payload: dict[str, Any]) -> None:
        """落盘并广播审批挂起（`interrupt`）结构化事件。"""
        await self.emit_event({"type": "interrupt", "payload": dict(payload)})

    async def emit_event(self, event: dict[str, Any]) -> None:
        """先强制刷盘剩余 `delta`，再逐条落盘并广播结构化事件。"""
        await self.flush_deltas()
        redacted = self._redact_event_payload(event)
        event_type = _classify_event_type(redacted)
        await self._event_sink(self, event_type, redacted)

    def redacted_partial_text(self) -> str:
        """返回经 PII 脱敏的已累计部分回复文本。"""
        if not self.partial_text:
            return ""
        return self._redact_text(self.partial_text).strip()

    def build_trace_json(
        self,
        *,
        finish_reason: TraceFinishReason,
    ) -> dict[str, Any] | None:
        """将当前已采集步骤脱敏序列化为可落盘的 `trace_json`。"""
        steps = self.trace_collector.steps
        if finish_reason != "completed" and not steps:
            fallback_step = fallback_step_for_finish_reason(finish_reason)
            if fallback_step is not None:
                steps = [fallback_step]
        return sanitize_trace_for_persistence(
            steps,
            duration_seconds=self.trace_collector.elapsed_seconds(),
            finish_reason=finish_reason,
            redactor=self.redactor,
            known_names=self.known_names,
        )


@runtime_checkable
class ThreadRunRuntime(Protocol):
    """跨 Worker 工作会话后台运行态深模块协议（ADR-0016）。"""

    @property
    def max_concurrent_per_staff(self) -> int: ...

    @property
    def max_active_sse_per_worker(self) -> int: ...

    @property
    def active_sse_count(self) -> int: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    def event_bus_status(self) -> EventBusStatus: ...

    def acquire_sse_slot(self) -> None: ...

    def release_sse_slot(self) -> None: ...

    async def is_running(self, thread_id: str, staff_id: str | None = None) -> bool: ...

    async def running_thread_ids(self, staff_id: str | None = None) -> set[str]: ...

    async def running_thread_statuses(
        self, staff_id: str | None = None
    ) -> dict[str, Literal["running", "stopping"]]: ...

    async def get_run_status(
        self, thread_id: str, staff_id: str | None = None
    ) -> WorkThreadRunStatus: ...

    async def reserve_slot(self, *, thread_id: str, staff_id: str) -> None: ...

    async def release_slot(self, *, thread_id: str, staff_id: str) -> None: ...

    async def start_run(
        self,
        *,
        thread_id: str,
        staff_id: str,
        user_message_id: str,
        coro_factory: Callable[[ThreadRunHandle], Coroutine[Any, Any, None]],
        known_names: tuple[str, ...] = (),
        initial_event: dict[str, Any] | None = None,
    ) -> tuple[ThreadRunHandle, RunSubscription]: ...

    async def subscribe(
        self,
        *,
        thread_id: str,
        staff_id: str,
        after_seq: int | None = None,
        last_event_id: str | None = None,
        include_terminal: bool = False,
    ) -> RunSubscription: ...

    async def request_stop(
        self,
        *,
        thread_id: str,
        staff_id: str,
        timeout_seconds: float | None = None,
        on_orphan_reclaimed: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> bool: ...

    async def drain_or_cancel(self, *, timeout_seconds: float = 5.0) -> None: ...


class _RunWaiters:
    """进程内按 `run_id` 组织的异步唤醒事件集合。"""

    def __init__(self) -> None:
        self._waiters: dict[str, set[asyncio.Event]] = {}

    def register(self, run_id: str) -> asyncio.Event:
        evt = asyncio.Event()
        self._waiters.setdefault(run_id, set()).add(evt)
        return evt

    def unregister(self, run_id: str, evt: asyncio.Event) -> None:
        bucket = self._waiters.get(run_id)
        if bucket is not None:
            bucket.discard(evt)
            if not bucket:
                self._waiters.pop(run_id, None)

    def notify(self, run_id: str) -> None:
        for evt in list(self._waiters.get(run_id, ())):
            evt.set()

    def notify_all(self) -> None:
        for bucket in list(self._waiters.values()):
            for evt in list(bucket):
                evt.set()


class _InMemoryRunState:
    def __init__(self, handle: ThreadRunHandle) -> None:
        self.handle = handle
        self.events: list[RunStreamEnvelope] = []
        self.next_seq: int = 1


class InMemoryThreadRunRuntime:
    """离线单测用内存态 `ThreadRunRuntime` 实现，严格遵循与 PG 版本相同的契约。"""

    def __init__(
        self,
        *,
        max_concurrent_per_staff: int = DEFAULT_MAX_CONCURRENT_RUNS_PER_STAFF,
        max_active_sse_per_worker: int = DEFAULT_MAX_ACTIVE_SSE_PER_WORKER,
        reserved_ttl_seconds: float = DEFAULT_RESERVED_TTL_SECONDS,
        delta_flush_interval_seconds: float = DEFAULT_DELTA_FLUSH_INTERVAL_SECONDS,
        delta_flush_min_chars: int = DEFAULT_DELTA_FLUSH_MIN_CHARS,
        event_retention_seconds: float = DEFAULT_EVENT_RETENTION_SECONDS,
        stop_wait_timeout_seconds: float = DEFAULT_STOP_WAIT_TIMEOUT_SECONDS,
        clock: ClockFn = _utc_now,
    ) -> None:
        self._max_concurrent_per_staff = max(1, max_concurrent_per_staff)
        self._max_active_sse_per_worker = max(1, max_active_sse_per_worker)
        self._reserved_ttl_seconds = max(0.1, reserved_ttl_seconds)
        self._delta_flush_interval_seconds = delta_flush_interval_seconds
        self._delta_flush_min_chars = max(1, delta_flush_min_chars)
        self._event_retention_seconds = max(1.0, event_retention_seconds)
        self._stop_wait_timeout_seconds = max(0.05, stop_wait_timeout_seconds)
        self._clock = clock
        self._active_sse_count = 0
        self._runs: dict[str, _InMemoryRunState] = {}
        self._runs_by_id: dict[str, _InMemoryRunState] = {}
        self._latest_finished_by_thread: dict[str, tuple[_InMemoryRunState, datetime]] = {}
        self._reserved_slots: dict[str, tuple[str, datetime]] = {}
        self._waiters = _RunWaiters()

    @property
    def max_concurrent_per_staff(self) -> int:
        return self._max_concurrent_per_staff

    @property
    def max_active_sse_per_worker(self) -> int:
        return self._max_active_sse_per_worker

    @property
    def active_sse_count(self) -> int:
        return self._active_sse_count

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def event_bus_status(self) -> EventBusStatus:
        return EventBusStatus(ok=True, degraded=False, mode="in_memory", detail="in-memory runtime")

    def acquire_sse_slot(self) -> None:
        if self._active_sse_count >= self._max_active_sse_per_worker:
            raise TooManyRequestsError(
                "当前服务节点活跃 SSE 连接数已达上限"
                f"（最多 {self._max_active_sse_per_worker} 条），请稍后重试"
            )
        self._active_sse_count += 1

    def release_sse_slot(self) -> None:
        if self._active_sse_count > 0:
            self._active_sse_count -= 1

    def _cleanup_expired_reservations(self) -> None:
        now = self._clock()
        expired = [
            tid for tid, (_owner, expires_at) in self._reserved_slots.items() if expires_at <= now
        ]
        for tid in expired:
            self._reserved_slots.pop(tid, None)

    async def is_running(self, thread_id: str, staff_id: str | None = None) -> bool:
        self._cleanup_expired_reservations()
        state = self._runs.get(thread_id)
        if state is not None and not state.handle.finished:
            return staff_id is None or state.handle.staff_id == staff_id
        reserved = self._reserved_slots.get(thread_id)
        if reserved is not None:
            owner, _ = reserved
            return staff_id is None or owner == staff_id
        return False

    async def running_thread_ids(self, staff_id: str | None = None) -> set[str]:
        statuses = await self.running_thread_statuses(staff_id=staff_id)
        return set(statuses.keys())

    async def running_thread_statuses(
        self, staff_id: str | None = None
    ) -> dict[str, Literal["running", "stopping"]]:
        self._cleanup_expired_reservations()
        result: dict[str, Literal["running", "stopping"]] = {}
        for tid, state in self._runs.items():
            if not state.handle.finished and (
                staff_id is None or state.handle.staff_id == staff_id
            ):
                result[tid] = "stopping" if state.handle.stop_requested else "running"
        for tid, (owner, _exp) in self._reserved_slots.items():
            if tid not in result and (staff_id is None or owner == staff_id):
                result[tid] = "running"
        return result

    async def get_run_status(
        self, thread_id: str, staff_id: str | None = None
    ) -> WorkThreadRunStatus:
        statuses = await self.running_thread_statuses(staff_id=staff_id)
        return statuses.get(thread_id, "idle")

    def _active_count_for_staff(self, staff_id: str) -> int:
        active_ids = {
            tid
            for tid, state in self._runs.items()
            if not state.handle.finished and state.handle.staff_id == staff_id
        }
        reserved_ids = {
            tid for tid, (owner, _exp) in self._reserved_slots.items() if owner == staff_id
        }
        return len(active_ids | reserved_ids)

    async def reserve_slot(self, *, thread_id: str, staff_id: str) -> None:
        self._cleanup_expired_reservations()
        active_state = self._runs.get(thread_id)
        if (active_state is not None and not active_state.handle.finished) or (
            thread_id in self._reserved_slots
        ):
            raise IdempotencyConflictError("该工作会话已有正在执行的任务，请稍候或先停止生成")
        if self._active_count_for_staff(staff_id) >= self._max_concurrent_per_staff:
            raise TooManyRequestsError(
                f"当前并行执行的会话数已达上限（最多 {self._max_concurrent_per_staff} 个），"
                "请等待已有任务完成或停止后再试"
            )
        expires_at = self._clock() + timedelta(seconds=self._reserved_ttl_seconds)
        self._reserved_slots[thread_id] = (staff_id, expires_at)

    async def release_slot(self, *, thread_id: str, staff_id: str) -> None:
        reserved = self._reserved_slots.get(thread_id)
        if reserved is not None and reserved[0] == staff_id:
            self._reserved_slots.pop(thread_id, None)

    async def _append_event(
        self,
        handle: ThreadRunHandle,
        event_type: RunStreamEventType,
        payload: dict[str, Any],
    ) -> RunStreamEnvelope:
        state = self._runs_by_id[handle.run_id]
        env = RunStreamEnvelope(
            run_id=handle.run_id,
            seq=state.next_seq,
            event_type=event_type,
            payload=dict(payload),
        )
        state.next_seq += 1
        state.events.append(env)
        self._waiters.notify(handle.run_id)
        return env

    def _build_subscription(
        self,
        state: _InMemoryRunState,
        *,
        after_seq: int = 0,
    ) -> RunSubscription:
        run_id = state.handle.run_id
        wait_evt = self._waiters.register(run_id)
        closed = False

        async def _close() -> None:
            nonlocal closed
            if not closed:
                closed = True
                self._waiters.unregister(run_id, wait_evt)
                wait_evt.set()

        async def _iter() -> AsyncIterator[RunStreamEnvelope]:
            cursor = after_seq
            try:
                while not closed:
                    emitted = False
                    for env in list(state.events):
                        if env.seq > cursor:
                            cursor = env.seq
                            emitted = True
                            yield env
                    if emitted:
                        continue
                    if state.handle.finished:
                        break
                    wait_evt.clear()
                    if any(env.seq > cursor for env in state.events) or state.handle.finished:
                        continue
                    await wait_evt.wait()
            finally:
                await _close()

        return RunSubscription(
            run_id=run_id,
            thread_id=state.handle.thread_id,
            stream=_iter(),
            on_close=_close,
        )

    async def start_run(
        self,
        *,
        thread_id: str,
        staff_id: str,
        user_message_id: str,
        coro_factory: Callable[[ThreadRunHandle], Coroutine[Any, Any, None]],
        known_names: tuple[str, ...] = (),
        initial_event: dict[str, Any] | None = None,
    ) -> tuple[ThreadRunHandle, RunSubscription]:
        self._cleanup_expired_reservations()
        active_state = self._runs.get(thread_id)
        if active_state is not None and not active_state.handle.finished:
            raise IdempotencyConflictError("该工作会话已有正在执行的任务，请稍候或先停止生成")
        reserved = self._reserved_slots.get(thread_id)
        if reserved is not None:
            if reserved[0] != staff_id:
                raise IdempotencyConflictError("该工作会话已有正在执行的任务，请稍候或先停止生成")
        elif self._active_count_for_staff(staff_id) >= self._max_concurrent_per_staff:
            raise TooManyRequestsError(
                f"当前并行执行的会话数已达上限（最多 {self._max_concurrent_per_staff} 个），"
                "请等待已有任务完成或停止后再试"
            )

        run_id = f"RUN-{uuid.uuid4().hex[:12]}"
        handle = ThreadRunHandle(
            run_id=run_id,
            thread_id=thread_id,
            staff_id=staff_id,
            user_message_id=user_message_id,
            started_at=self._clock(),
            _event_sink=self._append_event,
            delta_flush_interval_seconds=self._delta_flush_interval_seconds,
            delta_flush_min_chars=self._delta_flush_min_chars,
            known_names=known_names,
            initial_event=dict(initial_event) if initial_event is not None else None,
        )
        state = _InMemoryRunState(handle)
        self._reserved_slots.pop(thread_id, None)
        self._runs[thread_id] = state
        self._runs_by_id[run_id] = state

        if initial_event is not None:
            await self._append_event(
                handle,
                _classify_event_type(initial_event),
                dict(initial_event),
            )

        sub = self._build_subscription(state, after_seq=0)

        async def _guarded_runner() -> None:
            try:
                await coro_factory(handle)
            finally:
                try:
                    await asyncio.shield(handle.flush_deltas())
                except Exception:
                    logger.exception("Failed flushing buffered deltas for run %s", handle.run_id)
                self._finish_run(handle)

        try:
            handle.task = asyncio.create_task(_guarded_runner(), name=f"workspace-run-{thread_id}")
        except BaseException:
            self._runs.pop(thread_id, None)
            self._runs_by_id.pop(run_id, None)
            await sub.close()
            raise
        return handle, sub

    def _finish_run(self, handle: ThreadRunHandle) -> None:
        if handle.finished:
            return
        handle.finished = True
        # 句柄由本模块运行态协调器统一收尾，需要取消其内部刷盘定时器
        handle._cancel_flush_timer()  # pyright: ignore[reportPrivateUsage]
        current = self._runs.get(handle.thread_id)
        if current is not None and current.handle is handle:
            self._runs.pop(handle.thread_id, None)
            self._latest_finished_by_thread[handle.thread_id] = (current, self._clock())
        handle.completed_event.set()
        self._waiters.notify(handle.run_id)

    def _build_static_subscription(
        self,
        *,
        run_id: str,
        thread_id: str,
        envelopes: list[RunStreamEnvelope],
    ) -> RunSubscription:
        async def _close() -> None:
            return None

        async def _iter() -> AsyncIterator[RunStreamEnvelope]:
            for env in envelopes:
                yield env

        return RunSubscription(
            run_id=run_id,
            thread_id=thread_id,
            stream=_iter(),
            on_close=_close,
        )

    async def subscribe(
        self,
        *,
        thread_id: str,
        staff_id: str,
        after_seq: int | None = None,
        last_event_id: str | None = None,
        include_terminal: bool = False,
    ) -> RunSubscription:
        state = self._runs.get(thread_id)
        if state is not None and not state.handle.finished:
            if state.handle.staff_id != staff_id:
                raise AuthorizationError("无权订阅其他员工的后台运行任务")
            cursor = resolve_run_stream_after_seq(
                target_run_id=state.handle.run_id,
                last_event_id=last_event_id,
                after_seq_param=after_seq,
            )
            return self._build_subscription(state, after_seq=cursor)

        if not include_terminal:
            raise EntityNotFoundError("当前会话没有正在运行的后台任务")

        latest = self._latest_finished_by_thread.get(thread_id)
        if latest is None:
            raise EntityNotFoundError("当前会话没有正在运行的后台任务")
        fin_state, finished_at = latest
        if fin_state.handle.staff_id != staff_id:
            raise AuthorizationError("无权订阅其他员工的后台运行任务")
        if (self._clock() - finished_at).total_seconds() > self._event_retention_seconds:
            raise EntityNotFoundError("当前会话没有正在运行的后台任务")
        if not fin_state.events:
            raise EntityNotFoundError("当前会话没有正在运行的后台任务")

        cursor, has_explicit = _resolve_cursor_state(
            target_run_id=fin_state.handle.run_id,
            last_event_id=last_event_id,
            after_seq_param=after_seq,
        )
        if has_explicit:
            pending = [env for env in fin_state.events if env.seq > cursor]
            return self._build_static_subscription(
                run_id=fin_state.handle.run_id,
                thread_id=thread_id,
                envelopes=pending,
            )
        terminals = [env for env in fin_state.events if env.event_type in TERMINAL_EVENT_TYPES]
        selected = [terminals[-1]] if terminals else list(fin_state.events)
        return self._build_static_subscription(
            run_id=fin_state.handle.run_id,
            thread_id=thread_id,
            envelopes=selected,
        )

    async def request_stop(
        self,
        *,
        thread_id: str,
        staff_id: str,
        timeout_seconds: float | None = None,
        on_orphan_reclaimed: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> bool:
        del on_orphan_reclaimed
        effective_timeout = (
            self._stop_wait_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        state = self._runs.get(thread_id)
        if state is None or state.handle.finished:
            return False
        handle = state.handle
        if handle.staff_id != staff_id:
            raise AuthorizationError("无权停止其他员工的后台运行任务")
        handle.stop_requested = True
        handle.terminal_status = "stopped"
        if handle.task is not None and not handle.task.done():
            handle.task.cancel()
        try:
            await asyncio.wait_for(handle.completed_event.wait(), timeout=effective_timeout)
        except TimeoutError:
            logger.warning(
                "Timed out waiting %.1fs for stopped run %s to finish persisting",
                effective_timeout,
                thread_id,
            )
        return True

    async def drain_or_cancel(
        self, *, timeout_seconds: float = DEFAULT_DRAIN_GRACE_SECONDS
    ) -> None:
        active_handles = [state.handle for state in list(self._runs.values())]
        if not active_handles:
            return
        pending = {
            handle.task
            for handle in active_handles
            if handle.task is not None and not handle.task.done()
        }
        # 阶段 1：宽限期内优先等待活跃运行自然完成
        if pending and timeout_seconds > 0:
            _done, pending = await asyncio.wait(pending, timeout=timeout_seconds)

        # 阶段 2：宽限期届满仍未结束的本地运行执行协作取消
        if pending:
            still_running_handles = [
                handle
                for handle in active_handles
                if handle.task in pending and not handle.finished
            ]
            for handle in still_running_handles:
                handle.stop_requested = False
                handle.draining_cancelled = True
                handle.terminal_status = "interrupted_by_restart"
                if handle.task is not None and not handle.task.done():
                    handle.task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True),
                    timeout=_DRAIN_CANCEL_CLEANUP_SECONDS,
                )
            except TimeoutError:
                logger.warning("Timed out draining %d in-memory workspace runs", len(pending))
        for handle in active_handles:
            self._finish_run(handle)


class PostgresThreadRunRuntime:
    """生产多 Worker PostgreSQL `ThreadRunRuntime` 实现（ADR-0016）。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        listen_database_url: str,
        worker_id: str | None = None,
        max_concurrent_per_staff: int = DEFAULT_MAX_CONCURRENT_RUNS_PER_STAFF,
        max_active_sse_per_worker: int = DEFAULT_MAX_ACTIVE_SSE_PER_WORKER,
        reserved_ttl_seconds: float = DEFAULT_RESERVED_TTL_SECONDS,
        delta_flush_interval_seconds: float = DEFAULT_DELTA_FLUSH_INTERVAL_SECONDS,
        delta_flush_min_chars: int = DEFAULT_DELTA_FLUSH_MIN_CHARS,
        heartbeat_interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        heartbeat_timeout_seconds: float = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
        event_retention_seconds: float = DEFAULT_EVENT_RETENTION_SECONDS,
        stop_wait_timeout_seconds: float = DEFAULT_STOP_WAIT_TIMEOUT_SECONDS,
        listen_poll_interval_seconds: float = DEFAULT_LISTEN_POLL_INTERVAL_SECONDS,
        listen_backoff_schedule: tuple[float, ...] = LISTEN_BACKOFF_SCHEDULE_SECONDS,
        clock: ClockFn = _utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._listen_database_url = listen_database_url
        self._worker_id = worker_id or default_worker_id()
        self._max_concurrent_per_staff = max(1, max_concurrent_per_staff)
        self._max_active_sse_per_worker = max(1, max_active_sse_per_worker)
        self._reserved_ttl_seconds = max(0.1, reserved_ttl_seconds)
        self._delta_flush_interval_seconds = delta_flush_interval_seconds
        self._delta_flush_min_chars = max(1, delta_flush_min_chars)
        self._heartbeat_interval_seconds = max(0.2, heartbeat_interval_seconds)
        self._heartbeat_timeout_seconds = max(1.0, heartbeat_timeout_seconds)
        self._event_retention_seconds = max(1.0, event_retention_seconds)
        self._stop_wait_timeout_seconds = max(0.05, stop_wait_timeout_seconds)
        self._listen_poll_interval_seconds = max(0.05, listen_poll_interval_seconds)
        self._listen_backoff_schedule = listen_backoff_schedule or LISTEN_BACKOFF_SCHEDULE_SECONDS
        self._clock = clock

        self._active_sse_count = 0
        self._local_runs: dict[str, ThreadRunHandle] = {}
        self._local_runs_by_id: dict[str, ThreadRunHandle] = {}
        self._waiters = _RunWaiters()

        self._started = False
        self._stopping = False
        self._listen_connected = False
        self._listen_last_error: str | None = None
        self._listen_task: asyncio.Task[None] | None = None
        self._listen_conn: psycopg.AsyncConnection[tuple[Any, ...]] | None = None
        self._listen_ready_event = asyncio.Event()
        self._listen_reconnect_attempts = 0
        self._backoff_history: list[float] = []

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def max_concurrent_per_staff(self) -> int:
        return self._max_concurrent_per_staff

    @property
    def max_active_sse_per_worker(self) -> int:
        return self._max_active_sse_per_worker

    @property
    def active_sse_count(self) -> int:
        return self._active_sse_count

    @property
    def listen_connected(self) -> bool:
        return self._listen_connected

    @property
    def listen_reconnect_backoff_history(self) -> tuple[float, ...]:
        """返回断连重试期间记录的退避间隔序列（便于可观测与测试断言）。"""
        return tuple(self._backoff_history)

    async def start(self) -> None:
        """启动每 Worker 唯一常驻 `LISTEN` 门铃连接。"""
        if self._started:
            return
        self._started = True
        self._stopping = False
        self._listen_ready_event.clear()
        self._listen_task = asyncio.create_task(
            self._listen_loop(),
            name=f"wings-pg-listen-{self._worker_id}",
        )
        # 短暂等待首次连接建立，避免启动后立即请求 /readyz 误报降级
        try:
            await asyncio.wait_for(self._listen_ready_event.wait(), timeout=2.0)
        except TimeoutError:
            logger.warning(
                "LISTEN connection for worker %s did not establish within 2.0s; "
                "falling back to %.0fms polling",
                self._worker_id,
                self._listen_poll_interval_seconds * 1000,
            )

    async def stop(self) -> None:
        """优雅关闭常驻 `LISTEN` 连接并唤醒等待中的订阅者。"""
        self._stopping = True
        self._listen_connected = False
        task = self._listen_task
        self._listen_task = None
        if task is not None and not task.done():
            task.cancel()
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=3.0)
            except TimeoutError:
                conn = self._listen_conn
                if conn is not None and not conn.closed:
                    with contextlib.suppress(Exception):
                        await conn.close()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._listen_conn = None
        self._waiters.notify_all()
        self._started = False

    def event_bus_status(self) -> EventBusStatus:
        """返回 `LISTEN/NOTIFY` 门铃连接状态（断连降级时保持 `ok=True` 避免误摘流）。"""
        if self._listen_connected:
            return EventBusStatus(
                ok=True,
                degraded=False,
                mode="listen",
                detail=f"listen connected (worker={self._worker_id})",
            )
        if not self._started:
            return EventBusStatus(
                ok=True,
                degraded=True,
                mode="polling",
                detail=(
                    "degraded: polling fallback "
                    f"({int(self._listen_poll_interval_seconds * 1000)}ms) "
                    "- listener not started"
                ),
            )
        err_note = f"; last_error={self._listen_last_error}" if self._listen_last_error else ""
        return EventBusStatus(
            ok=True,
            degraded=True,
            mode="polling",
            detail=(
                f"degraded: polling fallback ({int(self._listen_poll_interval_seconds * 1000)}ms) "
                f"while reconnecting (attempts={self._listen_reconnect_attempts}{err_note})"
            ),
        )

    def acquire_sse_slot(self) -> None:
        if self._active_sse_count >= self._max_active_sse_per_worker:
            raise TooManyRequestsError(
                "当前服务节点活跃 SSE 连接数已达上限"
                f"（最多 {self._max_active_sse_per_worker} 条），请稍后重试"
            )
        self._active_sse_count += 1

    def release_sse_slot(self) -> None:
        if self._active_sse_count > 0:
            self._active_sse_count -= 1

    def _next_backoff(self, attempt_index: int) -> float:
        idx = min(attempt_index, len(self._listen_backoff_schedule) - 1)
        return self._listen_backoff_schedule[idx]

    async def _handle_notify(self, channel: str, payload: str) -> None:
        try:
            data = cast(dict[str, Any], json.loads(payload) if payload else {})
        except json.JSONDecodeError:
            logger.warning("Ignoring malformed pg_notify payload on %s: %r", channel, payload)
            return
        run_id = str(data.get("run_id") or "")
        if not run_id:
            return
        if channel == RUN_EVENTS_NOTIFY_CHANNEL:
            self._waiters.notify(run_id)
            return
        if channel == RUN_CANCEL_NOTIFY_CHANNEL:
            local_handle = self._local_runs_by_id.get(run_id)
            if local_handle is not None and not local_handle.finished:
                local_handle.stop_requested = True
                local_handle.terminal_status = "stopped"
                if local_handle.task is not None and not local_handle.task.done():
                    local_handle.task.cancel()

    async def _listen_loop(self) -> None:
        dsn = to_libpq_dsn(self._listen_database_url)
        backoff_idx = 0
        while not self._stopping:
            conn: psycopg.AsyncConnection[tuple[Any, ...]] | None = None
            try:
                conn = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
                self._listen_conn = conn
                await conn.execute(f"LISTEN {RUN_EVENTS_NOTIFY_CHANNEL}")
                await conn.execute(f"LISTEN {RUN_CANCEL_NOTIFY_CHANNEL}")
                self._listen_connected = True
                self._listen_last_error = None
                backoff_idx = 0
                self._listen_ready_event.set()
                # 重连恢复后立即唤醒本地等待者补拉增量事件
                self._waiters.notify_all()

                async for notify in conn.notifies():
                    if self._stopping:
                        break
                    await self._handle_notify(notify.channel, notify.payload)

                if not self._stopping:
                    raise ConnectionError("LISTEN connection closed unexpectedly")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._listen_connected = False
                self._listen_last_error = str(exc)
                self._listen_ready_event.set()
                if self._stopping:
                    break
                delay = self._next_backoff(backoff_idx)
                backoff_idx += 1
                self._listen_reconnect_attempts += 1
                self._backoff_history.append(delay)
                logger.warning(
                    "LISTEN connection lost on worker %s (%s); falling back to %.0fms polling "
                    "and reconnecting in %.1fs",
                    self._worker_id,
                    exc,
                    self._listen_poll_interval_seconds * 1000,
                    delay,
                )
                self._waiters.notify_all()
                await asyncio.sleep(delay)
            finally:
                if self._listen_conn is conn:
                    self._listen_conn = None
                if conn is not None and not conn.closed:
                    with contextlib.suppress(Exception):
                        await conn.close()
        self._listen_connected = False

    async def _expire_reserved_in_tx(
        self,
        session: AsyncSession,
        *,
        now: datetime,
        staff_id: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        conditions = [
            ActiveThreadRunRecord.status == "reserved",
            ActiveThreadRunRecord.reserved_until.is_not(None),
            ActiveThreadRunRecord.reserved_until <= now,
        ]
        if staff_id is not None and thread_id is not None:
            conditions.append(
                or_(
                    ActiveThreadRunRecord.staff_id == staff_id,
                    ActiveThreadRunRecord.thread_id == thread_id,
                )
            )
        elif staff_id is not None:
            conditions.append(ActiveThreadRunRecord.staff_id == staff_id)
        elif thread_id is not None:
            conditions.append(ActiveThreadRunRecord.thread_id == thread_id)
        await session.execute(
            update(ActiveThreadRunRecord)
            .where(*conditions)
            .values(status="failed", updated_at=now, finished_at=now)
        )

    async def _lock_staff_slot(self, session: AsyncSession, staff_id: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('staff_run_slot:' || :staff_id))"),
            {"staff_id": staff_id},
        )

    async def is_running(self, thread_id: str, staff_id: str | None = None) -> bool:
        now = self._clock()
        conditions = [
            ActiveThreadRunRecord.thread_id == thread_id,
            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
            or_(
                ActiveThreadRunRecord.status != "reserved",
                ActiveThreadRunRecord.reserved_until.is_(None),
                ActiveThreadRunRecord.reserved_until > now,
            ),
        ]
        if staff_id is not None:
            conditions.append(ActiveThreadRunRecord.staff_id == staff_id)
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(ActiveThreadRunRecord.run_id).where(*conditions).limit(1)
                )
            ).first()
            return row is not None

    async def running_thread_ids(self, staff_id: str | None = None) -> set[str]:
        statuses = await self.running_thread_statuses(staff_id=staff_id)
        return set(statuses.keys())

    async def running_thread_statuses(
        self, staff_id: str | None = None
    ) -> dict[str, Literal["running", "stopping"]]:
        now = self._clock()
        conditions = [
            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
            or_(
                ActiveThreadRunRecord.status != "reserved",
                ActiveThreadRunRecord.reserved_until.is_(None),
                ActiveThreadRunRecord.reserved_until > now,
            ),
        ]
        if staff_id is not None:
            conditions.append(ActiveThreadRunRecord.staff_id == staff_id)
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(
                        ActiveThreadRunRecord.thread_id,
                        ActiveThreadRunRecord.status,
                        ActiveThreadRunRecord.cancel_requested,
                    ).where(*conditions)
                )
            ).all()
        return {
            str(tid): _derive_run_status(str(status_val), bool(cancel_req))
            for tid, status_val, cancel_req in rows
        }

    async def get_run_status(
        self, thread_id: str, staff_id: str | None = None
    ) -> WorkThreadRunStatus:
        now = self._clock()
        conditions = [
            ActiveThreadRunRecord.thread_id == thread_id,
            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
            or_(
                ActiveThreadRunRecord.status != "reserved",
                ActiveThreadRunRecord.reserved_until.is_(None),
                ActiveThreadRunRecord.reserved_until > now,
            ),
        ]
        if staff_id is not None:
            conditions.append(ActiveThreadRunRecord.staff_id == staff_id)
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(
                        ActiveThreadRunRecord.status,
                        ActiveThreadRunRecord.cancel_requested,
                    )
                    .where(*conditions)
                    .limit(1)
                )
            ).first()
        if row is None:
            return "idle"
        return _derive_run_status(str(row[0]), bool(row[1]))

    async def reserve_slot(self, *, thread_id: str, staff_id: str) -> None:
        now = self._clock()
        expires_at = now + timedelta(seconds=self._reserved_ttl_seconds)
        try:
            async with self._session_factory() as session, session.begin():
                await self._lock_staff_slot(session, staff_id)
                await self._expire_reserved_in_tx(
                    session, now=now, staff_id=staff_id, thread_id=thread_id
                )

                existing_thread = (
                    await session.execute(
                        select(ActiveThreadRunRecord.run_id)
                        .where(
                            ActiveThreadRunRecord.thread_id == thread_id,
                            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                        )
                        .limit(1)
                    )
                ).first()
                if existing_thread is not None:
                    raise IdempotencyConflictError(
                        "该工作会话已有正在执行的任务，请稍候或先停止生成"
                    )

                active_count = int(
                    (
                        await session.execute(
                            select(func.count())
                            .select_from(ActiveThreadRunRecord)
                            .where(
                                ActiveThreadRunRecord.staff_id == staff_id,
                                ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                            )
                        )
                    ).scalar_one()
                )
                if active_count >= self._max_concurrent_per_staff:
                    raise TooManyRequestsError(
                        "当前并行执行的会话数已达上限"
                        f"（最多 {self._max_concurrent_per_staff} 个），"
                        "请等待已有任务完成或停止后再试"
                    )

                session.add(
                    ActiveThreadRunRecord(
                        run_id=f"RUN-{uuid.uuid4().hex[:12]}",
                        thread_id=thread_id,
                        staff_id=staff_id,
                        user_message_id=None,
                        worker_id=self._worker_id,
                        status="reserved",
                        cancel_requested=False,
                        metadata_json=None,
                        heartbeat_at=now,
                        reserved_until=expires_at,
                        created_at=now,
                        updated_at=now,
                        finished_at=None,
                    )
                )
        except IntegrityError as exc:
            raise IdempotencyConflictError(
                "该工作会话已有正在执行的任务，请稍候或先停止生成"
            ) from exc

    async def release_slot(self, *, thread_id: str, staff_id: str) -> None:
        now = self._clock()
        async with self._session_factory() as session, session.begin():
            await session.execute(
                update(ActiveThreadRunRecord)
                .where(
                    ActiveThreadRunRecord.thread_id == thread_id,
                    ActiveThreadRunRecord.staff_id == staff_id,
                    ActiveThreadRunRecord.status == "reserved",
                )
                .values(status="failed", updated_at=now, finished_at=now)
            )

    async def _insert_event_in_tx(
        self,
        session: AsyncSession,
        *,
        run_id: str,
        thread_id: str,
        event_type: RunStreamEventType,
        payload: dict[str, Any],
        now: datetime,
    ) -> RunStreamEnvelope:
        # 锁定租约行以保证单 run_id 下 seq 严格单调递增且无竞态冲突
        await session.execute(
            select(ActiveThreadRunRecord.run_id)
            .where(ActiveThreadRunRecord.run_id == run_id)
            .with_for_update()
        )
        max_seq = int(
            (
                await session.execute(
                    select(func.coalesce(func.max(RunStreamEventRecord.seq), 0)).where(
                        RunStreamEventRecord.run_id == run_id
                    )
                )
            ).scalar_one()
        )
        next_seq = max_seq + 1
        session.add(
            RunStreamEventRecord(
                run_id=run_id,
                seq=next_seq,
                thread_id=thread_id,
                event_type=event_type,
                payload_json=dict(payload),
                created_at=now,
            )
        )
        await session.flush()
        notify_payload = build_notify_payload(run_id, next_seq)
        await session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": RUN_EVENTS_NOTIFY_CHANNEL, "payload": notify_payload},
        )
        return RunStreamEnvelope(
            run_id=run_id,
            seq=next_seq,
            event_type=event_type,
            payload=dict(payload),
        )

    async def _append_event(
        self,
        handle: ThreadRunHandle,
        event_type: RunStreamEventType,
        payload: dict[str, Any],
    ) -> RunStreamEnvelope:
        now = self._clock()
        async with self._session_factory() as session, session.begin():
            env = await self._insert_event_in_tx(
                session,
                run_id=handle.run_id,
                thread_id=handle.thread_id,
                event_type=event_type,
                payload=payload,
                now=now,
            )
        self._waiters.notify(handle.run_id)
        return env

    async def _fetch_events_after(
        self,
        *,
        run_id: str,
        after_seq: int,
    ) -> tuple[list[RunStreamEnvelope], bool]:
        async with self._session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(RunStreamEventRecord)
                        .where(
                            RunStreamEventRecord.run_id == run_id,
                            RunStreamEventRecord.seq > after_seq,
                        )
                        .order_by(RunStreamEventRecord.seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            status_val = (
                await session.execute(
                    select(ActiveThreadRunRecord.status).where(
                        ActiveThreadRunRecord.run_id == run_id
                    )
                )
            ).scalar_one_or_none()
        envelopes = [
            RunStreamEnvelope(
                run_id=r.run_id,
                seq=r.seq,
                event_type=r.event_type,  # type: ignore[arg-type]
                payload=dict(r.payload_json),
            )
            for r in rows
        ]
        is_finished = status_val is None or status_val not in ACTIVE_RUN_STATUSES
        return envelopes, is_finished

    def _build_subscription(
        self,
        *,
        run_id: str,
        thread_id: str,
        after_seq: int = 0,
    ) -> RunSubscription:
        wait_evt = self._waiters.register(run_id)
        closed = False

        async def _close() -> None:
            nonlocal closed
            if not closed:
                closed = True
                self._waiters.unregister(run_id, wait_evt)
                wait_evt.set()

        async def _iter() -> AsyncIterator[RunStreamEnvelope]:
            cursor = after_seq
            try:
                while not closed:
                    envelopes, is_finished = await self._fetch_events_after(
                        run_id=run_id,
                        after_seq=cursor,
                    )
                    if envelopes:
                        for env in envelopes:
                            cursor = env.seq
                            yield env
                        continue
                    if is_finished:
                        break
                    wait_evt.clear()
                    # 双重检查避免清除等待信号前恰好提交的新事件漏唤醒
                    envelopes2, is_finished2 = await self._fetch_events_after(
                        run_id=run_id,
                        after_seq=cursor,
                    )
                    if envelopes2:
                        for env in envelopes2:
                            cursor = env.seq
                            yield env
                        continue
                    if is_finished2:
                        break
                    timeout = (
                        self._listen_poll_interval_seconds
                        if not self._listen_connected
                        else max(self._listen_poll_interval_seconds, 2.0)
                    )
                    try:
                        await asyncio.wait_for(wait_evt.wait(), timeout=timeout)
                    except TimeoutError:
                        continue
            finally:
                await _close()

        return RunSubscription(
            run_id=run_id,
            thread_id=thread_id,
            stream=_iter(),
            on_close=_close,
        )

    async def _heartbeat_and_cancel_watch(self, handle: ThreadRunHandle) -> None:
        last_heartbeat = asyncio.get_running_loop().time()
        try:
            while not handle.finished:
                tick = (
                    self._listen_poll_interval_seconds
                    if not self._listen_connected
                    else min(self._heartbeat_interval_seconds, 2.0)
                )
                await asyncio.sleep(tick)
                if handle.finished:
                    break
                now_mono = asyncio.get_running_loop().time()
                need_hb = (now_mono - last_heartbeat) >= self._heartbeat_interval_seconds
                now = self._clock()
                async with self._session_factory() as session, session.begin():
                    if need_hb:
                        await session.execute(
                            update(ActiveThreadRunRecord)
                            .where(
                                ActiveThreadRunRecord.run_id == handle.run_id,
                                ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                            )
                            .values(heartbeat_at=now, updated_at=now)
                        )
                        last_heartbeat = now_mono
                    cancel_flag = (
                        await session.execute(
                            select(ActiveThreadRunRecord.cancel_requested).where(
                                ActiveThreadRunRecord.run_id == handle.run_id
                            )
                        )
                    ).scalar_one_or_none()
                if cancel_flag and not handle.stop_requested:
                    handle.stop_requested = True
                    handle.terminal_status = "stopped"
                    if handle.task is not None and not handle.task.done():
                        handle.task.cancel()
                    break
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Heartbeat watcher failed for run %s", handle.run_id)

    async def _finalize_run_record(self, handle: ThreadRunHandle, status: RunStatus) -> None:
        now = self._clock()
        async with self._session_factory() as session, session.begin():
            await session.execute(
                update(ActiveThreadRunRecord)
                .where(
                    ActiveThreadRunRecord.run_id == handle.run_id,
                    ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                )
                .values(status=status, updated_at=now, finished_at=now)
            )
            # 发送一次轻量门铃通知跨 Worker 等待方（包括 POST /run/stop）状态已终结
            await session.execute(
                text("SELECT pg_notify(:channel, :payload)"),
                {
                    "channel": RUN_EVENTS_NOTIFY_CHANNEL,
                    "payload": build_notify_payload(handle.run_id, 0),
                },
            )

    async def start_run(
        self,
        *,
        thread_id: str,
        staff_id: str,
        user_message_id: str,
        coro_factory: Callable[[ThreadRunHandle], Coroutine[Any, Any, None]],
        known_names: tuple[str, ...] = (),
        initial_event: dict[str, Any] | None = None,
    ) -> tuple[ThreadRunHandle, RunSubscription]:
        now = self._clock()
        metadata: dict[str, Any] = {}
        if known_names:
            metadata["known_names"] = list(known_names)
        if initial_event is not None:
            metadata["initial_event"] = dict(initial_event)

        try:
            async with self._session_factory() as session, session.begin():
                await self._lock_staff_slot(session, staff_id)
                await self._expire_reserved_in_tx(
                    session, now=now, staff_id=staff_id, thread_id=thread_id
                )

                existing = (
                    await session.execute(
                        select(ActiveThreadRunRecord)
                        .where(
                            ActiveThreadRunRecord.thread_id == thread_id,
                            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                        )
                        .with_for_update()
                        .limit(1)
                    )
                ).scalar_one_or_none()

                if existing is not None:
                    if existing.status != "reserved" or existing.staff_id != staff_id:
                        raise IdempotencyConflictError(
                            "该工作会话已有正在执行的任务，请稍候或先停止生成"
                        )
                    run_id = existing.run_id
                    existing.user_message_id = user_message_id
                    existing.worker_id = self._worker_id
                    existing.status = "running"
                    existing.metadata_json = metadata or None
                    existing.heartbeat_at = now
                    existing.reserved_until = None
                    existing.updated_at = now
                else:
                    active_count = int(
                        (
                            await session.execute(
                                select(func.count())
                                .select_from(ActiveThreadRunRecord)
                                .where(
                                    ActiveThreadRunRecord.staff_id == staff_id,
                                    ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                                )
                            )
                        ).scalar_one()
                    )
                    if active_count >= self._max_concurrent_per_staff:
                        raise TooManyRequestsError(
                            "当前并行执行的会话数已达上限"
                            f"（最多 {self._max_concurrent_per_staff} 个），"
                            "请等待已有任务完成或停止后再试"
                        )
                    run_id = f"RUN-{uuid.uuid4().hex[:12]}"
                    session.add(
                        ActiveThreadRunRecord(
                            run_id=run_id,
                            thread_id=thread_id,
                            staff_id=staff_id,
                            user_message_id=user_message_id,
                            worker_id=self._worker_id,
                            status="running",
                            cancel_requested=False,
                            metadata_json=metadata or None,
                            heartbeat_at=now,
                            reserved_until=None,
                            created_at=now,
                            updated_at=now,
                            finished_at=None,
                        )
                    )
                    await session.flush()

                if initial_event is not None:
                    await self._insert_event_in_tx(
                        session,
                        run_id=run_id,
                        thread_id=thread_id,
                        event_type=_classify_event_type(initial_event),
                        payload=dict(initial_event),
                        now=now,
                    )
        except IntegrityError as exc:
            raise IdempotencyConflictError(
                "该工作会话已有正在执行的任务，请稍候或先停止生成"
            ) from exc

        handle = ThreadRunHandle(
            run_id=run_id,
            thread_id=thread_id,
            staff_id=staff_id,
            user_message_id=user_message_id,
            started_at=now,
            _event_sink=self._append_event,
            delta_flush_interval_seconds=self._delta_flush_interval_seconds,
            delta_flush_min_chars=self._delta_flush_min_chars,
            known_names=known_names,
            initial_event=dict(initial_event) if initial_event is not None else None,
        )
        self._local_runs[thread_id] = handle
        self._local_runs_by_id[run_id] = handle
        self._waiters.notify(run_id)

        sub = self._build_subscription(run_id=run_id, thread_id=thread_id, after_seq=0)

        async def _guarded_runner() -> None:
            final_status: RunStatus = "completed"
            try:
                await coro_factory(handle)
                final_status = handle.terminal_status
            except asyncio.CancelledError:
                if handle.stop_requested:
                    final_status = "stopped"
                elif handle.draining_cancelled:
                    final_status = "interrupted_by_restart"
                else:
                    final_status = "failed"
                raise
            except Exception:
                final_status = "failed"
                raise
            finally:
                try:
                    flush_task = asyncio.create_task(handle.flush_deltas())
                    while not flush_task.done():
                        try:
                            await asyncio.shield(flush_task)
                        except asyncio.CancelledError:
                            continue
                    await flush_task
                except Exception:
                    logger.exception("Failed flushing buffered deltas for run %s", handle.run_id)
                try:
                    finalize_task = asyncio.create_task(
                        self._finalize_run_record(handle, final_status)
                    )
                    while not finalize_task.done():
                        try:
                            await asyncio.shield(finalize_task)
                        except asyncio.CancelledError:
                            continue
                    await finalize_task
                except Exception:
                    logger.exception("Failed finalizing run record %s", handle.run_id)
                finally:
                    self._finish_local_handle(handle)

        try:
            handle.task = asyncio.create_task(_guarded_runner(), name=f"workspace-run-{thread_id}")
            handle.heartbeat_task = asyncio.create_task(
                self._heartbeat_and_cancel_watch(handle),
                name=f"workspace-hb-{run_id}",
            )
        except BaseException:
            self._finish_local_handle(handle)
            await asyncio.shield(self._finalize_run_record(handle, "failed"))
            await sub.close()
            raise

        return handle, sub

    def _finish_local_handle(self, handle: ThreadRunHandle) -> None:
        if handle.finished:
            return
        handle.finished = True
        # 句柄由本模块运行态协调器统一收尾，需要取消其内部刷盘定时器
        handle._cancel_flush_timer()  # pyright: ignore[reportPrivateUsage]
        hb = handle.heartbeat_task
        if hb is not None and hb is not asyncio.current_task() and not hb.done():
            hb.cancel()
        if self._local_runs.get(handle.thread_id) is handle:
            self._local_runs.pop(handle.thread_id, None)
        if self._local_runs_by_id.get(handle.run_id) is handle:
            self._local_runs_by_id.pop(handle.run_id, None)
        handle.completed_event.set()
        self._waiters.notify(handle.run_id)

    def _build_static_subscription(
        self,
        *,
        run_id: str,
        thread_id: str,
        envelopes: list[RunStreamEnvelope],
    ) -> RunSubscription:
        async def _close() -> None:
            return None

        async def _iter() -> AsyncIterator[RunStreamEnvelope]:
            for env in envelopes:
                yield env

        return RunSubscription(
            run_id=run_id,
            thread_id=thread_id,
            stream=_iter(),
            on_close=_close,
        )

    async def subscribe(
        self,
        *,
        thread_id: str,
        staff_id: str,
        after_seq: int | None = None,
        last_event_id: str | None = None,
        include_terminal: bool = False,
    ) -> RunSubscription:
        now = self._clock()
        async with self._session_factory() as session:
            active_row = (
                await session.execute(
                    select(ActiveThreadRunRecord)
                    .where(
                        ActiveThreadRunRecord.thread_id == thread_id,
                        ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                        or_(
                            ActiveThreadRunRecord.status != "reserved",
                            ActiveThreadRunRecord.reserved_until.is_(None),
                            ActiveThreadRunRecord.reserved_until > now,
                        ),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if active_row is not None:
                if active_row.staff_id != staff_id:
                    raise AuthorizationError("无权订阅其他员工的后台运行任务")
                cursor = resolve_run_stream_after_seq(
                    target_run_id=active_row.run_id,
                    last_event_id=last_event_id,
                    after_seq_param=after_seq,
                )
                return self._build_subscription(
                    run_id=active_row.run_id,
                    thread_id=thread_id,
                    after_seq=cursor,
                )

            if not include_terminal:
                raise EntityNotFoundError("当前会话没有正在运行的后台任务")

            latest_row = (
                await session.execute(
                    select(ActiveThreadRunRecord)
                    .where(ActiveThreadRunRecord.thread_id == thread_id)
                    .order_by(ActiveThreadRunRecord.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_row is None:
                raise EntityNotFoundError("当前会话没有正在运行的后台任务")
            if latest_row.staff_id != staff_id:
                raise AuthorizationError("无权订阅其他员工的后台运行任务")

            finished_at = latest_row.finished_at or latest_row.updated_at
            if (now - finished_at).total_seconds() > self._event_retention_seconds:
                raise EntityNotFoundError("当前会话没有正在运行的后台任务")

            all_rows = (
                (
                    await session.execute(
                        select(RunStreamEventRecord)
                        .where(RunStreamEventRecord.run_id == latest_row.run_id)
                        .order_by(RunStreamEventRecord.seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            if not all_rows:
                raise EntityNotFoundError("当前会话没有正在运行的后台任务")

            all_envelopes = [
                RunStreamEnvelope(
                    run_id=r.run_id,
                    seq=r.seq,
                    event_type=r.event_type,  # type: ignore[arg-type]
                    payload=dict(r.payload_json),
                )
                for r in all_rows
            ]

        cursor, has_explicit = _resolve_cursor_state(
            target_run_id=latest_row.run_id,
            last_event_id=last_event_id,
            after_seq_param=after_seq,
        )
        if has_explicit:
            pending = [env for env in all_envelopes if env.seq > cursor]
            return self._build_static_subscription(
                run_id=latest_row.run_id,
                thread_id=thread_id,
                envelopes=pending,
            )

        terminals = [env for env in all_envelopes if env.event_type in TERMINAL_EVENT_TYPES]
        selected = [terminals[-1]] if terminals else all_envelopes
        return self._build_static_subscription(
            run_id=latest_row.run_id,
            thread_id=thread_id,
            envelopes=selected,
        )

    async def get_latest_run_snapshot(self, *, thread_id: str) -> RunLeaseSnapshot | None:
        """查询指定会话最近一次运行租约快照（供 T3 保留期终态回放与 T5 巡检复用）。"""
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(ActiveThreadRunRecord)
                    .where(ActiveThreadRunRecord.thread_id == thread_id)
                    .order_by(ActiveThreadRunRecord.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if row is None:
            return None
        return RunLeaseSnapshot(
            run_id=row.run_id,
            thread_id=row.thread_id,
            staff_id=row.staff_id,
            worker_id=row.worker_id,
            status=row.status,  # type: ignore[arg-type]
            cancel_requested=bool(row.cancel_requested),
            heartbeat_at=row.heartbeat_at,
            reserved_until=row.reserved_until,
            created_at=row.created_at,
            updated_at=row.updated_at,
            finished_at=row.finished_at,
        )

    async def read_events_after(
        self,
        *,
        run_id: str,
        after_seq: int = 0,
    ) -> list[RunStreamEnvelope]:
        """按序号增量读取指定运行的持久化脱敏事件（供 T3 `Last-Event-ID` 复用）。"""
        envelopes, _ = await self._fetch_events_after(run_id=run_id, after_seq=after_seq)
        return envelopes

    async def _persist_ai_message_if_missing(
        self,
        session: AsyncSession,
        *,
        thread_id: str,
        user_message_id: str | None,
        content: str,
        trace_json: dict[str, Any] | None,
        now: datetime,
    ) -> WorkThread | None:
        """在会话行锁下幂等补写缺失的 AI 消息，并返回锁定的 WorkThread。"""
        wt = (
            await session.execute(
                select(WorkThread).where(WorkThread.id == thread_id).with_for_update()
            )
        ).scalar_one_or_none()
        if wt is None:
            return None
        already_replied = False
        if user_message_id:
            user_msg_ts = (
                await session.execute(
                    select(WorkThreadMessage.created_at).where(
                        WorkThreadMessage.id == user_message_id
                    )
                )
            ).scalar_one_or_none()
            if user_msg_ts is not None:
                existing_ai = (
                    await session.execute(
                        select(WorkThreadMessage.id)
                        .where(
                            WorkThreadMessage.thread_id == thread_id,
                            WorkThreadMessage.sender_type == "ai",
                            WorkThreadMessage.created_at >= user_msg_ts,
                        )
                        .limit(1)
                    )
                ).first()
                already_replied = existing_ai is not None
        if not already_replied:
            wt.updated_at = now
            session.add(
                WorkThreadMessage(
                    id=f"WTM-{uuid.uuid4().hex[:12]}",
                    thread_id=thread_id,
                    sender_type="ai",
                    sender_name="Wings 助手",
                    content=content,
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    trace_json=trace_json,
                    created_at=now,
                )
            )
        return wt

    async def _reclaim_dead_run(
        self,
        *,
        run_id: str,
        thread_id: str,
        force_stopped: bool = False,
        on_orphan_reclaimed: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> TraceFinishReason | None:
        """在宿主心跳超时判定死亡时，原子认领租约并提取脱敏进度固化终态与审计事件。"""
        now = self._clock()
        cutoff = now - timedelta(seconds=self._heartbeat_timeout_seconds)
        final_reason: TraceFinishReason | None = None

        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(ActiveThreadRunRecord)
                    .where(
                        ActiveThreadRunRecord.run_id == run_id,
                        ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                        ActiveThreadRunRecord.heartbeat_at <= cutoff,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None

            is_stopped = force_stopped or bool(row.cancel_requested)
            final_reason = "stopped" if is_stopped else "worker_crashed"
            dead_worker_id = row.worker_id
            owner_staff_id = row.staff_id
            original_heartbeat_at = row.heartbeat_at

            if on_orphan_reclaimed is None:
                row.status = final_reason
                if is_stopped:
                    row.cancel_requested = True
                row.updated_at = now
                row.finished_at = now
            else:
                # 带回调路径先以 cancelling 认领并续新心跳，避免事务外构建快照时订阅者漏收 done
                row.worker_id = self._worker_id
                row.status = "cancelling"
                row.cancel_requested = True
                row.heartbeat_at = now
                row.updated_at = now

            event_rows = (
                (
                    await session.execute(
                        select(RunStreamEventRecord)
                        .where(RunStreamEventRecord.run_id == run_id)
                        .order_by(RunStreamEventRecord.seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            envelopes = [
                RunStreamEnvelope(
                    run_id=r.run_id,
                    seq=r.seq,
                    event_type=r.event_type,  # type: ignore[arg-type]
                    payload=dict(r.payload_json),
                )
                for r in event_rows
            ]
            has_partial_text = any(
                env.event_type == "delta" and bool(str(env.payload.get("text") or "").strip())
                for env in envelopes
            )
            raw_known = (row.metadata_json or {}).get("known_names")
            known_names = (
                tuple(str(n) for n in cast(list[object], raw_known) if isinstance(n, str))
                if isinstance(raw_known, list)
                else ()
            )
            partial_text, trace_json = extract_progress_from_events(
                envelopes,
                started_at=row.created_at,
                finished_at=now,
                finish_reason=final_reason,
                known_names=known_names,
            )

            wt = await self._persist_ai_message_if_missing(
                session,
                thread_id=thread_id,
                user_message_id=row.user_message_id,
                content=partial_text,
                trace_json=trace_json,
                now=now,
            )

            # 仅崩溃中断（非人工显式停止）追加不可变审计事件留痕，且与租约回收同事务幂等落盘
            if final_reason == "worker_crashed":
                if wt is not None and wt.entity_type and wt.entity_id:
                    audit_entity_type = wt.entity_type
                    audit_entity_id = wt.entity_id
                else:
                    audit_entity_type = "WorkThread"
                    audit_entity_id = wt.id if wt is not None else thread_id
                step_count = len((trace_json or {}).get("steps") or [])
                await DeliveryAuditRepository().append_audit_event(
                    session,
                    entity_type=audit_entity_type,
                    entity_id=audit_entity_id,
                    turn_no=0,
                    event_type="run_worker_crashed",
                    actor_role=None,
                    high_signal_tag="worker_crashed",
                    payload={
                        "run_id": run_id,
                        "thread_id": thread_id,
                        "staff_id": owner_staff_id,
                        "dead_worker_id": dead_worker_id,
                        "finish_reason": "worker_crashed",
                        "heartbeat_at": original_heartbeat_at.isoformat(),
                        "reclaimed_at": now.isoformat(),
                        "reclaimed_by_worker_id": self._worker_id,
                        "has_partial_text": has_partial_text,
                        "step_count": step_count,
                    },
                    idempotency_key=IdempotencyKey(
                        entity_type=audit_entity_type,
                        entity_id=audit_entity_id,
                        turn_no=0,
                        action_type=f"worker_crashed_{run_id}",
                    ),
                    known_names=known_names,
                    created_at=now,
                )

            # 无回调路径在同一事务内原子写入终态与 done 事件，避免订阅者在双事务间隙漏收结束帧
            if on_orphan_reclaimed is None:
                default_done_payload: dict[str, Any] = {
                    "type": "done",
                    "stopped": final_reason == "stopped",
                    "finish_reason": final_reason,
                    "thread_id": thread_id,
                }
                if final_reason != "stopped":
                    default_done_payload["interrupted"] = True
                await self._insert_event_in_tx(
                    session,
                    run_id=run_id,
                    thread_id=thread_id,
                    event_type="done",
                    payload=default_done_payload,
                    now=now,
                )

        if on_orphan_reclaimed is None:
            self._waiters.notify(run_id)
            return final_reason

        # 事务外构建携带最新会话快照的 done 事件，随后与终态切换同事务原子提交
        done_payload: dict[str, Any] | None = None
        try:
            with contextlib.suppress(Exception):
                done_payload = await on_orphan_reclaimed(run_id)
            if done_payload is None:
                done_payload = {
                    "type": "done",
                    "stopped": final_reason == "stopped",
                    "finish_reason": final_reason,
                    "thread_id": thread_id,
                }
                if final_reason != "stopped":
                    done_payload["interrupted"] = True
            else:
                done_payload = dict(done_payload)
                thread_dict = done_payload.get("thread")
                if isinstance(thread_dict, dict):
                    normalized_thread = dict(cast(dict[str, Any], thread_dict))
                    normalized_thread["is_running"] = False
                    normalized_thread["run_status"] = "idle"
                    done_payload["thread"] = normalized_thread
        finally:
            if done_payload is None:
                done_payload = {
                    "type": "done",
                    "stopped": final_reason == "stopped",
                    "finish_reason": final_reason,
                    "thread_id": thread_id,
                }
                if final_reason != "stopped":
                    done_payload["interrupted"] = True
            async with self._session_factory() as session, session.begin():
                row_to_close = (
                    await session.execute(
                        select(ActiveThreadRunRecord)
                        .where(ActiveThreadRunRecord.run_id == run_id)
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if row_to_close is not None and row_to_close.status in ACTIVE_RUN_STATUSES:
                    row_to_close.status = final_reason
                    if is_stopped:
                        row_to_close.cancel_requested = True
                    row_to_close.updated_at = now
                    row_to_close.finished_at = now
                    await self._insert_event_in_tx(
                        session,
                        run_id=run_id,
                        thread_id=thread_id,
                        event_type="done",
                        payload=done_payload,
                        now=now,
                    )
            self._waiters.notify(run_id)
        return final_reason

    async def reclaim_orphan_runs(self) -> OrphanSweepReport:
        """扫描过期 `reserved` 行与心跳超时的活跃租约，原子回收并记录审计事件。"""
        now = self._clock()
        cutoff = now - timedelta(seconds=self._heartbeat_timeout_seconds)

        # 步骤 1：清理超时未启动的预占槽位（reserved -> failed）
        expired_reserved = 0
        async with self._session_factory() as session, session.begin():
            expired_result = await session.execute(
                update(ActiveThreadRunRecord)
                .where(
                    ActiveThreadRunRecord.status == "reserved",
                    ActiveThreadRunRecord.reserved_until.is_not(None),
                    ActiveThreadRunRecord.reserved_until <= now,
                )
                .values(status="failed", updated_at=now, finished_at=now)
                .returning(ActiveThreadRunRecord.run_id)
            )
            expired_reserved = len(expired_result.all())

        # 步骤 2：找出全部心跳超时的 running / cancelling 孤儿租约
        async with self._session_factory() as session:
            candidates = (
                await session.execute(
                    select(
                        ActiveThreadRunRecord.run_id,
                        ActiveThreadRunRecord.thread_id,
                    )
                    .where(
                        ActiveThreadRunRecord.status.in_(("running", "cancelling")),
                        ActiveThreadRunRecord.heartbeat_at <= cutoff,
                    )
                    .order_by(ActiveThreadRunRecord.heartbeat_at.asc())
                )
            ).all()

        reclaimed_crashed = 0
        reclaimed_stopped = 0
        reclaimed_ids: list[str] = []
        for run_id, thread_id in candidates:
            try:
                outcome = await self._reclaim_dead_run(
                    run_id=str(run_id),
                    thread_id=str(thread_id),
                    force_stopped=False,
                )
            except Exception:
                logger.exception(
                    "Failed to reclaim orphan run run_id=%s thread_id=%s",
                    run_id,
                    thread_id,
                )
                continue
            if outcome == "worker_crashed":
                reclaimed_crashed += 1
                reclaimed_ids.append(str(run_id))
            elif outcome == "stopped":
                reclaimed_stopped += 1
                reclaimed_ids.append(str(run_id))

        if expired_reserved or reclaimed_crashed or reclaimed_stopped:
            logger.warning(
                "orphan_run_sweep_completed expired_reserved=%d reclaimed_crashed=%d "
                "reclaimed_stopped=%d worker=%s",
                expired_reserved,
                reclaimed_crashed,
                reclaimed_stopped,
                self._worker_id,
            )
        return OrphanSweepReport(
            expired_reserved=expired_reserved,
            reclaimed_crashed=reclaimed_crashed,
            reclaimed_stopped=reclaimed_stopped,
            reclaimed_run_ids=tuple(reclaimed_ids),
        )

    async def request_stop(
        self,
        *,
        thread_id: str,
        staff_id: str,
        timeout_seconds: float | None = None,
        on_orphan_reclaimed: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> bool:
        effective_timeout = (
            self._stop_wait_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        now = self._clock()
        heartbeat_cutoff = now - timedelta(seconds=self._heartbeat_timeout_seconds)
        is_dead_host = False

        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(ActiveThreadRunRecord)
                    .where(
                        ActiveThreadRunRecord.thread_id == thread_id,
                        ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                    )
                    .with_for_update()
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is None:
                return False
            if row.staff_id != staff_id:
                raise AuthorizationError("无权停止其他员工的后台运行任务")
            run_id = row.run_id
            local_handle = self._local_runs_by_id.get(run_id)
            if (local_handle is None or local_handle.finished) and (
                row.heartbeat_at <= heartbeat_cutoff
            ):
                is_dead_host = True
            else:
                await session.execute(
                    update(ActiveThreadRunRecord)
                    .where(
                        and_(
                            ActiveThreadRunRecord.run_id == run_id,
                            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                        )
                    )
                    .values(
                        cancel_requested=True,
                        status=case(
                            (ActiveThreadRunRecord.status == "running", "cancelling"),
                            else_=ActiveThreadRunRecord.status,
                        ),
                        updated_at=now,
                    )
                )
                await session.execute(
                    text("SELECT pg_notify(:channel, :payload)"),
                    {
                        "channel": RUN_CANCEL_NOTIFY_CHANNEL,
                        "payload": build_cancel_notify_payload(run_id),
                    },
                )

        if is_dead_host:
            reclaimed = await self._reclaim_dead_run(
                run_id=run_id,
                thread_id=thread_id,
                force_stopped=True,
                on_orphan_reclaimed=on_orphan_reclaimed,
            )
            if reclaimed is not None:
                return True
            # 若回收返回 None，可能是原宿主刚续新心跳或被并发终结，需复核真实状态并补发取消信号
            recheck_now = self._clock()
            async with self._session_factory() as session, session.begin():
                live_row = (
                    await session.execute(
                        select(ActiveThreadRunRecord)
                        .where(ActiveThreadRunRecord.run_id == run_id)
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if live_row is None or live_row.status not in ACTIVE_RUN_STATUSES:
                    return True
                await session.execute(
                    update(ActiveThreadRunRecord)
                    .where(
                        and_(
                            ActiveThreadRunRecord.run_id == run_id,
                            ActiveThreadRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                        )
                    )
                    .values(
                        cancel_requested=True,
                        status=case(
                            (ActiveThreadRunRecord.status == "running", "cancelling"),
                            else_=ActiveThreadRunRecord.status,
                        ),
                        updated_at=recheck_now,
                    )
                )
                await session.execute(
                    text("SELECT pg_notify(:channel, :payload)"),
                    {
                        "channel": RUN_CANCEL_NOTIFY_CHANNEL,
                        "payload": build_cancel_notify_payload(run_id),
                    },
                )

        local_handle = self._local_runs_by_id.get(run_id)
        if local_handle is not None and not local_handle.finished:
            already_stopping = local_handle.stop_requested
            local_handle.stop_requested = True
            local_handle.terminal_status = "stopped"
            if (
                not already_stopping
                and local_handle.task is not None
                and not local_handle.task.done()
            ):
                local_handle.task.cancel()
            try:
                await asyncio.wait_for(
                    local_handle.completed_event.wait(), timeout=effective_timeout
                )
            except TimeoutError:
                logger.warning(
                    "Timed out waiting %.1fs for local stopped run %s to finish persisting",
                    effective_timeout,
                    thread_id,
                )
            return True

        # 跨 Worker 等待宿主 Worker 完成取消落盘（LISTEN 唤醒 + 500ms 轮询兜底）
        deadline = asyncio.get_running_loop().time() + effective_timeout
        wait_evt = self._waiters.register(run_id)
        try:
            while True:
                async with self._session_factory() as session:
                    state_row = (
                        await session.execute(
                            select(
                                ActiveThreadRunRecord.status,
                                ActiveThreadRunRecord.heartbeat_at,
                            ).where(ActiveThreadRunRecord.run_id == run_id)
                        )
                    ).first()
                if state_row is None or state_row[0] not in ACTIVE_RUN_STATUSES:
                    return True
                check_cutoff = self._clock() - timedelta(seconds=self._heartbeat_timeout_seconds)
                if state_row[1] <= check_cutoff:
                    reclaimed = await self._reclaim_dead_run(
                        run_id=run_id,
                        thread_id=thread_id,
                        force_stopped=True,
                        on_orphan_reclaimed=on_orphan_reclaimed,
                    )
                    if reclaimed is not None:
                        return True
                    continue
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    logger.warning(
                        "Timed out waiting %.1fs for remote stopped run %s (run_id=%s)",
                        effective_timeout,
                        thread_id,
                        run_id,
                    )
                    return True
                wait_evt.clear()
                wait_timeout = min(remaining, self._listen_poll_interval_seconds)
                try:
                    await asyncio.wait_for(wait_evt.wait(), timeout=wait_timeout)
                except TimeoutError:
                    continue
        finally:
            self._waiters.unregister(run_id, wait_evt)

    async def _persist_missing_interrupted_message_and_done(
        self,
        *,
        handle: ThreadRunHandle,
        finish_reason: TraceFinishReason,
    ) -> None:
        """排水超窗但业务协程未完成自行收尾时，幂等固化脱敏进度与终态 `done` 事件。"""
        now = self._clock()
        should_emit_done = False
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(ActiveThreadRunRecord)
                    .where(ActiveThreadRunRecord.run_id == handle.run_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is not None and row.status in ACTIVE_RUN_STATUSES:
                row.status = finish_reason
                row.updated_at = now
                row.finished_at = now

            event_rows = (
                (
                    await session.execute(
                        select(RunStreamEventRecord)
                        .where(RunStreamEventRecord.run_id == handle.run_id)
                        .order_by(RunStreamEventRecord.seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            has_terminal = any(r.event_type in TERMINAL_EVENT_TYPES for r in event_rows)
            if not has_terminal:
                should_emit_done = True
                envelopes = [
                    RunStreamEnvelope(
                        run_id=r.run_id,
                        seq=r.seq,
                        event_type=r.event_type,  # type: ignore[arg-type]
                        payload=dict(r.payload_json),
                    )
                    for r in event_rows
                ]
                started_at = row.created_at if row is not None else handle.started_at
                partial_text, trace_json = extract_progress_from_events(
                    envelopes,
                    started_at=started_at,
                    finished_at=now,
                    finish_reason=finish_reason,
                    known_names=handle.known_names,
                )
                if not partial_text:
                    partial_text = placeholder_for_finish_reason(finish_reason)
                await self._persist_ai_message_if_missing(
                    session,
                    thread_id=handle.thread_id,
                    user_message_id=handle.user_message_id,
                    content=partial_text,
                    trace_json=trace_json,
                    now=now,
                )
                done_payload: dict[str, Any] = {
                    "type": "done",
                    "stopped": finish_reason == "stopped",
                    "finish_reason": finish_reason,
                    "thread_id": handle.thread_id,
                }
                if finish_reason != "stopped":
                    done_payload["interrupted"] = True
                await self._insert_event_in_tx(
                    session,
                    run_id=handle.run_id,
                    thread_id=handle.thread_id,
                    event_type="done",
                    payload=done_payload,
                    now=now,
                )
        if should_emit_done:
            self._waiters.notify(handle.run_id)

    async def drain_or_cancel(
        self, *, timeout_seconds: float = DEFAULT_DRAIN_GRACE_SECONDS
    ) -> None:
        active_handles = list(self._local_runs.values())
        if not active_handles:
            return
        pending = {
            handle.task
            for handle in active_handles
            if handle.task is not None and not handle.task.done()
        }
        # 阶段 1：宽限期内优先等待本地活跃运行自然收尾并正常落盘 completed
        if pending and timeout_seconds > 0:
            _done, pending = await asyncio.wait(pending, timeout=timeout_seconds)

        # 阶段 2：宽限期届满仍未结束的运行执行协作取消，等待落盘 interrupted_by_restart
        cancelled_handles: list[ThreadRunHandle] = []
        if pending:
            cancelled_handles = [
                handle
                for handle in active_handles
                if handle.task in pending and not handle.finished
            ]
            for handle in cancelled_handles:
                already_stopping = handle.stop_requested
                handle.stop_requested = False
                handle.draining_cancelled = True
                handle.terminal_status = "interrupted_by_restart"
                if (
                    not already_stopping
                    and handle.task is not None
                    and not handle.task.done()
                ):
                    handle.task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True),
                    timeout=_DRAIN_CANCEL_CLEANUP_SECONDS,
                )
            except TimeoutError:
                logger.warning("Timed out draining %d postgres workspace runs", len(pending))

        for handle in cancelled_handles:
            with contextlib.suppress(Exception):
                await asyncio.shield(handle.flush_deltas())
            if not handle.finished:
                await self._persist_missing_interrupted_message_and_done(
                    handle=handle,
                    finish_reason="interrupted_by_restart",
                )
                self._finish_local_handle(handle)
            else:
                # 若业务协程未自行写入终态 done 事件（如离线测试简易协程），在此兜底补齐
                await self._persist_missing_interrupted_message_and_done(
                    handle=handle,
                    finish_reason="interrupted_by_restart",
                )
