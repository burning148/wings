"""FastAPI 应用工厂：组合根、探针、鉴权门禁、路由装配与 Vite 静态托管。"""

from __future__ import annotations

import asyncio
import hmac
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

if sys.platform == "win32":
    # psycopg3 异步模式在 Windows（Python 3.12）上需要 SelectorEventLoop。
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]

from wings.api.auth import build_staff_auth_dependencies
from wings.api.config import DEFAULT_DEV_SESSION_SECRET, AppSettings
from wings.api.errors import register_domain_error_handlers
from wings.api.intake import build_events_router
from wings.api.probes import DatabaseReadinessProbe, ReadinessProbe
from wings.api.registry import (
    build_default_tool_registry,
    build_default_work_item_registry,
)
from wings.api.routes.admin import build_admin_router
from wings.api.routes.ag_ui import build_ag_ui_router
from wings.api.routes.approvals import build_hitl_router
from wings.api.routes.sandbox import build_sandbox_router
from wings.api.schemas import (
    HealthzResponse,
    ReadinessCheckResult,
    ReadyzResponse,
    SystemInfoResponse,
)
from wings.api.workspace import (
    build_auth_router,
    build_copilot_router,
    build_workspace_router,
)
from wings.delivery_and_audit import (
    NoOpTelemetryExporter,
    OtlpTelemetryExporter,
    PostgresSpendReader,
    SecurityAuditService,
    TelemetryExporter,
    reset_sandbox_audit_and_traces,
)
from wings.domain_ledger import SqlOrgCatalogReader
from wings.domain_ledger.sandbox_seed import SandboxResetSummary, reset_sandbox_ledger
from wings.model_gateway import (
    LLMProviderAdapter,
    ModelGateway,
    ProviderName,
    SpendReader,
    validate_gateway_configuration,
)
from wings.platform.agent_runtime import (
    DEFAULT_KEEPALIVE_SECONDS,
    PromptRegistry,
    ToolExecutionContext,
    ToolPolicyGate,
    ToolSpec,
    WorkflowDependencies,
    create_checkpointer_pool,
    resolve_git_sha,
    run_ttl_cleanup_async,
)
from wings.platform.hitl import HitlApprovalService
from wings.platform.jobs import (
    BackgroundJobQueue,
    CpuSubprocessPool,
    SingleLeaderPeriodicScheduler,
)
from wings.platform.rate_limit import RateLimiter
from wings.platform.workspace import (
    AdminGovernanceService,
    AgUiRunService,
    CopilotSessionService,
    PostgresThreadRunRuntime,
    StaffAuthService,
    ThreadRunRuntime,
    ThreadTitleService,
    WorkspaceActionService,
    WorkspaceService,
)
from wings.shared import ActorType, ConfigurationError
from wings.verticals.compliance_reviews import ComplianceReviewIntakeService
from wings.verticals.staff_copilot import run_internal_copilot_turn, run_thread_command
from wings.verticals.tickets import TicketIntakeService

CANONICAL_MODULES: list[str] = [
    "shared",
    "platform",
    "compliance_knowledge",
    "model_gateway",
    "intake_and_guard",
    "domain_ledger",
    "delivery_and_audit",
    "verticals",
    "api",
]


def _extract_presented_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    token_header = request.headers.get("X-Demo-Access-Token")
    if token_header:
        return token_header.strip()
    return None


