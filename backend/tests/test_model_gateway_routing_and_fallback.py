"""Behavior tests for ModelGateway 3-tier routing, fallback, and thought-signature stripping."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from wings.model_gateway import (
    BudgetPolicy,
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    InMemorySpendReader,
    ModelGateway,
    ModelTier,
    ProviderCallError,
    ProviderName,
    ProviderTimeoutError,
    ScriptedError,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
    load_pricing_catalog,
    load_routing_config,
)

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _build_gateway(
    *,
    doubao_adapter: FakeLLMProviderAdapter,
    gemini_adapter: FakeLLMProviderAdapter,
    spend_reader: InMemorySpendReader | None = None,
    budget_policy: BudgetPolicy | None = None,
) -> ModelGateway:
    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")
    return ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: doubao_adapter,
            ProviderName.GOOGLE_GEMINI: gemini_adapter,
        },
        spend_reader=spend_reader or InMemorySpendReader(),
        budget_policy=budget_policy or BudgetPolicy(),
    )


async def test_routes_by_capability_tier_without_exposing_raw_model_ids_to_callers() -> None:
    doubao = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content="fast-reply",
                usage=TokenUsage(input_tokens=1_000, output_tokens=500),
                ttft_ms=120,
                latency_ms=260,
            ),
            ScriptedResponse(
                content="standard-reply",
                tool_calls=[ToolCall(id="call_1", name="get_worker_payout", arguments={"days": 7})],
                usage=TokenUsage(input_tokens=2_000, output_tokens=400),
                ttft_ms=180,
                latency_ms=420,
            ),
            ScriptedResponse(
                content="reasoning-reply",
                reasoning_content="step-1: verify statutory overtime multiplier",
                usage=TokenUsage(input_tokens=3_000, output_tokens=1_000, reasoning_tokens=600),
                ttft_ms=350,
                latency_ms=900,
            ),
        ],
    )
    gemini = FakeLLMProviderAdapter(provider_name=ProviderName.GOOGLE_GEMINI)
    gateway = _build_gateway(doubao_adapter=doubao, gemini_adapter=gemini)

    fast_resp = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="hi")])
    )
    standard_resp = await gateway.invoke(
        GatewayRequest(
            tier=ModelTier.STANDARD,
            messages=[GatewayMessage(role="user", content="check payout")],
        )
    )
    reasoning_resp = await gateway.invoke(
        GatewayRequest(
            tier=ModelTier.REASONING,
            messages=[GatewayMessage(role="user", content="audit labor dispute")],
        )
    )

    assert fast_resp.provider == ProviderName.DOUBAO_ARK
    assert fast_resp.model_id == "doubao-1-5-lite-32k-250115"
    assert fast_resp.content == "fast-reply"
    assert fast_resp.fallback_used is False
    # 1000*0.30 + 500*0.60 = 600 / 1e6 = 0.000600 CNY
    assert fast_resp.estimated_cost_cny == Decimal("0.000600")

    assert standard_resp.model_id == "doubao-1-5-pro-32k-250115"
    assert len(standard_resp.tool_calls) == 1
    assert standard_resp.tool_calls[0].name == "get_worker_payout"

    assert reasoning_resp.model_id == "doubao-1-5-thinking-pro-250415"
    assert reasoning_resp.reasoning_content == "step-1: verify statutory overtime multiplier"
    assert reasoning_resp.usage.reasoning_tokens == 600
    assert len(gemini.recorded_invocations) == 0


async def test_cross_provider_fallback_strips_encrypted_thought_signatures_before_retry() -> None:
    doubao = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedError(
                ProviderTimeoutError(
                    "First token timeout on Ark",
                    provider=ProviderName.DOUBAO_ARK.value,
                    model_id="doubao-1-5-thinking-pro-250415",
                    timeout_stage="first_token",
                )
            )
        ],
    )
    gemini = FakeLLMProviderAdapter(
        provider_name=ProviderName.GOOGLE_GEMINI,
        script=[
            ScriptedResponse(
                content="fallback-gemini-answer",
                thought_signature="enc_gem_sig_new_999",
                provider_metadata={"thought_signature": "enc_gem_sig_new_999"},
                usage=TokenUsage(input_tokens=2_000, output_tokens=500),
                ttft_ms=210,
                latency_ms=520,
            )
        ],
    )
    gateway = _build_gateway(doubao_adapter=doubao, gemini_adapter=gemini)

    history = [
        GatewayMessage(role="user", content="检查这份岗位文本是否合规"),
        GatewayMessage(
            role="assistant",
            content="正在核查规则",
            reasoning_content="source-provider-internal-thought",
            provider_metadata={
                "thought_signature": "enc_source_sig_abc123",
                "thinking_signature": "enc_thinking_xyz",
                "safe_trace_tag": "turn-1",
            },
        ),
        GatewayMessage(role="user", content="请给出最终结论"),
    ]

    resp = await gateway.invoke(GatewayRequest(tier=ModelTier.REASONING, messages=history))

    assert resp.fallback_used is True
    assert resp.provider == ProviderName.GOOGLE_GEMINI
    assert resp.model_id == "gemini-2.5-pro"
    assert resp.content == "fallback-gemini-answer"
    assert resp.thought_signature == "enc_gem_sig_new_999"
    assert len(resp.attempts) == 2
    assert resp.attempts[0].role == "primary"
    assert resp.attempts[0].succeeded is False
    assert resp.attempts[0].error_code == "provider_timeout"
    assert resp.attempts[1].role == "fallback"
    assert resp.attempts[1].succeeded is True
    assert resp.attempts[1].stripped_thought_signatures is True

    # Primary saw original messages; fallback received stripped messages (no encrypted signatures!)
    assert len(doubao.recorded_invocations) == 1
    assert (
        doubao.recorded_invocations[0].messages[1].provider_metadata["thought_signature"]
        == "enc_source_sig_abc123"
    )
    assert len(gemini.recorded_invocations) == 1
    fallback_assistant_msg = gemini.recorded_invocations[0].messages[1]
    assert "thought_signature" not in fallback_assistant_msg.provider_metadata
    assert "thinking_signature" not in fallback_assistant_msg.provider_metadata
    assert fallback_assistant_msg.reasoning_content is None
    assert fallback_assistant_msg.content == "正在核查规则"
    assert fallback_assistant_msg.provider_metadata.get("safe_trace_tag") == "turn-1"


async def test_raises_provider_call_error_when_both_primary_and_fallback_fail() -> None:
    doubao = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedError(
                ProviderCallError(
                    "Rate limited",
                    provider=ProviderName.DOUBAO_ARK.value,
                    model_id="doubao-1-5-lite-32k-250115",
                    status_code=429,
                )
            )
        ],
    )
    gemini = FakeLLMProviderAdapter(
        provider_name=ProviderName.GOOGLE_GEMINI,
        script=[
            ScriptedError(
                ProviderCallError(
                    "Upstream 503",
                    provider=ProviderName.GOOGLE_GEMINI.value,
                    model_id="gemini-2.5-flash-lite",
                    status_code=503,
                )
            )
        ],
    )
    gateway = _build_gateway(doubao_adapter=doubao, gemini_adapter=gemini)

    with pytest.raises(ProviderCallError) as exc_info:
        await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="hi")],
            )
        )

    assert len(exc_info.value.details["attempts"]) == 2
