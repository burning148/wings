"""未覆盖企业/站点待审单兜底预警判定器（ADR-0017）。

位于 `wings.platform.workspace`，零 `domain_ledger` 导入，严守四层 DAG 单向依赖。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.workspace.models import (
    RolePermissionRecord,
    StaffAccount,
    StaffDataScopeRecord,
    StaffRoleRecord,
)
from wings.shared import DataScope

UNCOVERED_SCOPE_WARNING_MESSAGE = (
    "该用工企业/站点暂未分配专属审批人，已自动兜底推送至全局视野账号处理。"
)


@dataclass(frozen=True, slots=True)
class UncoveredScopeIndex:
    """内存快照：记录全部非全局视野活跃员工的「权限码 -> DataScope 列表」。"""

    scoped_staff_by_permission: dict[str, tuple[DataScope, ...]]

    def has_scoped_staff(self, required_permission: str) -> bool:
        """判断当前系统中是否已存在至少 1 名持有该权限的非全局视野活跃员工。"""
        scopes = self.scoped_staff_by_permission.get(required_permission)
        return bool(scopes)

    def is_uncovered(
        self,
        *,
        client_id: str | None,
        site_id: str | None,
        required_permission: str,
    ) -> bool:
        """判定指定待审单是否无任何非全局视野且持有对应权限的活跃员工覆盖。"""
        if client_id is None and site_id is None:
            return False
        scopes = self.scoped_staff_by_permission.get(required_permission)
        if not scopes:
            return True
        return not any(scope.covers(client_id, site_id) for scope in scopes)


async def load_uncovered_scope_index(session: AsyncSession) -> UncoveredScopeIndex:
    """单批查询加载所有非全局视野活跃审批员工的授权边界快照。"""
    active_staff_ids = list(
        (
            await session.scalars(
                select(StaffAccount.id).where(StaffAccount.is_active.is_(True))
            )
        ).all()
    )
    if not active_staff_ids:
        return UncoveredScopeIndex(scoped_staff_by_permission={})

    scope_rows = (
        await session.execute(
            select(
                StaffDataScopeRecord.staff_id,
                StaffDataScopeRecord.scope_type,
                StaffDataScopeRecord.client_id,
                StaffDataScopeRecord.site_id,
            ).where(StaffDataScopeRecord.staff_id.in_(active_staff_ids))
        )
    ).all()

    grants_by_staff: dict[str, list[tuple[str, str | None, str | None]]] = defaultdict(list)
    for staff_id, scope_type, client_id, site_id in scope_rows:
        grants_by_staff[str(staff_id)].append((str(scope_type), client_id, site_id))

    non_global_scopes: dict[str, DataScope] = {}
    for staff_id in active_staff_ids:
        grants = grants_by_staff.get(staff_id)
        if not grants:
            continue
        scope = DataScope.from_grants(grants)
        if not scope.is_all and not scope.is_empty:
            non_global_scopes[staff_id] = scope

    if not non_global_scopes:
        return UncoveredScopeIndex(scoped_staff_by_permission={})

    perm_rows = (
        await session.execute(
            select(StaffRoleRecord.staff_id, RolePermissionRecord.permission_code)
            .join(
                RolePermissionRecord,
                RolePermissionRecord.role_id == StaffRoleRecord.role_id,
            )
            .where(StaffRoleRecord.staff_id.in_(list(non_global_scopes.keys())))
        )
    ).all()

    scopes_by_perm: dict[str, list[DataScope]] = defaultdict(list)
    seen_pairs: set[tuple[str, str]] = set()
    for staff_id, perm_code in perm_rows:
        pair = (str(staff_id), str(perm_code))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        scope = non_global_scopes.get(pair[0])
        if scope is not None:
            scopes_by_perm[pair[1]].append(scope)

    return UncoveredScopeIndex(
        scoped_staff_by_permission={
            perm: tuple(scope_list) for perm, scope_list in scopes_by_perm.items()
        }
    )
