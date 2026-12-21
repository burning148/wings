"""从 agent_run_traces 汇总 estimated_cost_cny 的 PostgreSQL SpendReader（ADR-0002/0006）。

在结构上满足 `wings.model_gateway.SpendReader` 协议，且不导入 `model_gateway`。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit.models import AgentRunTraceRecord


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _utc_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    utc_now = _to_utc(now)
    start = datetime(utc_now.year, utc_now.month, utc_now.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


def _utc_month_bounds(now: datetime) -> tuple[datetime, datetime]:
    utc_now = _to_utc(now)
    start = datetime(utc_now.year, utc_now.month, 1, tzinfo=UTC)
    if utc_now.month == 12:
        end = datetime(utc_now.year + 1, 1, 1, tzinfo=UTC)
    else:
        end = datetime(utc_now.year, utc_now.month + 1, 1, tzinfo=UTC)
    return start, end


class PostgresSpendReader:
    """从 public.agent_run_traces 读取日度与月度累计 LLM 开销。"""

    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def _sum_range(self, start: datetime, end: datetime) -> Decimal:
        stmt = select(
            func.coalesce(func.sum(AgentRunTraceRecord.estimated_cost_cny), Decimal("0"))
        ).where(
            AgentRunTraceRecord.created_at >= start,
            AgentRunTraceRecord.created_at < end,
        )
        async with self._session_factory() as session:
            total = (await session.execute(stmt)).scalar_one()
        return Decimal(total)

    async def get_daily_spend_cny(self, now: datetime) -> Decimal:
        """汇总 `now` 所在 UTC 自然日内所有轨迹记录的 estimated_cost_cny。"""
        start, end = _utc_day_bounds(now)
        return await self._sum_range(start, end)

    async def get_monthly_spend_cny(self, now: datetime) -> Decimal:
        """汇总 `now` 所在 UTC 自然月内所有轨迹记录的 estimated_cost_cny。"""
        start, end = _utc_month_bounds(now)
        return await self._sum_range(start, end)
