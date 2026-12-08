"""Behavior tests for model_gateway pricing catalog, routing config, and Fail-Fast checks."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from wings.model_gateway import (
    RESERVED_PROVIDERS,
    ModelGatewaySettings,
    ModelTier,
    ProviderName,
    TokenUsage,
    load_pricing_catalog,
    load_routing_config,
    validate_gateway_configuration,
)
from wings.shared import ConfigurationError

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def test_loads_repo_routing_and_pricing_catalog_and_calculates_exact_cny_and_usd_costs() -> None:
    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")

    pricing.validate_active_routes(routing)

    assert routing.routing_version == "2026-04-v1"
    assert set(routing.tiers.keys()) == {ModelTier.FAST, ModelTier.STANDARD, ModelTier.REASONING}
    assert pricing.pricing_version == "2026-04-v1"
    assert pricing.usd_to_cny_rate == Decimal("7.25")

    # Worked example 1 (CNY): doubao-1-5-pro-32k-250115
    # input=0.80/1M, cached=0.16/1M, output=2.00/1M
    # 10,000 total input tokens of which 4,000 are cached => 6,000 uncached + 4,000 cached
    # output = 2,000 tokens
    # cost = (6000*0.80 + 4000*0.16 + 2000*2.00) / 1_000_000
    #      = (4800 + 640 + 4000) / 1_000_000 = 0.009440 CNY
    doubao_cost = pricing.estimate_cost_cny(
        provider=ProviderName.DOUBAO_ARK,
        model_id="doubao-1-5-pro-32k-250115",
        usage=TokenUsage(input_tokens=10_000, cached_input_tokens=4_000, output_tokens=2_000),
    )
    assert doubao_cost == Decimal("0.009440")

    # Worked example 2 (USD -> CNY at 7.25): gemini-2.5-flash
    # input=0.30/1M, cached=0.075/1M, output=2.50/1M
    # 10,000 uncached input, 0 cached, 1,000 output
    # usd = (10000*0.30 + 1000*2.50) / 1_000_000 = 0.0055 USD
    # cny = 0.0055 * 7.25 = 0.039875 CNY
    gemini_cost = pricing.estimate_cost_cny(
        provider=ProviderName.GOOGLE_GEMINI,
        model_id="gemini-2.5-flash",
        usage=TokenUsage(input_tokens=10_000, cached_input_tokens=0, output_tokens=1_000),
    )
    assert gemini_cost == Decimal("0.039875")


def test_pricing_fail_fast_raises_configuration_error_when_active_route_model_missing(
    tmp_path: Path,
) -> None:
    routing_file = tmp_path / "model_routing.yaml"
    routing_file.write_text(
        """
routing_version: "2026-04-test"
tiers:
  fast:
    primary:
      provider: "doubao_ark"
      model_id: "doubao-unpriced-model"
    fallback:
      provider: "google_gemini"
      model_id: "gemini-2.5-flash-lite"
  standard:
    primary:
      provider: "doubao_ark"
      model_id: "doubao-1-5-pro-32k-250115"
    fallback:
      provider: "google_gemini"
      model_id: "gemini-2.5-flash"
  reasoning:
    primary:
      provider: "doubao_ark"
      model_id: "doubao-1-5-thinking-pro-250415"
    fallback:
      provider: "google_gemini"
      model_id: "gemini-2.5-pro"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    routing = load_routing_config(routing_file)
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")

    with pytest.raises(ConfigurationError) as exc_info:
        pricing.validate_active_routes(routing)

    assert "doubao-unpriced-model" in exc_info.value.message

    # Runtime estimation for an unpriced model also fails explicitly (never silent ¥0)
    with pytest.raises(ConfigurationError):
        pricing.estimate_cost_cny(
            provider=ProviderName.DOUBAO_ARK,
            model_id="doubao-unpriced-model",
            usage=TokenUsage(input_tokens=100, output_tokens=50),
        )


def test_active_route_key_validation_requires_all_active_providers_and_masks_secrets() -> None:
    # Missing both keys -> Fail-Fast
    settings_missing_both = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        ark_api_key=None,
        gemini_api_key=None,
        allow_single_provider_degraded=False,
    )
    with pytest.raises(ConfigurationError) as exc_info:
        validate_gateway_configuration(settings_missing_both)
    assert "doubao_ark" in exc_info.value.message
    assert "google_gemini" in exc_info.value.message

    # Only Ark key present without degraded flag -> Fail-Fast, and secret NEVER leaks in repr/error
    secret_ark = "ark-super-secret-value-998877"
    settings_missing_gemini = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        ark_api_key=SecretStr(secret_ark),
        gemini_api_key=None,
        allow_single_provider_degraded=False,
    )
    assert secret_ark not in repr(settings_missing_gemini)
    assert secret_ark not in str(settings_missing_gemini)

    with pytest.raises(ConfigurationError) as exc_info2:
        validate_gateway_configuration(settings_missing_gemini)
    assert "google_gemini" in exc_info2.value.message
    assert secret_ark not in exc_info2.value.message
    assert secret_ark not in repr(exc_info2.value.details)

    # Both active keys present -> Ready (reserved openai/anthropic/deepseek remain empty cleanly)
    secret_gemini = "AIzaSy-secret-gemini-value-5566"
    settings_ok = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        ark_api_key=SecretStr(secret_ark),
        gemini_api_key=SecretStr(secret_gemini),
    )
    assert secret_gemini not in repr(settings_ok)
    report = validate_gateway_configuration(settings_ok)
    assert report.ok is True
    assert report.degraded is False
    assert report.missing_providers == ()
    assert set(RESERVED_PROVIDERS) == {
        ProviderName.OPENAI,
        ProviderName.ANTHROPIC,
        ProviderName.DEEPSEEK,
    }


def test_single_provider_degraded_mode_warns_and_allows_startup(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        ark_api_key=SecretStr("ark-only-key-123"),
        gemini_api_key=None,
        allow_single_provider_degraded=True,
    )
    with caplog.at_level("WARNING"):
        report = validate_gateway_configuration(settings)

    assert report.ok is True
    assert report.degraded is True
    assert report.missing_providers == (ProviderName.GOOGLE_GEMINI,)
    assert any("ALLOW_SINGLE_PROVIDER_DEGRADED" in rec.message for rec in caplog.records)
    assert all("ark-only-key-123" not in rec.message for rec in caplog.records)


def test_single_provider_degraded_mode_still_fails_if_no_provider_available_for_a_tier() -> None:
    settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        ark_api_key=None,
        gemini_api_key=None,
        allow_single_provider_degraded=True,
    )
    with pytest.raises(ConfigurationError):
        validate_gateway_configuration(settings)


def test_fake_provider_mode_bypasses_live_api_key_requirement_but_still_validates_pricing(
    tmp_path: Path,
) -> None:
    # Valid config + fake mode -> passes without live API keys
    fake_settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        use_fake_provider=True,
        ark_api_key=None,
        gemini_api_key=None,
    )
    report = validate_gateway_configuration(fake_settings)
    assert report.ok is True
    assert report.degraded is False

    # Broken pricing catalog still fails even in fake mode
    (tmp_path / "model_routing.yaml").write_text(
        (REPO_CONFIG_DIR / "model_routing.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (tmp_path / "pricing_catalog.yaml").write_text(
        """
pricing_version: "broken"
usd_to_cny_rate: 7.25
models: {}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    broken_fake = ModelGatewaySettings(
        config_dir=tmp_path,
        use_fake_provider=True,
    )
    with pytest.raises(ConfigurationError):
        validate_gateway_configuration(broken_fake)
