"""零数据库依赖的供应商健康熔断器（Closed → Open → Half-Open 三态机）。

遵循 ADR-0017：
- 当主厂商发生超时、上游 5xx 或 429 限流等可重试失败达到阈值时跳闸冷却；
- 冷却期内同层级请求直接跳过故障厂商切备，避免全员请求阻塞干等超时；
- 冷却期满进入 Half-Open 放行单次探测，成功恢复 Closed，失败重回 Open 并重置冷却；
- Embedding 场景可通过 `allow_cross_provider_fallback=False` 固化严禁跨厂商切备红线。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from wings.model_gateway.types import ProviderName

RETRYABLE_CIRCUIT_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class CircuitState(StrEnum):
    """供应商健康熔断器三态枚举。"""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class ProviderCircuitBreakerConfig:
    """供应商健康熔断器阈值与冷却配置。"""

    failure_threshold: int = 3
    cooldown_seconds: float = 60.0
    half_open_max_probes: int = 1

    def __post_init__(self) -> None:
        if self.failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if self.cooldown_seconds <= 0:
            raise ValueError("cooldown_seconds must be > 0")
        if self.half_open_max_probes < 1:
            raise ValueError("half_open_max_probes must be >= 1")


class ProviderCircuitSnapshot(BaseModel):
    """单个厂商熔断状态的不可变只读快照（用于测试断言与尝试留痕）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    state: CircuitState
    consecutive_failures: int
    opened_at: float | None = None
    cooldown_until: float | None = None
    half_open_in_flight: int = 0
    allow_cross_provider_fallback: bool = True


@dataclass
class _ProviderCircuitEntry:
    state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    opened_at: float | None = None
    cooldown_until: float | None = None
    half_open_in_flight: int = 0


def is_retryable_circuit_failure(*, retryable: bool, status_code: int | None) -> bool:
    """判定上游错误是否属于应计入熔断器健康故障的可重试失败。"""
    if status_code in RETRYABLE_CIRCUIT_STATUS_CODES:
        return True
    return retryable


class ProviderHealthCircuitBreaker:
    """进程内按厂商隔离的健康熔断器（100% 零数据库依赖，支持注入单调时钟）。"""

    def __init__(
        self,
        *,
        config: ProviderCircuitBreakerConfig | None = None,
        clock: Callable[[], float] = time.monotonic,
        allow_cross_provider_fallback: bool = True,
    ) -> None:
        self._config = config or ProviderCircuitBreakerConfig()
        self._clock = clock
        self._allow_cross_provider_fallback = allow_cross_provider_fallback
        self._entries: dict[ProviderName, _ProviderCircuitEntry] = {}

    @property
    def config(self) -> ProviderCircuitBreakerConfig:
        return self._config

    @property
    def allow_cross_provider_fallback(self) -> bool:
        return self._allow_cross_provider_fallback

    def _entry(self, provider: ProviderName) -> _ProviderCircuitEntry:
        entry = self._entries.get(provider)
        if entry is None:
            entry = _ProviderCircuitEntry()
            self._entries[provider] = entry
        return entry

    def _advance_if_cooldown_elapsed(self, entry: _ProviderCircuitEntry, now: float) -> None:
        if (
            entry.state == CircuitState.OPEN
            and entry.cooldown_until is not None
            and now >= entry.cooldown_until
        ):
            entry.state = CircuitState.HALF_OPEN
            entry.half_open_in_flight = 0

    def get_snapshot(self, provider: ProviderName) -> ProviderCircuitSnapshot:
        """返回厂商当前熔断快照，若冷却期已过则自动推进至 Half-Open。"""
        entry = self._entry(provider)
        self._advance_if_cooldown_elapsed(entry, self._clock())
        return ProviderCircuitSnapshot(
            provider=provider,
            state=entry.state,
            consecutive_failures=entry.consecutive_failures,
            opened_at=entry.opened_at,
            cooldown_until=entry.cooldown_until,
            half_open_in_flight=entry.half_open_in_flight,
            allow_cross_provider_fallback=self._allow_cross_provider_fallback,
        )

    def get_state(self, provider: ProviderName) -> CircuitState:
        """返回厂商当前熔断状态枚举（自动推进已过期冷却期）。"""
        return self.get_snapshot(provider).state

    def allow_request(self, provider: ProviderName) -> bool:
        """判断当前请求是否允许发往指定厂商。"""
        entry = self._entry(provider)
        now = self._clock()
        self._advance_if_cooldown_elapsed(entry, now)

        if entry.state == CircuitState.CLOSED:
            return True
        if entry.state == CircuitState.OPEN:
            return False

        # Half-Open 状态：仅放行有界探测请求数（默认 1 次）
        if entry.half_open_in_flight < self._config.half_open_max_probes:
            entry.half_open_in_flight += 1
            return True
        return False

    def record_success(self, provider: ProviderName) -> None:
        """记录成功调用，任意状态均立即恢复 Closed 并清零失败计数。"""
        entry = self._entry(provider)
        entry.state = CircuitState.CLOSED
        entry.consecutive_failures = 0
        entry.opened_at = None
        entry.cooldown_until = None
        entry.half_open_in_flight = 0

    def record_failure(self, provider: ProviderName, *, retryable: bool = True) -> None:
        """记录失败调用；仅可重试故障计入熔断计数与状态跳闸。"""
        if not retryable:
            return

        entry = self._entry(provider)
        now = self._clock()
        self._advance_if_cooldown_elapsed(entry, now)

        if entry.state == CircuitState.HALF_OPEN:
            # 探测失败立即回到 Open 并重新计时冷却窗口
            entry.state = CircuitState.OPEN
            entry.consecutive_failures += 1
            entry.opened_at = now
            entry.cooldown_until = now + self._config.cooldown_seconds
            entry.half_open_in_flight = 0
            return

        if entry.state == CircuitState.OPEN:
            entry.consecutive_failures += 1
            entry.opened_at = now
            entry.cooldown_until = now + self._config.cooldown_seconds
            entry.half_open_in_flight = 0
            return

        entry.consecutive_failures += 1
        if entry.consecutive_failures >= self._config.failure_threshold:
            entry.state = CircuitState.OPEN
            entry.opened_at = now
            entry.cooldown_until = now + self._config.cooldown_seconds
            entry.half_open_in_flight = 0

    def reset(self, provider: ProviderName | None = None) -> None:
        """重置指定厂商或全部厂商的熔断状态。"""
        if provider is None:
            self._entries.clear()
        else:
            self._entries.pop(provider, None)
