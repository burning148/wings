"""Pluggable readiness probes (DB, Alembic, pg_trgm, static routing/pricing config)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from wings.api.schemas import ReadinessCheckResult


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
    routing_path = config_dir / "model_routing.yaml"
    pricing_path = config_dir / "pricing_catalog.yaml"

    if not routing_path.is_file():
        return ReadinessCheckResult(ok=False, detail=f"missing {routing_path.name}")
    if not pricing_path.is_file():
        return ReadinessCheckResult(ok=False, detail=f"missing {pricing_path.name}")

    try:
        routing_raw: Any = yaml.safe_load(routing_path.read_text(encoding="utf-8"))
        pricing_raw: Any = yaml.safe_load(pricing_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return ReadinessCheckResult(ok=False, detail=f"invalid YAML: {exc}")

    if not isinstance(routing_raw, dict) or not isinstance(pricing_raw, dict):
        return ReadinessCheckResult(ok=False, detail="config root must be a YAML mapping")

    routing_map = cast(dict[str, Any], routing_raw)
    pricing_map = cast(dict[str, Any], pricing_raw)

    tiers_raw = routing_map.get("tiers")
    models_raw = pricing_map.get("models")
    if not isinstance(tiers_raw, dict) or not isinstance(models_raw, dict):
        return ReadinessCheckResult(ok=False, detail="missing tiers or models section")

    tiers = cast(dict[str, Any], tiers_raw)
    models = cast(dict[str, Any], models_raw)

    missing_models: list[str] = []
    for tier_name, tier_cfg_raw in tiers.items():
        if not isinstance(tier_cfg_raw, dict):
            return ReadinessCheckResult(ok=False, detail=f"invalid tier config: {tier_name}")
        tier_cfg = cast(dict[str, Any], tier_cfg_raw)
        for role in ("primary", "fallback"):
            slot_raw = tier_cfg.get(role)
            if not isinstance(slot_raw, dict):
                continue
            slot = cast(dict[str, Any], slot_raw)
            provider = slot.get("provider")
            model_id = slot.get("model_id")
            if not isinstance(provider, str) or not isinstance(model_id, str):
                missing_models.append(f"{tier_name}.{role}:malformed")
                continue
            provider_catalog_raw = models.get(provider)
            if not isinstance(provider_catalog_raw, dict):
                missing_models.append(f"{provider}/{model_id}")
                continue
            provider_catalog = cast(dict[str, Any], provider_catalog_raw)
            if model_id not in provider_catalog:
                missing_models.append(f"{provider}/{model_id}")

    if missing_models:
        return ReadinessCheckResult(
            ok=False,
            detail=f"active models missing from pricing_catalog.yaml: {', '.join(missing_models)}",
        )

    pricing_version = str(pricing_map.get("pricing_version", "unknown"))
    return ReadinessCheckResult(ok=True, detail=f"pricing_version={pricing_version}")


class DatabaseReadinessProbe:
    """Production readiness probe checking PostgreSQL, Alembic revision, pg_trgm, and YAML configs.

    Never sends any live LLM provider calls.
    """

    def __init__(self, *, database_url: str, config_dir: Path) -> None:
        self._database_url = database_url
        self._config_dir = config_dir

    async def check(self) -> ReadinessReport:
        checks: dict[str, ReadinessCheckResult] = {}

        checks["config"] = validate_routing_and_pricing_configs(self._config_dir)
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