def _build_token_dependency(settings: AppSettings) -> Callable[[Request], Awaitable[None]]:
    async def _verify_demo_token(request: Request) -> None:
        if not settings.auth_required or settings.demo_access_token is None:
            return
        expected = settings.demo_access_token.get_secret_value().strip()
        presented = _extract_presented_token(request)
        if presented is None or not hmac.compare_digest(
            presented.encode("utf-8"),
            expected.encode("utf-8"),
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Valid DEMO_ACCESS_TOKEN required",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return _verify_demo_token


def _mount_static_frontend(app: FastAPI, dist_dir: Path) -> None:
    resolved_dist = dist_dir.resolve()
    index_file = resolved_dist / "index.html"
    if not index_file.is_file():
        return

    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    async def serve_spa_root() -> Response:
        return FileResponse(index_file)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa_fallback(full_path: str) -> Response:
        if full_path == "api" or full_path.startswith("api/") or full_path in ("healthz", "readyz"):
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={"detail": "Not Found"},
            )

        candidate = (resolved_dist / full_path).resolve()
        try:
            candidate.relative_to(resolved_dist)
        except ValueError:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={"detail": "Not Found"},
            )

        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index_file)


def create_app(
    settings: AppSettings | None = None,
    *,
    readiness_probe: ReadinessProbe | None = None,
    validate_gateway_on_startup: bool | None = None,
    llm_adapters: Mapping[ProviderName, LLMProviderAdapter] | None = None,
    spend_reader: SpendReader | None = None,
    telemetry_exporter: TelemetryExporter | None = None,
    ag_ui_keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    max_concurrent_runs_per_staff: int | None = None,
    max_active_sse_per_worker: int | None = None,
    run_runtime: ThreadRunRuntime | None = None,
    listen_poll_interval_seconds: float | None = None,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    """创建并装配 Wings FastAPI 组合根。"""
    effective_settings = settings or AppSettings()
    effective_settings.validate_connection_pool_budget()
    effective_max_runs = (
        max_concurrent_runs_per_staff
        if max_concurrent_runs_per_staff is not None
        else effective_settings.max_concurrent_runs_per_staff
    )
    effective_max_sse = (
        max_active_sse_per_worker
        if max_active_sse_per_worker is not None
        else effective_settings.max_active_sse_per_worker
    )
    effective_poll_interval = (
        listen_poll_interval_seconds
        if listen_poll_interval_seconds is not None
        else effective_settings.listen_poll_interval_seconds
    )

    if effective_settings.app_env != "local" and not effective_settings.auth_required:
        raise ConfigurationError(
            f"DEMO_ACCESS_TOKEN must be configured when APP_ENV={effective_settings.app_env}",
            details={"app_env": effective_settings.app_env},
        )
    if (
        effective_settings.app_env in ("staging", "production")
        and effective_settings.effective_session_secret == DEFAULT_DEV_SESSION_SECRET
    ):
        raise ConfigurationError(
            f"SESSION_SECRET must be overridden when APP_ENV={effective_settings.app_env}",
            details={"app_env": effective_settings.app_env},
        )

    should_validate_gateway = (
        validate_gateway_on_startup
        if validate_gateway_on_startup is not None
        else readiness_probe is None
    )
    gateway_settings = effective_settings.to_model_gateway_settings()
    if should_validate_gateway and llm_adapters is None:
        validate_gateway_configuration(gateway_settings)

    prompt_registry = PromptRegistry.load_from_dir(effective_settings.config_dir / "prompts")
    git_sha = resolve_git_sha()

    resolved_telemetry: TelemetryExporter
    if telemetry_exporter is not None:
        resolved_telemetry = telemetry_exporter
    elif effective_settings.otel_exporter_otlp_endpoint:
        resolved_telemetry = OtlpTelemetryExporter(
            endpoint=effective_settings.otel_exporter_otlp_endpoint
        )
    else:
        resolved_telemetry = NoOpTelemetryExporter()

    work_item_registry = build_default_work_item_registry()
    tool_registry = build_default_tool_registry()
    security_audit = SecurityAuditService()

    lifespan_state: dict[
        str,
        AsyncEngine
        | async_sessionmaker[AsyncSession]
        | AsyncConnectionPool[AsyncConnection[DictRow]]
        | AsyncPostgresSaver
        | WorkflowDependencies
        | ThreadTitleService
        | ThreadRunRuntime
        | BackgroundJobQueue
        | SingleLeaderPeriodicScheduler
        | CpuSubprocessPool
        | None,
    ] = {
        "engine": None,
        "session_factory": None,
        "checkpointer_pool": None,
        "checkpointer": None,
        "workflow_deps": None,
        "title_service": None,
        "run_runtime": run_runtime,
        "job_queue": None,
        "periodic_scheduler": None,
        "cpu_pool": None,
    }
    draining_state = {"draining": False}

    def get_engine() -> AsyncEngine:
        existing_engine = lifespan_state["engine"]
        if isinstance(existing_engine, AsyncEngine):
            return existing_engine
        engine = create_async_engine(effective_settings.database_url, poolclass=NullPool)
        lifespan_state["engine"] = engine
        lifespan_state["session_factory"] = async_sessionmaker(engine, expire_on_commit=False)
        return engine

    def get_session_factory() -> async_sessionmaker[AsyncSession]:
        factory = lifespan_state["session_factory"]
        if isinstance(factory, async_sessionmaker):
            return factory
        engine = get_engine()
        new_factory = async_sessionmaker(engine, expire_on_commit=False)
        lifespan_state["session_factory"] = new_factory
        return new_factory

    async def _on_policy_access_denied(
        _session: AsyncSession,
        ctx: ToolExecutionContext,
        spec: ToolSpec,
        reason: str,
        required_permission: str | None,
    ) -> None:
        factory = get_session_factory()
        async with factory() as audit_session, audit_session.begin():
            await security_audit.record_access_denied(
                audit_session,
                actor_staff_id=ctx.staff_account_id,
                actor_type=ActorType(ctx.trust_scope.value),
                actor_id=ctx.staff_account_id
                or (
                    ctx.worker_id
                    if ctx.trust_scope.value == "external_worker"
                    else ctx.client_id
                    if ctx.trust_scope.value == "external_client"
                    else ctx.work_item_id
                    if ctx.trust_scope.value == "system_pipeline"
                    else None
                ),
                actor_role=(ctx.resolve_actor_role_label() or "")[:64] or None,
                resource_type="Tool",
                resource_id=spec.name,
                reason=reason,
                required_permission=required_permission,
                data_scope_summary=(
                    ctx.data_scope.to_summary_dict() if ctx.data_scope is not None else None
                ),
            )

    tool_policy_gate = ToolPolicyGate(
        tool_registry,
        on_access_denied=_on_policy_access_denied,
    )

    def _build_default_run_runtime() -> PostgresThreadRunRuntime:
        return PostgresThreadRunRuntime(
            session_factory=get_session_factory(),
            listen_database_url=effective_settings.effective_listen_database_url,
            max_concurrent_per_staff=effective_max_runs,
            max_active_sse_per_worker=effective_max_sse,
            reserved_ttl_seconds=effective_settings.run_reserved_ttl_seconds,
            delta_flush_interval_seconds=effective_settings.run_delta_flush_interval_ms / 1000.0,
            delta_flush_min_chars=effective_settings.run_delta_flush_min_chars,
            heartbeat_interval_seconds=effective_settings.run_heartbeat_interval_seconds,
            heartbeat_timeout_seconds=effective_settings.run_heartbeat_timeout_seconds,
            event_retention_seconds=effective_settings.run_stream_events_retention_hours * 3600.0,
            stop_wait_timeout_seconds=effective_settings.run_stop_wait_timeout_seconds,
            listen_poll_interval_seconds=effective_poll_interval,
        )

    def get_run_runtime() -> ThreadRunRuntime:
        existing = lifespan_state["run_runtime"]
        if existing is not None and isinstance(existing, ThreadRunRuntime):
            return existing
        runtime = _build_default_run_runtime()
        lifespan_state["run_runtime"] = runtime
        return runtime

    probe: ReadinessProbe = readiness_probe or DatabaseReadinessProbe(
        config_dir=effective_settings.config_dir,
        model_gateway_settings=gateway_settings,
        engine_provider=get_engine,
        require_pgvector=effective_settings.require_pgvector,
        is_draining=lambda: draining_state["draining"],
        event_bus_status_provider=lambda: get_run_runtime().event_bus_status(),
    )

    def get_workflow_deps() -> WorkflowDependencies:
        existing = lifespan_state["workflow_deps"]
        if isinstance(existing, WorkflowDependencies):
            return existing
        factory = get_session_factory()
        resolved_spend: SpendReader = spend_reader or PostgresSpendReader(session_factory=factory)
        gateway = ModelGateway.from_settings(
            gateway_settings,
            spend_reader=resolved_spend,
            adapters=llm_adapters,
        )
        deps = WorkflowDependencies(
            session_factory=factory,
            database_url=effective_settings.database_url,
            model_gateway=gateway,
            telemetry_exporter=resolved_telemetry,
            prompt_registry=prompt_registry,
            git_sha=git_sha,
            tool_registry=tool_registry,
            policy_gate=tool_policy_gate,
            checkpointer=lifespan_state["checkpointer"],
        )
        lifespan_state["workflow_deps"] = deps
        return deps

    def get_auth_service() -> StaffAuthService:
        return StaffAuthService(session_factory=get_session_factory())

    org_catalog_reader = SqlOrgCatalogReader()

    def get_admin_service() -> AdminGovernanceService:
        return AdminGovernanceService(
            session_factory=get_session_factory(),
            org_catalog_reader=org_catalog_reader,
        )

    def get_rate_limiter() -> RateLimiter:
        if rate_limiter is not None:
            return rate_limiter
        return RateLimiter(
            session_factory=get_session_factory(),
            policies=effective_settings.to_rate_limit_policies(),
        )

    def get_hitl_service() -> HitlApprovalService:
        return HitlApprovalService(
            session_factory=get_session_factory(),
            policy_gate=tool_policy_gate,
            work_item_registry=work_item_registry,
        )

    def get_workspace_service() -> WorkspaceService:
        return WorkspaceService(
            session_factory=get_session_factory(),
            work_item_registry=work_item_registry,
            run_runtime=get_run_runtime(),
        )

    def get_action_service() -> WorkspaceActionService:
        return WorkspaceActionService(
            session_factory=get_session_factory(),
            policy_gate=tool_policy_gate,
            work_item_registry=work_item_registry,
            get_workflow_deps=get_workflow_deps,
            thread_command_runner=run_thread_command,
            run_runtime=get_run_runtime(),
            keepalive_seconds=ag_ui_keepalive_seconds,
        )

    def _build_job_queue(
        session_factory: async_sessionmaker[AsyncSession],
    ) -> BackgroundJobQueue:
        return BackgroundJobQueue(
            session_factory=session_factory,
            lease_seconds=effective_settings.job_lease_seconds,
            heartbeat_interval_seconds=effective_settings.job_heartbeat_interval_seconds,
            default_max_attempts=effective_settings.job_max_attempts,
            backoff_base_seconds=effective_settings.job_backoff_base_seconds,
            backoff_max_seconds=effective_settings.job_backoff_max_seconds,
            poll_interval_seconds=effective_settings.job_poll_interval_seconds,
            concurrency=effective_settings.job_worker_concurrency,
        )

    def get_title_service() -> ThreadTitleService:
        existing = lifespan_state["title_service"]
        if isinstance(existing, ThreadTitleService):
            return existing
        existing_queue = lifespan_state["job_queue"]
        queue_for_title: BackgroundJobQueue | None = (
            existing_queue if isinstance(existing_queue, BackgroundJobQueue) else None
        )
        if queue_for_title is None and effective_settings.app_role == "web":
            queue_for_title = _build_job_queue(get_session_factory())
            lifespan_state["job_queue"] = queue_for_title
        service = ThreadTitleService(
            session_factory=get_session_factory(),
            get_workflow_deps=get_workflow_deps,
            job_queue=queue_for_title,
        )
        lifespan_state["title_service"] = service
        return service

    def get_copilot_service() -> CopilotSessionService:
        return CopilotSessionService(
            session_factory=get_session_factory(),
            work_item_registry=work_item_registry,
            get_workflow_deps=get_workflow_deps,
            copilot_runner=run_internal_copilot_turn,
            title_service=get_title_service(),
            run_runtime=get_run_runtime(),
            keepalive_seconds=ag_ui_keepalive_seconds,
        )

    def get_ticket_intake() -> TicketIntakeService:
        return TicketIntakeService(
            session_factory=get_session_factory(),
            get_workflow_deps=get_workflow_deps,
        )

    def get_compliance_intake() -> ComplianceReviewIntakeService:
        return ComplianceReviewIntakeService(
            session_factory=get_session_factory(),
            get_workflow_deps=get_workflow_deps,
        )

    def get_ag_ui_service() -> AgUiRunService:
        return AgUiRunService(
            session_factory=get_session_factory(),
            work_item_registry=work_item_registry,
            get_workflow_deps=get_workflow_deps,
            keepalive_seconds=ag_ui_keepalive_seconds,
        )

    async def execute_sandbox_reset() -> SandboxResetSummary:
        engine = create_async_engine(effective_settings.database_url, pool_pre_ping=True)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session, session.begin():
                await reset_sandbox_audit_and_traces(session)
                return await reset_sandbox_ledger(session)
        finally:
            await engine.dispose()

    def _pop_title_service() -> ThreadTitleService | None:
        existing = lifespan_state["title_service"]
        lifespan_state["title_service"] = None
        return existing if isinstance(existing, ThreadTitleService) else None

    def _pop_run_runtime() -> ThreadRunRuntime | None:
        existing = lifespan_state["run_runtime"]
        lifespan_state["run_runtime"] = None
        return existing if isinstance(existing, ThreadRunRuntime) else None

    @asynccontextmanager
    async def lifespan(current_app: FastAPI) -> AsyncGenerator[None, None]:
        engine = create_async_engine(
            effective_settings.database_url,
            pool_size=effective_settings.db_pool_size,
            max_overflow=effective_settings.db_max_overflow,
            pool_pre_ping=True,
        )
        checkpointer_pool = create_checkpointer_pool(
            effective_settings.database_url,
            max_size=effective_settings.checkpointer_pool_max_size,
            min_size=1,
            schema="langgraph",
        )
        await checkpointer_pool.open(wait=False)
        checkpointer = AsyncPostgresSaver(conn=checkpointer_pool)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        lifespan_state["engine"] = engine
        lifespan_state["session_factory"] = session_factory
        lifespan_state["checkpointer_pool"] = checkpointer_pool
        lifespan_state["checkpointer"] = checkpointer
        lifespan_state["workflow_deps"] = None
        lifespan_state["title_service"] = None
        active_runtime: ThreadRunRuntime = (
            run_runtime if run_runtime is not None else _build_default_run_runtime()
        )
        lifespan_state["run_runtime"] = active_runtime
        await active_runtime.start()
        job_queue = _build_job_queue(session_factory)
        lifespan_state["job_queue"] = job_queue
        title_service = ThreadTitleService(
            session_factory=session_factory,
            get_workflow_deps=get_workflow_deps,
            job_queue=job_queue,
        )
        lifespan_state["title_service"] = title_service

        periodic_scheduler: SingleLeaderPeriodicScheduler | None = None
        cpu_pool: CpuSubprocessPool | None = None
        if effective_settings.app_role == "all":
            title_service.register_handler(job_queue)
            cpu_pool = CpuSubprocessPool(max_workers=effective_settings.job_cpu_pool_max_workers)
            periodic_scheduler = SingleLeaderPeriodicScheduler(
                database_url=effective_settings.effective_listen_database_url,
                poll_interval_seconds=effective_settings.scheduler_poll_interval_seconds,
            )
            if isinstance(active_runtime, PostgresThreadRunRuntime):
                periodic_scheduler.register(
                    "orphan_run_sweep",
                    interval_seconds=effective_settings.run_orphan_sweep_interval_seconds,
                    handler=active_runtime.reclaim_orphan_runs,
                    run_immediately=False,
                )

            async def _run_ttl_cleanup_task() -> object:
                return await run_ttl_cleanup_async(
                    effective_settings.database_url,
                    run_leases_retention_days=effective_settings.run_leases_retention_days,
                    run_stream_events_retention_hours=(
                        effective_settings.run_stream_events_retention_hours
                    ),
                    completed_jobs_retention_days=(
                        effective_settings.completed_jobs_retention_days
                    ),
                    dead_letter_jobs_retention_days=(
                        effective_settings.dead_letter_jobs_retention_days
                    ),
                    rate_limit_buckets_retention_hours=(
                        effective_settings.rate_limit_buckets_retention_hours
                    ),
                    checkpoints_retention_days=effective_settings.checkpoints_retention_days,
                    events_delete_batch_size=effective_settings.events_delete_batch_size,
                )

            periodic_scheduler.register(
                "ttl_cleanup",
                interval_seconds=effective_settings.ttl_cleanup_interval_seconds,
                handler=_run_ttl_cleanup_task,
                run_immediately=False,
            )
            await job_queue.start()
            await periodic_scheduler.start()

        lifespan_state["periodic_scheduler"] = periodic_scheduler
        lifespan_state["cpu_pool"] = cpu_pool
        current_app.state.draining = False
        draining_state["draining"] = False
        current_app.state.db_engine = engine
        current_app.state.checkpointer_pool = checkpointer_pool
        current_app.state.checkpointer = checkpointer
        current_app.state.run_runtime = active_runtime
        current_app.state.job_queue = job_queue
        current_app.state.periodic_scheduler = periodic_scheduler
        current_app.state.cpu_pool = cpu_pool
        try:
            yield
        finally:
            current_app.state.draining = True
            draining_state["draining"] = True
            runtime_to_stop = _pop_run_runtime()
            if runtime_to_stop is not None:
                await runtime_to_stop.drain_or_cancel(
                    timeout_seconds=effective_settings.run_drain_grace_seconds
                )
                await runtime_to_stop.stop()
            active_title_service = _pop_title_service()
            if active_title_service is not None:
                await active_title_service.drain_or_cancel()
            if periodic_scheduler is not None:
                await periodic_scheduler.stop()
            if effective_settings.app_role == "all":
                await job_queue.stop(grace_seconds=effective_settings.job_shutdown_grace_seconds)
            if cpu_pool is not None:
                await cpu_pool.aclose()
            lifespan_state["workflow_deps"] = None
            lifespan_state["checkpointer"] = None
            lifespan_state["checkpointer_pool"] = None
            lifespan_state["job_queue"] = None
            lifespan_state["periodic_scheduler"] = None
            lifespan_state["cpu_pool"] = None
            lifespan_state["session_factory"] = None
            lifespan_state["engine"] = None
            current_app.state.run_runtime = None
            current_app.state.checkpointer = None
            current_app.state.job_queue = None
            current_app.state.periodic_scheduler = None
            current_app.state.cpu_pool = None
            current_app.state.db_engine = None
            await checkpointer_pool.close()
            await engine.dispose()

    app = FastAPI(
        title="Wings Agent Platform API",
        version=effective_settings.app_version,
        description="Flex-work compliance pre-review and service ticket triage platform.",
        lifespan=lifespan,
    )
    register_domain_error_handlers(app)
    app.state.work_item_registry = work_item_registry
    app.state.tool_registry = tool_registry
    app.state.tool_policy_gate = tool_policy_gate
    app.state.app_role = effective_settings.app_role
    app.state.draining = False
    app.state.db_engine = None
    app.state.checkpointer_pool = None
    app.state.checkpointer = None
    app.state.run_runtime = run_runtime
    app.state.job_queue = None
    app.state.periodic_scheduler = None
    app.state.cpu_pool = None

    verify_token = _build_token_dependency(effective_settings)
    get_optional_staff, require_staff = build_staff_auth_dependencies(
        settings=effective_settings,
        get_auth_service=get_auth_service,
    )

    @app.get(
        "/healthz",
        response_model=HealthzResponse,
        operation_id="getHealthz",
        tags=["system"],
    )
    async def healthz() -> HealthzResponse:
        return HealthzResponse(
            status="ok",
            service="wings",
            app_env=effective_settings.app_env,
            version=effective_settings.app_version,
        )

    @app.get(
        "/readyz",
        response_model=ReadyzResponse,
        responses={503: {"model": ReadyzResponse}},
        operation_id="getReadyz",
        tags=["system"],
    )
    async def readyz(response: Response) -> ReadyzResponse:
        if app.state.draining:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return ReadyzResponse(
                status="not_ready",
                checks={
                    "lifecycle": ReadinessCheckResult(
                        ok=False,
                        detail="draining",
                    )
                },
            )
        report = await probe.check()
        if not report.ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return ReadyzResponse(status="not_ready", checks=report.checks)
        return ReadyzResponse(status="ready", checks=report.checks)

    @app.get(
        "/api/v1/system/info",
        response_model=SystemInfoResponse,
        operation_id="getSystemInfo",
        tags=["system"],
        dependencies=[Depends(verify_token)],
    )
    async def system_info() -> SystemInfoResponse:
        return SystemInfoResponse(
            service="wings",
            version=effective_settings.app_version,
            app_env=effective_settings.app_env,
            auth_required=effective_settings.auth_required,
            sandbox_reset_enabled=effective_settings.sandbox_reset_enabled,
            modules=list(CANONICAL_MODULES),
        )

    app.include_router(
        build_auth_router(
            settings=effective_settings,
            get_auth_service=get_auth_service,
            require_staff=require_staff,
            get_optional_staff=get_optional_staff,
            get_rate_limiter=get_rate_limiter,
        )
    )
    app.include_router(
        build_admin_router(
            get_admin_service=get_admin_service,
            require_staff=require_staff,
        )
    )
    app.include_router(
        build_workspace_router(
            get_workspace_service=get_workspace_service,
            get_action_service=get_action_service,
            get_copilot_service=get_copilot_service,
            require_staff=require_staff,
            get_rate_limiter=get_rate_limiter,
            keepalive_seconds=ag_ui_keepalive_seconds,
        )
    )
    app.include_router(
        build_copilot_router(
            get_copilot_service=get_copilot_service,
            require_staff=require_staff,
            get_rate_limiter=get_rate_limiter,
        )
    )
    app.include_router(
        build_events_router(
            get_ticket_intake=get_ticket_intake,
            get_compliance_intake=get_compliance_intake,
            verify_token=verify_token,
            get_rate_limiter=get_rate_limiter,
        )
    )
    app.include_router(
        build_hitl_router(
            get_hitl_service=get_hitl_service,
            verify_token=verify_token,
            get_optional_staff=get_optional_staff,
        )
    )
    app.include_router(
        build_ag_ui_router(
            get_ag_ui_service=get_ag_ui_service,
            verify_token=verify_token,
        )
    )
    app.include_router(
        build_sandbox_router(
            settings=effective_settings,
            reset_sandbox_fn=execute_sandbox_reset,
            verify_token=verify_token,
        )
    )

    if effective_settings.frontend_dist_dir is not None:
        _mount_static_frontend(app, effective_settings.frontend_dist_dir)

    return app
