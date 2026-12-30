"""权限与组织管理（`/api/v1/admin`）薄 HTTP 路由（零 SQL，ADR-0008 / ADR-0017）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response, status

from wings.platform.workspace import (
    AdminGovernanceService,
    CreateRoleRequest,
    CreateStaffAccountRequest,
    OrgTreeResponse,
    PermissionListResponse,
    ResetStaffPasswordRequest,
    RoleListResponse,
    RoleSummary,
    SecurityAuditEventListResponse,
    SetStaffStatusRequest,
    StaffAccountListResponse,
    StaffAccountSummary,
    StaffDataScopeResponse,
    StaffEffectiveAccessResponse,
    StaffPrincipal,
    UpdateRoleRequest,
    UpdateStaffAccountRequest,
    UpdateStaffDataScopeRequest,
)
from wings.shared import ActorType, AuthorizationError, PermissionCode


def _make_permission_dependency(
    *,
    permissions: tuple[PermissionCode, ...],
    require_staff: Callable[[Request], Awaitable[StaffPrincipal]],
    get_admin_service: Callable[[], AdminGovernanceService],
) -> Callable[[Request, StaffPrincipal], Awaitable[StaffPrincipal]]:
    """构造管理接口权限校验依赖：任一指定权限码命中即放行，否则 403 并落盘越权审计。"""

    async def _require_permissions(
        request: Request,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StaffPrincipal:
        if staff.has_any_permission(*permissions):
            return staff
        perm_desc = ",".join(perm.value for perm in permissions)
        await get_admin_service().record_access_denied(
            actor=staff,
            resource_type="AdminAPI",
            resource_id=f"{request.method} {request.url.path}",
            reason="缺少管理治理接口所需权限码",
            required_permission=perm_desc,
        )
        raise AuthorizationError(
            f"缺少访问该管理接口所需的权限: {perm_desc}",
            code="permission_denied",
        )

    return _require_permissions


def build_admin_router(
    *,
    get_admin_service: Callable[[], AdminGovernanceService],
    require_staff: Callable[[Request], Awaitable[StaffPrincipal]],
) -> APIRouter:
    """创建 `/api/v1/admin` 权限与组织管理路由组。"""
    router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

    require_staff_manage = _make_permission_dependency(
        permissions=(PermissionCode.ADMIN_STAFF_MANAGE,),
        require_staff=require_staff,
        get_admin_service=get_admin_service,
    )
    require_data_scope_manage = _make_permission_dependency(
        permissions=(PermissionCode.ADMIN_DATA_SCOPE_MANAGE,),
        require_staff=require_staff,
        get_admin_service=get_admin_service,
    )
    require_effective_access_read = _make_permission_dependency(
        permissions=(
            PermissionCode.ADMIN_DATA_SCOPE_MANAGE,
            PermissionCode.ADMIN_STAFF_MANAGE,
        ),
        require_staff=require_staff,
        get_admin_service=get_admin_service,
    )
    require_audit_read = _make_permission_dependency(
        permissions=(PermissionCode.ADMIN_AUDIT_READ,),
        require_staff=require_staff,
        get_admin_service=get_admin_service,
    )
    require_role_manage = _make_permission_dependency(
        permissions=(PermissionCode.ADMIN_ROLE_MANAGE,),
        require_staff=require_staff,
        get_admin_service=get_admin_service,
    )

    @router.get(
        "/staff",
        response_model=StaffAccountListResponse,
        operation_id="listAdminStaff",
        summary="分页搜索员工账号（StaffAccount）列表（需 admin:staff:manage）",
    )
    async def list_admin_staff(
        q: str | None = Query(default=None, max_length=128),
        is_active: bool | None = Query(default=None),
        role_code: str | None = Query(default=None, max_length=64),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _actor: StaffPrincipal = Depends(require_staff_manage),
    ) -> StaffAccountListResponse:
        return await get_admin_service().list_staff_accounts(
            q=q,
            is_active=is_active,
            role_code=role_code,
            limit=limit,
            offset=offset,
        )

    @router.get(
        "/staff/{staff_id}",
        response_model=StaffAccountSummary,
        operation_id="getAdminStaff",
        summary="查询指定员工账号（StaffAccount）详情（需 admin:staff:manage）",
    )
    async def get_admin_staff(
        staff_id: str,
        _actor: StaffPrincipal = Depends(require_staff_manage),
    ) -> StaffAccountSummary:
        return await get_admin_service().get_staff_account(staff_id)

    @router.post(
        "/staff",
        response_model=StaffAccountSummary,
        status_code=status.HTTP_201_CREATED,
        operation_id="createAdminStaff",
        summary="新建员工账号（强制首登改密、多角色与初始数据域）（需 admin:staff:manage）",
    )
    async def create_admin_staff(
        payload: CreateStaffAccountRequest,
        actor: StaffPrincipal = Depends(require_staff_manage),
    ) -> StaffAccountSummary:
        return await get_admin_service().create_staff_account(actor=actor, request=payload)

    @router.patch(
        "/staff/{staff_id}",
        response_model=StaffAccountSummary,
        operation_id="updateAdminStaff",
        summary="编辑员工资料与多角色分配，保护最后一名活跃系统管理员（需 admin:staff:manage）",
    )
    async def update_admin_staff(
        staff_id: str,
        payload: UpdateStaffAccountRequest,
        actor: StaffPrincipal = Depends(require_staff_manage),
    ) -> StaffAccountSummary:
        return await get_admin_service().update_staff_account(
            actor=actor,
            staff_id=staff_id,
            request=payload,
        )

    @router.post(
        "/staff/{staff_id}/reset-password",
        response_model=StaffAccountSummary,
        operation_id="resetAdminStaffPassword",
        summary="重置员工密码（强制改密 + 递增 auth_version 秒级踢下线）（需 admin:staff:manage）",
    )
    async def reset_admin_staff_password(
        staff_id: str,
        payload: ResetStaffPasswordRequest,
        actor: StaffPrincipal = Depends(require_staff_manage),
    ) -> StaffAccountSummary:
        return await get_admin_service().reset_staff_password(
            actor=actor,
            staff_id=staff_id,
            request=payload,
        )

    @router.post(
        "/staff/{staff_id}/status",
        response_model=StaffAccountSummary,
        operation_id="setAdminStaffStatus",
        summary="停用或启用员工账号（不物理删除，停用秒级踢下线）（需 admin:staff:manage）",
    )
    async def set_admin_staff_status(
        staff_id: str,
        payload: SetStaffStatusRequest,
        actor: StaffPrincipal = Depends(require_staff_manage),
    ) -> StaffAccountSummary:
        return await get_admin_service().set_staff_active(
            actor=actor,
            staff_id=staff_id,
            request=payload,
        )

    @router.get(
        "/permissions",
        response_model=PermissionListResponse,
        operation_id="listAdminPermissions",
        summary="查询系统标准功能权限点（Permission）字典（需 admin:role:manage）",
    )
    async def list_admin_permissions(
        _actor: StaffPrincipal = Depends(require_role_manage),
    ) -> PermissionListResponse:
        return await get_admin_service().list_permissions()

    @router.get(
        "/roles",
        response_model=RoleListResponse,
        operation_id="listAdminRoles",
        summary="查询所有内置与自定义权限角色（Role）列表（需 admin:role:manage）",
    )
    async def list_admin_roles(
        _actor: StaffPrincipal = Depends(require_role_manage),
    ) -> RoleListResponse:
        return await get_admin_service().list_roles()

    @router.post(
        "/roles",
        response_model=RoleSummary,
        status_code=status.HTTP_201_CREATED,
        operation_id="createAdminRole",
        summary="创建自定义权限角色（Role）并配置权限包（需 admin:role:manage）",
    )
    async def create_admin_role(
        payload: CreateRoleRequest,
        actor: StaffPrincipal = Depends(require_role_manage),
    ) -> RoleSummary:
        return await get_admin_service().create_role(actor=actor, request=payload)

    @router.patch(
        "/roles/{role_id}",
        response_model=RoleSummary,
        operation_id="updateAdminRole",
        summary="编辑权限角色资料与权限包，保护内置编码与核心治理权限（需 admin:role:manage）",
    )
    async def update_admin_role(
        role_id: str,
        payload: UpdateRoleRequest,
        actor: StaffPrincipal = Depends(require_role_manage),
    ) -> RoleSummary:
        return await get_admin_service().update_role(
            actor=actor,
            role_id=role_id,
            request=payload,
        )

    @router.delete(
        "/roles/{role_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        operation_id="deleteAdminRole",
        summary="删除未被绑定的自定义权限角色，内置角色禁删（需 admin:role:manage）",
    )
    async def delete_admin_role(
        role_id: str,
        reason: str | None = Query(default=None, max_length=500),
        actor: StaffPrincipal = Depends(require_role_manage),
    ) -> Response:
        await get_admin_service().delete_role(actor=actor, role_id=role_id, reason=reason)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get(
        "/org-tree",
        response_model=OrgTreeResponse,
        operation_id="getAdminOrgTree",
        summary="获取只读 Client -> Site 组织目录树（需 admin:data_scope:manage）",
    )
    async def get_admin_org_tree(
        _actor: StaffPrincipal = Depends(require_data_scope_manage),
    ) -> OrgTreeResponse:
        return await get_admin_service().get_org_tree()

    @router.put(
        "/staff/{staff_id}/data-scope",
        response_model=StaffDataScopeResponse,
        operation_id="updateAdminStaffDataScope",
        summary="更新指定员工的三级数据域树形授权（需 admin:data_scope:manage）",
    )
    async def update_admin_staff_data_scope(
        staff_id: str,
        payload: UpdateStaffDataScopeRequest,
        actor: StaffPrincipal = Depends(require_data_scope_manage),
    ) -> StaffDataScopeResponse:
        return await get_admin_service().update_staff_data_scope(
            actor=actor,
            staff_id=staff_id,
            request=payload,
        )

    @router.get(
        "/staff/{staff_id}/effective-access",
        response_model=StaffEffectiveAccessResponse,
        operation_id="getAdminStaffEffectiveAccess",
        summary=(
            "聚合查询员工生效角色、合并权限码与生效数据域总览"
            "（需 admin:data_scope:manage 或 admin:staff:manage）"
        ),
    )
    async def get_admin_staff_effective_access(
        staff_id: str,
        _actor: StaffPrincipal = Depends(require_effective_access_read),
    ) -> StaffEffectiveAccessResponse:
        return await get_admin_service().get_staff_effective_access(staff_id)

    @router.get(
        "/audit-events",
        response_model=SecurityAuditEventListResponse,
        operation_id="listAdminSecurityAuditEvents",
        summary=(
            "按 4 类高敏事件、操作者、目标实体与时间范围分页检索安全审计台"
            "（需 admin:audit:read）"
        ),
    )
    async def list_admin_security_audit_events(
        category: str | None = Query(default=None, max_length=64),
        event_type: str | None = Query(default=None, max_length=64),
        actor_staff_id: str | None = Query(default=None, max_length=64),
        actor_type: ActorType | None = Query(default=None),
        actor_id: str | None = Query(default=None, max_length=64),
        target_type: str | None = Query(default=None, max_length=64),
        target_id: str | None = Query(default=None, max_length=64),
        since: datetime | None = Query(default=None),
        until: datetime | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _actor: StaffPrincipal = Depends(require_audit_read),
    ) -> SecurityAuditEventListResponse:
        return await get_admin_service().list_security_audit_events(
            category=category,
            event_type=event_type,
            actor_staff_id=actor_staff_id,
            actor_type=actor_type,
            actor_id=actor_id,
            target_type=target_type,
            target_id=target_id,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )

    return router
