"""SpendReader Protocol (Aux Seam #2), 5s TTL cache, and 3-layer budget circuit breaker."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from wings.model_gateway.errors import BudgetCircuitOpenError
from wings.model_gateway.types import BudgetStatus


class SpendReader(Protocol):
    """Aux Test Seam #2: reads cumulative daily & monthly LLM spend (CNY) without DB coupling."""

    async def get_daily_spend_cny(self, now: datetime) -> Decimal: ...

    async def get_monthly_spend_cny(self, now: datetime) -> Decimal: ...


class InMemorySpendReader:
    """In-memory SpendReader stub for unit tests and zero-DB verification."""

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
        """Increment both daily and monthly simulated spend."""
        self.daily_spend_cny += amount_cny
        self.monthly_spend_cny += amount_cny


@dataclass(frozen=True)
class BudgetPolicy:
    """3-layer cost & budget circuit breaker thresholds (CNY)."""

    per_turn_cap_cny: Decimal = Decimal("0.04")
    per_ticket_cap_cny: Decimal = Decimal("0.08")
    daily_budget_cny: Decimal = Decimal("20.00")
    monthly_budget_cny: Decimal = Decimal("300.00")
    warning_threshold_ratio: Decimal = Decimal("0.80")
    cache_ttl_seconds: float = 5.0


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BudgetGuard:
    """Enforces per-turn, per-Ticket, and TTL-cached global daily/monthly Fail-Closed caps."""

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

    @property
    def policy(self) -> BudgetPolicy:
        return self._policy

    async def _read_global_spend(self) -> tuple[Decimal, Decimal]:
        now_monotonic = self._clock()
        ttl = self._policy.cache_ttl_seconds
        cache_valid = (
            self._cache_timestamp is not None
            and ttl > 0
            and (now_monotonic - self._cache_timestamp) < ttl
        )
        if not cache_valid:
            now_dt = self._now_fn()
            self._cached_daily_base = await self._spend_reader.get_daily_spend_cny(now_dt)
            self._cached_monthly_base = await self._spend_reader.get_monthly_spend_cny(now_dt)
            self._cache_timestamp = now_monotonic
            self._local_delta_cny = Decimal("0")

        return (
            self._cached_daily_base + self._local_delta_cny,
            self._cached_monthly_base + self._local_delta_cny,
        )

    def _build_status(self, daily_spent: Decimal, monthly_spent: Decimal) -> BudgetStatus:
        daily_warn_line = self._policy.daily_budget_cny * self._policy.warning_threshold_ratio
        monthly_warn_line = self._policy.monthly_budget_cny * self._policy.warning_threshold_ratio
        daily_warning = daily_spent >= daily_warn_line
        monthly_warning = monthly_spent >= monthly_warn_line

        daily_open = daily_spent >= self._policy.daily_budget_cny
        monthly_open = monthly_spent >= self._policy.monthly_budget_cny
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
        """Return current global daily/monthly budget status (non-raising, for workbench banner)."""
        daily_spent, monthly_spent = await self._read_global_spend()
        return self._build_status(daily_spent, monthly_spent)

    async def check_before_call(
        self,
        *,
        turn_spent_cny: Decimal,
        ticket_spent_cny: Decimal,
    ) -> BudgetStatus:
        """Fail-Closed pre-flight budget verification before every LLM invocation."""
        daily_spent, monthly_spent = await self._read_global_spend()
        status = self._build_status(daily_spent, monthly_spent)

        if turn_spent_cny >= self._policy.per_turn_cap_cny:
            raise BudgetCircuitOpenError(
                f"Per-turn LLM budget cap reached: {turn_spent_cny} >= "
                f"{self._policy.per_turn_cap_cny} CNY",
                scope="turn",
                reason="budget_circuit_open",
                budget_status=status,
                details={
                    "turn_spent_cny": str(turn_spent_cny),
                    "per_turn_cap_cny": str(self._policy.per_turn_cap_cny),
                },
            )

        if ticket_spent_cny >= self._policy.per_ticket_cap_cny:
            raise BudgetCircuitOpenError(
                f"Per-Ticket cumulative LLM budget cap reached: {ticket_spent_cny} >= "
                f"{self._policy.per_ticket_cap_cny} CNY",
                scope="ticket",
                reason="budget_circuit_open",
                budget_status=status,
                details={
                    "ticket_spent_cny": str(ticket_spent_cny),
                    "per_ticket_cap_cny": str(self._policy.per_ticket_cap_cny),
                },
            )

        if daily_spent >= self._policy.daily_budget_cny:
            raise BudgetCircuitOpenError(
                f"Global daily LLM budget cap reached: {daily_spent} >= "
                f"{self._policy.daily_budget_cny} CNY",
                scope="daily",
                reason="budget_circuit_open",
                budget_status=status,
            )

        if monthly_spent >= self._policy.monthly_budget_cny:
            raise BudgetCircuitOpenError(
                f"Global monthly LLM budget cap reached: {monthly_spent} >= "
                f"{self._policy.monthly_budget_cny} CNY",
                scope="monthly",
                reason="budget_circuit_open",
                budget_status=status,
            )

        return status

    def record_local_spend(self, cost_cny: Decimal) -> None:
        """Record completed call cost into the active TTL window without extra SpendReader calls."""
        if cost_cny > Decimal("0"):
            self._local_delta_cny += cost_cny

    def invalidate_cache(self) -> None:
        """Force the next read to refresh from SpendReader."""
        self._cache_timestamp = None
        self._local_delta_cny = Decimal("0")
