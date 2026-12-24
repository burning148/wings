"""组织目录只读协议（`OrgCatalogReader`），解耦平台治理与领域台账（ADR-0008 / ADR-0017）。

本模块仅定义不可变值对象与 `Protocol`，严禁导入 `wings.domain_ledger`。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class OrgSiteNode:
    """组织目录树中的用工站点（`Site`）只读节点。"""

    id: str
    site_code: str
    client_id: str
    name: str
    city_code: str
    city_name: str
    district: str
    status: str


@dataclass(frozen=True, slots=True)
class OrgClientNode:
    """组织目录树中的用工企业（`Client`）只读节点及其下属站点列表。"""

    id: str
    client_code: str
    name: str
    industry: str
    city_code: str
    city_name: str
    contract_status: str
    sites: tuple[OrgSiteNode, ...] = ()


class OrgCatalogReader(Protocol):
    """供平台层权限与数据域治理服务消费的只读组织目录协议。"""

    async def list_org_tree(self, session: AsyncSession) -> list[OrgClientNode]:
        """返回按企业与站点编码排序的 `Client` -> `Site` 只读组织目录树。"""
        ...

    async def resolve_clients_and_sites(
        self,
        session: AsyncSession,
        *,
        client_ids: Iterable[str],
        site_ids: Iterable[str],
    ) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
        """查询给定企业与站点 ID 的存在性与归属关系。

        返回值 `(clients_by_id, sites_by_id)`：
        - `clients_by_id`: `{client_id: client_name}`
        - `sites_by_id`: `{site_id: (client_id, site_name)}`
        """
        ...
