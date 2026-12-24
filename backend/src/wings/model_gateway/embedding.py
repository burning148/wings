"""Embedding 网关与熔断红线契约（严禁跨厂商切备 -> lexical_degraded）。

遵循 ADR-0014 与 ADR-0017：
- 不同厂商 Embedding 模型的向量空间互不兼容，严禁跨厂商自动切换备选模型；
- 主 Embedding 厂商熔断跳闸或调用失败后，确定性输出标准化降级信号 `lexical_degraded`，
  供 Phase 3 混合检索安全退化为纯关键词检索；
- Embedding Token 用量与估算费用仅做后台纯记账，绝不触发预算拦截；
- 100% 零数据库依赖。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from wings.model_gateway.adapters import ScriptedError
from wings.model_gateway.budget import (
    EmbeddingSpendRecorder,
    EmbeddingUsageRecord,
    InMemoryEmbeddingSpendRecorder,
)
from wings.model_gateway.circuit_breaker import (
    CircuitState,
    ProviderCircuitBreakerConfig,
    ProviderHealthCircuitBreaker,
    is_retryable_circuit_failure,
)
from wings.model_gateway.errors import ProviderCallError
from wings.model_gateway.pricing import PricingCatalog
from wings.model_gateway.types import ProviderName
from wings.shared import ConfigurationError, WingsError

EMBEDDING_DEGRADATION_SIGNAL: Literal["lexical_degraded"] = "lexical_degraded"
EmbeddingDegradationSignal = Literal["lexical_degraded"]


class EmbeddingCircuitOpenError(WingsError):
    """主 Embedding 厂商熔断跳闸异常（携带标准化 `lexical_degraded` 降级信号）。"""

    default_code = "embedding_circuit_open"

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model_id: str,
        circuit_state: str,
        degradation_signal: EmbeddingDegradationSignal = EMBEDDING_DEGRADATION_SIGNAL,
    ) -> None:
        super().__init__(
            message,
            code=self.default_code,
            details={
                "provider": provider,
                "model_id": model_id,
                "circuit_state": circuit_state,
                "degradation_signal": degradation_signal,
                "allow_cross_provider_fallback": False,
            },
        )
        self.provider = provider
        self.model_id = model_id
        self.circuit_state = circuit_state
        self.degradation_signal: EmbeddingDegradationSignal = degradation_signal


class EmbeddingInvocation(BaseModel):
    """跨越 EmbeddingProviderAdapter 接缝的调用载荷。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    model_id: str
    texts: tuple[str, ...]


class EmbeddingResponse(BaseModel):
    """跨越 EmbeddingProviderAdapter 接缝返回的向量与 Token 用量。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    model_id: str
    vectors: tuple[tuple[float, ...], ...]
    input_tokens: int = 0


class EmbeddingOutcome(BaseModel):
    """面向混合检索调用方的确定性结果（成功向量或 `lexical_degraded` 降级信号）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    degraded: bool
    provider: ProviderName
    model_id: str
    vectors: tuple[tuple[float, ...], ...] = ()
    input_tokens: int = 0
    estimated_cost_cny: Decimal = Decimal("0")
    degradation_signal: EmbeddingDegradationSignal | None = None
    error_code: str | None = None
    circuit_state: CircuitState = CircuitState.CLOSED
    fallback_used: Literal[False] = False


class EmbeddingProviderAdapter(Protocol):
    """Embedding 厂商适配器最小协议。"""

    provider_name: ProviderName

    async def embed(self, invocation: EmbeddingInvocation) -> EmbeddingResponse: ...


class FakeEmbeddingAdapter:
    """用于单元测试与无网络验证的脚本化 Embedding 桩适配器。"""

    def __init__(
        self,
        *,
        provider_name: ProviderName = ProviderName.DOUBAO_ARK,
        script: Sequence[EmbeddingResponse | ScriptedError] | None = None,
    ) -> None:
        self.provider_name = provider_name
        self._script = list(script or [])
        self._cursor = 0
        self.recorded_invocations: list[EmbeddingInvocation] = []

    async def embed(self, invocation: EmbeddingInvocation) -> EmbeddingResponse:
        self.recorded_invocations.append(invocation)
        if self._cursor < len(self._script):
            outcome = self._script[self._cursor]
            self._cursor += 1
            if isinstance(outcome, ScriptedError):
                raise outcome.error
            return outcome
        return EmbeddingResponse(
            provider=self.provider_name,
            model_id=invocation.model_id,
            vectors=tuple((0.0,) for _ in invocation.texts),
            input_tokens=0,
        )


