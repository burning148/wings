"""Read-only HTTP API router for versioned ComplianceRules and municipal labor parameters."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from wings.compliance_knowledge import (
    SUPPORTED_CITIES,
    CityParametersSummary,
    ComplianceKnowledgeService,
    ComplianceRuleView,
)


class ComplianceRulesListResponse(BaseModel):
    """Read-only response payload for the ComplianceRule version library."""

    model_config = ConfigDict(extra="forbid")

    rule_set_version: str
    supported_cities: list[str]
    total: int
    empty_reason: Literal["unsupported_jurisdiction"] | None = None
    rules: list[ComplianceRuleView]
    city_parameters: dict[str, CityParametersSummary]


def build_compliance_rules_router(
    *,
    get_session: Callable[[], AsyncIterator[AsyncSession]],
    verify_token: Callable[..., Awaitable[None]],
) -> APIRouter:
    """Create the read-only ComplianceRule library router."""
    router = APIRouter(
        prefix="/api/v1/compliance-rules",
        tags=["compliance-rules"],
        dependencies=[Depends(verify_token)],
    )

    @router.get(
        "",
        response_model=ComplianceRulesListResponse,
        operation_id="listComplianceRules",
        summary="List active Git-versioned ComplianceRules and SH/SZ municipal labor parameters",
    )
    async def list_compliance_rules(
        session: AsyncSession = Depends(get_session),
        city_code: str | None = Query(
            default=None,
            description="Optional jurisdiction filter (national, SH, SZ, 上海, 深圳)",
        ),
        category: str | None = Query(
            default=None,
            description="Optional ComplianceRule category filter",
        ),
        include_national: bool = Query(
            default=False,
            description="When filtering by SH or SZ, also include national core redline rules",
        ),
    ) -> ComplianceRulesListResponse:
        service = ComplianceKnowledgeService(session)
        rules, city_parameters, rule_set_version, empty_reason = await service.list_active_rules(
            city_code=city_code,
            category=category,
            include_national=include_national,
        )
        typed_empty: Literal["unsupported_jurisdiction"] | None = (
            "unsupported_jurisdiction" if empty_reason == "unsupported_jurisdiction" else None
        )
        return ComplianceRulesListResponse(
            rule_set_version=rule_set_version,
            supported_cities=list(SUPPORTED_CITIES.keys()),
            total=len(rules),
            empty_reason=typed_empty,
            rules=rules,
            city_parameters=city_parameters,
        )

    return router
