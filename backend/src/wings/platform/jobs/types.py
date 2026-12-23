"""后台作业队列共享类型、回调协议与退避计算辅助函数（ADR-0016）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

JobStatus = Literal["pending", "running", "completed", "dead_letter"]
ClockFn = Callable[[], datetime]

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_LEASE_SECONDS = 60.0
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 15.0
DEFAULT_BACKOFF_BASE_SECONDS = 5.0
DEFAULT_BACKOFF_MAX_SECONDS = 300.0
DEFAULT_POLL_INTERVAL_SECONDS = 0.5


def default_utc_clock() -> datetime:
    """返回当前 UTC 时间（tz-aware）。"""
    return datetime.now(UTC)


def compute_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
    max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
) -> float:
    """计算第 `attempt` 次失败后的指数退避延迟秒数。"""
    exponent = max(0, attempt - 1)
    return float(min(max_seconds, base_seconds * (2**exponent)))


@dataclass(frozen=True)
class BackgroundJob:
    """不可变后台作业快照视图。"""

    id: str
    job_type: str
    idempotency_key: str | None
    payload: Mapping[str, Any]
    status: JobStatus
    attempts: int
    max_attempts: int
    available_at: datetime
    worker_id: str | None
    locked_at: datetime | None
    heartbeat_at: datetime | None
    lease_expires_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    completed_at: datetime | None
    dead_lettered_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DeadLetterEvent:
    """作业超过最大重试次数进入死信队列时发布的事件载荷。"""

    job: BackgroundJob
    error: str
    occurred_at: datetime


JobHandler = Callable[[BackgroundJob], Awaitable[None]]
DeadLetterCallback = Callable[[DeadLetterEvent], Awaitable[None] | None]
PeriodicTaskHandler = Callable[[], Awaitable[Any]]
