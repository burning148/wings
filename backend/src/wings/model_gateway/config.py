"""Routing configuration, SecretStr provider settings, and Fail-Fast startup validators."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from wings.model_gateway.pricing import PricingCatalog, load_pricing_catalog
from wings.model_gateway.types import RESERVED_PROVIDERS, ModelTier, ProviderName, TimeoutPolicy
from wings.shared import ConfigurationError

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
DEFAULT_ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"


def _empty_str_as_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


class RouteSlot(BaseModel):
    """Single provider + model slot assigned as primary or fallback for a tier."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    model_id: str = Field(min_length=1)
    thinking_enabled: bool | None = None


class TierRoute(BaseModel):
    """Primary and optional cross-provider fallback routing configuration for one tier."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    primary: RouteSlot
    fallback: RouteSlot | None = None


class RoutingConfig(BaseModel):
    """3-tier capability routing configuration loaded from config/model_routing.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    routing_version: str = Field(min_length=1)
    tiers: dict[ModelTier, TierRoute]
    reserved_providers: tuple[ProviderName, ...] = tuple(
        sorted(RESERVED_PROVIDERS, key=lambda item: item.value)
    )

    @model_validator(mode="after")
    def _ensure_all_tiers_present(self) -> RoutingConfig:
        required = {ModelTier.FAST, ModelTier.STANDARD, ModelTier.REASONING}
        missing = required - set(self.tiers.keys())
        if missing:
            missing_names = ", ".join(sorted(t.value for t in missing))
            raise ValueError(f"model_routing.yaml missing required tiers: {missing_names}")
        return self

    def active_models(self) -> list[tuple[ProviderName, str]]:
        """Return deduplicated list of (provider, model_id) referenced by active routes."""
        seen: set[tuple[ProviderName, str]] = set()
        ordered: list[tuple[ProviderName, str]] = []
        for tier in (ModelTier.FAST, ModelTier.STANDARD, ModelTier.REASONING):
            route = self.tiers[tier]
            for slot in (route.primary, route.fallback):
                if slot is None:
                    continue
                pair = (slot.provider, slot.model_id)
                if pair not in seen:
                    seen.add(pair)
                    ordered.append(pair)
        return ordered

    def active_providers(self) -> set[ProviderName]:
        """Return unique providers referenced across all active tier slots."""
        return {provider for provider, _ in self.active_models()}


