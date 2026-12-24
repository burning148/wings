"""版本化 LLM 定价目录，支持 Fail-Fast 校验与精确人民币成本核算。"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from wings.model_gateway.types import ProviderName, TokenUsage
from wings.shared import ConfigurationError

if TYPE_CHECKING:
    from wings.model_gateway.config import RoutingConfig

_TOKENS_PER_MILLION = Decimal("1000000")
_COST_QUANTUM = Decimal("0.000001")


class ModelPrice(BaseModel):
    """单个 `(provider, model_id)` 条目的每百万 Token 定价费率。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    currency: Literal["CNY", "USD"]
    input_per_1m_tokens: Decimal = Field(ge=Decimal("0"))
    cached_input_per_1m_tokens: Decimal = Field(ge=Decimal("0"))
    output_per_1m_tokens: Decimal = Field(ge=Decimal("0"))


class EmbeddingModelPrice(BaseModel):
    """单个 Embedding `(provider, model_id)` 条目的每百万输入 Token 费率。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    currency: Literal["CNY", "USD"]
    input_per_1m_tokens: Decimal = Field(ge=Decimal("0"))


def _empty_embedding_models() -> dict[ProviderName, dict[str, EmbeddingModelPrice]]:
    return {}


def _empty_vision_models() -> dict[ProviderName, dict[str, ModelPrice]]:
    return {}


class PricingCatalog(BaseModel):
    """纳入 Git 版本管理的模型定价目录，用于 Fail-Fast 检查与成本估算。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pricing_version: str = Field(min_length=1)
    usd_to_cny_rate: Decimal = Field(gt=Decimal("0"))
    models: dict[ProviderName, dict[str, ModelPrice]]
    embedding_models: dict[ProviderName, dict[str, EmbeddingModelPrice]] = Field(
        default_factory=_empty_embedding_models
    )
    # 视觉模型定价预留配置槽位（Phase 3 接入，ADR-0015）
    vision_models: dict[ProviderName, dict[str, ModelPrice]] = Field(
        default_factory=_empty_vision_models
    )

    def lookup_price(self, provider: ProviderName, model_id: str) -> ModelPrice:
        """返回 `(provider, model_id)` 对应的定价条目，缺失时抛出 ConfigurationError。"""
        provider_models = self.models.get(provider)
        if provider_models is None or model_id not in provider_models:
            raise ConfigurationError(
                f"Missing pricing entry for active model {provider.value}/{model_id} "
                f"in pricing_catalog.yaml (pricing_version={self.pricing_version})",
                details={
                    "provider": provider.value,
                    "model_id": model_id,
                    "pricing_version": self.pricing_version,
                },
            )
        return provider_models[model_id]

    def validate_active_routes(self, routing: RoutingConfig) -> None:
        """Fail-Fast 检查：验证路由配置中所有活跃 `(provider, model_id)` 均存在于定价目录。"""
        missing: list[str] = []
        for provider, model_id in routing.active_models():
            if provider == ProviderName.FAKE:
                continue
            provider_models = self.models.get(provider)
            if provider_models is None or model_id not in provider_models:
                missing.append(f"{provider.value}/{model_id}")

        if missing:
            raise ConfigurationError(
                "Active routed models missing from pricing_catalog.yaml: " + ", ".join(missing),
                details={
                    "missing_models": missing,
                    "pricing_version": self.pricing_version,
                    "routing_version": routing.routing_version,
                },
            )

    def estimate_cost_cny(
        self,
        *,
        provider: ProviderName,
        model_id: str,
        usage: TokenUsage,
    ) -> Decimal:
        """使用 Decimal 精度计算 estimated_cost_cny（真实模型绝不静默返回 ¥0）。"""
        if provider == ProviderName.FAKE:
            provider_models = self.models.get(ProviderName.FAKE)
            if provider_models is None or model_id not in provider_models:
                return Decimal("0.000000")

        price = self.lookup_price(provider, model_id)
        uncached_input = max(usage.input_tokens - usage.cached_input_tokens, 0)
        raw_cost = (
            Decimal(uncached_input) * price.input_per_1m_tokens
            + Decimal(usage.cached_input_tokens) * price.cached_input_per_1m_tokens
            + Decimal(usage.output_tokens) * price.output_per_1m_tokens
        ) / _TOKENS_PER_MILLION

        cny_cost = raw_cost * self.usd_to_cny_rate if price.currency == "USD" else raw_cost
        return cny_cost.quantize(_COST_QUANTUM, rounding=ROUND_HALF_UP)

    def lookup_embedding_price(self, provider: ProviderName, model_id: str) -> EmbeddingModelPrice:
        """返回 Embedding `(provider, model_id)` 对应的定价条目，缺失时抛出 ConfigurationError。"""
        provider_models = self.embedding_models.get(provider)
        if provider_models is None or model_id not in provider_models:
            raise ConfigurationError(
                f"Missing embedding pricing entry for {provider.value}/{model_id} "
                f"in pricing_catalog.yaml (pricing_version={self.pricing_version})",
                details={
                    "provider": provider.value,
                    "model_id": model_id,
                    "pricing_version": self.pricing_version,
                },
            )
        return provider_models[model_id]

    def estimate_embedding_cost_cny(
        self,
        *,
        provider: ProviderName,
        model_id: str,
        input_tokens: int,
    ) -> Decimal:
        """使用 Decimal 精度估算 Embedding 费用（CNY；仅用于后台纯记账）。"""
        if provider == ProviderName.FAKE:
            provider_models = self.embedding_models.get(ProviderName.FAKE)
            if provider_models is None or model_id not in provider_models:
                return Decimal("0.000000")

        price = self.lookup_embedding_price(provider, model_id)
        safe_tokens = max(input_tokens, 0)
        raw_cost = (Decimal(safe_tokens) * price.input_per_1m_tokens) / _TOKENS_PER_MILLION
        cny_cost = raw_cost * self.usd_to_cny_rate if price.currency == "USD" else raw_cost
        return cny_cost.quantize(_COST_QUANTUM, rounding=ROUND_HALF_UP)


def load_pricing_catalog(path: Path) -> PricingCatalog:
    """加载并严格校验 config/pricing_catalog.yaml。"""
    if not path.is_file():
        raise ConfigurationError(
            f"Pricing catalog file not found: {path}",
            details={"path": str(path)},
        )
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(
            f"Invalid YAML in pricing catalog {path.name}: {exc}",
            details={"path": str(path)},
        ) from exc

    if not isinstance(raw, dict):
        raise ConfigurationError(
            f"Pricing catalog root must be a YAML mapping: {path.name}",
            details={"path": str(path)},
        )

    try:
        return PricingCatalog.model_validate(raw)
    except ValidationError as exc:
        raise ConfigurationError(
            f"Invalid pricing catalog schema in {path.name}: {exc}",
            details={"path": str(path)},
        ) from exc
