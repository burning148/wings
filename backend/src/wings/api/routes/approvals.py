"""Synchronous HITL Approval & Entity Takeover / Reopen-Amend HTTP routers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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


def build_hitl_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    verify_token: Callable[[Request], Awaitable[None]],
) -> APIRouter:
    """Create synchronous HITL approval action and entity takeover endpoints."""
    router = APIRouter(
        prefix="/api/v1",
        tags=["hitl-approvals"],
        dependencies=[Depends(verify_token)],
    )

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
        x_wings_actor_role: ActorRole = Header(
            ...,
            alias="X-Wings-Actor-Role",
            description=(
                "Operator role enforcing strict HITL boundary (CaseSpecialist | ComplianceReviewer)"
            ),
        ),
    ) -> ApprovalActionResponse:
        service = HitlApprovalService(session_factory=get_session_factory())
        return await service.execute_approval_action(
            approval_id=approval_id,
            actor_role=x_wings_actor_role,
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
        x_wings_actor_role: ActorRole = Header(
            ...,
            alias="X-Wings-Actor-Role",
            description="Operator role authorizing human takeover completion",
        ),
    ) -> TakeoverReplyResponse:
        service = HitlApprovalService(session_factory=get_session_factory())
        return await service.submit_takeover_reply(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=x_wings_actor_role,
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
        x_wings_actor_role: ActorRole = Header(
            ...,
            alias="X-Wings-Actor-Role",
            description="Operator role authorizing Reopen & Amend",
        ),
    ) -> ReopenAmendResponse:
        service = HitlApprovalService(session_factory=get_session_factory())
        return await service.reopen_and_amend(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=x_wings_actor_role,
            payload=payload,
        )

    return router
