"""基于 PostgreSQL SKIP LOCKED 的持久化后台作业队列（ADR-0016）。"""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.jobs.models import PlatformBackgroundJob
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
    compute_backoff_seconds,
    default_utc_clock,
)

logger = logging.getLogger(__name__)

_MAX_ERROR_CHARS = 2000

_JOB_RETURNING_COLUMNS = """
    j.id,
    j.job_type,
    j.idempotency_key,
    j.payload,
    j.status,
    j.attempts,
    j.max_attempts,
    j.available_at,
    j.worker_id,
    j.locked_at,
    j.heartbeat_at,
    j.lease_expires_at,
    j.last_error,
    j.last_error_at,
    j.completed_at,
    j.dead_lettered_at,
    j.created_at,
    j.updated_at
"""


def _row_to_job(row: Any) -> BackgroundJob:
    return BackgroundJob(
        id=row["id"],
        job_type=row["job_type"],
        idempotency_key=row["idempotency_key"],
        payload=dict(row["payload"] or {}),
        status=row["status"],
        attempts=int(row["attempts"]),
        max_attempts=int(row["max_attempts"]),
        available_at=row["available_at"],
        worker_id=row["worker_id"],
        locked_at=row["locked_at"],
        heartbeat_at=row["heartbeat_at"],
        lease_expires_at=row["lease_expires_at"],
        last_error=row["last_error"],
        last_error_at=row["last_error_at"],
        completed_at=row["completed_at"],
        dead_lettered_at=row["dead_lettered_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _orm_to_job(model: PlatformBackgroundJob) -> BackgroundJob:
    return BackgroundJob(
        id=model.id,
        job_type=model.job_type,
        idempotency_key=model.idempotency_key,
        payload=dict(model.payload or {}),
        status=model.status,  # type: ignore[arg-type]
        attempts=model.attempts,
        max_attempts=model.max_attempts,
        available_at=model.available_at,
        worker_id=model.worker_id,
        locked_at=model.locked_at,
        heartbeat_at=model.heartbeat_at,
        lease_expires_at=model.lease_expires_at,
        last_error=model.last_error,
        last_error_at=model.last_error_at,
        completed_at=model.completed_at,
        dead_lettered_at=model.dead_lettered_at,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _truncate_error(error: str) -> str:
    cleaned = error.strip()
    if len(cleaned) <= _MAX_ERROR_CHARS:
        return cleaned
    return cleaned[: _MAX_ERROR_CHARS - 3] + "..."


class BackgroundJobQueue:
    """单库持久化后台作业队列深模块。

    封装入队幂等去重、多消费者 `SKIP LOCKED` 无重复抢占、执行租约心跳与围栏、
    失败指数退避重试、死信回调钩子与结构化告警，以及可选的进程内消费循环托管。
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        clock: ClockFn = default_utc_clock,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        heartbeat_interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        default_max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        concurrency: int = 4,
    ) -> None:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if heartbeat_interval_seconds <= 0:
            raise ValueError("heartbeat_interval_seconds must be positive")
        if default_max_attempts < 1:
            raise ValueError("default_max_attempts must be >= 1")
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")

        self._session_factory = session_factory
        self._clock = clock
        self._lease_seconds = lease_seconds
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._default_max_attempts = default_max_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._backoff_max_seconds = backoff_max_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._concurrency = concurrency

        self._handlers: dict[str, JobHandler] = {}
        self._dead_letter_hooks: dict[str, list[DeadLetterCallback]] = {}
        self._global_dead_letter_hooks: list[DeadLetterCallback] = []
        self._wakeup_event: asyncio.Event | None = None
        self._stop_event: asyncio.Event | None = None
        self._worker_tasks: list[asyncio.Task[None]] = []
        self._worker_id: str | None = None

    def register_handler(self, job_type: str, handler: JobHandler) -> None:
        """注册指定 `job_type` 的异步执行处理器。"""
        if not job_type.strip():
            raise ValueError("job_type must be non-empty")
        self._handlers[job_type] = handler

    def register_dead_letter_hook(
        self,
        callback: DeadLetterCallback,
        *,
        job_type: str | None = None,
    ) -> None:
        """注册死信回调钩子；未指定 `job_type` 时作为全局钩子接收全部死信事件。"""
        if job_type is None:
            self._global_dead_letter_hooks.append(callback)
        else:
            self._dead_letter_hooks.setdefault(job_type, []).append(callback)

    def notify_wakeup(self) -> None:
        """在同进程入队后即时唤醒消费循环，避免等待空轮询间隔。"""
        if self._wakeup_event is not None:
            self._wakeup_event.set()

    async def enqueue(
        self,
        job_type: str,
        payload: Mapping[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
        max_attempts: int | None = None,
        delay_seconds: float = 0.0,
    ) -> str:
        """入队一条持久化后台作业；若 `idempotency_key` 已存在则返回既有作业 ID。"""
        now = self._clock()
        available_at = now + timedelta(seconds=max(0.0, delay_seconds))
        resolved_max_attempts = (
            max_attempts if max_attempts is not None else self._default_max_attempts
        )
        if resolved_max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")

        job_id = f"JOB-{uuid.uuid4().hex[:16]}"
        values: dict[str, Any] = {
            "id": job_id,
            "job_type": job_type,
            "idempotency_key": idempotency_key,
            "payload": dict(payload or {}),
            "status": "pending",
            "attempts": 0,
            "max_attempts": resolved_max_attempts,
            "available_at": available_at,
            "created_at": now,
            "updated_at": now,
        }

        async with self._session_factory() as session, session.begin():
            stmt = pg_insert(PlatformBackgroundJob).values(**values)
            if idempotency_key is not None:
                stmt = stmt.on_conflict_do_nothing(index_elements=["idempotency_key"])
            inserted_id = (
                await session.execute(stmt.returning(PlatformBackgroundJob.id))
            ).scalar_one_or_none()
            if inserted_id is not None:
                result_id = inserted_id
            else:
                result_id = (
                    await session.execute(
                        select(PlatformBackgroundJob.id).where(
                            PlatformBackgroundJob.idempotency_key == idempotency_key
                        )
                    )
                ).scalar_one()

        self.notify_wakeup()
        return result_id

    async def get_job(self, job_id: str) -> BackgroundJob | None:
        """按 ID 查询作业快照。"""
        async with self._session_factory() as session:
            model = await session.get(PlatformBackgroundJob, job_id)
            return _orm_to_job(model) if model is not None else None

    async def claim_jobs(
        self,
        *,
        worker_id: str,
        batch_size: int = 1,
        lease_seconds: float | None = None,
    ) -> list[BackgroundJob]:
        """使用 `FOR UPDATE SKIP LOCKED` 原子回收超限过期作业并抢占可执行作业。"""
        if batch_size < 1:
            return []
        now = self._clock()
        effective_lease = lease_seconds if lease_seconds is not None else self._lease_seconds
        lease_expires_at = now + timedelta(seconds=effective_lease)

        expire_exhausted_sql = text(
            f"""
            WITH exhausted AS (
                SELECT id
                FROM public.platform_background_jobs
                WHERE status = 'running'
                  AND lease_expires_at IS NOT NULL
                  AND lease_expires_at <= :now
                  AND attempts >= max_attempts
                ORDER BY lease_expires_at ASC
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE public.platform_background_jobs AS j
            SET status = 'dead_letter',
                worker_id = NULL,
                lease_expires_at = NULL,
                last_error = COALESCE(j.last_error, :expired_error),
                last_error_at = :now,
                dead_lettered_at = :now,
                updated_at = :now
            FROM exhausted
            WHERE j.id = exhausted.id
            RETURNING {_JOB_RETURNING_COLUMNS}
            """
        )

        claim_sql = text(
            f"""
            WITH candidate AS (
                SELECT id
                FROM public.platform_background_jobs
                WHERE (status = 'pending' AND available_at <= :now)
                   OR (
                       status = 'running'
                       AND lease_expires_at IS NOT NULL
                       AND lease_expires_at <= :now
                       AND attempts < max_attempts
                   )
                ORDER BY available_at ASC, created_at ASC
                LIMIT :batch_size
                FOR UPDATE SKIP LOCKED
            )
            UPDATE public.platform_background_jobs AS j
            SET status = 'running',
                attempts = j.attempts + 1,
                worker_id = :worker_id,
                locked_at = :now,
                heartbeat_at = :now,
                lease_expires_at = :lease_expires_at,
                updated_at = :now
            FROM candidate
            WHERE j.id = candidate.id
            RETURNING {_JOB_RETURNING_COLUMNS}
            """
        )

        dead_letter_jobs: list[BackgroundJob] = []
        claimed_jobs: list[BackgroundJob] = []

        async with self._session_factory() as session, session.begin():
            exhausted_rows = (
                await session.execute(
                    expire_exhausted_sql,
                    {
                        "now": now,
                        "limit": max(batch_size, 10),
                        "expired_error": "lease expired after reaching max_attempts",
                    },
                )
            ).mappings()
            dead_letter_jobs = [_row_to_job(row) for row in exhausted_rows]

            rows = (
                await session.execute(
                    claim_sql,
                    {
                        "now": now,
                        "batch_size": batch_size,
                        "worker_id": worker_id,
                        "lease_expires_at": lease_expires_at,
                    },
                )
            ).mappings()
            claimed_jobs = [_row_to_job(row) for row in rows]

        for dead_job in dead_letter_jobs:
            await self._emit_dead_letter(
                dead_job,
                error=dead_job.last_error or "lease expired after reaching max_attempts",
                occurred_at=now,
            )

        return claimed_jobs

    async def renew_lease(
        self,
        job_id: str,
        *,
        worker_id: str,
        attempts: int,
        lease_seconds: float | None = None,
    ) -> bool:
        """为当前合法持有的执行中作业续期心跳；若已被其他 Worker 接管则返回 False。"""
        now = self._clock()
        effective_lease = lease_seconds if lease_seconds is not None else self._lease_seconds
        lease_expires_at = now + timedelta(seconds=effective_lease)

        stmt = (
            update(PlatformBackgroundJob)
            .where(
                PlatformBackgroundJob.id == job_id,
                PlatformBackgroundJob.status == "running",
                PlatformBackgroundJob.worker_id == worker_id,
                PlatformBackgroundJob.attempts == attempts,
            )
            .values(
                heartbeat_at=now,
                lease_expires_at=lease_expires_at,
                updated_at=now,
            )
            .returning(PlatformBackgroundJob.id)
        )

        async with self._session_factory() as session, session.begin():
            updated_id = (await session.execute(stmt)).scalar_one_or_none()
            return updated_id is not None

    async def mark_completed(
        self,
        job_id: str,
        *,
        worker_id: str,
        attempts: int,
    ) -> bool:
        """将当前合法持有的作业标记为 `completed`；围栏校验失败返回 False。"""
        now = self._clock()
        stmt = (
            update(PlatformBackgroundJob)
            .where(
                PlatformBackgroundJob.id == job_id,
                PlatformBackgroundJob.status == "running",
                PlatformBackgroundJob.worker_id == worker_id,
                PlatformBackgroundJob.attempts == attempts,
            )
            .values(
                status="completed",
                worker_id=None,
                lease_expires_at=None,
                completed_at=now,
                updated_at=now,
            )
            .returning(PlatformBackgroundJob.id)
        )

        async with self._session_factory() as session, session.begin():
            updated_id = (await session.execute(stmt)).scalar_one_or_none()
            return updated_id is not None

    async def mark_failed(
        self,
        job_id: str,
        *,
        worker_id: str,
        attempts: int,
        error: str,
    ) -> BackgroundJob | None:
        """记录作业失败并执行指数退避重试，达到 `max_attempts` 后转入 `dead_letter`。"""
        now = self._clock()
        truncated_error = _truncate_error(error)
        transitioned_job: BackgroundJob | None = None
        entered_dead_letter = False

        async with self._session_factory() as session, session.begin():
            model = (
                await session.execute(
                    select(PlatformBackgroundJob)
                    .where(
                        PlatformBackgroundJob.id == job_id,
                        PlatformBackgroundJob.status == "running",
                        PlatformBackgroundJob.worker_id == worker_id,
                        PlatformBackgroundJob.attempts == attempts,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if model is None:
                return None

            model.last_error = truncated_error
            model.last_error_at = now
            model.worker_id = None
            model.lease_expires_at = None
            model.updated_at = now

            if model.attempts >= model.max_attempts:
                model.status = "dead_letter"
                model.dead_lettered_at = now
                entered_dead_letter = True
            else:
                backoff_seconds = compute_backoff_seconds(
                    model.attempts,
                    base_seconds=self._backoff_base_seconds,
                    max_seconds=self._backoff_max_seconds,
                )
                model.status = "pending"
                model.available_at = now + timedelta(seconds=backoff_seconds)

            await session.flush()
            transitioned_job = _orm_to_job(model)

        if entered_dead_letter:
            await self._emit_dead_letter(
                transitioned_job,
                error=truncated_error,
                occurred_at=now,
            )

        return transitioned_job

    async def _emit_dead_letter(
        self,
        job: BackgroundJob,
        *,
        error: str,
        occurred_at: datetime,
    ) -> None:
        logger.error(
            "background_job_dead_letter job_id=%s job_type=%s attempts=%d/%d error=%s",
            job.id,
            job.job_type,
            job.attempts,
            job.max_attempts,
            error,
            extra={
                "job_id": job.id,
                "job_type": job.job_type,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "idempotency_key": job.idempotency_key,
                "error": error,
            },
        )
        event = DeadLetterEvent(job=job, error=error, occurred_at=occurred_at)
        callbacks = [
            *self._dead_letter_hooks.get(job.job_type, ()),
            *self._global_dead_letter_hooks,
        ]
        for callback in callbacks:
            try:
                result = callback(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception(
                    "dead_letter_hook_failed job_id=%s job_type=%s",
                    job.id,
                    job.job_type,
                )

    async def _heartbeat_loop(
        self,
        job: BackgroundJob,
        *,
        worker_id: str,
        handler_task: asyncio.Task[Any],
        on_lease_lost: Callable[[], None],
    ) -> None:
        max_consecutive_errors = max(
            1,
            int(self._lease_seconds // max(self._heartbeat_interval_seconds, 0.05)),
        )
        consecutive_errors = 0
        while True:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            if handler_task.done():
                return
            try:
                renewed = await self.renew_lease(
                    job.id,
                    worker_id=worker_id,
                    attempts=job.attempts,
                )
                consecutive_errors = 0
                if not renewed:
                    logger.warning(
                        "background_job_lease_lost job_id=%s worker_id=%s attempts=%d",
                        job.id,
                        worker_id,
                        job.attempts,
                    )
                    on_lease_lost()
                    if not handler_task.done():
                        handler_task.cancel()
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                consecutive_errors += 1
                logger.exception(
                    "background_job_heartbeat_error job_id=%s worker_id=%s consecutive=%d/%d",
                    job.id,
                    worker_id,
                    consecutive_errors,
                    max_consecutive_errors,
                )
                if consecutive_errors >= max_consecutive_errors:
                    on_lease_lost()
                    if not handler_task.done():
                        handler_task.cancel()
                    return

    async def _execute_job(self, job: BackgroundJob, *, worker_id: str) -> None:
        handler = self._handlers.get(job.job_type)
        if handler is None:
            await self.mark_failed(
                job.id,
                worker_id=worker_id,
                attempts=job.attempts,
                error=f"No handler registered for job_type={job.job_type!r}",
            )
            return

        lease_lost = False

        def _mark_lease_lost() -> None:
            nonlocal lease_lost
            lease_lost = True

        async def _run_handler() -> None:
            await handler(job)

        handler_task: asyncio.Task[None] = asyncio.create_task(
            _run_handler(),
            name=f"job-handler-{job.id}",
        )
        heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(
                job,
                worker_id=worker_id,
                handler_task=handler_task,
                on_lease_lost=_mark_lease_lost,
            ),
            name=f"job-heartbeat-{job.id}",
        )
        try:
            await handler_task
        except asyncio.CancelledError:
            if lease_lost:
                # 租约已丢失并由心跳主动取消当前 handler，静默退出避免双 Worker 竞态写状态
                return
            # 停机取消时不计为业务失败，仅取消 handler 并让租约到期或由后续策略回收
            handler_task.cancel()
            await asyncio.gather(handler_task, return_exceptions=True)
            raise
        except Exception as exc:
            if not lease_lost:
                await self.mark_failed(
                    job.id,
                    worker_id=worker_id,
                    attempts=job.attempts,
                    error=f"{type(exc).__name__}: {exc}",
                )
        else:
            if not lease_lost:
                await self.mark_completed(
                    job.id,
                    worker_id=worker_id,
                    attempts=job.attempts,
                )
        finally:
            if not handler_task.done():
                handler_task.cancel()
                await asyncio.gather(handler_task, return_exceptions=True)
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

    async def run_once(
        self,
        *,
        worker_id: str | None = None,
        batch_size: int = 1,
    ) -> int:
        """抢占并执行至多 `batch_size` 条到期作业，返回实际领取执行的作业数量。"""
        effective_worker_id = worker_id or self._worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        jobs = await self.claim_jobs(worker_id=effective_worker_id, batch_size=batch_size)
        if not jobs:
            return 0
        await asyncio.gather(
            *(self._execute_job(job, worker_id=effective_worker_id) for job in jobs)
        )
        return len(jobs)

    async def start(self, *, worker_id: str | None = None) -> None:
        """在当前事件循环中启动后台并发消费协程。"""
        if self._worker_tasks:
            return
        self._worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self._wakeup_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        for slot in range(self._concurrency):
            task = asyncio.create_task(
                self._consumer_loop(f"{self._worker_id}-{slot}"),
                name=f"bg-job-consumer-{slot}",
            )
            self._worker_tasks.append(task)

    async def _consumer_loop(self, slot_worker_id: str) -> None:
        assert self._stop_event is not None
        assert self._wakeup_event is not None
        while not self._stop_event.is_set():
            try:
                processed = await self.run_once(worker_id=slot_worker_id, batch_size=1)
                if processed > 0:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("background_job_consumer_error worker_id=%s", slot_worker_id)

            try:
                self._wakeup_event.clear()
                await asyncio.wait_for(
                    self._wait_stop_or_wakeup(),
                    timeout=self._poll_interval_seconds,
                )
            except TimeoutError:
                continue
            except asyncio.CancelledError:
                raise

    async def _wait_stop_or_wakeup(self) -> None:
        assert self._stop_event is not None
        assert self._wakeup_event is not None
        stop_wait = asyncio.create_task(self._stop_event.wait())
        wake_wait = asyncio.create_task(self._wakeup_event.wait())
        try:
            done, pending = await asyncio.wait(
                {stop_wait, wake_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            _ = done
        except asyncio.CancelledError:
            stop_wait.cancel()
            wake_wait.cancel()
            await asyncio.gather(stop_wait, wake_wait, return_exceptions=True)
            raise

    async def stop(self, *, grace_seconds: float = 25.0) -> None:
        """优雅停止消费循环：不再抢占新作业，等待在途任务于宽限期内收尾。"""
        if not self._worker_tasks:
            return
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wakeup_event is not None:
            self._wakeup_event.set()

        tasks = list(self._worker_tasks)
        self._worker_tasks.clear()
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=grace_seconds,
            )
        except TimeoutError:
            logger.warning(
                "background_job_shutdown_timeout grace_seconds=%.1f pending=%d",
                grace_seconds,
                sum(1 for t in tasks if not t.done()),
            )
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self._stop_event = None
            self._wakeup_event = None
