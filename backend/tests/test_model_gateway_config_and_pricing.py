"""model_gateway 计费目录、路由配置与 Fail-Fast 校验的行为测试。"""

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

    # 示例 1（CNY）：doubao-1-5-pro-32k-250115
    # 输入=0.80/1M，缓存命中=0.16/1M，输出=2.00/1M
    # 总输入 10,000 tokens 中含 4,000 缓存命中 => 6,000 未命中 + 4,000 缓存命中
    # 输出 = 2,000 tokens
    # 费用 = (6000*0.80 + 4000*0.16 + 2000*2.00) / 1_000_000
    #      = (4800 + 640 + 4000) / 1_000_000 = 0.009440 CNY
    doubao_cost = pricing.estimate_cost_cny(
        provider=ProviderName.DOUBAO_ARK,
        model_id="doubao-1-5-pro-32k-250115",
        usage=TokenUsage(input_tokens=10_000, cached_input_tokens=4_000, output_tokens=2_000),
    )
    assert doubao_cost == Decimal("0.009440")

    # 示例 2（USD 按 7.25 折算 CNY）：gemini-2.5-flash
    # 输入=0.30/1M，缓存命中=0.075/1M，输出=2.50/1M
    # 10,000 未命中输入，0 缓存命中，1,000 输出
    # 美元 = (10000*0.30 + 1000*2.50) / 1_000_000 = 0.0055 USD
    # 人民币 = 0.0055 * 7.25 = 0.039875 CNY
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

    # 未定价模型在运行时估算成本也必须显式失败（绝不静默返回 ¥0）
    with pytest.raises(ConfigurationError):
        pricing.estimate_cost_cny(
            provider=ProviderName.DOUBAO_ARK,
            model_id="doubao-unpriced-model",
            usage=TokenUsage(input_tokens=100, output_tokens=50),
        )


def test_active_route_key_validation_requires_all_active_providers_and_masks_secrets() -> None:
    # 缺少两个密钥 -> Fail-Fast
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

    # 未开启降级开关且仅提供 Ark 密钥 -> Fail-Fast，且密钥绝不泄露到 repr/异常信息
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

    # 两个活跃密钥均存在 -> 就绪（预留的 openai/anthropic/deepseek 可保持为空）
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
    # 有效配置 + fake 模式 -> 无需真实 API 密钥即可通过校验
    fake_settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        use_fake_provider=True,
        ark_api_key=None,
        gemini_api_key=None,
    )
    report = validate_gateway_configuration(fake_settings)
    assert report.ok is True
    assert report.degraded is False

    # 即使在 fake 模式下，损坏的计费目录仍会校验失败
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


async def test_pricing_catalog_supports_embedding_and_reserves_vision_slots() -> None:
    from wings.model_gateway import (
        FakeLLMProviderAdapter,
        InMemoryEmbeddingSpendRecorder,
        InMemorySpendReader,
        ModelGateway,
        load_pricing_catalog,
        load_routing_config,
    )

    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")

    assert ProviderName.DOUBAO_ARK in pricing.embedding_models
    assert "doubao-embedding-text-240715" in pricing.embedding_models[ProviderName.DOUBAO_ARK]
    assert ProviderName.GOOGLE_GEMINI in pricing.embedding_models
    assert "text-embedding-004" in pricing.embedding_models[ProviderName.GOOGLE_GEMINI]
    # 视觉模型槽位已预留（字典类型，当前 Phase 1 可为空）
    assert isinstance(pricing.vision_models, dict)

    # CNY Embedding 精确估算：doubao-embedding-text-240715 (0.50 CNY / 1M tokens)
    # 10,000 tokens -> 0.005000 CNY
    emb_cny = pricing.estimate_embedding_cost_cny(
        provider=ProviderName.DOUBAO_ARK,
        model_id="doubao-embedding-text-240715",
        input_tokens=10_000,
    )
    assert emb_cny == Decimal("0.005000")

    # USD Embedding 按 7.25 折算：text-embedding-004 (0.025 USD / 1M tokens)
    # 40,000 tokens -> 0.001 USD -> 0.007250 CNY
    emb_usd_cny = pricing.estimate_embedding_cost_cny(
        provider=ProviderName.GOOGLE_GEMINI,
        model_id="text-embedding-004",
        input_tokens=40_000,
    )
    assert emb_usd_cny == Decimal("0.007250")

    # 即使全局日预算已超限熔断，Embedding 用量后台记账仍正常执行、绝不拦截
    spend_reader = InMemorySpendReader(
        daily_spend_cny=Decimal("500.00"),
        monthly_spend_cny=Decimal("5000.00"),
    )
    emb_recorder = InMemoryEmbeddingSpendRecorder()
    gw = ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: FakeLLMProviderAdapter(
                provider_name=ProviderName.DOUBAO_ARK
            ),
            ProviderName.GOOGLE_GEMINI: FakeLLMProviderAdapter(
                provider_name=ProviderName.GOOGLE_GEMINI
            ),
        },
        spend_reader=spend_reader,
        embedding_spend_recorder=emb_recorder,
    )

    rec1 = gw.record_embedding_usage(
        provider=ProviderName.DOUBAO_ARK,
        model_id="doubao-embedding-text-240715",
        input_tokens=10_000,
    )
    rec2 = gw.record_embedding_usage(
        provider=ProviderName.GOOGLE_GEMINI,
        model_id="text-embedding-004",
        input_tokens=40_000,
    )
    assert rec1.estimated_cost_cny == Decimal("0.005000")
    assert rec2.estimated_cost_cny == Decimal("0.007250")
    assert emb_recorder.total_input_tokens == 50_000
    assert emb_recorder.total_estimated_cost_cny == Decimal("0.012250")
    assert len(emb_recorder.records) == 2

    # 视觉与 Embedding 槽位配置可在 ModelGatewaySettings 中预留
    settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        vision_model_provider=ProviderName.DOUBAO_ARK,
        vision_model_id="doubao-vision-reserved",
        embedding_model_provider=ProviderName.DOUBAO_ARK,
        embedding_model_id="doubao-embedding-text-240715",
    )
    assert settings.vision_model_provider == ProviderName.DOUBAO_ARK
    assert settings.vision_model_id == "doubao-vision-reserved"
    assert settings.embedding_model_provider == ProviderName.DOUBAO_ARK
    assert settings.embedding_model_id == "doubao-embedding-text-240715"

