"""Thin internal free Copilot HTTP routes protected by StaffAccount session (zero SQL)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from wings.platform.workspace import (
    CopilotMessageRequest,
    CopilotMessageResponse,
    CopilotSessionService,
    StaffPrincipal,
)


def build_copilot_router(
    *,
    get_copilot_service: Callable[[], CopilotSessionService],
    require_staff: Callable[[Request], Awaitable[StaffPrincipal]],
) -> APIRouter:
    """Create thin StaffAccount-authenticated internal Copilot conversation endpoints."""
    router = APIRouter(prefix="/api/v1/workspace/copilot", tags=["workspace"])

    @router.post(
        "/{thread_id}/messages",
        response_model=CopilotMessageResponse,
        operation_id="sendCopilotMessage",
        summary="Send a read-only lookup or ad-hoc compliance check message in Copilot",
    )
    async def send_copilot_message(
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> CopilotMessageResponse:
        return await get_copilot_service().send_message(
            thread_id=thread_id,
            payload=payload,
            staff=staff,
        )

    @router.post(
        "/{thread_id}/messages/stream",
        operation_id="streamCopilotMessage",
        summary="Stream real-time progress, reply deltas, and final WorkThreadDetail via SSE",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "SSE stream of progress, delta, and done frames.",
            },
        },
    )
    async def stream_copilot_message(
        thread_id: str,
        payload: CopilotMessageRequest,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StreamingResponse:
        iterator = await get_copilot_service().prepare_message_stream(
            thread_id=thread_id,
            payload=payload,
            staff=staff,
        )
        return StreamingResponse(
            iterator,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "Content-Encoding": "identity",
                "X-Accel-Buffering": "no",
            },
        )

    return router
