"""权限与组织管理平台治理服务（ADR-0017，零 `domain_ledger` 导入）。"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import SecurityAuditCategory, SecurityAuditService
from wings.platform.workspace.auth import MIN_PASSWORD_LENGTH, hash_password
from wings.platform.workspace.models import (
    PermissionRecord,
    RolePermissionRecord,
    RoleRecord,
    StaffAccount,
    StaffDataScopeRecord,
    StaffRoleRecord,
)
from wings.platform.workspace.org_catalog import OrgCatalogReader, OrgClientNode
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.projection import escape_ilike_pattern
from wings.shared import (
    ADMIN_PERMISSION_CODES,
    BUILTIN_ROLE_DEFINITIONS,
    BUILTIN_ROLE_OPERATOR,
    BUILTIN_ROLE_SYSTEM_ADMIN,
    ActorType,
    DataScope,
    DomainValidationError,
    EntityNotFoundError,
    IdempotencyConflictError,
)

# 跨行/跨表 RBAC 治理写锁（事务级 advisory lock，防止并发写偏斜导致管理锁死）
_RBAC_GOVERNANCE_LOCK_ID = 7_384_920_193_847

BUILTIN_ROLE_CODES: frozenset[str] = frozenset(
    {
        BUILTIN_ROLE_OPERATOR,
        BUILTIN_ROLE_SYSTEM_ADMIN,
    }
)

_ROLE_CODE_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,63}$")


class OrgSiteItem(BaseModel):
    """组织目录树中的用工站点（`Site`）响应项。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    site_code: str
    client_id: str
    name: str
    city_code: str
    city_name: str
    district: str
    status: str


class OrgClientItem(BaseModel):
    """组织目录树中的用工企业（`Client`）响应项。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    client_code: str
    name: str
    industry: str
    city_code: str
    city_name: str
    contract_status: str
    sites: list[OrgSiteItem]


class OrgTreeResponse(BaseModel):
    """`Client` -> `Site` 只读组织目录树响应。"""

    model_config = ConfigDict(extra="forbid")

    clients: list[OrgClientItem]


class PermissionItem(BaseModel):
    """标准原子级功能权限点（Permission）字典条目。"""

    model_config = ConfigDict(extra="forbid")

    code: str
    category: str
    name: str
    description: str
    is_builtin: bool


class PermissionListResponse(BaseModel):
    """功能权限点（Permission）字典列表响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[PermissionItem]


class RoleSummary(BaseModel):
    """权限角色（Role）详情（含绑定权限码与活跃/历史绑定账号数）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    code: str
    name: str
    description: str
    is_builtin: bool
    permission_codes: list[str]
    staff_count: int
    created_at: datetime
    updated_at: datetime


class RoleListResponse(BaseModel):
    """权限角色（Role）列表响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[RoleSummary]


class CreateRoleRequest(BaseModel):
    """创建自定义权限角色（Role）请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    permission_codes: list[str] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=500)


class UpdateRoleRequest(BaseModel):
    """编辑权限角色（Role）与权限包请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    code: str | None = Field(default=None, min_length=2, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    permission_codes: list[str] | None = None
    reason: str | None = Field(default=None, max_length=500)


class DataScopePayload(BaseModel):
    """员工账号级数据域范围（DataScope）配置载荷。"""

    model_config = ConfigDict(extra="forbid")

    is_all: bool = False
    client_ids: list[str] = Field(default_factory=list)
    site_ids: list[str] = Field(default_factory=list)


class StaffAccountSummary(BaseModel):
    """管理端员工账号（StaffAccount）详情与授权摘要。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    email: str
    phone: str | None
    display_name: str
    primary_role: str
    roles: list[str]
    is_active: bool
    auth_version: int
    must_change_password: bool
    data_scope: DataScopePayload
    created_at: datetime
    updated_at: datetime


class StaffAccountListResponse(BaseModel):
    """管理端员工账号分页列表响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[StaffAccountSummary]
    total: int
    limit: int
    offset: int


class CreateStaffAccountRequest(BaseModel):
    """新建员工账号（StaffAccount）请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    display_name: str = Field(..., min_length=1, max_length=64)
    initial_password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=256)
    role_codes: list[str] = Field(..., min_length=1)
    data_scope: DataScopePayload | None = None
    reason: str | None = Field(default=None, max_length=500)


class UpdateStaffAccountRequest(BaseModel):
    """编辑员工资料与多角色分配请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    update_phone: bool = False
    role_codes: list[str] | None = None
    reason: str | None = Field(default=None, max_length=500)


class ResetStaffPasswordRequest(BaseModel):
    """管理员重置员工密码请求载荷（强制首登改密 + 递增 auth_version）。"""

    model_config = ConfigDict(extra="forbid")

    new_password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=256)
    reason: str | None = Field(default=None, max_length=500)


class SetStaffStatusRequest(BaseModel):
    """停用或启用员工账号请求载荷（不物理删除）。"""

    model_config = ConfigDict(extra="forbid")

    is_active: bool
    reason: str | None = Field(default=None, max_length=500)


class UpdateStaffDataScopeRequest(BaseModel):
    """更新指定员工三级数据域范围（DataScope）树形授权载荷。"""

    model_config = ConfigDict(extra="forbid")

    is_all: bool = False
    client_ids: list[str] = Field(default_factory=list)
    site_ids: list[str] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=500)


class StaffDataScopeResponse(BaseModel):
    """员工数据域范围（DataScope）更新响应。"""

    model_config = ConfigDict(extra="forbid")

    staff_id: str
    data_scope: DataScopePayload
    updated_at: datetime


class EffectiveRoleDetail(BaseModel):
    """生效权限总览中的单个角色及其贡献权限码明细。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    code: str
    name: str
    is_builtin: bool
    permission_codes: list[str]


class EffectiveClientSummary(BaseModel):
    """生效权限总览中的已覆盖用工企业（Client）摘要。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    client_code: str
    name: str


