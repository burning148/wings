"""基于领域台账（`Client` / `Site`）的 `OrgCatalogReader` 只读实现。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import Client, Site
from wings.platform.workspace.org_catalog import OrgClientNode, OrgSiteNode


class SqlOrgCatalogReader:
    """从 PostgreSQL `clients` / `sites` 表只读投影组织树并校验数据域目标 ID。"""

    async def list_org_tree(self, session: AsyncSession) -> list[OrgClientNode]:
        """返回完整 `Client` -> `Site` 只读组织目录树。"""
        clients = list(
            (
                await session.scalars(
                    select(Client).order_by(Client.client_code.asc(), Client.id.asc())
                )
            ).all()
        )
        sites = list(
            (
                await session.scalars(
                    select(Site).order_by(Site.site_code.asc(), Site.id.asc())
                )
            ).all()
        )
        sites_by_client: dict[str, list[OrgSiteNode]] = defaultdict(list)
        for site in sites:
            sites_by_client[site.client_id].append(
                OrgSiteNode(
                    id=site.id,
                    site_code=site.site_code,
                    client_id=site.client_id,
                    name=site.name,
                    city_code=site.city_code,
                    city_name=site.city_name,
                    district=site.district,
                    status=site.status,
                )
            )
        return [
            OrgClientNode(
                id=client.id,
                client_code=client.client_code,
                name=client.name,
                industry=client.industry,
                city_code=client.city_code,
                city_name=client.city_name,
                contract_status=client.contract_status,
                sites=tuple(sites_by_client.get(client.id, ())),
            )
            for client in clients
        ]

    async def resolve_clients_and_sites(
        self,
        session: AsyncSession,
        *,
        client_ids: Iterable[str],
        site_ids: Iterable[str],
    ) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
        """批量查询指定企业/站点 ID 的名称与归属 `client_id`。"""
        clean_clients = sorted({cid.strip() for cid in client_ids if cid and cid.strip()})
        clean_sites = sorted({sid.strip() for sid in site_ids if sid and sid.strip()})

        clients_by_id: dict[str, str] = {}
        if clean_clients:
            rows = (
                await session.execute(
                    select(Client.id, Client.name).where(Client.id.in_(clean_clients))
                )
            ).all()
            clients_by_id = {row[0]: row[1] for row in rows}

        sites_by_id: dict[str, tuple[str, str]] = {}
        if clean_sites:
            rows = (
                await session.execute(
                    select(Site.id, Site.client_id, Site.name).where(Site.id.in_(clean_sites))
                )
            ).all()
            sites_by_id = {row[0]: (row[1], row[2]) for row in rows}

        return clients_by_id, sites_by_id
