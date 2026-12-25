"""SpendReader 协议（辅助接缝 #2）、5 秒 TTL 缓存及全局粗粒度日/月预算安全阀。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from wings.model_gateway.errors import BudgetCircuitOpenError
from wings.model_gateway.types import BudgetStatus, ProviderName


@dataclass(frozen=True)
class EmbeddingUsageRecord:
    """Embedding Token 用量与估算费用的后台纯记账条目（不触发拦截）。"""

    provider: ProviderName
    model_id: str
    input_tokens: int
    estimated_cost_cny: Decimal
    pricing_version: str
    recorded_at: datetime


class EmbeddingSpendRecorder(Protocol):
    """Embedding 后台纯记账协议（零数据库耦合）。"""

    def record(self, entry: EmbeddingUsageRecord) -> None: ...


class InMemoryEmbeddingSpendRecorder:
    """用于单测与默认进程内观测的内存版 Embedding 纯记账器。"""

    def __init__(self) -> None:
        self._records: list[EmbeddingUsageRecord] = []

    def record(self, entry: EmbeddingUsageRecord) -> None:
        self._records.append(entry)

    @property
    def records(self) -> tuple[EmbeddingUsageRecord, ...]:
        return tuple(self._records)

    @property
    def total_input_tokens(self) -> int:
        return sum(item.input_tokens for item in self._records)

    @property
    def total_estimated_cost_cny(self) -> Decimal:
        return sum((item.estimated_cost_cny for item in self._records), Decimal("0"))


class SpendReader(Protocol):
    """辅助测试接缝 #2：在不耦合数据库的情况下读取日/月累计 LLM 消费（CNY）。"""

    async def get_daily_spend_cny(self, now: datetime) -> Decimal: ...

    async def get_monthly_spend_cny(self, now: datetime) -> Decimal: ...


class InMemorySpendReader:
    """用于单元测试与无数据库验证的内存版 SpendReader 桩实现。"""

    def __init__(
        self,
        *,
        daily_spend_cny: Decimal = Decimal("0.00"),
        monthly_spend_cny: Decimal = Decimal("0.00"),
    ) -> None:
        self.daily_spend_cny = daily_spend_cny
        self.monthly_spend_cny = monthly_spend_cny
        self.daily_calls = 0
        self.monthly_calls = 0

    async def get_daily_spend_cny(self, now: datetime) -> Decimal:
        del now
        self.daily_calls += 1
        return self.daily_spend_cny

    async def get_monthly_spend_cny(self, now: datetime) -> Decimal:
        del now
        self.monthly_calls += 1
        return self.monthly_spend_cny

    def add_spend(self, amount_cny: Decimal) -> None:
        """同时累加模拟的每日与每月消费额度。"""
        self.daily_spend_cny += amount_cny
        self.monthly_spend_cny += amount_cny


