"""PostgreSQL SpendReader summing estimated_cost_cny from agent_run_traces (ADR-0002 / ADR-0006).

Structurally satisfies `wings.model_gateway.SpendReader` WITHOUT importing `model_gateway`.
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
    """Reads cumulative daily and monthly LLM spend from public.agent_run_traces."""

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
        """Sum estimated_cost_cny across all traces recorded on the UTC day of `now`."""
        start, end = _utc_day_bounds(now)
        return await self._sum_range(start, end)

    async def get_monthly_spend_cny(self, now: datetime) -> Decimal:
        """Sum estimated_cost_cny across all traces recorded in the UTC month of `now`."""
        start, end = _utc_month_bounds(now)
        return await self._sum_range(start, end)
