"""三层解耦 RBAC 权限码字典、内置角色定义与不可变 DataScope 值对象（ADR-0017）。

严格零数据库 / 零 LLM / 零 HTTP 依赖，位于共享纯领域内核 `wings.shared`。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from wings.shared.enums import ActorRole


class PermissionCode(StrEnum):
    """Wings 标准原子级功能权限点（Permission）字典。"""

    WORKSPACE_USE = "workspace:use"
    LEDGER_READ = "ledger:read"
    APPROVAL_TICKET_STANDARD = "approval:ticket:standard"
    APPROVAL_RISK_HIGH = "approval:risk:high"
    WORK_ITEM_REOPEN_AMEND = "work_item:reopen_amend"
    # Phase 2 预置：大额调账 / 冲正审批（ADR-0012）
    APPROVAL_LEDGER_WRITE = "approval:ledger:write"
    # Phase 3 预置：合规规则发布 / 回滚（ADR-0014）
    COMPLIANCE_RULE_PUBLISH = "compliance_rule:publish"
    # Phase 3 预置：显式查看加密附件原件（ADR-0015）
    ATTACHMENT_VIEW_ORIGINAL = "attachment:view_original"
    # 权限与组织管理治理权限
    ADMIN_STAFF_MANAGE = "admin:staff:manage"
    ADMIN_ROLE_MANAGE = "admin:role:manage"
    ADMIN_DATA_SCOPE_MANAGE = "admin:data_scope:manage"
    ADMIN_AUDIT_READ = "admin:audit:read"


ADMIN_PERMISSION_CODES: frozenset[str] = frozenset(
    {
        PermissionCode.ADMIN_STAFF_MANAGE.value,
        PermissionCode.ADMIN_ROLE_MANAGE.value,
        PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value,
        PermissionCode.ADMIN_AUDIT_READ.value,
    }
)


@dataclass(frozen=True, slots=True)
class PermissionDefinition:
    """标准功能权限点（Permission）元数据定义。"""

    code: str
    category: str
    name: str
    description: str
    is_builtin: bool = True


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    """内置权限角色（Role）元数据与默认权限包定义。"""

    id: str
    code: str
    name: str
    description: str
    permission_codes: tuple[str, ...]
    is_builtin: bool = True


STANDARD_PERMISSION_DEFINITIONS: tuple[PermissionDefinition, ...] = (
    PermissionDefinition(
        code=PermissionCode.WORKSPACE_USE.value,
        category="workspace",
        name="使用工作空间",
        description="访问内部智能工作空间、发起自由查证对话与查看授权范围内的工作会话。",
    ),
    PermissionDefinition(
        code=PermissionCode.LEDGER_READ.value,
        category="workspace",
        name="只读台账查证",
        description="通过 AI 只读工具在授权数据域范围内查询零工班次、结算与批次事实。",
    ),
    PermissionDefinition(
        code=PermissionCode.APPROVAL_TICKET_STANDARD.value,
        category="approval",
        name="常规工单审批",
        description="审批低/中风险人工审批单、执行常规确认或向上升级转交。",
    ),
    PermissionDefinition(
        code=PermissionCode.APPROVAL_RISK_HIGH.value,
        category="approval",
        name="高危风控审批",
        description="审批高风险劳资投诉、合规拦截放行与升级案件裁决。",
    ),
    PermissionDefinition(
        code=PermissionCode.WORK_ITEM_REOPEN_AMEND.value,
        category="approval",
        name="已闭环重开更正",
        description="对已闭环的服务工单或合规预审单发起追加更正并留存审计轨迹。",
    ),
    PermissionDefinition(
        code=PermissionCode.APPROVAL_LEDGER_WRITE.value,
        category="approval",
        name="大额调账与冲正审批",
        description="Phase 2 预置：审批台账补差、扣款更正与红字冲正等受控写动作。",
    ),
    PermissionDefinition(
        code=PermissionCode.COMPLIANCE_RULE_PUBLISH.value,
        category="governance",
        name="合规规则发布与回滚",
        description="Phase 3 预置：在线发布、停用或回滚版本化合规规则条目。",
    ),
    PermissionDefinition(
        code=PermissionCode.ATTACHMENT_VIEW_ORIGINAL.value,
        category="security",
        name="查看加密附件原件",
        description="Phase 3 预置：显式查看加密存储的业务附件原件并强制记录审计事件。",
    ),
    PermissionDefinition(
        code=PermissionCode.ADMIN_STAFF_MANAGE.value,
        category="admin",
        name="员工账号管理",
        description="新建、编辑、停启用内部员工账号、分配角色与重置密码。",
    ),
    PermissionDefinition(
        code=PermissionCode.ADMIN_ROLE_MANAGE.value,
        category="admin",
        name="角色与权限配置",
        description="创建、编辑、删除自定义权限角色并配置角色关联的功能权限点。",
    ),
    PermissionDefinition(
        code=PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value,
        category="admin",
        name="数据域授权管理",
        description="为员工账号配置全局、用工企业级或用工站点级数据域范围。",
    ),
    PermissionDefinition(
        code=PermissionCode.ADMIN_AUDIT_READ.value,
        category="admin",
        name="安全与权限审计检索",
        description="在管理中心检索与审阅权限变更、批量查询、附件查看及越权拦截审计事件。",
    ),
)

BUILTIN_ROLE_CASE_SPECIALIST = "CaseSpecialist"
BUILTIN_ROLE_COMPLIANCE_REVIEWER = "ComplianceReviewer"
BUILTIN_ROLE_SYSTEM_ADMIN = "SystemAdmin"

BUILTIN_ROLE_DEFINITIONS: tuple[RoleDefinition, ...] = (
    RoleDefinition(
        id="ROLE-CASE-SPECIALIST",
        code=BUILTIN_ROLE_CASE_SPECIALIST,
        name="处置专员",
        description="一线运营与客服人员，负责授权范围内的工作空间查证与常规工单审批。",
        permission_codes=(
            PermissionCode.WORKSPACE_USE.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.APPROVAL_TICKET_STANDARD.value,
        ),
    ),
    RoleDefinition(
        id="ROLE-COMPLIANCE-REVIEWER",
        code=BUILTIN_ROLE_COMPLIANCE_REVIEWER,
        name="风控审核员",
        description="平台风控与法务人员，负责高危劳资投诉、合规拦截审批与重开更正。",
        permission_codes=(
            PermissionCode.WORKSPACE_USE.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.APPROVAL_TICKET_STANDARD.value,
            PermissionCode.APPROVAL_RISK_HIGH.value,
            PermissionCode.WORK_ITEM_REOPEN_AMEND.value,
            PermissionCode.APPROVAL_LEDGER_WRITE.value,
            PermissionCode.COMPLIANCE_RULE_PUBLISH.value,
            PermissionCode.ATTACHMENT_VIEW_ORIGINAL.value,
        ),
    ),
    RoleDefinition(
        id="ROLE-SYSTEM-ADMIN",
        code=BUILTIN_ROLE_SYSTEM_ADMIN,
        name="系统管理员",
        description="系统治理人员，默认仅持有账号、角色、数据域与审计权限（与业务审批三权分立）。",
        permission_codes=(
            PermissionCode.ADMIN_STAFF_MANAGE.value,
            PermissionCode.ADMIN_ROLE_MANAGE.value,
            PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value,
            PermissionCode.ADMIN_AUDIT_READ.value,
        ),
    ),
)

_ROLE_DEFAULT_PERMISSION_MAP: dict[str, PermissionCode] = {
    ActorRole.CASE_SPECIALIST.value: PermissionCode.APPROVAL_TICKET_STANDARD,
    ActorRole.COMPLIANCE_REVIEWER.value: PermissionCode.APPROVAL_RISK_HIGH,
}


def resolve_required_permission_for_role(assigned_role: str | ActorRole) -> PermissionCode:
    """将历史岗位角色投影（CaseSpecialist/ComplianceReviewer）映射为标准审批权限码。"""
    role_key = assigned_role.value if isinstance(assigned_role, ActorRole) else assigned_role
    return _ROLE_DEFAULT_PERMISSION_MAP.get(role_key, PermissionCode.APPROVAL_RISK_HIGH)


@dataclass(frozen=True, slots=True)
class DataScope:
    """不可变三级数据域范围（DataScope）值对象，支持 all / client / site 覆盖判定。"""

    is_all: bool = False
    client_ids: frozenset[str] = frozenset()
    site_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.is_all:
            # 全局视野归一化：避免携带冗余的局部企业或站点集合
            object.__setattr__(self, "client_ids", frozenset())
            object.__setattr__(self, "site_ids", frozenset())
        else:
            object.__setattr__(
                self,
                "client_ids",
                frozenset(cid.strip() for cid in self.client_ids if cid and cid.strip()),
            )
            object.__setattr__(
                self,
                "site_ids",
                frozenset(sid.strip() for sid in self.site_ids if sid and sid.strip()),
            )

    @classmethod
    def all_access(cls) -> DataScope:
        """构建全局数据域范围（覆盖所有用工企业与用工站点）。"""
        return cls(is_all=True)

    @classmethod
    def empty(cls) -> DataScope:
        """构建空数据域范围（默认拒绝一切业务实体访问）。"""
        return cls(is_all=False, client_ids=frozenset(), site_ids=frozenset())

    @classmethod
    def restricted(
        cls,
        *,
        client_ids: Iterable[str] = (),
        site_ids: Iterable[str] = (),
    ) -> DataScope:
        """构建受限的企业/站点并集数据域范围。"""
        return cls(
            is_all=False,
            client_ids=frozenset(client_ids),
            site_ids=frozenset(site_ids),
        )

    @classmethod
    def from_grants(
        cls,
        grants: Iterable[tuple[str, str | None, str | None]],
    ) -> DataScope:
        """由持久化授权行 `(scope_type, client_id, site_id)` 归并构建 DataScope。"""
        client_ids: set[str] = set()
        site_ids: set[str] = set()
        for scope_type, client_id, site_id in grants:
            normalized = scope_type.strip().lower()
            if normalized == "all":
                return cls.all_access()
            if normalized == "client" and client_id and client_id.strip():
                client_ids.add(client_id.strip())
            elif normalized == "site" and site_id and site_id.strip():
                site_ids.add(site_id.strip())
        return cls(
            is_all=False,
            client_ids=frozenset(client_ids),
            site_ids=frozenset(site_ids),
        )

    @property
    def is_empty(self) -> bool:
        """当前数据域是否未授予任何访问范围。"""
        return not self.is_all and not self.client_ids and not self.site_ids

    def covers(
        self,
        client_id: str | None = None,
        site_id: str | None = None,
    ) -> bool:
        """判定当前数据域是否动态覆盖目标 `(client_id, site_id)`。"""
        if self.is_all:
            return True
        if client_id is not None and client_id.strip() in self.client_ids:
            return True
        return site_id is not None and site_id.strip() in self.site_ids

    def to_summary_dict(self) -> dict[str, Any]:
        """导出稳定有序的数据域摘要字典（用于响应载荷与审计留痕）。"""
        return {
            "is_all": self.is_all,
            "client_ids": sorted(self.client_ids),
            "site_ids": sorted(self.site_ids),
        }
