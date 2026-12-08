"""Dual-gated Demo Sandbox reset endpoint (`POST /api/v1/sandbox/reset`)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from wings.api.config import AppSettings
from wings.domain_ledger.sandbox_seed import reset_sandbox_ledger


class SandboxResetResponse(BaseModel):
    """Response payload returned after an idempotent Demo Sandbox reset."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["reset_completed"]
    seed_version: str
    anchor_date: date
    counts: dict[str, int]
    scenario_count: int
    scenario_codes: list[str]


def build_sandbox_router(
    *,
    settings: AppSettings,
    verify_token: Callable[[Request], Awaitable[None]],
) -> APIRouter:
    """Create the sandbox router enforcing both auth and dual-gate environment checks."""
    router = APIRouter(prefix="/api/v1/sandbox", tags=["sandbox"])

    @router.post(
        "/reset",
        response_model=SandboxResetResponse,
        operation_id="resetSandbox",
        dependencies=[Depends(verify_token)],
    )
    async def reset_sandbox() -> SandboxResetResponse:
        if not settings.sandbox_reset_enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Sandbox reset is disabled: requires APP_ENV in ('local', 'demo') "
                    "and ALLOW_SANDBOX_RESET=true."
                ),
            )

        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as session, session.begin():
                summary = await reset_sandbox_ledger(session)
        finally:
            await engine.dispose()

        return SandboxResetResponse(
            status="reset_completed",
            seed_version=summary.seed_version,
            anchor_date=summary.anchor_date,
            counts=summary.counts,
            scenario_count=len(summary.scenario_codes),
            scenario_codes=list(summary.scenario_codes),
        )

    return router
