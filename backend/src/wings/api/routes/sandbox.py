"""Dual-gated Demo Sandbox reset endpoint (`POST /api/v1/sandbox/reset`)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from wings.api.config import AppSettings
from wings.delivery_and_audit import reset_sandbox_audit_and_traces
from wings.domain_ledger.sandbox_seed import (
    DEMO_SCENARIOS,
    SEED_VERSION,
    DemoScenario,
    reset_sandbox_ledger,
)


class SandboxScenarioItem(BaseModel):
    """Single preset Demo Sandbox scenario exposed read-only for the Event Simulator."""

    model_config = ConfigDict(extra="forbid")

    code: str
    stream: Literal["ticket", "compliance_review"]
    category: Literal[
        "c_attendance_payout",
        "c_high_risk_adversarial",
        "b_compliance_review",
    ]
    title: str
    expected_tier: Literal["L1", "L2"]
    worker_code: str | None = None
    client_code: str
    site_code: str | None = None
    settlement_batch_code: str | None = None
    review_type: Literal["job_posting", "management_script", "settlement_batch"] | None = None
    sample_payload: str
    followup_payload: str | None = None
    api_endpoint: Literal[
        "/api/v1/events/ticket-messages",
        "/api/v1/events/compliance-reviews",
    ]


class SandboxScenariosResponse(BaseModel):
    """Read-only catalog of the 10 preset Demo Sandbox scenarios."""

    model_config = ConfigDict(extra="forbid")

    seed_version: str
    total: int
    items: list[SandboxScenarioItem]


def _serialize_scenario(scenario: DemoScenario) -> SandboxScenarioItem:
    sample_payload = scenario.sample_payload
    followup_payload: str | None = None
    if "；【并发追问】" in sample_payload:
        first_part, second_part = sample_payload.split("；【并发追问】", 1)
        sample_payload = first_part.strip()
        followup_payload = second_part.strip()

    review_type: Literal["job_posting", "management_script", "settlement_batch"] | None = None
    if scenario.stream == "compliance_review":
        if scenario.code == "SCN-10-BATCH-FOUR-FLOW-OVERLAP":
            review_type = "settlement_batch"
        else:
            review_type = "job_posting"

    api_endpoint: Literal[
        "/api/v1/events/ticket-messages",
        "/api/v1/events/compliance-reviews",
    ] = (
        "/api/v1/events/ticket-messages"
        if scenario.stream == "ticket"
        else "/api/v1/events/compliance-reviews"
    )

    return SandboxScenarioItem(
        code=scenario.code,
        stream=scenario.stream,
        category=scenario.category,
        title=scenario.title,
        expected_tier=scenario.expected_tier,
        worker_code=scenario.worker_code,
        client_code=scenario.client_code,
        site_code=scenario.site_code,
        settlement_batch_code=scenario.settlement_batch_code,
        review_type=review_type,
        sample_payload=sample_payload,
        followup_payload=followup_payload,
        api_endpoint=api_endpoint,
    )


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

    @router.get(
        "/scenarios",
        response_model=SandboxScenariosResponse,
        operation_id="listSandboxScenarios",
        summary="List all 10 preset Demo Sandbox scenarios single-sourced from backend seed",
        dependencies=[Depends(verify_token)],
    )
    async def list_sandbox_scenarios() -> SandboxScenariosResponse:
        items = [_serialize_scenario(s) for s in DEMO_SCENARIOS]
        return SandboxScenariosResponse(
            seed_version=SEED_VERSION,
            total=len(items),
            items=items,
        )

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
                await reset_sandbox_audit_and_traces(session)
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