@dataclass(frozen=True)
class BudgetPolicy:
    """全公司级粗粒度日/月总预算安全阀配置（人民币 CNY）。

    任一维度设为 `0` 时显式关闭该维度的拦截与 80% 预警。
    """

    daily_budget_cny: Decimal = Decimal("200.00")
    monthly_budget_cny: Decimal = Decimal("3000.00")
    warning_threshold_ratio: Decimal = Decimal("0.80")
    cache_ttl_seconds: float = 5.0


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BudgetGuard:
    """执行带 TTL 缓存的全局粗粒度日/月 Fail-Closed 预算安全阀（0 表示关闭该维度）。"""

    def __init__(
        self,
        *,
        spend_reader: SpendReader,
        policy: BudgetPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._spend_reader = spend_reader
        self._policy = policy or BudgetPolicy()
        self._clock = clock
        self._now_fn = now_fn
        self._cache_timestamp: float | None = None
        self._cached_daily_base: Decimal = Decimal("0")
        self._cached_monthly_base: Decimal = Decimal("0")
        self._local_delta_cny: Decimal = Decimal("0")
        self._refresh_lock = asyncio.Lock()

    @property
    def policy(self) -> BudgetPolicy:
        return self._policy

    async def _read_global_spend(self) -> tuple[Decimal, Decimal]:
        async with self._refresh_lock:
            now_monotonic = self._clock()
            ttl = self._policy.cache_ttl_seconds
            cache_valid = (
                self._cache_timestamp is not None
                and ttl > 0
                and (now_monotonic - self._cache_timestamp) < ttl
            )
            if cache_valid:
                return (
                    self._cached_daily_base + self._local_delta_cny,
                    self._cached_monthly_base + self._local_delta_cny,
                )

            # 原子取走刷新前的本地增量；读取期间新增的费用继续写入 _local_delta_cny。
            pending_delta = self._local_delta_cny
            self._local_delta_cny = Decimal("0")
            old_daily_base = self._cached_daily_base
            old_monthly_base = self._cached_monthly_base
            try:
                now_dt = self._now_fn()
                new_daily_base = await self._spend_reader.get_daily_spend_cny(now_dt)
                new_monthly_base = await self._spend_reader.get_monthly_spend_cny(now_dt)
            except BaseException:
                # 读取失败或取消时保留全部未确认费用，交由下次刷新重试。
                self._local_delta_cny += pending_delta
                raise

            daily_increase = max(Decimal("0"), new_daily_base - old_daily_base)
            monthly_increase = max(Decimal("0"), new_monthly_base - old_monthly_base)
            confirmed_delta = min(pending_delta, daily_increase, monthly_increase)
            self._cached_daily_base = new_daily_base
            self._cached_monthly_base = new_monthly_base
            self._cache_timestamp = now_monotonic
            self._local_delta_cny += pending_delta - confirmed_delta

            return (
                self._cached_daily_base + self._local_delta_cny,
                self._cached_monthly_base + self._local_delta_cny,
            )

    def _build_status(self, daily_spent: Decimal, monthly_spent: Decimal) -> BudgetStatus:
        daily_enabled = self._policy.daily_budget_cny > Decimal("0")
        monthly_enabled = self._policy.monthly_budget_cny > Decimal("0")

        daily_warning = (
            daily_enabled
            and daily_spent
            >= self._policy.daily_budget_cny * self._policy.warning_threshold_ratio
        )
        monthly_warning = (
            monthly_enabled
            and monthly_spent
            >= self._policy.monthly_budget_cny * self._policy.warning_threshold_ratio
        )

        daily_open = daily_enabled and daily_spent >= self._policy.daily_budget_cny
        monthly_open = monthly_enabled and monthly_spent >= self._policy.monthly_budget_cny
        circuit_open = daily_open or monthly_open
        circuit_reason = "budget_circuit_open" if circuit_open else None

        return BudgetStatus(
            daily_spent_cny=daily_spent,
            daily_budget_cny=self._policy.daily_budget_cny,
            monthly_spent_cny=monthly_spent,
            monthly_budget_cny=self._policy.monthly_budget_cny,
            warning_threshold_ratio=self._policy.warning_threshold_ratio,
            daily_warning=daily_warning,
            monthly_warning=monthly_warning,
            warning_active=daily_warning or monthly_warning,
            circuit_open=circuit_open,
            circuit_reason=circuit_reason,
        )

    async def get_status(self) -> BudgetStatus:
        """返回当前全局日/月预算状态（不抛出异常，供工作台横幅展示）。"""
        daily_spent, monthly_spent = await self._read_global_spend()
        return self._build_status(daily_spent, monthly_spent)

    async def check_before_call(self) -> BudgetStatus:
        """在每次 LLM 调用前执行全局粗粒度日/月 Fail-Closed 预算预检。"""
        daily_spent, monthly_spent = await self._read_global_spend()
        status = self._build_status(daily_spent, monthly_spent)

        if (
            self._policy.daily_budget_cny > Decimal("0")
            and daily_spent >= self._policy.daily_budget_cny
        ):
            raise BudgetCircuitOpenError(
                f"Global daily LLM budget cap reached: {daily_spent} >= "
                f"{self._policy.daily_budget_cny} CNY",
                scope="daily",
                reason="budget_circuit_open",
                budget_status=status,
            )

        if (
            self._policy.monthly_budget_cny > Decimal("0")
            and monthly_spent >= self._policy.monthly_budget_cny
        ):
            raise BudgetCircuitOpenError(
                f"Global monthly LLM budget cap reached: {monthly_spent} >= "
                f"{self._policy.monthly_budget_cny} CNY",
                scope="monthly",
                reason="budget_circuit_open",
                budget_status=status,
            )

        return status

    def record_local_spend(self, cost_cny: Decimal) -> None:
        """将已完成调用的费用记入当前 TTL 窗口，避免额外查询 SpendReader。"""
        if cost_cny > Decimal("0"):
            self._local_delta_cny += cost_cny

    def invalidate_cache(self) -> None:
        """强制下次读取时从 SpendReader 刷新全局消费数据。"""
        self._cache_timestamp = None
