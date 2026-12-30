"""受员工账号（StaffAccount）会话保护的轻量级工作空间会话路由（零 SQL）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Body, Depends, Header, Query, Request, status
from fastapi.responses import StreamingResponse

from wings.platform.agent_runtime import DEFAULT_KEEPALIVE_SECONDS
from wings.platform.rate_limit import RateLimiter
from wings.platform.workspace import (
    ConfirmWorkThreadRequest,
    CopilotSessionService,
    CreateWorkThreadRequest,
    ResolveThreadActionRequest,
    SendThreadMessageRequest,
    StaffPrincipal,
    ThreadListView,
    ThreadViewStateResponse,
    UpdateThreadViewStateRequest,
    WorkspaceActionService,
    WorkspaceService,
    WorkspaceThreadMutationResponse,
    WorkThreadDetail,
    WorkThreadListResponse,
)


def build_workspace_router(
    *,
    get_workspace_service: Callable[[], WorkspaceService],
    get_action_service: Callable[[], WorkspaceActionService],
    get_copilot_service: Callable[[], CopilotSessionService],
    require_staff: Callable[[Request], Awaitable[StaffPrincipal]],
    get_rate_limiter: Callable[[], RateLimiter] | None = None,
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
) -> APIRouter:
    """创建受员工账号鉴权的工作会话（WorkThread）列表、创建、详情、流式与确认路由。"""
    router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])

    @router.get(
        "/threads",
        response_model=WorkThreadListResponse,
        operation_id="listWorkspaceThreads",
        summary="List role-scoped pending and recent WorkThreads for the authenticated staff",
    )
    async def list_workspace_threads(
        q: str | None = Query(
            default=None,
            description=(
                "Case-insensitive pg_trgm search across titles, custom title, "
                "subtitle, and message content"
            ),
        ),
        view: ThreadListView = Query(
            default="active",
            description="List view filter: active (default) or archived",
        ),
        cursor: str | None = Query(
            default=None,
            description="Base64url JSON pagination cursor ({updated_at, id}) from previous page",
        ),
        limit: int = Query(
            default=30,
            ge=1,
            le=100,
            description="Maximum number of regular threads returned per page (1-100)",
        ),
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkThreadListResponse:
        return await get_workspace_service().list_threads(
            staff=staff,
            query=q,
            view=view,
            cursor=cursor,
            limit=limit,
        )

    @router.post(
        "/threads",
        response_model=WorkThreadDetail,
        status_code=status.HTTP_201_CREATED,
        operation_id="createCopilotThread",
        summary="Create an empty Copilot WorkThread owned by the authenticated staff",
    )
    async def create_copilot_thread(
        payload: CreateWorkThreadRequest | None = Body(default=None),
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await get_workspace_service().create_copilot_thread(
            staff=staff,
            title=payload.title if payload is not None else None,
        )

    @router.post(
        "/threads/messages/stream",
        operation_id="streamNewWorkspaceThreadMessage",
        summary="Atomically create a Copilot WorkThread from the first message and stream SSE",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": (
                    "SSE stream starting with thread_created followed by "
                    "progress, delta, and done frames."
                ),
            },
        },
    )
    async def stream_new_workspace_thread_message(
        payload: SendThreadMessageRequest,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StreamingResponse:
        if get_rate_limiter is not None:
            await get_rate_limiter().enforce_staff_message(staff_id=staff.id)
        iterator = await get_copilot_service().prepare_lazy_message_stream(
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

    @router.get(
        "/threads/{thread_id}",
        response_model=WorkThreadDetail,
        operation_id="getWorkspaceThreadDetail",
        summary="Get unified WorkThreadDetail with clean evidence, messages, and draft",
    )
    async def get_workspace_thread_detail(
        thread_id: str,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await get_workspace_service().get_thread_detail(staff=staff, thread_id=thread_id)

    @router.patch(
        "/threads/{thread_id}/view-state",
        response_model=ThreadViewStateResponse,
        operation_id="updateWorkspaceThreadViewState",
        summary="Update staff-scoped view state (rename, pin, archive, soft-delete/undo)",
    )
    async def update_workspace_thread_view_state(
        thread_id: str,
        payload: UpdateThreadViewStateRequest,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> ThreadViewStateResponse:
        return await get_workspace_service().update_thread_view_state(
            staff=staff,
            thread_id=thread_id,
            payload=payload,
        )

    @router.get(
        "/threads/{thread_id}/run/stream",
        operation_id="reconnectWorkspaceThreadRunStream",
        summary=(
            "Reconnect to a background run with Last-Event-ID or after_seq resume, "
            "or receive terminal done frame within retention window"
        ),
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": (
                    "Standard SSE frames carrying id: {run_id}:{seq}. Resumes strictly after "
                    "the given cursor, replays persisted events when omitted, or immediately "
                    "returns terminal done/error frame within retention window."
                ),
            },
            403: {"description": "Authenticated staff does not own this background run."},
            404: {
                "description": (
                    "No active background run or retained run events for the given WorkThread."
                ),
            },
        },
    )
    async def reconnect_workspace_thread_run_stream(
        thread_id: str,
        last_event_id: str | None = Header(
            default=None,
            alias="Last-Event-ID",
            description="Standard SSE resume cursor formatted as {run_id}:{seq} or seq.",
        ),
        after_seq: int | None = Query(
            default=None,
            ge=0,
            description="Fallback resume cursor sequence when Last-Event-ID header is absent.",
        ),
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StreamingResponse:
        iterator = await get_workspace_service().prepare_run_reconnect_stream(
            staff=staff,
            thread_id=thread_id,
            last_event_id=last_event_id,
            after_seq=after_seq,
            keepalive_seconds=keepalive_seconds,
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

    @router.post(
        "/threads/{thread_id}/run/stop",
        response_model=WorkThreadDetail,
        operation_id="stopWorkspaceThreadRun",
        summary=(
            "Explicitly stop an active background run and persist partial reply with stopped trace"
        ),
    )
    async def stop_workspace_thread_run(
        thread_id: str,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await get_workspace_service().stop_thread_run(
            staff=staff,
            thread_id=thread_id,
        )

    @router.get(
        "/threads/{thread_id}/stream",
        operation_id="streamWorkspaceThreadProgress",
        summary="Stream human-readable progress events and final WorkThreadDetail via SSE",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "Calm business-readable progress frames followed by final detail.",
            },
        },
    )
    async def stream_workspace_thread_progress(
        thread_id: str,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StreamingResponse:
        iterator = await get_action_service().prepare_stream(staff=staff, thread_id=thread_id)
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

    @router.post(
        "/threads/{thread_id}/confirm",
        response_model=WorkThreadDetail,
        operation_id="confirmWorkspaceThreadDraft",
        summary="Confirm pending WorkThread draft (with optional inline edits) via HITL service",
    )
    async def confirm_workspace_thread_draft(
        thread_id: str,
        payload: ConfirmWorkThreadRequest | None = Body(default=None),
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await get_action_service().confirm_thread(
            staff=staff,
            thread_id=thread_id,
            payload=payload,
        )

    @router.post(
        "/threads/{thread_id}/messages",
        response_model=WorkspaceThreadMutationResponse,
        operation_id="sendWorkspaceThreadMessage",
        summary="Send natural-language chat-as-action command on Ticket or ComplianceReview thread",
    )
    async def send_workspace_thread_message(
        thread_id: str,
        payload: SendThreadMessageRequest,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkspaceThreadMutationResponse:
        if get_rate_limiter is not None:
            await get_rate_limiter().enforce_staff_message(staff_id=staff.id)
        return await get_action_service().send_thread_message(
            staff=staff,
            thread_id=thread_id,
            payload=payload,
        )

    @router.post(
        "/threads/{thread_id}/messages/stream",
        operation_id="streamWorkspaceThreadMessage",
        summary="Stream progress, reply deltas, and final WorkThreadDetail for thread commands",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "SSE stream of progress, delta, and done frames.",
            },
        },
    )
    async def stream_workspace_thread_message(
        thread_id: str,
        payload: SendThreadMessageRequest,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StreamingResponse:
        if get_rate_limiter is not None:
            await get_rate_limiter().enforce_staff_message(staff_id=staff.id)
        iterator = await get_action_service().prepare_thread_message_stream(
            staff=staff,
            thread_id=thread_id,
            payload=payload,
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

    @router.post(
        "/threads/{thread_id}/confirm-action/{confirm_id}",
        response_model=WorkspaceThreadMutationResponse,
        operation_id="confirmWorkspaceThreadAction",
        summary="处理工作会话拟议动作确认卡",
    )
    async def confirm_workspace_thread_action(
        thread_id: str,
        confirm_id: str,
        payload: ResolveThreadActionRequest | None = Body(default=None),
        staff: StaffPrincipal = Depends(require_staff),
    ) -> WorkspaceThreadMutationResponse:
        return await get_action_service().confirm_thread_action(
            staff=staff,
            thread_id=thread_id,
            confirm_id=confirm_id,
            payload=payload,
        )

    return router
