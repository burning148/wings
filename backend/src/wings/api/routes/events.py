"""轻量级事件接入 HTTP 路由（服务工单消息与合规预审单事件，零 SQL）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request, Response

from wings.platform.rate_limit import RateLimiter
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
    get_rate_limiter: Callable[[], RateLimiter] | None = None,
) -> APIRouter:
    """创建轻量级标准事件接入路由。"""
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
        if get_rate_limiter is not None:
            await get_rate_limiter().enforce_event_ingest(source="ticket_messages")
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
        if get_rate_limiter is not None:
            await get_rate_limiter().enforce_event_ingest(source="compliance_reviews")
        status_code, result = await get_compliance_intake().ingest(payload)
        response.status_code = status_code
        return result

    return router
