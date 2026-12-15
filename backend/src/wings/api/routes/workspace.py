"""Workspace WorkThread HTTP routes protected strictly by StaffAccount session."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Body, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.api.auth import AuthenticatedStaff
from wings.api.services.workspace import (
    CreateWorkThreadRequest,
    WorkspaceService,
    WorkThreadDetail,
    WorkThreadListResponse,
)


def build_workspace_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    require_staff: Callable[[Request], Awaitable[AuthenticatedStaff]],
) -> APIRouter:
    """Create StaffAccount-authenticated WorkThread list, create, and detail endpoints."""
    router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])

    def _service() -> WorkspaceService:
        return WorkspaceService(session_factory=get_session_factory())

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

    return router
