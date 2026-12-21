"""轻量级 AG-UI 协议 SSE 流式接口（`POST /api/v1/ag-ui/runs`，零 SQL）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from wings.platform.workspace import AgUiRunRequest, AgUiRunService


def build_ag_ui_router(
    *,
    get_ag_ui_service: Callable[[], AgUiRunService],
    verify_token: Callable[[Request], Awaitable[None]],
) -> APIRouter:
    """创建轻量级 AG-UI SSE 流式路由。"""
    router = APIRouter(prefix="/api/v1/ag-ui", tags=["ag-ui"])

    @router.post(
        "/runs",
        operation_id="streamAgUiRun",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "AG-UI SSE event stream with 15s keepalive heartbeats.",
            },
            404: {"description": "Entity not found."},
            409: {"description": "Turn already claimed or executed (DB re-entry guard)."},
        },
        dependencies=[Depends(verify_token)],
    )
    async def stream_ag_ui_run(payload: AgUiRunRequest) -> StreamingResponse:
        iterator = await get_ag_ui_service().prepare_stream(payload)
        return StreamingResponse(
            iterator,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
