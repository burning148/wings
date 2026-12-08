"""Pluggable readiness probes (DB, Alembic, pg_trgm, routing/pricing config, model gateway)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from wings.api.schemas import ReadinessCheckResult
from wings.model_gateway import (
    ModelGatewaySettings,
    load_pricing_catalog,
    load_routing_config,
    validate_gateway_configuration,
)
from wings.shared import ConfigurationError


@dataclass(frozen=True)
class ReadinessReport:
    """Aggregated readiness probe output."""

    ready: bool
    checks: dict[str, ReadinessCheckResult]


class ReadinessProbe(Protocol):
    """Seam for readiness verification without issuing any live LLM requests."""

    async def check(self) -> ReadinessReport: ...


def validate_routing_and_pricing_configs(config_dir: Path) -> ReadinessCheckResult:
    """Verify model_routing.yaml and pricing_catalog.yaml exist and cover all active routes."""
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
    """Verify active-route provider keys and pricing catalog without issuing any live LLM call."""
    try:
        report = validate_gateway_configuration(settings)
    except ConfigurationError as exc:
        return ReadinessCheckResult(ok=False, detail=exc.message)
    return ReadinessCheckResult(ok=report.ok, detail=report.detail)


class DatabaseReadinessProbe:
    """Production readiness probe checking PostgreSQL, Alembic, pg_trgm, and model_gateway.

    Never sends any live LLM provider calls.
    """

    def __init__(
        self,
        *,
        database_url: str,
        config_dir: Path,
        model_gateway_settings: ModelGatewaySettings | None = None,
    ) -> None:
        self._database_url = database_url
        self._config_dir = config_dir
        self._model_gateway_settings = model_gateway_settings

    async def check(self) -> ReadinessReport:
        checks: dict[str, ReadinessCheckResult] = {}

        checks["config"] = validate_routing_and_pricing_configs(self._config_dir)
        if self._model_gateway_settings is not None:
            checks["model_gateway"] = validate_model_gateway_readiness(self._model_gateway_settings)
        checks["database"] = await self._check_database()

        overall = all(item.ok for item in checks.values())
        return ReadinessReport(ready=overall, checks=checks)

    async def _check_database(self) -> ReadinessCheckResult:
        engine = create_async_engine(self._database_url, pool_pre_ping=True)
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

                trgm_row = (
                    await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"))
                ).first()
                if trgm_row is None:
                    return ReadinessCheckResult(ok=False, detail="pg_trgm extension not enabled")

                langgraph_row = (
                    await conn.execute(
                        text(
                            "SELECT 1 FROM information_schema.schemata "
                            "WHERE schema_name = 'langgraph'"
                        )
                    )
                ).first()
                if langgraph_row is None:
                    return ReadinessCheckResult(ok=False, detail="langgraph schema not initialized")

                alembic_row = (
                    await conn.execute(text("SELECT version_num FROM public.alembic_version"))
                ).first()
                if alembic_row is None or not alembic_row[0]:
                    return ReadinessCheckResult(ok=False, detail="alembic_version empty")

                return ReadinessCheckResult(ok=True, detail=f"alembic_revision={alembic_row[0]}")
        except Exception as exc:
            return ReadinessCheckResult(ok=False, detail=f"database check failed: {exc}")
        finally:
            await engine.dispose()