class EmbeddingGateway:
    """固化单厂商向量空间红线的 Embedding 网关（严禁跨厂商切备）。"""

    def __init__(
        self,
        *,
        primary_provider: ProviderName,
        primary_model_id: str,
        adapter: EmbeddingProviderAdapter,
        pricing: PricingCatalog,
        circuit_breaker: ProviderHealthCircuitBreaker | None = None,
        spend_recorder: EmbeddingSpendRecorder | None = None,
        allow_cross_provider_fallback: bool = False,
    ) -> None:
        # 架构红线（ADR-0014 / ADR-0017）：绝不允许开启跨厂商 Embedding 切备
        if allow_cross_provider_fallback:
            raise ConfigurationError(
                "EmbeddingGateway forbids cross-provider fallback "
                "(allow_cross_provider_fallback must remain False).",
                details={"provider": primary_provider.value, "model_id": primary_model_id},
            )
        resolved_cb = circuit_breaker or ProviderHealthCircuitBreaker(
            config=ProviderCircuitBreakerConfig(),
            allow_cross_provider_fallback=False,
        )
        if resolved_cb.allow_cross_provider_fallback:
            raise ConfigurationError(
                "EmbeddingGateway circuit breaker must set allow_cross_provider_fallback=False.",
                details={"provider": primary_provider.value, "model_id": primary_model_id},
            )

        self._primary_provider = primary_provider
        self._primary_model_id = primary_model_id
        self._adapter = adapter
        self._pricing = pricing
        self._circuit_breaker = resolved_cb
        self._spend_recorder: EmbeddingSpendRecorder = (
            spend_recorder or InMemoryEmbeddingSpendRecorder()
        )

    @property
    def allow_cross_provider_fallback(self) -> Literal[False]:
        return False

    @property
    def circuit_breaker(self) -> ProviderHealthCircuitBreaker:
        return self._circuit_breaker

    async def embed(self, texts: Sequence[str]) -> EmbeddingOutcome:
        """执行向量化并后台纯记账；熔断期抛出 `EmbeddingCircuitOpenError(lexical_degraded)`。"""
        if not self._circuit_breaker.allow_request(self._primary_provider):
            state = self._circuit_breaker.get_state(self._primary_provider)
            raise EmbeddingCircuitOpenError(
                f"Embedding provider '{self._primary_provider.value}' circuit is '{state.value}'; "
                f"degrading to {EMBEDDING_DEGRADATION_SIGNAL} without cross-provider fallback.",
                provider=self._primary_provider.value,
                model_id=self._primary_model_id,
                circuit_state=state.value,
                degradation_signal=EMBEDDING_DEGRADATION_SIGNAL,
            )

        invocation = EmbeddingInvocation(
            provider=self._primary_provider,
            model_id=self._primary_model_id,
            texts=tuple(texts),
        )
        try:
            resp = await self._adapter.embed(invocation)
        except ProviderCallError as exc:
            self._circuit_breaker.record_failure(
                self._primary_provider,
                retryable=is_retryable_circuit_failure(
                    retryable=exc.retryable,
                    status_code=exc.status_code,
                ),
            )
            state = self._circuit_breaker.get_state(self._primary_provider)
            raise ProviderCallError(
                f"Embedding call failed on '{self._primary_provider.value}': {exc.message}",
                provider=exc.provider,
                model_id=exc.model_id,
                status_code=exc.status_code,
                retryable=exc.retryable,
                code=exc.code,
                details={
                    **exc.details,
                    "degradation_signal": EMBEDDING_DEGRADATION_SIGNAL,
                    "circuit_state": state.value,
                    "allow_cross_provider_fallback": False,
                },
            ) from exc

        self._circuit_breaker.record_success(self._primary_provider)
        cost_cny = self._pricing.estimate_embedding_cost_cny(
            provider=self._primary_provider,
            model_id=self._primary_model_id,
            input_tokens=resp.input_tokens,
        )
        self._spend_recorder.record(
            EmbeddingUsageRecord(
                provider=self._primary_provider,
                model_id=self._primary_model_id,
                input_tokens=max(resp.input_tokens, 0),
                estimated_cost_cny=cost_cny,
                pricing_version=self._pricing.pricing_version,
                recorded_at=datetime.now(UTC),
            )
        )
        return EmbeddingOutcome(
            degraded=False,
            provider=resp.provider,
            model_id=resp.model_id,
            vectors=resp.vectors,
            input_tokens=max(resp.input_tokens, 0),
            estimated_cost_cny=cost_cny,
            degradation_signal=None,
            circuit_state=CircuitState.CLOSED,
            fallback_used=False,
        )

    async def embed_with_degradation(self, texts: Sequence[str]) -> EmbeddingOutcome:
        """面向混合检索的降级包装：熔断或上游失败时确定性返回 `lexical_degraded`。"""
        try:
            return await self.embed(texts)
        except EmbeddingCircuitOpenError as exc:
            return EmbeddingOutcome(
                degraded=True,
                provider=self._primary_provider,
                model_id=self._primary_model_id,
                degradation_signal=EMBEDDING_DEGRADATION_SIGNAL,
                error_code=exc.code,
                circuit_state=CircuitState(exc.circuit_state),
                fallback_used=False,
            )
        except ProviderCallError as exc:
            return EmbeddingOutcome(
                degraded=True,
                provider=self._primary_provider,
                model_id=self._primary_model_id,
                degradation_signal=EMBEDDING_DEGRADATION_SIGNAL,
                error_code=exc.code,
                circuit_state=self._circuit_breaker.get_state(self._primary_provider),
                fallback_used=False,
            )
