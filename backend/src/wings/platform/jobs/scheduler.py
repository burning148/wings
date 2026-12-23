"""基于 PostgreSQL 咨询锁的单活周期任务调度器（ADR-0016）。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg

from wings.platform.agent_runtime.checkpointer import to_libpq_dsn
from wings.platform.jobs.types import ClockFn, PeriodicTaskHandler, default_utc_clock

logger = logging.getLogger(__name__)

# 与 bootstrap.py 中 ALEMBIC_MIGRATION_LOCK_ID (7_914_623_001) 显式错开
DEFAULT_PERIODIC_SCHEDULER_LOCK_ID: int = 7_914_623_002
DEFAULT_SCHEDULER_POLL_INTERVAL_SECONDS: float = 5.0


@dataclass
class _RegisteredPeriodicTask:
    name: str
    interval_seconds: float
    handler: PeriodicTaskHandler
    next_run_at: datetime | None


class SingleLeaderPeriodicScheduler:
    """多 Worker 部署下的 PostgreSQL 咨询锁单活周期调度器。

    每个节点定期尝试非阻塞 `pg_try_advisory_lock`：仅持有锁的单一主节点会按间隔
    执行已注册周期任务（供 T5 孤儿运行回收、T6 TTL 清理、ADR-0011/0014/0015 直接注册）；
    主节点停止或连接断开后，备用节点在下一轮探测自动接管。
    """

    def __init__(
        self,
        *,
        database_url: str,
        lock_id: int = DEFAULT_PERIODIC_SCHEDULER_LOCK_ID,
        clock: ClockFn = default_utc_clock,
        poll_interval_seconds: float = DEFAULT_SCHEDULER_POLL_INTERVAL_SECONDS,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be positive")
        self._libpq_dsn = to_libpq_dsn(database_url)
        self._lock_id = lock_id
        self._clock = clock
        self._poll_interval_seconds = poll_interval_seconds

        self._tasks: dict[str, _RegisteredPeriodicTask] = {}
        self._conn: psycopg.AsyncConnection[tuple[Any, ...]] | None = None
        self._is_leader = False
        self._lock_guard = asyncio.Lock()
        self._stop_event: asyncio.Event | None = None
        self._loop_task: asyncio.Task[None] | None = None

    @property
    def is_leader(self) -> bool:
        """当前调度器实例是否持有主节点咨询锁。"""
        return self._is_leader

    @property
    def lock_id(self) -> int:
        """当前调度器使用的 PostgreSQL 咨询锁 ID。"""
        return self._lock_id

    @property
    def registered_task_names(self) -> tuple[str, ...]:
        """返回已注册的周期任务名称列表。"""
        return tuple(self._tasks.keys())

    def register(
        self,
        name: str,
        *,
        interval_seconds: float,
        handler: PeriodicTaskHandler,
        run_immediately: bool = False,
    ) -> None:
        """注册周期任务；重复注册同名任务将覆盖既有定义。"""
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValueError("periodic task name must be non-empty")
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")

        now = self._clock()
        next_run_at = now if run_immediately else now + timedelta(seconds=interval_seconds)
        self._tasks[cleaned_name] = _RegisteredPeriodicTask(
            name=cleaned_name,
            interval_seconds=interval_seconds,
            handler=handler,
            next_run_at=next_run_at,
        )

    async def _ensure_leadership(self) -> bool:
        if self._conn is not None and self._is_leader:
            if self._conn.closed or self._conn.broken:
                await self._release_connection_locked()
            else:
                try:
                    await self._conn.execute("SELECT 1")
                    return True
                except Exception:
                    logger.warning(
                        "periodic_scheduler_leader_connection_lost lock_id=%d",
                        self._lock_id,
                    )
                    await self._release_connection_locked()

        if self._conn is None or self._conn.closed or self._conn.broken:
            self._conn = await psycopg.AsyncConnection.connect(
                self._libpq_dsn,
                autocommit=True,
            )

        cursor = await self._conn.execute(
            "SELECT pg_try_advisory_lock(%s)",
            (self._lock_id,),
        )
        row = await cursor.fetchone()
        acquired = bool(row[0]) if row is not None else False
        if acquired:
            self._is_leader = True
            logger.info("periodic_scheduler_leader_acquired lock_id=%d", self._lock_id)
            return True

        # 未抢到主锁时主动释放空闲连接，确保主节点全集群仅额外常驻 1 条咨询锁连接
        await self._release_connection_locked()
        return False

    async def _release_connection_locked(self) -> None:
        conn = self._conn
        was_leader = self._is_leader
        self._conn = None
        self._is_leader = False
        if conn is None:
            return
        try:
            if not conn.closed and not conn.broken and was_leader:
                await conn.execute("SELECT pg_advisory_unlock(%s)", (self._lock_id,))
        except Exception:
            logger.debug(
                "periodic_scheduler_unlock_ignored lock_id=%d",
                self._lock_id,
                exc_info=True,
            )
        finally:
            try:
                if not conn.closed:
                    await conn.close()
            except Exception:
                logger.debug("periodic_scheduler_conn_close_ignored", exc_info=True)

    async def run_once(self) -> bool:
        """执行单次选主探测；若为主节点则按顺序运行所有到期周期任务。"""
        async with self._lock_guard:
            is_leader = await self._ensure_leadership()
            if not is_leader:
                return False

            now = self._clock()
            due_tasks = [
                task
                for task in self._tasks.values()
                if task.next_run_at is None or task.next_run_at <= now
            ]
            for task in due_tasks:
                try:
                    await task.handler()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception(
                        "periodic_task_failed name=%s lock_id=%d",
                        task.name,
                        self._lock_id,
                    )
                finally:
                    task.next_run_at = self._clock() + timedelta(seconds=task.interval_seconds)
            return True

    async def start(self) -> None:
        """在当前事件循环中启动周期调度后台协程。"""
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._stop_event = asyncio.Event()
        self._loop_task = asyncio.create_task(
            self._scheduler_loop(),
            name=f"periodic-scheduler-{self._lock_id}",
        )

    async def _scheduler_loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "periodic_scheduler_tick_error lock_id=%d",
                    self._lock_id,
                )

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._poll_interval_seconds,
                )
            except TimeoutError:
                continue
            except asyncio.CancelledError:
                raise

    async def stop(self) -> None:
        """优雅停止周期调度器并立即释放主节点咨询锁，供备节点接管。"""
        if self._stop_event is not None:
            self._stop_event.set()
        loop_task = self._loop_task
        self._loop_task = None
        if loop_task is not None and not loop_task.done():
            loop_task.cancel()
            await asyncio.gather(loop_task, return_exceptions=True)
        self._stop_event = None
        async with self._lock_guard:
            await self._release_connection_locked()
