"""平台统一后台作业队列、单活周期调度与 CPU 子进程池导出入口（ADR-0016）。"""

from wings.platform.jobs.cpu_pool import DEFAULT_CPU_POOL_MAX_WORKERS, CpuSubprocessPool
from wings.platform.jobs.models import PlatformBackgroundJob
from wings.platform.jobs.queue import BackgroundJobQueue
from wings.platform.jobs.scheduler import (
    DEFAULT_PERIODIC_SCHEDULER_LOCK_ID,
    DEFAULT_SCHEDULER_POLL_INTERVAL_SECONDS,
    SingleLeaderPeriodicScheduler,
)
from wings.platform.jobs.types import (
    DEFAULT_BACKOFF_BASE_SECONDS,
    DEFAULT_BACKOFF_MAX_SECONDS,
    DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    DEFAULT_LEASE_SECONDS,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_POLL_INTERVAL_SECONDS,
    BackgroundJob,
    ClockFn,
    DeadLetterCallback,
    DeadLetterEvent,
    JobHandler,
    JobStatus,
    PeriodicTaskHandler,
    compute_backoff_seconds,
    default_utc_clock,
)

__all__ = [
    "DEFAULT_BACKOFF_BASE_SECONDS",
    "DEFAULT_BACKOFF_MAX_SECONDS",
    "DEFAULT_CPU_POOL_MAX_WORKERS",
    "DEFAULT_HEARTBEAT_INTERVAL_SECONDS",
    "DEFAULT_LEASE_SECONDS",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_PERIODIC_SCHEDULER_LOCK_ID",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_SCHEDULER_POLL_INTERVAL_SECONDS",
    "BackgroundJob",
    "BackgroundJobQueue",
    "ClockFn",
    "CpuSubprocessPool",
    "DeadLetterCallback",
    "DeadLetterEvent",
    "JobHandler",
    "JobStatus",
    "PeriodicTaskHandler",
    "PlatformBackgroundJob",
    "SingleLeaderPeriodicScheduler",
    "compute_backoff_seconds",
    "default_utc_clock",
]
