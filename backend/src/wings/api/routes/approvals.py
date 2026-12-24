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
from wings.shared import ActorRole, AuthorizationError, PermissionCode

_HITL_APPROVAL_PERMISSIONS: tuple[PermissionCode, ...] = (
    PermissionCode.APPROVAL_TICKET_STANDARD,
    PermissionCode.APPROVAL_RISK_HIGH,
    PermissionCode.APPROVAL_LEDGER_WRITE,
    PermissionCode.WORK_ITEM_REOPEN_AMEND,
)


async def _resolve_hitl_actor(
    *,
    staff: StaffPrincipal | None,
    header_role: ActorRole | None,
    hitl_service: HitlApprovalService,
    resource_type: str,
    resource_id: str,
) -> tuple[StaffPrincipal | None, ActorRole | None]:
    """解析 HITL 操作主体；已认证时强制执行改密门禁、角色头校验与审批权校验（防 ID 枚举）。"""
    if staff is not None:
        if staff.must_change_password:
            raise AuthorizationError(
                "请先修改初始密码后再继续访问系统",
                code="password_change_required",
            )
        if header_role is not None and header_role.value not in staff.roles:
            reason = (
                f"伪造或冲突的 X-Wings-Actor-Role 请求头 '{header_role.value}' "
                f"与当前员工账号角色 '{staff.display_role_code}' 不符"
            )
            await hitl_service.record_access_denied(
                actor_staff_id=staff.id,
                actor_role=staff.audit_actor_role,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=reason,
                data_scope=staff.data_scope,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forged role header conflicts with authenticated StaffAccount",
            )
        if not staff.has_any_permission(*_HITL_APPROVAL_PERMISSIONS):
            reason = "当前账号缺少一线业务审批权限（三权分立），禁止访问 HITL 审批接口"
            await hitl_service.record_access_denied(
                actor_staff_id=staff.id,
                actor_role=staff.audit_actor_role,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=reason,
                data_scope=staff.data_scope,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authenticated StaffAccount lacks frontline approval permission",
            )
        return staff, header_role if header_role is not None else staff.role
    if header_role is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Authentication session or X-Wings-Actor-Role header is required",
        )
    return None, header_role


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
        hitl_service = get_hitl_service()
        resolved_staff, effective_role = await _resolve_hitl_actor(
            staff=staff,
            header_role=x_wings_actor_role,
            hitl_service=hitl_service,
            resource_type="ApprovalRequest",
            resource_id=approval_id,
        )
        return await hitl_service.execute_approval_action(
            approval_id=approval_id,
            actor_role=effective_role,
            staff=resolved_staff,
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
        hitl_service = get_hitl_service()
        resolved_staff, effective_role = await _resolve_hitl_actor(
            staff=staff,
            header_role=x_wings_actor_role,
            hitl_service=hitl_service,
            resource_type=entity_type,
            resource_id=entity_id,
        )
        return await hitl_service.submit_takeover_reply(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=effective_role,
            staff=resolved_staff,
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
        hitl_service = get_hitl_service()
        resolved_staff, effective_role = await _resolve_hitl_actor(
            staff=staff,
            header_role=x_wings_actor_role,
            hitl_service=hitl_service,
            resource_type=entity_type,
            resource_id=entity_id,
        )
        return await hitl_service.reopen_and_amend(
            raw_entity_type=entity_type,
            entity_id=entity_id,
            actor_role=effective_role,
            staff=resolved_staff,
            payload=payload,
        )

    return router
