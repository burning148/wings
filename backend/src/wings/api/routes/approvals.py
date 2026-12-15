"""Synchronous HITL Approval & Entity Takeover / Reopen-Amend HTTP routers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.api.auth import AuthenticatedStaff
from wings.api.services.hitl import (
    ApprovalActionRequest,
    ApprovalActionResponse,
    HitlApprovalService,
    ReopenAmendRequest,
    ReopenAmendResponse,
    TakeoverReplyRequest,
    TakeoverReplyResponse,
)
from wings.shared import ActorRole


def _resolve_hitl_actor_role(
    staff: AuthenticatedStaff | None,
    header_role: ActorRole | None,
) -> ActorRole:
    """Enforce server-bound StaffAccount role when authenticated; reject spoofed mismatch."""
    if staff is not None:
        if header_role is not None and header_role != staff.role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forged role header conflicts with authenticated StaffAccount",
            )
        return staff.role
    if header_role is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Authentication session or X-Wings-Actor-Role header is required",
        )
    return header_role


def build_hitl_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    verify_token: Callable[[Request], Awaitable[None]],
    get_optional_staff: Callable[[Request], Awaitable[AuthenticatedStaff | None]] | None = None,
) -> APIRouter:
    """Create synchronous HITL approval action and entity takeover endpoints."""
    router = APIRouter(
        prefix="/api/v1",
        tags=["approvals"],
        dependencies=[Depends(verify_token)],
    )

    async def _optional_staff_dep(request: Request) -> AuthenticatedStaff | None:
        if get_optional_staff is None:
            return None
        return await get_optional_staff(request)

    @router.post(
        "/approvals/{approval_id}/actions",
        response_model=ApprovalActionResponse,
        operation_id="executeApprovalAction",
        summary=(
            "Execute synchronous HITL approval action "
            "(approve/edit_and_approve/reject_and_takeover/escalate)"
        ),
    )
    async def execute_approval_action(
        approval_id: str,
        payload: ApprovalActionRequest,
        x_wings_actor_role: ActorRole | None = Header(
            default=None,
            alias="X-Wings-Actor-Role",
            description=(
                "Legacy operator role header; rejected with 403 if conflicting with "
                "StaffAccount session"
            ),
        ),
        staff: AuthenticatedStaff | None = Depends(_optional_staff_dep),
    ) -> ApprovalActionResponse:
        effective_role = _resolve_hitl_actor_role(staff, x_wings_actor_role)
        service = HitlApprovalService(session_factory=get_session_factory())
        return await service.execute_approval_action(
            approval_id=approval_id,
            actor_role=effective_role,
            payload=payload,
        )

    @router.post(
        "/entities/{entity_type}/{entity_id}/takeover-reply",
        response_model=TakeoverReplyResponse,
        operation_id="submitHumanTakeoverReply",
        summary="Submit human-authored OutboundMessage for a human_takeover entity and resolve it",
    )
    async def submit_human_takeover_reply(
        entity_type: str,
        entity_id: str,
        payload: TakeoverReplyRequest,
        x_wings_actor_role: ActorRole | None = Header(
            default=None,
            alias="X-Wings-Actor-Role",
            description=(
                "Legacy operator role header; rejected with 403 if conflicting with "
                "StaffAccount session"
            ),
        ),
        staff: AuthenticatedStaff | None = Depends(_optional_staff_dep),
    ) -> TakeoverReplyResponse:
        effective_role = _resolve_hitl_actor_role(staff, x_wings_actor_role)
        service = HitlApprovalService(session_factory=get_session_factory())
        return await service.submit_takeover_reply(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=effective_role,
            payload=payload,
        )

    @router.post(
        "/entities/{entity_type}/{entity_id}/reopen-amend",
        response_model=ReopenAmendResponse,
        operation_id="reopenAndAmendEntity",
        summary=(
            "Append-Only Reopen & Amend a closed entity into human_takeover "
            "with amending OutboundMessage"
        ),
    )
    async def reopen_and_amend_entity(
        entity_type: str,
        entity_id: str,
        payload: ReopenAmendRequest,
        x_wings_actor_role: ActorRole | None = Header(
            default=None,
            alias="X-Wings-Actor-Role",
            description=(
                "Legacy operator role header; rejected with 403 if conflicting with "
                "StaffAccount session"
            ),
        ),
        staff: AuthenticatedStaff | None = Depends(_optional_staff_dep),
    ) -> ReopenAmendResponse:
        effective_role = _resolve_hitl_actor_role(staff, x_wings_actor_role)
        service = HitlApprovalService(session_factory=get_session_factory())
        return await service.reopen_and_amend(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=effective_role,
            payload=payload,
        )

    return router
