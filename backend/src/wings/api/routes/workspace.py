"""Workspace WorkThread HTTP routes protected strictly by StaffAccount session."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Body, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import DEFAULT_KEEPALIVE_SECONDS, TicketWorkflowDependencies
from wings.api.auth import AuthenticatedStaff
from wings.api.services.workspace import (
    CreateWorkThreadRequest,
    WorkspaceService,
    WorkThreadDetail,
    WorkThreadListResponse,
)
from wings.api.services.workspace_actions import (
    ConfirmWorkThreadRequest,
    SendThreadMessageRequest,
    WorkspaceActionService,
    WorkspaceThreadMutationResponse,
)


def build_workspace_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    require_staff: Callable[[Request], Awaitable[AuthenticatedStaff]],
    get_workflow_deps: Callable[[], TicketWorkflowDependencies] | None = None,
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
) -> APIRouter:
    """Create StaffAccount-authenticated WorkThread list, create, detail, stream, and confirm."""
    router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])

    def _service() -> WorkspaceService:
        return WorkspaceService(session_factory=get_session_factory())

    def _action_service() -> WorkspaceActionService:
        return WorkspaceActionService(
            session_factory=get_session_factory(),
            get_workflow_deps=get_workflow_deps,
            keepalive_seconds=keepalive_seconds,
        )

    @router.get(
        "/threads",
        response_model=WorkThreadListResponse,
        operation_id="listWorkspaceThreads",
        summary="List role-scoped pending and recent WorkThreads for the authenticated staff",
    )
    async def list_workspace_threads(
        q: str | None = Query(
            default=None,
            description="Case-insensitive substring filter on title and subtitle",
        ),
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> WorkThreadListResponse:
        return await _service().list_threads(staff=staff, query=q)

    @router.post(
        "/threads",
        response_model=WorkThreadDetail,
        status_code=status.HTTP_201_CREATED,
        operation_id="createCopilotThread",
        summary="Create an empty Copilot WorkThread owned by the authenticated staff",
    )
    async def create_copilot_thread(
        payload: CreateWorkThreadRequest | None = Body(default=None),
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await _service().create_copilot_thread(
            staff=staff,
            title=payload.title if payload is not None else None,
        )

    @router.get(
        "/threads/{thread_id}",
        response_model=WorkThreadDetail,
        operation_id="getWorkspaceThreadDetail",
        summary="Get unified WorkThreadDetail with clean evidence, messages, and draft",
    )
    async def get_workspace_thread_detail(
        thread_id: str,
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await _service().get_thread_detail(staff=staff, thread_id=thread_id)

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
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> StreamingResponse:
        iterator = await _action_service().prepare_stream(staff=staff, thread_id=thread_id)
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
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> WorkThreadDetail:
        return await _action_service().confirm_thread(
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
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> WorkspaceThreadMutationResponse:
        return await _action_service().send_thread_message(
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
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> StreamingResponse:
        iterator = await _action_service().prepare_thread_message_stream(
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
        summary="Execute a pending inline action confirmation card (escalate / takeover / amend)",
    )
    async def confirm_workspace_thread_action(
        thread_id: str,
        confirm_id: str,
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> WorkspaceThreadMutationResponse:
        return await _action_service().confirm_thread_action(
            staff=staff,
            thread_id=thread_id,
            confirm_id=confirm_id,
        )

    return router
