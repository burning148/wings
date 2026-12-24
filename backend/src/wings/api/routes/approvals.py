"""轻量级同步 HITL 审批与人工接管/重开更正 HTTP 路由（零 SQL）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from wings.platform.hitl import (
    ApprovalActionRequest,
    ApprovalActionResponse,
    HitlApprovalService,
    ReopenAmendRequest,
    ReopenAmendResponse,
    TakeoverReplyRequest,
    TakeoverReplyResponse,
)
from wings.platform.workspace import StaffPrincipal
from wings.shared import ActorRole


def _resolve_hitl_actor_role(
    staff: StaffPrincipal | None,
    header_role: ActorRole | None,
) -> ActorRole:
    """已认证时强制使用服务端绑定的员工账号（StaffAccount）角色，拒绝伪造不匹配。"""
    if staff is not None:
        if staff.role is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authenticated StaffAccount lacks frontline approval role",
            )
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
    get_hitl_service: Callable[[], HitlApprovalService],
    verify_token: Callable[[Request], Awaitable[None]],
    get_optional_staff: Callable[[Request], Awaitable[StaffPrincipal | None]] | None = None,
) -> APIRouter:
    """创建轻量级同步 HITL 审批动作与人工接管接口路由。"""
    router = APIRouter(
        prefix="/api/v1",
        tags=["approvals"],
        dependencies=[Depends(verify_token)],
    )

    async def _optional_staff_dep(request: Request) -> StaffPrincipal | None:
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
        staff: StaffPrincipal | None = Depends(_optional_staff_dep),
    ) -> ApprovalActionResponse:
        effective_role = _resolve_hitl_actor_role(staff, x_wings_actor_role)
        return await get_hitl_service().execute_approval_action(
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
        staff: StaffPrincipal | None = Depends(_optional_staff_dep),
    ) -> TakeoverReplyResponse:
        effective_role = _resolve_hitl_actor_role(staff, x_wings_actor_role)
        return await get_hitl_service().submit_takeover_reply(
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
        staff: StaffPrincipal | None = Depends(_optional_staff_dep),
    ) -> ReopenAmendResponse:
        effective_role = _resolve_hitl_actor_role(staff, x_wings_actor_role)
        return await get_hitl_service().reopen_and_amend(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=effective_role,
            payload=payload,
        )

    return router
