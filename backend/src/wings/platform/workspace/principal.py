"""已认证的内部员工账号（StaffAccount）主体值对象（ADR-0008 / ADR-0017）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from wings.shared import (
    ADMIN_PERMISSION_CODES,
    ActorRole,
    AuthorizationError,
    DataScope,
    PermissionCode,
)


@dataclass(frozen=True)
class StaffPrincipal:
    """从 PostgreSQL 实时解析出的已认证内部员工账号（StaffAccount）主体。"""

    id: str
    email: str
    phone: str | None
    display_name: str
    roles: tuple[str, ...] = ()
    permissions: frozenset[str] = frozenset()
    data_scope: DataScope = field(default_factory=DataScope.all_access)
    auth_version: int = 1
    must_change_password: bool = False
    primary_role: str = ""

    @property
    def role(self) -> ActorRole | None:
        """向后兼容主业务角色投影；纯 SystemAdmin 或自定义角色返回 None。"""
        if ActorRole.COMPLIANCE_REVIEWER.value in self.roles:
            return ActorRole.COMPLIANCE_REVIEWER
        if ActorRole.CASE_SPECIALIST.value in self.roles:
            return ActorRole.CASE_SPECIALIST
        if self.primary_role in (
            ActorRole.CASE_SPECIALIST.value,
            ActorRole.COMPLIANCE_REVIEWER.value,
        ):
            return ActorRole(self.primary_role)
        return None

    @property
    def display_role_code(self) -> str:
        """返回用于展示或令牌投影的主角色编码字符串。"""
        if self.primary_role:
            return self.primary_role
        if self.roles:
            return self.roles[0]
        return ""

    @property
    def audit_actor_role(self) -> str | None:
        """返回截断至 64 字符的审计角色标签，空串返回 None。"""
        return self.display_role_code[:64] or None

    def has_permission(self, permission: str | PermissionCode) -> bool:
        """判定当前员工是否持有指定功能权限点（Permission）。"""
        code = permission.value if isinstance(permission, PermissionCode) else permission
        return code in self.permissions

    def has_any_permission(self, *permissions: str | PermissionCode) -> bool:
        """判定当前员工是否至少持有给定权限码之一。"""
        return any(self.has_permission(perm) for perm in permissions)

    @property
    def has_admin_access(self) -> bool:
        """判定当前员工是否具备至少一项管理治理权限。"""
        return bool(self.permissions & ADMIN_PERMISSION_CODES)


def require_workspace_role(staff: StaffPrincipal) -> ActorRole:
    """要求员工持有兼容的一线业务角色，否则抛出 AuthorizationError（三权分立）。"""
    role = staff.role
    if role is None:
        raise AuthorizationError(
            "当前账号缺少工作空间业务角色权限，无法执行一线业务操作",
            code="workspace_role_required",
        )
    return role
