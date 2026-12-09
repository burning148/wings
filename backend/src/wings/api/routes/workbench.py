"""Workbench read-only query endpoints: Approval Queue, Cases List, and 4-piece Cockpit Detail."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.api.services.workbench import (
    ApprovalQueueResponse,
    CaseDetailResponse,
    CaseListResponse,
    WorkbenchQueryService,
)
from wings.model_gateway import SpendReader
from wings.shared import ActorRole, ApprovalStatus, RiskLevel


def build_workbench_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    daily_budget_cny: Decimal,
    monthly_budget_cny: Decimal,
    verify_token: Callable[[Request], Awaitable[None]],
    spend_reader: SpendReader | None = None,
) -> APIRouter:
    """Create read-only workbench query endpoints for approvals and cases."""
    router = APIRouter(
        prefix="/api/v1",
        tags=["workbench"],
        dependencies=[Depends(verify_token)],
    )

    def _service() -> WorkbenchQueryService:
        return WorkbenchQueryService(
            session_factory=get_session_factory(),
            daily_budget_cny=daily_budget_cny,
            monthly_budget_cny=monthly_budget_cny,
            spend_reader=spend_reader,
        )

    @router.get(
        "/approvals",
        response_model=ApprovalQueueResponse,
        operation_id="listApprovals",
        summary="List ApprovalRequests with real-time SLA overdue calculation and priority sorting",
    )
    async def list_approvals(
        assigned_role: ActorRole | None = Query(
            default=None,
            description="Filter approvals by assigned workbench role",
        ),
        approval_status: ApprovalStatus | Literal["all"] = Query(
            default=ApprovalStatus.PENDING,
            alias="status",
            description="Approval status filter (default 'pending', or 'all')",
        ),
        risk_level: RiskLevel | None = Query(
            default=None,
            description="Filter by RiskLevel (low | medium | high)",
        ),
        overdue_only: bool = Query(
            default=False,
            description="When true, return only overdue pending approvals",
        ),
        entity_type: str | None = Query(
            default=None,
            description="Optional entity_type filter (Ticket | ComplianceReview)",
        ),
    ) -> ApprovalQueueResponse:
        return await _service().list_approvals(
            assigned_role=assigned_role,
            approval_status=approval_status,
            risk_level=risk_level,
            overdue_only=overdue_only,
            entity_type=entity_type,
        )

    @router.get(
        "/cases",
        response_model=CaseListResponse,
        operation_id="listCases",
        summary=(
            "List all Tickets and ComplianceReviews with high-signal feedback filters "
            "& budget banner"
        ),
    )
    async def list_cases(
        entity_type: str | None = Query(
            default=None,
            description="Optional entity_type filter (Ticket | ComplianceReview)",
        ),
        case_status: str | None = Query(
            default=None,
            alias="status",
            description="Optional entity lifecycle status filter",
        ),
        risk_level: RiskLevel | None = Query(
            default=None,
            description="Optional RiskLevel filter",
        ),
        assigned_role: ActorRole | None = Query(
            default=None,
            description="Optional assigned ApprovalRequest role filter",
        ),
        high_signal_only: bool = Query(
            default=False,
            description="When true, return only the 4 high-signal feedback categories",
        ),
    ) -> CaseListResponse:
        return await _service().list_cases(
            entity_type=entity_type,
            entity_status=case_status,
            risk_level=risk_level,
            assigned_role=assigned_role,
            high_signal_only=high_signal_only,
        )

    @router.get(
        "/cases/{entity_type}/{entity_id}",
        response_model=CaseDetailResponse,
        operation_id="getCaseDetail",
        summary=(
            "Get full 4-piece approval cockpit detail, citations, outbound history, "
            "traces, and audits"
        ),
    )
    async def get_case_detail(
        entity_type: str,
        entity_id: str,
    ) -> CaseDetailResponse:
        return await _service().get_case_detail(
            raw_entity_type=entity_type,
            entity_id=entity_id,
        )

    return router
