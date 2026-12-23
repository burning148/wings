"""可插拔就绪探针（PostgreSQL、Alembic、pg_trgm、pgvector、路由/定价配置与模型网关）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from wings.api.schemas import ReadinessCheckResult
from wings.model_gateway import (
    ModelGatewaySettings,
    load_pricing_catalog,
    load_routing_config,
    validate_gateway_configuration,
)
from wings.platform.workspace.run_runtime import EventBusStatus
from wings.shared import ConfigurationError


@dataclass(frozen=True)
class ReadinessReport:
    """汇总后的就绪探针检查输出。"""

    ready: bool
    checks: dict[str, ReadinessCheckResult]


class ReadinessProbe(Protocol):
    """用于在不发起任何真实 LLM 请求的前提下验证服务就绪状态的接缝接口。"""

    async def check(self) -> ReadinessReport: ...


def validate_routing_and_pricing_configs(config_dir: Path) -> ReadinessCheckResult:
    """校验 model_routing.yaml 与 pricing_catalog.yaml 存在且覆盖全部启用路由。"""
    try:
        routing = load_routing_config(config_dir / "model_routing.yaml")
        pricing = load_pricing_catalog(config_dir / "pricing_catalog.yaml")
        pricing.validate_active_routes(routing)
    except ConfigurationError as exc:
        return ReadinessCheckResult(ok=False, detail=exc.message)

    return ReadinessCheckResult(
        ok=True,
        detail=(
            f"routing_version={routing.routing_version} pricing_version={pricing.pricing_version}"
        ),
    )


def validate_model_gateway_readiness(settings: ModelGatewaySettings) -> ReadinessCheckResult:
    """在不发起任何真实 LLM 调用的前提下校验启用路由的供应商密钥与定价目录。"""
    try:
        report = validate_gateway_configuration(settings)
    except ConfigurationError as exc:
        return ReadinessCheckResult(ok=False, detail=exc.message)
    return ReadinessCheckResult(ok=report.ok, detail=report.detail)


class DatabaseReadinessProbe:
    """生产环境就绪探针，复用共享 SQLAlchemy AsyncEngine 检查数据库与模型网关。

    严禁在每次 /readyz 请求时临时创建或销毁 AsyncEngine，绝不发起真实 LLM 供应商调用。
    """

    def __init__(
        self,
        *,
        config_dir: Path,
        model_gateway_settings: ModelGatewaySettings | None = None,
        engine: AsyncEngine | None = None,
        engine_provider: Callable[[], AsyncEngine] | None = None,
        require_pgvector: bool = False,
        is_draining: Callable[[], bool] | None = None,
        event_bus_status_provider: Callable[[], EventBusStatus] | None = None,
    ) -> None:
        if engine is None and engine_provider is None:
            raise ValueError("DatabaseReadinessProbe requires either engine or engine_provider")
        self._config_dir = config_dir
        self._model_gateway_settings = model_gateway_settings
        self._engine = engine
        self._engine_provider = engine_provider
        self._require_pgvector = require_pgvector
        self._is_draining = is_draining
        self._event_bus_status_provider = event_bus_status_provider

    def _get_engine(self) -> AsyncEngine:
        if self._engine is not None:
            return self._engine
        assert self._engine_provider is not None
        return self._engine_provider()

    async def check(self) -> ReadinessReport:
        if self._is_draining is not None and self._is_draining():
            return ReadinessReport(
                ready=False,
                checks={
                    "lifecycle": ReadinessCheckResult(
                        ok=False,
                        detail="draining",
                    )
                },
            )

        checks: dict[str, ReadinessCheckResult] = {}

        checks["config"] = validate_routing_and_pricing_configs(self._config_dir)
        if self._model_gateway_settings is not None:
            checks["model_gateway"] = validate_model_gateway_readiness(self._model_gateway_settings)
        db_result, pgvector_result = await self._check_database()
        checks["database"] = db_result
        checks["pgvector"] = pgvector_result
        if self._event_bus_status_provider is not None:
            bus_status = self._event_bus_status_provider()
            checks["event_bus"] = ReadinessCheckResult(
                ok=bus_status.ok,
                detail=bus_status.detail,
            )

        overall = all(item.ok for item in checks.values())
        return ReadinessReport(ready=overall, checks=checks)

    async def _check_database(self) -> tuple[ReadinessCheckResult, ReadinessCheckResult]:
        try:
            engine = self._get_engine()
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

                trgm_row = (
                    await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"))
                ).first()
                if trgm_row is None:
                    return (
                        ReadinessCheckResult(ok=False, detail="pg_trgm extension not enabled"),
                        self._disabled_pgvector_result(),
                    )

                langgraph_row = (
                    await conn.execute(
                        text(
                            "SELECT 1 FROM information_schema.schemata "
                            "WHERE schema_name = 'langgraph'"
                        )
                    )
                ).first()
                if langgraph_row is None:
                    return (
                        ReadinessCheckResult(ok=False, detail="langgraph schema not initialized"),
                        self._disabled_pgvector_result(),
                    )

                alembic_row = (
                    await conn.execute(text("SELECT version_num FROM public.alembic_version"))
                ).first()
                if alembic_row is None or not alembic_row[0]:
                    return (
                        ReadinessCheckResult(ok=False, detail="alembic_version empty"),
                        self._disabled_pgvector_result(),
                    )

                if self._require_pgvector:
                    vector_row = (
                        await conn.execute(
                            text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
                        )
                    ).first()
                    if vector_row is None:
                        pgvector_result = ReadinessCheckResult(
                            ok=False,
                            detail="pgvector extension not enabled (REQUIRE_PGVECTOR=true)",
                        )
                    else:
                        pgvector_result = ReadinessCheckResult(ok=True, detail="enabled")
                else:
                    pgvector_result = self._disabled_pgvector_result()

                return (
                    ReadinessCheckResult(ok=True, detail=f"alembic_revision={alembic_row[0]}"),
                    pgvector_result,
                )
        except Exception as exc:
            return (
                ReadinessCheckResult(ok=False, detail=f"database check failed: {exc}"),
                self._disabled_pgvector_result(),
            )

    def _disabled_pgvector_result(self) -> ReadinessCheckResult:
        if self._require_pgvector:
            return ReadinessCheckResult(ok=False, detail="pgvector check skipped due to db error")
        return ReadinessCheckResult(ok=True, detail="optional (REQUIRE_PGVECTOR=false)")