class EffectiveSiteSummary(BaseModel):
    """生效权限总览中的已覆盖用工站点（Site）摘要（含企业级动态继承站点）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    site_code: str
    client_id: str
    name: str


class StaffEffectiveAccessResponse(BaseModel):
    """聚合展示指定员工生效角色、合并权限码与生效数据域总览响应。"""

    model_config = ConfigDict(extra="forbid")

    staff_id: str
    email: str
    display_name: str
    is_active: bool
    auth_version: int
    must_change_password: bool
    roles: list[EffectiveRoleDetail]
    effective_permissions: list[str]
    data_scope: DataScopePayload
    effective_clients: list[EffectiveClientSummary]
    effective_sites: list[EffectiveSiteSummary]


class SecurityAuditEventItem(BaseModel):
    """安全与权限审计台单条高敏不可变审计事件（含脱敏字段级 Diff）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    event_type: str
    security_category: str
    actor_type: ActorType
    actor_id: str | None
    actor_staff_id: str | None
    actor_role: str | None
    entity_type: str
    entity_id: str
    field_diff: dict[str, dict[str, Any]] | None
    payload: dict[str, Any]
    created_at: datetime


class SecurityAuditEventListResponse(BaseModel):
    """安全与权限审计台分页查询响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[SecurityAuditEventItem]
    total: int
    limit: int
    offset: int


def _select_primary_role_code(role_codes: list[str]) -> str:
    """选择向后兼容的主展示角色编码（真实鉴权以 staff_roles 为准）。"""
    if BUILTIN_ROLE_OPERATOR in role_codes:
        return BUILTIN_ROLE_OPERATOR
    if BUILTIN_ROLE_SYSTEM_ADMIN in role_codes:
        return BUILTIN_ROLE_SYSTEM_ADMIN
    return role_codes[0]


def _normalize_optional_phone(raw_phone: str | None) -> str | None:
    if raw_phone is None:
        return None
    cleaned = raw_phone.strip()
    return cleaned if cleaned else None


def _to_data_scope_payload(scope: DataScope) -> DataScopePayload:
    return DataScopePayload(
        is_all=scope.is_all,
        client_ids=sorted(scope.client_ids),
        site_ids=sorted(scope.site_ids),
    )


async def _ensure_active_system_admin_exists(session: AsyncSession) -> None:
    """事务写锁内校验系统至少保留 1 名活跃且持有核心治理权限的系统管理员。"""
    admin_role = await session.scalar(
        select(RoleRecord).where(RoleRecord.code == BUILTIN_ROLE_SYSTEM_ADMIN)
    )
    if admin_role is None:
        raise DomainValidationError(
            "系统缺少内置 SystemAdmin 角色，操作已回滚",
            code="last_system_admin_protected",
        )
    role_perms = set(
        (
            await session.scalars(
                select(RolePermissionRecord.permission_code).where(
                    RolePermissionRecord.role_id == admin_role.id
                )
            )
        ).all()
    )
    if not ADMIN_PERMISSION_CODES.issubset(role_perms):
        raise DomainValidationError(
            "SystemAdmin 角色缺少核心治理权限，操作已回滚",
            code="system_admin_permission_protected",
        )

    active_admin_count = (
        await session.scalar(
            select(func.count(func.distinct(StaffAccount.id)))
            .join(StaffRoleRecord, StaffRoleRecord.staff_id == StaffAccount.id)
            .where(
                StaffAccount.is_active.is_(True),
                StaffRoleRecord.role_id == admin_role.id,
            )
        )
        or 0
    )
    if int(active_admin_count) < 1:
        raise DomainValidationError(
            "系统至少需保留 1 名活跃的系统管理员，禁止停用、解绑或降级最后一名管理员",
            code="last_system_admin_protected",
        )


async def _resolve_role_records(
    session: AsyncSession,
    role_codes: list[str],
) -> list[RoleRecord]:
    """规范化去重并校验角色编码全部存在于 `roles` 表。"""
    normalized = sorted({code.strip() for code in role_codes if code and code.strip()})
    if not normalized:
        raise DomainValidationError("至少需要为员工分配 1 个权限角色", code="empty_roles")
    rows = list(
        (
            await session.scalars(
                select(RoleRecord)
                .where(RoleRecord.code.in_(normalized))
                .order_by(RoleRecord.code.asc())
            )
        ).all()
    )
    found_codes = {row.code for row in rows}
    missing = [code for code in normalized if code not in found_codes]
    if missing:
        raise DomainValidationError(
            f"存在未登记的权限角色: {', '.join(missing)}",
            code="unknown_role_code",
            details={"missing_roles": missing},
        )
    return rows


async def _replace_staff_data_scopes(
    session: AsyncSession,
    *,
    org_catalog_reader: OrgCatalogReader,
    staff_id: str,
    payload: DataScopePayload,
    now: datetime,
) -> DataScope:
    """校验企业/站点 ID 合法性并原子替换指定员工的 `staff_data_scopes` 记录。"""
    await session.execute(
        delete(StaffDataScopeRecord).where(StaffDataScopeRecord.staff_id == staff_id)
    )
    if payload.is_all:
        session.add(
            StaffDataScopeRecord(
                id=f"SDS-{uuid.uuid4().hex[:12].upper()}",
                staff_id=staff_id,
                scope_type="all",
                client_id=None,
                site_id=None,
                created_at=now,
            )
        )
        await session.flush()
        return DataScope.all_access()

    clean_clients = sorted({cid.strip() for cid in payload.client_ids if cid and cid.strip()})
    clean_sites = sorted({sid.strip() for sid in payload.site_ids if sid and sid.strip()})
    if clean_clients or clean_sites:
        clients_by_id, sites_by_id = await org_catalog_reader.resolve_clients_and_sites(
            session,
            client_ids=clean_clients,
            site_ids=clean_sites,
        )
        missing_clients = [cid for cid in clean_clients if cid not in clients_by_id]
        missing_sites = [sid for sid in clean_sites if sid not in sites_by_id]
        if missing_clients or missing_sites:
            parts: list[str] = []
            if missing_clients:
                parts.append(f"用工企业不存在: {', '.join(missing_clients)}")
            if missing_sites:
                parts.append(f"用工站点不存在: {', '.join(missing_sites)}")
            raise DomainValidationError(
                "；".join(parts),
                code="invalid_data_scope_target",
                details={
                    "missing_client_ids": missing_clients,
                    "missing_site_ids": missing_sites,
                },
            )
        for cid in clean_clients:
            session.add(
                StaffDataScopeRecord(
                    id=f"SDS-{uuid.uuid4().hex[:12].upper()}",
                    staff_id=staff_id,
                    scope_type="client",
                    client_id=cid,
                    site_id=None,
                    created_at=now,
                )
            )
        for sid in clean_sites:
            site_client_id, _ = sites_by_id[sid]
            session.add(
                StaffDataScopeRecord(
                    id=f"SDS-{uuid.uuid4().hex[:12].upper()}",
                    staff_id=staff_id,
                    scope_type="site",
                    client_id=site_client_id,
                    site_id=sid,
                    created_at=now,
                )
            )
    await session.flush()
    return DataScope.restricted(client_ids=clean_clients, site_ids=clean_sites)


async def _load_staff_scope(session: AsyncSession, staff_id: str) -> DataScope:
    rows = (
        await session.execute(
            select(
                StaffDataScopeRecord.scope_type,
                StaffDataScopeRecord.client_id,
                StaffDataScopeRecord.site_id,
            ).where(StaffDataScopeRecord.staff_id == staff_id)
        )
    ).all()
    if not rows:
        return DataScope.empty()
    return DataScope.from_grants([(st, cid, sid) for st, cid, sid in rows])


async def _load_staff_summary(session: AsyncSession, account: StaffAccount) -> StaffAccountSummary:
    role_codes = list(
        (
            await session.scalars(
                select(RoleRecord.code)
                .join(StaffRoleRecord, StaffRoleRecord.role_id == RoleRecord.id)
                .where(StaffRoleRecord.staff_id == account.id)
                .order_by(RoleRecord.code.asc())
            )
        ).all()
    )
    scope = await _load_staff_scope(session, account.id)
    return StaffAccountSummary(
        id=account.id,
        email=account.email,
        phone=account.phone,
        display_name=account.display_name,
        primary_role=account.role,
        roles=role_codes,
        is_active=bool(account.is_active),
        auth_version=int(account.auth_version),
        must_change_password=bool(account.must_change_password),
        data_scope=_to_data_scope_payload(scope),
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


def _to_org_client_item(node: OrgClientNode) -> OrgClientItem:
    return OrgClientItem(
        id=node.id,
        client_code=node.client_code,
        name=node.name,
        industry=node.industry,
        city_code=node.city_code,
        city_name=node.city_name,
        contract_status=node.contract_status,
        sites=[
            OrgSiteItem(
                id=s.id,
                site_code=s.site_code,
                client_id=s.client_id,
                name=s.name,
                city_code=s.city_code,
                city_name=s.city_name,
                district=s.district,
                status=s.status,
            )
            for s in node.sites
        ],
    )


async def _acquire_governance_lock(session: AsyncSession) -> None:
    """获取事务级 RBAC 治理互斥锁，杜绝并发停用/降级造成的管理锁死。"""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_id)"),
        {"lock_id": _RBAC_GOVERNANCE_LOCK_ID},
    )


async def _validate_permission_codes(
    session: AsyncSession,
    permission_codes: list[str],
) -> list[str]:
    """规范化去重并校验权限码全部存在于 `permissions` 字典表。"""
    normalized = sorted({code.strip() for code in permission_codes if code and code.strip()})
    if not normalized:
        return []
    existing = set(
        (
            await session.scalars(
                select(PermissionRecord.code).where(PermissionRecord.code.in_(normalized))
            )
        ).all()
    )
    missing = [code for code in normalized if code not in existing]
    if missing:
        raise DomainValidationError(
            f"存在未登记的功能权限码: {', '.join(missing)}",
            code="unknown_permission_code",
            details={"missing_permissions": missing},
        )
    return normalized


async def _load_role_summary(session: AsyncSession, role: RoleRecord) -> RoleSummary:
    perm_codes = list(
        (
            await session.scalars(
                select(RolePermissionRecord.permission_code)
                .where(RolePermissionRecord.role_id == role.id)
                .order_by(RolePermissionRecord.permission_code.asc())
            )
        ).all()
    )
    staff_count = (
        await session.scalar(
            select(func.count(StaffRoleRecord.staff_id)).where(
                StaffRoleRecord.role_id == role.id
            )
        )
        or 0
    )
    return RoleSummary(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        is_builtin=bool(role.is_builtin),
        permission_codes=perm_codes,
        staff_count=int(staff_count),
        created_at=role.created_at,
        updated_at=role.updated_at,
    )


class AdminGovernanceService:
    """员工账号、角色权限、数据域授权与安全审计台治理服务。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        org_catalog_reader: OrgCatalogReader,
        security_audit: SecurityAuditService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._org_catalog_reader = org_catalog_reader
        self._security_audit = security_audit or SecurityAuditService()

    async def record_access_denied(
        self,
        *,
        actor: StaffPrincipal,
        resource_type: str,
        resource_id: str,
        reason: str,
        required_permission: str | None = None,
    ) -> None:
        """在独立事务中落盘越权拦截审计事件（AuditEvent）并输出结构化告警日志。"""
        async with self._session_factory() as session, session.begin():
            await self._security_audit.record_access_denied(
                session,
                actor_staff_id=actor.id,
                actor_role=actor.display_role_code or None,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=reason,
                required_permission=required_permission,
                data_scope_summary=actor.data_scope.to_summary_dict(),
            )

    async def get_org_tree(self) -> OrgTreeResponse:
        """通过只读 `OrgCatalogReader` 协议获取完整 `Client` -> `Site` 组织目录树。"""
        async with self._session_factory() as session:
            nodes = await self._org_catalog_reader.list_org_tree(session)
        return OrgTreeResponse(clients=[_to_org_client_item(node) for node in nodes])

    async def list_permissions(self) -> PermissionListResponse:
        """返回系统标准功能权限点（Permission）完整字典。"""
        async with self._session_factory() as session:
            rows = (
                await session.scalars(
                    select(PermissionRecord).order_by(
                        PermissionRecord.category.asc(),
                        PermissionRecord.code.asc(),
                    )
                )
            ).all()
        return PermissionListResponse(
            items=[
                PermissionItem(
                    code=row.code,
                    category=row.category,
                    name=row.name,
                    description=row.description,
                    is_builtin=bool(row.is_builtin),
                )
                for row in rows
            ]
        )

    async def list_roles(self) -> RoleListResponse:
        """返回所有权限角色（内置角色优先排序）及其关联权限码与员工数。"""
        async with self._session_factory() as session:
            roles = list(
                (
                    await session.scalars(
                        select(RoleRecord).order_by(
                            RoleRecord.is_builtin.desc(),
                            RoleRecord.code.asc(),
                        )
                    )
                ).all()
            )
            rp_rows = (
                await session.execute(
                    select(
                        RolePermissionRecord.role_id,
                        RolePermissionRecord.permission_code,
                    ).order_by(RolePermissionRecord.permission_code.asc())
                )
            ).all()
            perms_by_role: dict[str, list[str]] = defaultdict(list)
            for role_id, perm_code in rp_rows:
                perms_by_role[role_id].append(perm_code)

            count_rows = (
                await session.execute(
                    select(
                        StaffRoleRecord.role_id,
                        func.count(StaffRoleRecord.staff_id),
                    ).group_by(StaffRoleRecord.role_id)
                )
            ).all()
            counts_by_role = {row[0]: int(row[1]) for row in count_rows}

        return RoleListResponse(
            items=[
                RoleSummary(
                    id=role.id,
                    code=role.code,
                    name=role.name,
                    description=role.description,
                    is_builtin=bool(role.is_builtin),
                    permission_codes=perms_by_role.get(role.id, []),
                    staff_count=counts_by_role.get(role.id, 0),
                    created_at=role.created_at,
                    updated_at=role.updated_at,
                )
                for role in roles
            ]
        )

    async def create_role(
        self,
        *,
        actor: StaffPrincipal,
        request: CreateRoleRequest,
    ) -> RoleSummary:
        """创建自定义权限角色（Role）并同事务写入字段级 Diff 审计事件。"""
        code = request.code.strip()
        if not _ROLE_CODE_PATTERN.match(code):
            raise DomainValidationError(
                "角色编码需以字母开头，仅支持字母、数字、下划线或连字符（2-64位）",
                code="invalid_role_code",
            )
        name = request.name.strip()
        if not name:
            raise DomainValidationError("角色名称不能为空", code="invalid_role_name")
        description = request.description.strip()
        now = datetime.now(UTC)

        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            dup = await session.scalar(select(RoleRecord).where(RoleRecord.code == code))
            if dup is not None:
                raise IdempotencyConflictError(
                    f"角色编码 '{code}' 已存在",
                    code="role_code_exists",
                )
            perm_codes = await _validate_permission_codes(session, request.permission_codes)
            role_id = f"ROLE-{uuid.uuid4().hex[:12].upper()}"
            role = RoleRecord(
                id=role_id,
                code=code,
                name=name,
                description=description,
                is_builtin=False,
                created_at=now,
                updated_at=now,
            )
            session.add(role)
            await session.flush()
            for perm_code in perm_codes:
                session.add(
                    RolePermissionRecord(
                        role_id=role_id,
                        permission_code=perm_code,
                        created_at=now,
                    )
                )
            await session.flush()

            await self._security_audit.record_permission_change(
                session,
                actor_staff_id=actor.id,
                actor_role=actor.display_role_code or None,
                action="role_created",
                target_type="Role",
                target_id=role.id,
                before=None,
                after={
                    "code": role.code,
                    "name": role.name,
                    "description": role.description,
                    "is_builtin": False,
                    "permission_codes": perm_codes,
                },
                reason=request.reason or "创建自定义权限角色",
                created_at=now,
            )
            return await _load_role_summary(session, role)

    async def update_role(
        self,
        *,
        actor: StaffPrincipal,
        role_id: str,
        request: UpdateRoleRequest,
    ) -> RoleSummary:
        """编辑权限角色与权限包，严格校验内置角色与 SystemAdmin 核心权限保护。"""
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            role = await session.scalar(
                select(RoleRecord).where(RoleRecord.id == role_id).with_for_update()
            )
            if role is None:
                raise EntityNotFoundError(f"权限角色不存在: {role_id}", code="role_not_found")

            is_protected_builtin = bool(role.is_builtin) or role.code in BUILTIN_ROLE_CODES
            old_perms = list(
                (
                    await session.scalars(
                        select(RolePermissionRecord.permission_code)
                        .where(RolePermissionRecord.role_id == role.id)
                        .order_by(RolePermissionRecord.permission_code.asc())
                    )
                ).all()
            )
            before_state: dict[str, Any] = {
                "code": role.code,
                "name": role.name,
                "description": role.description,
                "permission_codes": old_perms,
            }

            if request.code is not None:
                new_code = request.code.strip()
                if not _ROLE_CODE_PATTERN.match(new_code):
                    raise DomainValidationError(
                        "角色编码需以字母开头，仅支持字母、数字、下划线或连字符（2-64位）",
                        code="invalid_role_code",
                    )
                if is_protected_builtin and new_code != role.code:
                    raise DomainValidationError(
                        "内置角色受保护，禁止修改编码",
                        code="builtin_role_protected",
                    )
                if new_code != role.code:
                    dup = await session.scalar(
                        select(RoleRecord).where(RoleRecord.code == new_code)
                    )
                    if dup is not None:
                        raise IdempotencyConflictError(
                            f"角色编码 '{new_code}' 已存在",
                            code="role_code_exists",
                        )
                    role.code = new_code

            if request.name is not None:
                new_name = request.name.strip()
                if not new_name:
                    raise DomainValidationError("角色名称不能为空", code="invalid_role_name")
                role.name = new_name

            if request.description is not None:
                role.description = request.description.strip()

            new_perms = old_perms
            if request.permission_codes is not None:
                new_perms = await _validate_permission_codes(session, request.permission_codes)
                if role.code == BUILTIN_ROLE_OPERATOR and set(new_perms) != {
                    code
                    for definition in BUILTIN_ROLE_DEFINITIONS
                    if definition.code == BUILTIN_ROLE_OPERATOR
                    for code in definition.permission_codes
                }:
                    raise DomainValidationError(
                        "运营专员角色的内置业务权限受保护，请使用自定义角色调整权限。",
                        code="builtin_role_protected",
                    )
                if role.code == BUILTIN_ROLE_SYSTEM_ADMIN and not ADMIN_PERMISSION_CODES.issubset(
                    set(new_perms)
                ):
                    missing_core = sorted(ADMIN_PERMISSION_CODES - set(new_perms))
                    raise DomainValidationError(
                        f"系统管理员角色禁止移除核心治理权限: {', '.join(missing_core)}",
                        code="system_admin_permission_protected",
                        details={"missing_core_permissions": missing_core},
                    )
                await session.execute(
                    delete(RolePermissionRecord).where(RolePermissionRecord.role_id == role.id)
                )
                for perm_code in new_perms:
                    session.add(
                        RolePermissionRecord(
                            role_id=role.id,
                            permission_code=perm_code,
                            created_at=now,
                        )
                    )

            role.updated_at = now
            await session.flush()

            after_state: dict[str, Any] = {
                "code": role.code,
                "name": role.name,
                "description": role.description,
                "permission_codes": new_perms,
            }
            if before_state != after_state:
                await self._security_audit.record_permission_change(
                    session,
                    actor_staff_id=actor.id,
                    actor_role=actor.display_role_code or None,
                    action="role_updated",
                    target_type="Role",
                    target_id=role.id,
                    before=before_state,
                    after=after_state,
                    reason=request.reason or "更新权限角色配置",
                    created_at=now,
                )
            return await _load_role_summary(session, role)

    async def delete_role(
        self,
        *,
        actor: StaffPrincipal,
        role_id: str,
        reason: str | None = None,
    ) -> None:
        """删除自定义权限角色（内置角色或仍有关联员工的角色均拒绝删除）。"""
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            role = await session.scalar(
                select(RoleRecord).where(RoleRecord.id == role_id).with_for_update()
            )
            if role is None:
                raise EntityNotFoundError(f"权限角色不存在: {role_id}", code="role_not_found")
            if bool(role.is_builtin) or role.code in BUILTIN_ROLE_CODES:
                raise DomainValidationError(
                    "内置角色受保护，禁止删除",
                    code="builtin_role_protected",
                )
            bound_count = (
                await session.scalar(
                    select(func.count(StaffRoleRecord.staff_id)).where(
                        StaffRoleRecord.role_id == role.id
                    )
                )
                or 0
            )
            if bound_count > 0:
                raise DomainValidationError(
                    f"该角色仍绑定 {bound_count} 名员工账号，请先解除绑定后再删除",
                    code="role_in_use",
                    details={"staff_count": int(bound_count)},
                )
            old_perms = list(
                (
                    await session.scalars(
                        select(RolePermissionRecord.permission_code)
                        .where(RolePermissionRecord.role_id == role.id)
                        .order_by(RolePermissionRecord.permission_code.asc())
                    )
                ).all()
            )
            before_state = {
                "code": role.code,
                "name": role.name,
                "description": role.description,
                "is_builtin": False,
                "permission_codes": old_perms,
            }
            await session.delete(role)
            await session.flush()
            await self._security_audit.record_permission_change(
                session,
                actor_staff_id=actor.id,
                actor_role=actor.display_role_code or None,
                action="role_deleted",
                target_type="Role",
                target_id=role_id,
                before=before_state,
                after=None,
                reason=reason or "删除自定义权限角色",
                created_at=now,
            )

    async def list_staff_accounts(
        self,
        *,
        q: str | None = None,
        is_active: bool | None = None,
        role_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> StaffAccountListResponse:
        """分页搜索员工账号列表（支持邮箱/手机号/姓名/ID、状态与角色筛选）。"""
        safe_limit = max(1, min(limit, 200))
        safe_offset = max(0, offset)
        base_stmt = select(StaffAccount)
        count_stmt = select(func.count(func.distinct(StaffAccount.id))).select_from(StaffAccount)

        if is_active is not None:
            base_stmt = base_stmt.where(StaffAccount.is_active.is_(is_active))
            count_stmt = count_stmt.where(StaffAccount.is_active.is_(is_active))

        if role_code and role_code.strip():
            clean_role = role_code.strip()
            role_subquery = (
                select(StaffRoleRecord.staff_id)
                .join(RoleRecord, RoleRecord.id == StaffRoleRecord.role_id)
                .where(RoleRecord.code == clean_role)
            )
            base_stmt = base_stmt.where(StaffAccount.id.in_(role_subquery))
            count_stmt = count_stmt.where(StaffAccount.id.in_(role_subquery))

        if q and q.strip():
            pattern = f"%{escape_ilike_pattern(q.strip())}%"
            cond = or_(
                StaffAccount.id.ilike(pattern, escape="\\"),
                StaffAccount.email.ilike(pattern, escape="\\"),
                StaffAccount.display_name.ilike(pattern, escape="\\"),
                StaffAccount.phone.ilike(pattern, escape="\\"),
            )
            base_stmt = base_stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        async with self._session_factory() as session:
            total = int((await session.scalar(count_stmt)) or 0)
            accounts = list(
                (
                    await session.scalars(
                        base_stmt.order_by(
                            StaffAccount.created_at.desc(),
                            StaffAccount.id.asc(),
                        )
                        .offset(safe_offset)
                        .limit(safe_limit)
                    )
                ).all()
            )
            if not accounts:
                return StaffAccountListResponse(
                    items=[], total=total, limit=safe_limit, offset=safe_offset
                )

            staff_ids = [acc.id for acc in accounts]
            role_rows = (
                await session.execute(
                    select(StaffRoleRecord.staff_id, RoleRecord.code)
                    .join(RoleRecord, RoleRecord.id == StaffRoleRecord.role_id)
                    .where(StaffRoleRecord.staff_id.in_(staff_ids))
                    .order_by(RoleRecord.code.asc())
                )
            ).all()
            roles_by_staff: dict[str, list[str]] = defaultdict(list)
            for sid, rcode in role_rows:
                roles_by_staff[sid].append(rcode)

            scope_rows = (
                await session.execute(
                    select(
                        StaffDataScopeRecord.staff_id,
                        StaffDataScopeRecord.scope_type,
                        StaffDataScopeRecord.client_id,
                        StaffDataScopeRecord.site_id,
                    ).where(StaffDataScopeRecord.staff_id.in_(staff_ids))
                )
            ).all()
            grants_by_staff: dict[str, list[tuple[str, str | None, str | None]]] = defaultdict(list)
            for sid, st, cid, site_id in scope_rows:
                grants_by_staff[sid].append((st, cid, site_id))

        items: list[StaffAccountSummary] = []
        for acc in accounts:
            grants = grants_by_staff.get(acc.id, [])
            scope = DataScope.from_grants(grants) if grants else DataScope.empty()
            items.append(
                StaffAccountSummary(
                    id=acc.id,
                    email=acc.email,
                    phone=acc.phone,
                    display_name=acc.display_name,
                    primary_role=acc.role,
                    roles=roles_by_staff.get(acc.id, []),
                    is_active=bool(acc.is_active),
                    auth_version=int(acc.auth_version),
                    must_change_password=bool(acc.must_change_password),
                    data_scope=_to_data_scope_payload(scope),
                    created_at=acc.created_at,
                    updated_at=acc.updated_at,
                )
            )
        return StaffAccountListResponse(
            items=items,
            total=total,
            limit=safe_limit,
            offset=safe_offset,
        )

    async def get_staff_account(self, staff_id: str) -> StaffAccountSummary:
        """按 ID 查询单个员工账号（StaffAccount）详情与授权摘要。"""
        async with self._session_factory() as session:
            account = await session.get(StaffAccount, staff_id)
            if account is None:
                raise EntityNotFoundError(f"员工账号不存在: {staff_id}", code="staff_not_found")
            return await _load_staff_summary(session, account)

    async def create_staff_account(
        self,
        *,
        actor: StaffPrincipal,
        request: CreateStaffAccountRequest,
    ) -> StaffAccountSummary:
        """新建员工账号（强制首登改密、多角色绑定与初始数据域），审计严禁泄露密码。"""
        email = request.email.strip().lower()
        if "@" not in email or len(email) < 3:
            raise DomainValidationError("邮箱格式不正确", code="invalid_email")
        phone = _normalize_optional_phone(request.phone)
        display_name = request.display_name.strip()
        if not display_name:
            raise DomainValidationError("员工姓名不能为空", code="invalid_display_name")
        if len(request.initial_password) < MIN_PASSWORD_LENGTH:
            raise DomainValidationError(
                f"初始密码长度至少为 {MIN_PASSWORD_LENGTH} 位",
                code="password_too_short",
            )
        now = datetime.now(UTC)

        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            dup_email = await session.scalar(
                select(StaffAccount).where(func.lower(StaffAccount.email) == email)
            )
            if dup_email is not None:
                raise IdempotencyConflictError(
                    f"邮箱 '{email}' 已被其他员工账号占用",
                    code="staff_email_exists",
                )
            if phone is not None:
                dup_phone = await session.scalar(
                    select(StaffAccount).where(StaffAccount.phone == phone)
                )
                if dup_phone is not None:
                    raise IdempotencyConflictError(
                        f"手机号 '{phone}' 已被其他员工账号占用",
                        code="staff_phone_exists",
                    )

            role_records = await _resolve_role_records(session, request.role_codes)
            role_codes = [r.code for r in role_records]
            primary_role = _select_primary_role_code(role_codes)
            staff_id = f"STAFF-{uuid.uuid4().hex[:12].upper()}"
            account = StaffAccount(
                id=staff_id,
                email=email,
                phone=phone,
                display_name=display_name,
                role=primary_role,
                password_hash=hash_password(request.initial_password),
                is_active=True,
                auth_version=1,
                must_change_password=True,
                created_at=now,
                updated_at=now,
            )
            session.add(account)
            await session.flush()

            for role in role_records:
                session.add(
                    StaffRoleRecord(
                        staff_id=staff_id,
                        role_id=role.id,
                        created_at=now,
                    )
                )
            await session.flush()

            scope_payload = request.data_scope or DataScopePayload()
            effective_scope = await _replace_staff_data_scopes(
                session,
                org_catalog_reader=self._org_catalog_reader,
                staff_id=staff_id,
                payload=scope_payload,
                now=now,
            )

            await self._security_audit.record_permission_change(
                session,
                actor_staff_id=actor.id,
                actor_role=actor.display_role_code or None,
                action="staff_created",
                target_type="StaffAccount",
                target_id=staff_id,
                before=None,
                after={
                    "email": email,
                    "phone": phone,
                    "display_name": display_name,
                    "roles": role_codes,
                    "primary_role": primary_role,
                    "is_active": True,
                    "auth_version": 1,
                    "must_change_password": True,
                    "data_scope": effective_scope.to_summary_dict(),
                },
                reason=request.reason or "管理员新建员工账号",
                created_at=now,
            )
            return await _load_staff_summary(session, account)

    async def update_staff_account(
        self,
        *,
        actor: StaffPrincipal,
        staff_id: str,
        request: UpdateStaffAccountRequest,
    ) -> StaffAccountSummary:
        """编辑员工资料与多角色分配；写锁内强制最后 1 名活跃 SystemAdmin 防锁死。"""
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            account = await session.scalar(
                select(StaffAccount).where(StaffAccount.id == staff_id).with_for_update()
            )
            if account is None:
                raise EntityNotFoundError(f"员工账号不存在: {staff_id}", code="staff_not_found")

            old_roles = list(
                (
                    await session.scalars(
                        select(RoleRecord.code)
                        .join(StaffRoleRecord, StaffRoleRecord.role_id == RoleRecord.id)
                        .where(StaffRoleRecord.staff_id == staff_id)
                        .order_by(RoleRecord.code.asc())
                    )
                ).all()
            )
            before_state: dict[str, Any] = {
                "display_name": account.display_name,
                "phone": account.phone,
                "primary_role": account.role,
                "roles": old_roles,
            }

            if request.display_name is not None:
                new_name = request.display_name.strip()
                if not new_name:
                    raise DomainValidationError("员工姓名不能为空", code="invalid_display_name")
                account.display_name = new_name

            if request.update_phone or request.phone is not None:
                new_phone = _normalize_optional_phone(request.phone)
                if new_phone != account.phone:
                    if new_phone is not None:
                        dup_phone = await session.scalar(
                            select(StaffAccount).where(
                                StaffAccount.phone == new_phone,
                                StaffAccount.id != staff_id,
                            )
                        )
                        if dup_phone is not None:
                            raise IdempotencyConflictError(
                                f"手机号 '{new_phone}' 已被其他员工账号占用",
                                code="staff_phone_exists",
                            )
                    account.phone = new_phone

            new_roles = old_roles
            if request.role_codes is not None:
                role_records = await _resolve_role_records(session, request.role_codes)
                new_roles = [r.code for r in role_records]
                await session.execute(
                    delete(StaffRoleRecord).where(StaffRoleRecord.staff_id == staff_id)
                )
                for role in role_records:
                    session.add(
                        StaffRoleRecord(
                            staff_id=staff_id,
                            role_id=role.id,
                            created_at=now,
                        )
                    )
                account.role = _select_primary_role_code(new_roles)
                await session.flush()
                await _ensure_active_system_admin_exists(session)

            account.updated_at = now
            await session.flush()

            after_state: dict[str, Any] = {
                "display_name": account.display_name,
                "phone": account.phone,
                "primary_role": account.role,
                "roles": new_roles,
            }
            if before_state != after_state:
                await self._security_audit.record_permission_change(
                    session,
                    actor_staff_id=actor.id,
                    actor_role=actor.display_role_code or None,
                    action="staff_updated",
                    target_type="StaffAccount",
                    target_id=staff_id,
                    before=before_state,
                    after=after_state,
                    reason=request.reason or "管理员编辑员工资料或角色分配",
                    created_at=now,
                )
            return await _load_staff_summary(session, account)

    async def reset_staff_password(
        self,
        *,
        actor: StaffPrincipal,
        staff_id: str,
        request: ResetStaffPasswordRequest,
    ) -> StaffAccountSummary:
        """管理员重置员工密码：强制首登改密并递增 auth_version 秒级踢下线。"""
        if len(request.new_password) < MIN_PASSWORD_LENGTH:
            raise DomainValidationError(
                f"新密码长度至少为 {MIN_PASSWORD_LENGTH} 位",
                code="password_too_short",
            )
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            account = await session.scalar(
                select(StaffAccount).where(StaffAccount.id == staff_id).with_for_update()
            )
            if account is None:
                raise EntityNotFoundError(f"员工账号不存在: {staff_id}", code="staff_not_found")

            old_version = int(account.auth_version)
            old_must_change = bool(account.must_change_password)
            account.password_hash = hash_password(request.new_password)
            account.must_change_password = True
            account.auth_version = old_version + 1
            account.updated_at = now
            await session.flush()

            await self._security_audit.record_permission_change(
                session,
                actor_staff_id=actor.id,
                actor_role=actor.display_role_code or None,
                action="staff_password_reset",
                target_type="StaffAccount",
                target_id=staff_id,
                before={
                    "auth_version": old_version,
                    "must_change_password": old_must_change,
                },
                after={
                    "auth_version": int(account.auth_version),
                    "must_change_password": True,
                },
                reason=request.reason or "管理员重置员工密码",
                created_at=now,
            )
            return await _load_staff_summary(session, account)

    async def set_staff_active(
        self,
        *,
        actor: StaffPrincipal,
        staff_id: str,
        request: SetStaffStatusRequest,
    ) -> StaffAccountSummary:
        """停用或启用员工账号（不物理删除），停用立即递增 auth_version 并防锁死。"""
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            account = await session.scalar(
                select(StaffAccount).where(StaffAccount.id == staff_id).with_for_update()
            )
            if account is None:
                raise EntityNotFoundError(f"员工账号不存在: {staff_id}", code="staff_not_found")

            old_active = bool(account.is_active)
            old_version = int(account.auth_version)
            if old_active == request.is_active:
                return await _load_staff_summary(session, account)

            account.is_active = request.is_active
            if not request.is_active:
                account.auth_version = old_version + 1
            account.updated_at = now
            await session.flush()

            if not request.is_active:
                await _ensure_active_system_admin_exists(session)

            action = "staff_activated" if request.is_active else "staff_deactivated"
            default_reason = "管理员启用员工账号" if request.is_active else "管理员停用员工账号"
            await self._security_audit.record_permission_change(
                session,
                actor_staff_id=actor.id,
                actor_role=actor.display_role_code or None,
                action=action,
                target_type="StaffAccount",
                target_id=staff_id,
                before={"is_active": old_active, "auth_version": old_version},
                after={
                    "is_active": bool(account.is_active),
                    "auth_version": int(account.auth_version),
                },
                reason=request.reason or default_reason,
                created_at=now,
            )
            return await _load_staff_summary(session, account)

    async def update_staff_data_scope(
        self,
        *,
        actor: StaffPrincipal,
        staff_id: str,
        request: UpdateStaffDataScopeRequest,
    ) -> StaffDataScopeResponse:
        """更新指定员工的三级数据域树形授权，同事务写入字段级 Diff 审计事件。"""
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            await _acquire_governance_lock(session)
            account = await session.scalar(
                select(StaffAccount).where(StaffAccount.id == staff_id).with_for_update()
            )
            if account is None:
                raise EntityNotFoundError(f"员工账号不存在: {staff_id}", code="staff_not_found")

            old_scope = await _load_staff_scope(session, staff_id)
            new_scope = await _replace_staff_data_scopes(
                session,
                org_catalog_reader=self._org_catalog_reader,
                staff_id=staff_id,
                payload=DataScopePayload(
                    is_all=request.is_all,
                    client_ids=request.client_ids,
                    site_ids=request.site_ids,
                ),
                now=now,
            )
            account.updated_at = now
            await session.flush()

            before_dict = old_scope.to_summary_dict()
            after_dict = new_scope.to_summary_dict()
            if before_dict != after_dict:
                await self._security_audit.record_permission_change(
                    session,
                    actor_staff_id=actor.id,
                    actor_role=actor.display_role_code or None,
                    action="staff_data_scope_updated",
                    target_type="StaffAccount",
                    target_id=staff_id,
                    before=before_dict,
                    after=after_dict,
                    reason=request.reason or "管理员更新员工数据域授权",
                    created_at=now,
                )
            return StaffDataScopeResponse(
                staff_id=staff_id,
                data_scope=_to_data_scope_payload(new_scope),
                updated_at=account.updated_at,
            )

    async def get_staff_effective_access(self, staff_id: str) -> StaffEffectiveAccessResponse:
        """聚合查询员工的生效角色、合并权限码及动态展开后的生效企业/站点清单。"""
        async with self._session_factory() as session:
            account = await session.get(StaffAccount, staff_id)
            if account is None:
                raise EntityNotFoundError(f"员工账号不存在: {staff_id}", code="staff_not_found")

            role_rows = list(
                (
                    await session.scalars(
                        select(RoleRecord)
                        .join(StaffRoleRecord, StaffRoleRecord.role_id == RoleRecord.id)
                        .where(StaffRoleRecord.staff_id == staff_id)
                        .order_by(RoleRecord.code.asc())
                    )
                ).all()
            )
            role_ids = [r.id for r in role_rows]
            perms_by_role: dict[str, list[str]] = defaultdict(list)
            merged_perms: set[str] = set()
            if role_ids:
                rp_rows = (
                    await session.execute(
                        select(
                            RolePermissionRecord.role_id,
                            RolePermissionRecord.permission_code,
                        )
                        .where(RolePermissionRecord.role_id.in_(role_ids))
                        .order_by(RolePermissionRecord.permission_code.asc())
                    )
                ).all()
                for rid, perm_code in rp_rows:
                    perms_by_role[rid].append(perm_code)
                    merged_perms.add(perm_code)

            scope = await _load_staff_scope(session, staff_id)
            org_tree = await self._org_catalog_reader.list_org_tree(session)

        effective_clients: list[EffectiveClientSummary] = []
        effective_sites: list[EffectiveSiteSummary] = []
        for client_node in org_tree:
            client_fully_covered = scope.is_all or client_node.id in scope.client_ids
            if client_fully_covered:
                effective_clients.append(
                    EffectiveClientSummary(
                        id=client_node.id,
                        client_code=client_node.client_code,
                        name=client_node.name,
                    )
                )
            for site_node in client_node.sites:
                if scope.covers(client_node.id, site_node.id):
                    effective_sites.append(
                        EffectiveSiteSummary(
                            id=site_node.id,
                            site_code=site_node.site_code,
                            client_id=client_node.id,
                            name=site_node.name,
                        )
                    )

        return StaffEffectiveAccessResponse(
            staff_id=account.id,
            email=account.email,
            display_name=account.display_name,
            is_active=bool(account.is_active),
            auth_version=int(account.auth_version),
            must_change_password=bool(account.must_change_password),
            roles=[
                EffectiveRoleDetail(
                    id=role.id,
                    code=role.code,
                    name=role.name,
                    is_builtin=bool(role.is_builtin),
                    permission_codes=perms_by_role.get(role.id, []),
                )
                for role in role_rows
            ],
            effective_permissions=sorted(merged_perms),
            data_scope=_to_data_scope_payload(scope),
            effective_clients=effective_clients,
            effective_sites=effective_sites,
        )

    async def list_security_audit_events(
        self,
        *,
        category: str | None = None,
        event_type: str | None = None,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> SecurityAuditEventListResponse:
        """按 4 类高敏事件分类、操作者、目标实体与时间范围分页检索安全审计事件。"""
        clean_category: str | None = None
        if category and category.strip():
            candidate = category.strip()
            valid_categories = {item.value for item in SecurityAuditCategory}
            if candidate not in valid_categories:
                raise DomainValidationError(
                    f"不支持的安全审计事件分类: {candidate}",
                    code="invalid_audit_category",
                    details={"allowed_categories": sorted(valid_categories)},
                )
            clean_category = candidate

        async with self._session_factory() as session:
            page = await self._security_audit.list_security_events(
                session,
                category=clean_category,
                event_type=event_type.strip() if event_type and event_type.strip() else None,
                actor_staff_id=(
                    actor_staff_id.strip() if actor_staff_id and actor_staff_id.strip() else None
                ),
                actor_type=actor_type,
                actor_id=actor_id.strip() if actor_id and actor_id.strip() else None,
                target_type=target_type.strip() if target_type and target_type.strip() else None,
                target_id=target_id.strip() if target_id and target_id.strip() else None,
                since=since,
                until=until,
                limit=limit,
                offset=offset,
            )

        items: list[SecurityAuditEventItem] = []
        for record in page.items:
            payload: dict[str, Any] = dict(record.payload)
            raw_diff = payload.get("field_diff")
            field_diff = (
                cast(dict[str, dict[str, Any]], raw_diff)
                if isinstance(raw_diff, dict)
                else None
            )
            items.append(
                SecurityAuditEventItem(
                    id=record.id,
                    event_type=record.event_type,
                    security_category=record.high_signal_tag
                    or str(payload.get("security_category") or ""),
                    actor_type=ActorType(record.actor_type),
                    actor_id=record.actor_id,
                    actor_staff_id=(
                        record.actor_id if record.actor_type == ActorType.INTERNAL_STAFF else None
                    ),
                    actor_role=record.actor_role,
                    entity_type=record.entity_type,
                    entity_id=record.entity_id,
                    field_diff=field_diff,
                    payload=payload,
                    created_at=record.created_at,
                )
            )
        return SecurityAuditEventListResponse(
            items=items,
            total=page.total,
            limit=page.limit,
            offset=page.offset,
        )
