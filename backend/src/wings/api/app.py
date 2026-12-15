"""FastAPI application factory: composition root, probes, auth gate, routes, and Vite hosting."""

from __future__ import annotations

import hmac
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from wings.agent_workflow import (
    DEFAULT_KEEPALIVE_SECONDS,
    PromptRegistry,
    TicketWorkflowDependencies,
    resolve_git_sha,
)
from wings.api.auth import build_staff_auth_dependencies
from wings.api.config import DEFAULT_DEV_SESSION_SECRET, AppSettings
from wings.api.probes import DatabaseReadinessProbe, ReadinessProbe
from wings.api.routes.ag_ui import build_ag_ui_router
from wings.api.routes.approvals import build_hitl_router
from wings.api.routes.auth import build_auth_router
from wings.api.routes.compliance_rules import build_compliance_rules_router
from wings.api.routes.copilot import build_copilot_router
from wings.api.routes.events import build_events_router
from wings.api.routes.prompts import build_prompts_router
from wings.api.routes.sandbox import build_sandbox_router
from wings.api.routes.workbench import build_workbench_router
from wings.api.routes.workspace import build_workspace_router
from wings.api.schemas import HealthzResponse, ReadyzResponse, SystemInfoResponse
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
from wings.shared import ConfigurationError

CANONICAL_MODULES: list[str] = [
    "shared",
    "compliance_knowledge",
    "model_gateway",
    "intake_and_guard",
    "domain_ledger",
    "delivery_and_audit",
    "agent_workflow",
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
        if presented is None or not hmac.compare_digest(presented, expected):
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
) -> FastAPI:
    """Create and wire the Wings FastAPI composition root."""
    effective_settings = settings or AppSettings()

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

    probe: ReadinessProbe = readiness_probe or DatabaseReadinessProbe(
        database_url=effective_settings.database_url,
        config_dir=effective_settings.config_dir,
        model_gateway_settings=gateway_settings,
    )

    lifespan_state: dict[
        str,
        AsyncEngine | async_sessionmaker[AsyncSession] | TicketWorkflowDependencies | None,
    ] = {
        "engine": None,
        "session_factory": None,
        "workflow_deps": None,
    }

    def get_session_factory() -> async_sessionmaker[AsyncSession]:
        factory = lifespan_state["session_factory"]
        if isinstance(factory, async_sessionmaker):
            return factory
        # Non-lifespan fallback (e.g. ASGI test transports): NullPool avoids idle connection leaks
        engine = create_async_engine(effective_settings.database_url, poolclass=NullPool)
        new_factory = async_sessionmaker(engine, expire_on_commit=False)
        lifespan_state["engine"] = engine
        lifespan_state["session_factory"] = new_factory
        return new_factory

    def get_workflow_deps() -> TicketWorkflowDependencies:
        existing = lifespan_state["workflow_deps"]
        if isinstance(existing, TicketWorkflowDependencies):
            return existing
        factory = get_session_factory()
        resolved_spend: SpendReader = spend_reader or PostgresSpendReader(session_factory=factory)
        gateway = ModelGateway.from_settings(
            gateway_settings,
            spend_reader=resolved_spend,
            adapters=llm_adapters,
        )
        deps = TicketWorkflowDependencies(
            session_factory=factory,
            database_url=effective_settings.database_url,
            model_gateway=gateway,
            telemetry_exporter=resolved_telemetry,
            prompt_registry=prompt_registry,
            git_sha=git_sha,
        )
        lifespan_state["workflow_deps"] = deps
        return deps

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        engine = create_async_engine(effective_settings.database_url, pool_pre_ping=True)
        lifespan_state["engine"] = engine
        lifespan_state["session_factory"] = async_sessionmaker(engine, expire_on_commit=False)
        lifespan_state["workflow_deps"] = None
        try:
            yield
        finally:
            lifespan_state["workflow_deps"] = None
            lifespan_state["session_factory"] = None
            lifespan_state["engine"] = None
            await engine.dispose()

    async def get_db_session() -> AsyncIterator[AsyncSession]:
        factory = lifespan_state["session_factory"]
        if isinstance(factory, async_sessionmaker):
            async with factory() as session:
                yield session
            return
        # Fallback for ASGI test transports invoked without lifespan startup
        ephemeral_engine = create_async_engine(effective_settings.database_url, pool_pre_ping=True)
        ephemeral_factory = async_sessionmaker(ephemeral_engine, expire_on_commit=False)
        try:
            async with ephemeral_factory() as session:
                yield session
        finally:
            await ephemeral_engine.dispose()

    app = FastAPI(
        title="Wings Agent Platform API",
        version=effective_settings.app_version,
        description="Flex-work compliance pre-review and service ticket triage platform.",
        lifespan=lifespan,
    )

    verify_token = _build_token_dependency(effective_settings)
    get_optional_staff, require_staff = build_staff_auth_dependencies(
        settings=effective_settings,
        get_session_factory=get_session_factory,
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
            get_session_factory=get_session_factory,
            require_staff=require_staff,
        )
    )
    app.include_router(
        build_workspace_router(
            get_session_factory=get_session_factory,
            require_staff=require_staff,
            get_workflow_deps=get_workflow_deps,
            keepalive_seconds=ag_ui_keepalive_seconds,
        )
    )
    app.include_router(
        build_copilot_router(
            get_session_factory=get_session_factory,
            get_workflow_deps=get_workflow_deps,
            require_staff=require_staff,
        )
    )
    app.include_router(
        build_compliance_rules_router(
            get_session=get_db_session,
            verify_token=verify_token,
        )
    )
    app.include_router(
        build_prompts_router(
            prompt_registry=prompt_registry,
            verify_token=verify_token,
        )
    )
    app.include_router(build_sandbox_router(settings=effective_settings, verify_token=verify_token))
    app.include_router(
        build_events_router(
            get_session_factory=get_session_factory,
            get_workflow_deps=get_workflow_deps,
            verify_token=verify_token,
        )
    )
    app.include_router(
        build_hitl_router(
            get_session_factory=get_session_factory,
            verify_token=verify_token,
            get_optional_staff=get_optional_staff,
        )
    )
    app.include_router(
        build_workbench_router(
            get_session_factory=get_session_factory,
            daily_budget_cny=effective_settings.daily_llm_budget_cny,
            monthly_budget_cny=effective_settings.monthly_llm_budget_cny,
            verify_token=verify_token,
            spend_reader=spend_reader,
        )
    )
    app.include_router(
        build_ag_ui_router(
            get_session_factory=get_session_factory,
            get_workflow_deps=get_workflow_deps,
            verify_token=verify_token,
            keepalive_seconds=ag_ui_keepalive_seconds,
        )
    )

    if effective_settings.frontend_dist_dir is not None:
        _mount_static_frontend(app, effective_settings.frontend_dist_dir)

    return app
