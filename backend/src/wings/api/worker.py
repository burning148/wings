"""专职后台 Worker 运行时入口（`--role=worker`，ADR-0016）。"""

from __future__ import annotations

import asyncio
import logging
import signal
import uuid
from collections.abc import Callable, Mapping

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from wings.api.config import AppSettings
from wings.api.registry import build_default_policy_gate, build_default_tool_registry
from wings.delivery_and_audit import (
    NoOpTelemetryExporter,
    OtlpTelemetryExporter,
    PostgresSpendReader,
    TelemetryExporter,
)
from wings.model_gateway import (
    LLMProviderAdapter,
    ModelGateway,
    ProviderName,
    SpendReader,
    validate_gateway_configuration,
)
from wings.platform.agent_runtime import (
    PromptRegistry,
    WorkflowDependencies,
    resolve_git_sha,
    run_ttl_cleanup_async,
)
from wings.platform.jobs import (
    BackgroundJobQueue,
    CpuSubprocessPool,
    SingleLeaderPeriodicScheduler,
)
from wings.platform.workspace import PostgresThreadRunRuntime, ThreadTitleService

logger = logging.getLogger(__name__)

WorkerConfigureHook = Callable[
    [BackgroundJobQueue, SingleLeaderPeriodicScheduler, CpuSubprocessPool],
    None,
]


def _install_signal_handlers(
    loop: asyncio.AbstractEventLoop,
    stop_event: asyncio.Event,
) -> list[int]:
    """注册 SIGTERM/SIGINT 优雅停机信号处理器，兼容 Linux 与 Windows 事件循环。"""
    registered: list[int] = []

    def _trigger_stop() -> None:
        if not stop_event.is_set():
            logger.info("worker_shutdown_signal_received")
            stop_event.set()

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, _trigger_stop)
            registered.append(sig)
        except (NotImplementedError, RuntimeError):
            try:
                signal.signal(sig, lambda _s, _f: loop.call_soon_threadsafe(_trigger_stop))
                registered.append(sig)
            except (ValueError, OSError):
                continue
    return registered


async def run_worker_runtime(
    settings: AppSettings,
    *,
    stop_event: asyncio.Event | None = None,
    configure_runtime: WorkerConfigureHook | None = None,
    validate_gateway_on_startup: bool = True,
    llm_adapters: Mapping[ProviderName, LLMProviderAdapter] | None = None,
    spend_reader: SpendReader | None = None,
    telemetry_exporter: TelemetryExporter | None = None,
    worker_id: str | None = None,
) -> None:
    """运行专职后台 Worker：消费作业队列与单活周期调度，不绑定业务 Web 流量。"""
    settings.validate_connection_pool_budget()
    gateway_settings = settings.to_model_gateway_settings()
    if validate_gateway_on_startup and llm_adapters is None:
        validate_gateway_configuration(gateway_settings)

    engine = create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    prompt_registry = PromptRegistry.load_from_dir(settings.config_dir / "prompts")
    git_sha = resolve_git_sha()
    resolved_telemetry: TelemetryExporter
    if telemetry_exporter is not None:
        resolved_telemetry = telemetry_exporter
    elif settings.otel_exporter_otlp_endpoint:
        resolved_telemetry = OtlpTelemetryExporter(endpoint=settings.otel_exporter_otlp_endpoint)
    else:
        resolved_telemetry = NoOpTelemetryExporter()

    tool_registry = build_default_tool_registry()
    policy_gate = build_default_policy_gate(tool_registry)
    resolved_spend: SpendReader = spend_reader or PostgresSpendReader(
        session_factory=session_factory
    )
    gateway = ModelGateway.from_settings(
        gateway_settings,
        spend_reader=resolved_spend,
        adapters=llm_adapters,
    )
    workflow_deps = WorkflowDependencies(
        session_factory=session_factory,
        database_url=settings.database_url,
        model_gateway=gateway,
        telemetry_exporter=resolved_telemetry,
        prompt_registry=prompt_registry,
        git_sha=git_sha,
        tool_registry=tool_registry,
        policy_gate=policy_gate,
    )

    job_queue = BackgroundJobQueue(
        session_factory=session_factory,
        lease_seconds=settings.job_lease_seconds,
        heartbeat_interval_seconds=settings.job_heartbeat_interval_seconds,
        default_max_attempts=settings.job_max_attempts,
        backoff_base_seconds=settings.job_backoff_base_seconds,
        backoff_max_seconds=settings.job_backoff_max_seconds,
        poll_interval_seconds=settings.job_poll_interval_seconds,
        concurrency=settings.job_worker_concurrency,
    )
    title_service = ThreadTitleService(
        session_factory=session_factory,
        get_workflow_deps=lambda: workflow_deps,
        job_queue=job_queue,
    )
    title_service.register_handler(job_queue)

    cpu_pool = CpuSubprocessPool(max_workers=settings.job_cpu_pool_max_workers)
    periodic_scheduler = SingleLeaderPeriodicScheduler(
        database_url=settings.effective_listen_database_url,
        poll_interval_seconds=settings.scheduler_poll_interval_seconds,
    )

    resolved_worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    orphan_sweeper = PostgresThreadRunRuntime(
        session_factory=session_factory,
        listen_database_url=settings.effective_listen_database_url,
        worker_id=resolved_worker_id,
        heartbeat_timeout_seconds=settings.run_heartbeat_timeout_seconds,
        reserved_ttl_seconds=settings.run_reserved_ttl_seconds,
    )
    periodic_scheduler.register(
        "orphan_run_sweep",
        interval_seconds=settings.run_orphan_sweep_interval_seconds,
        handler=orphan_sweeper.reclaim_orphan_runs,
        run_immediately=False,
    )

    async def _run_ttl_cleanup_task() -> object:
        return await run_ttl_cleanup_async(
            settings.database_url,
            run_leases_retention_days=settings.run_leases_retention_days,
            run_stream_events_retention_hours=settings.run_stream_events_retention_hours,
            completed_jobs_retention_days=settings.completed_jobs_retention_days,
            dead_letter_jobs_retention_days=settings.dead_letter_jobs_retention_days,
            rate_limit_buckets_retention_hours=settings.rate_limit_buckets_retention_hours,
            checkpoints_retention_days=settings.checkpoints_retention_days,
            events_delete_batch_size=settings.events_delete_batch_size,
        )

    periodic_scheduler.register(
        "ttl_cleanup",
        interval_seconds=settings.ttl_cleanup_interval_seconds,
        handler=_run_ttl_cleanup_task,
        run_immediately=False,
    )

    if configure_runtime is not None:
        configure_runtime(job_queue, periodic_scheduler, cpu_pool)

    effective_stop = stop_event or asyncio.Event()
    if stop_event is None:
        _install_signal_handlers(asyncio.get_running_loop(), effective_stop)

    logger.info(
        "worker_runtime_starting worker_id=%s concurrency=%d cpu_pool=%d",
        resolved_worker_id,
        settings.job_worker_concurrency,
        settings.job_cpu_pool_max_workers,
    )
    await job_queue.start(worker_id=resolved_worker_id)
    await periodic_scheduler.start()
    try:
        await effective_stop.wait()
    finally:
        logger.info("worker_runtime_stopping worker_id=%s", resolved_worker_id)
        await periodic_scheduler.stop()
        await job_queue.stop(grace_seconds=settings.job_shutdown_grace_seconds)
        await title_service.drain_or_cancel()
        await cpu_pool.aclose()
        await engine.dispose()
        logger.info("worker_runtime_stopped worker_id=%s", resolved_worker_id)
