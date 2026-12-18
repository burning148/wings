"""Thin event ingestion HTTP routes (ticket-messages & compliance-reviews, zero SQL)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request, Response

from wings.verticals.compliance_reviews import (
    ComplianceReviewEventRequest,
    ComplianceReviewEventResponse,
    ComplianceReviewIntakeService,
)
from wings.verticals.tickets import (
    TicketIntakeService,
    TicketMessageEventRequest,
    TicketMessageEventResponse,
)


def build_events_router(
    *,
    get_ticket_intake: Callable[[], TicketIntakeService],
    get_compliance_intake: Callable[[], ComplianceReviewIntakeService],
    verify_token: Callable[[Request], Awaitable[None]],
) -> APIRouter:
    """Create the thin standard event ingestion router."""
    router = APIRouter(prefix="/api/v1/events", tags=["events"])

    @router.post(
        "/ticket-messages",
        response_model=TicketMessageEventResponse,
        responses={
            200: {"model": TicketMessageEventResponse},
            202: {"model": TicketMessageEventResponse},
        },
        operation_id="ingestTicketMessageEvent",
        dependencies=[Depends(verify_token)],
    )
    async def ingest_ticket_message_event(
        payload: TicketMessageEventRequest,
        response: Response,
    ) -> TicketMessageEventResponse:
        status_code, result = await get_ticket_intake().ingest(payload)
        response.status_code = status_code
        return result

    @router.post(
        "/compliance-reviews",
        response_model=ComplianceReviewEventResponse,
        responses={
            200: {"model": ComplianceReviewEventResponse},
            202: {"model": ComplianceReviewEventResponse},
        },
        operation_id="ingestComplianceReviewEvent",
        dependencies=[Depends(verify_token)],
    )
    async def ingest_compliance_review_event(
        payload: ComplianceReviewEventRequest,
        response: Response,
    ) -> ComplianceReviewEventResponse:
        status_code, result = await get_compliance_intake().ingest(payload)
        response.status_code = status_code
        return result

    return router