class ProviderEndpointConfig(BaseModel):
    """Per-provider secret credential, independent endpoint/proxy, and segmented timeouts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    api_key: SecretStr | None = None
    base_url: str | None = None
    proxy_url: str | None = None
    timeout_policy: TimeoutPolicy = Field(default_factory=TimeoutPolicy)

    @property
    def has_api_key(self) -> bool:
        return self.api_key is not None and bool(self.api_key.get_secret_value().strip())


class ModelGatewaySettings(BaseSettings):
    """12-Factor environment settings for ModelGateway (all keys wrapped in SecretStr)."""

    model_config = SettingsConfigDict(
        env_file=(str(DEFAULT_CONFIG_DIR.parent / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    config_dir: Path = DEFAULT_CONFIG_DIR

    # Active Phase 1 providers: Volcengine Ark (Doubao) & Google Gemini
    ark_api_key: SecretStr | None = None
    ark_base_url: str = DEFAULT_ARK_BASE_URL
    ark_proxy_url: str | None = None
    ark_model_override: str | None = None

    gemini_api_key: SecretStr | None = None
    gemini_base_url: str | None = None
    gemini_proxy_url: str | None = None

    # Reserved slots for future activation (ADR-0002)
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openai_proxy_url: str | None = None

    anthropic_api_key: SecretStr | None = None
    anthropic_base_url: str | None = None
    anthropic_proxy_url: str | None = None

    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str | None = None
    deepseek_proxy_url: str | None = None

    # Startup & test seam switches
    allow_single_provider_degraded: bool = False
    use_fake_provider: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "use_fake_provider",
            "USE_FAKE_PROVIDER",
            "WINGS_USE_FAKE_PROVIDER",
        ),
    )

    # 3-layer cost & budget circuit breaker limits (CNY)
    per_turn_budget_cny: Decimal = Field(default=Decimal("0.04"), gt=Decimal("0"))
    per_ticket_budget_cny: Decimal = Field(default=Decimal("0.08"), gt=Decimal("0"))
    daily_llm_budget_cny: Decimal = Field(default=Decimal("20.00"), gt=Decimal("0"))
    monthly_llm_budget_cny: Decimal = Field(default=Decimal("300.00"), gt=Decimal("0"))
    budget_warning_ratio: Decimal = Field(
        default=Decimal("0.80"),
        gt=Decimal("0"),
        le=Decimal("1.00"),
    )
    spend_cache_ttl_seconds: float = Field(default=5.0, ge=0.0)

    # Segmented hard timeouts (seconds)
    connect_timeout_seconds: float = Field(default=5.0, gt=0.0)
    first_token_timeout_seconds: float = Field(default=10.0, gt=0.0)
    total_timeout_seconds: float = Field(default=30.0, gt=0.0)

    @field_validator(
        "ark_api_key",
        "ark_proxy_url",
        "ark_model_override",
        "gemini_api_key",
        "gemini_base_url",
        "gemini_proxy_url",
        "openai_api_key",
        "openai_base_url",
        "openai_proxy_url",
        "anthropic_api_key",
        "anthropic_base_url",
        "anthropic_proxy_url",
        "deepseek_api_key",
        "deepseek_base_url",
        "deepseek_proxy_url",
        mode="before",
    )
    @classmethod
    def _normalize_empty(cls, value: Any) -> Any:
        return _empty_str_as_none(value)

    @property
    def timeout_policy(self) -> TimeoutPolicy:
        return TimeoutPolicy(
            connect_seconds=self.connect_timeout_seconds,
            first_token_seconds=self.first_token_timeout_seconds,
            total_seconds=self.total_timeout_seconds,
        )

    def endpoint_config(self, provider: ProviderName) -> ProviderEndpointConfig:
        """Return per-provider endpoint/proxy/secret config without exposing raw secrets."""
        timeout = self.timeout_policy
        if provider == ProviderName.DOUBAO_ARK:
            return ProviderEndpointConfig(
                provider=provider,
                api_key=self.ark_api_key,
                base_url=self.ark_base_url,
                proxy_url=self.ark_proxy_url,
                timeout_policy=timeout,
            )
        if provider == ProviderName.GOOGLE_GEMINI:
            return ProviderEndpointConfig(
                provider=provider,
                api_key=self.gemini_api_key,
                base_url=self.gemini_base_url,
                proxy_url=self.gemini_proxy_url,
                timeout_policy=timeout,
            )
        if provider == ProviderName.OPENAI:
            return ProviderEndpointConfig(
                provider=provider,
                api_key=self.openai_api_key,
                base_url=self.openai_base_url,
                proxy_url=self.openai_proxy_url,
                timeout_policy=timeout,
            )
        if provider == ProviderName.ANTHROPIC:
            return ProviderEndpointConfig(
                provider=provider,
                api_key=self.anthropic_api_key,
                base_url=self.anthropic_base_url,
                proxy_url=self.anthropic_proxy_url,
                timeout_policy=timeout,
            )
        if provider == ProviderName.DEEPSEEK:
            return ProviderEndpointConfig(
                provider=provider,
                api_key=self.deepseek_api_key,
                base_url=self.deepseek_base_url,
                proxy_url=self.deepseek_proxy_url,
                timeout_policy=timeout,
            )
        return ProviderEndpointConfig(provider=provider, timeout_policy=timeout)


@dataclass(frozen=True)
class GatewayValidationReport:
    """Result of Fail-Fast startup or /readyz gateway validation (zero live LLM calls)."""

    ok: bool
    degraded: bool
    routing_version: str
    pricing_version: str
    active_providers: tuple[ProviderName, ...]
    missing_providers: tuple[ProviderName, ...]
    warnings: tuple[str, ...]
    detail: str
    routing: RoutingConfig
    pricing: PricingCatalog


def load_routing_config(path: Path) -> RoutingConfig:
    """Load and strictly validate config/model_routing.yaml."""
    if not path.is_file():
        raise ConfigurationError(
            f"Model routing config file not found: {path}",
            details={"path": str(path)},
        )
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(
            f"Invalid YAML in model routing config {path.name}: {exc}",
            details={"path": str(path)},
        ) from exc

    if not isinstance(raw, dict):
        raise ConfigurationError(
            f"Model routing config root must be a YAML mapping: {path.name}",
            details={"path": str(path)},
        )

    try:
        return RoutingConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigurationError(
            f"Invalid model routing config schema in {path.name}: {exc}",
            details={"path": str(path)},
        ) from exc


def validate_gateway_configuration(settings: ModelGatewaySettings) -> GatewayValidationReport:
    """Validate routing YAML, pricing catalog coverage, and active provider API keys Fail-Fast.

    Never issues live LLM calls and never includes raw secret values in logs or errors.
    """
    routing = load_routing_config(settings.config_dir / "model_routing.yaml")
    if settings.ark_model_override:
        overridden_tiers: dict[ModelTier, TierRoute] = {}
        for tier, route in routing.tiers.items():
            primary = (
                RouteSlot(
                    provider=route.primary.provider,
                    model_id=settings.ark_model_override,
                    thinking_enabled=route.primary.thinking_enabled,
                )
                if route.primary.provider == ProviderName.DOUBAO_ARK
                else route.primary
            )
            fallback = (
                RouteSlot(
                    provider=route.fallback.provider,
                    model_id=settings.ark_model_override,
                    thinking_enabled=route.fallback.thinking_enabled,
                )
                if route.fallback is not None
                and route.fallback.provider == ProviderName.DOUBAO_ARK
                else route.fallback
            )
            overridden_tiers[tier] = TierRoute(primary=primary, fallback=fallback)
        routing = RoutingConfig(
            routing_version=f"{routing.routing_version}+ark-override",
            tiers=overridden_tiers,
            reserved_providers=routing.reserved_providers,
        )
    pricing = load_pricing_catalog(settings.config_dir / "pricing_catalog.yaml")
    pricing.validate_active_routes(routing)

    active_providers = tuple(sorted(routing.active_providers(), key=lambda p: p.value))

    if settings.use_fake_provider or active_providers == (ProviderName.FAKE,):
        return GatewayValidationReport(
            ok=True,
            degraded=False,
            routing_version=routing.routing_version,
            pricing_version=pricing.pricing_version,
            active_providers=active_providers,
            missing_providers=(),
            warnings=(),
            detail=(
                f"mode=fake routing_version={routing.routing_version} "
                f"pricing_version={pricing.pricing_version}"
            ),
            routing=routing,
            pricing=pricing,
        )

    missing_providers = tuple(
        provider
        for provider in active_providers
        if provider != ProviderName.FAKE and not settings.endpoint_config(provider).has_api_key
    )

    if not missing_providers:
        return GatewayValidationReport(
            ok=True,
            degraded=False,
            routing_version=routing.routing_version,
            pricing_version=pricing.pricing_version,
            active_providers=active_providers,
            missing_providers=(),
            warnings=(),
            detail=(
                f"providers={','.join(p.value for p in active_providers)} "
                f"routing_version={routing.routing_version} "
                f"pricing_version={pricing.pricing_version}"
            ),
            routing=routing,
            pricing=pricing,
        )

    missing_set = set(missing_providers)
    missing_csv = ", ".join(p.value for p in missing_providers)

    if not settings.allow_single_provider_degraded:
        raise ConfigurationError(
            f"Missing API keys for active routed providers: {missing_csv}. "
            "Configure all active provider keys or explicitly set "
            "ALLOW_SINGLE_PROVIDER_DEGRADED=true for local single-provider debugging.",
            details={
                "missing_providers": [p.value for p in missing_providers],
                "routing_version": routing.routing_version,
            },
        )

    # Even with ALLOW_SINGLE_PROVIDER_DEGRADED=true, every tier MUST have at least one usable slot.
    uncovered_tiers: list[str] = []
    for tier in (ModelTier.FAST, ModelTier.STANDARD, ModelTier.REASONING):
        route = routing.tiers[tier]
        candidates = [route.primary]
        if route.fallback is not None:
            candidates.append(route.fallback)
        if not any(
            slot.provider == ProviderName.FAKE or slot.provider not in missing_set
            for slot in candidates
        ):
            uncovered_tiers.append(tier.value)

    if uncovered_tiers:
        raise ConfigurationError(
            "ALLOW_SINGLE_PROVIDER_DEGRADED=true enabled, but tiers "
            f"[{', '.join(uncovered_tiers)}] have no configured provider API key "
            f"(missing: {missing_csv}).",
            details={
                "uncovered_tiers": uncovered_tiers,
                "missing_providers": [p.value for p in missing_providers],
            },
        )

    warning_msg = (
        "ALLOW_SINGLE_PROVIDER_DEGRADED=true active: starting in degraded single-provider mode "
        f"with missing provider keys [{missing_csv}]; cross-provider fallback disabled."
    )
    logger.warning(warning_msg)

    return GatewayValidationReport(
        ok=True,
        degraded=True,
        routing_version=routing.routing_version,
        pricing_version=pricing.pricing_version,
        active_providers=active_providers,
        missing_providers=missing_providers,
        warnings=(warning_msg,),
        detail=(
            f"degraded=true missing={','.join(p.value for p in missing_providers)} "
            f"pricing_version={pricing.pricing_version}"
        ),
        routing=routing,
        pricing=pricing,
    )
