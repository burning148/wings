"""Pydantic v2 HTTP response contracts for system probes and metadata."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthzResponse(BaseModel):
    """Pure liveness response (no DB or external dependency checks)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    service: str
    app_env: str
    version: str


class ReadinessCheckResult(BaseModel):
    """Single readiness subsystem check result."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    detail: str


class ReadyzResponse(BaseModel):
    """Readiness probe payload aggregated across DB, migrations, and static configs."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "not_ready"]
    checks: dict[str, ReadinessCheckResult]


class SystemInfoResponse(BaseModel):
    """Authenticated system runtime summary."""

    model_config = ConfigDict(extra="forbid")

    service: str
    version: str
    app_env: str
    auth_required: bool
    sandbox_reset_enabled: bool
    modules: list[str]
