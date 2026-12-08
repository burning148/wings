"""Behavior tests for DoubaoArkAdapter, GeminiNativeAdapter, timeouts, and from_settings."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessageChunk, BaseMessage
from pydantic import SecretStr

from wings.model_gateway import (
    DoubaoArkAdapter,
    GatewayMessage,
    GatewayRequest,
    GeminiNativeAdapter,
    InMemorySpendReader,
    ModelGateway,
    ModelGatewaySettings,
    ModelTier,
    ProviderCallError,
    ProviderEndpointConfig,
    ProviderInvocation,
    ProviderName,
    ProviderTimeoutError,
    TimeoutPolicy,
    load_routing_config,
)
from wings.shared import ConfigurationError

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


class _StubStreamingChatModel:
    """In-memory stand-in for a LangChain chat model's astream() interface (no live network)."""

    def __init__(
        self,
        *,
        chunks: list[AIMessageChunk] | None = None,
        first_chunk_delay_s: float = 0.0,
        subsequent_delay_s: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self._chunks = chunks or []
        self._first_chunk_delay_s = first_chunk_delay_s
        self._subsequent_delay_s = subsequent_delay_s
        self._error = error
        self.received_messages: list[BaseMessage] = []
        self.bound_tools: list[Any] = []

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> _StubStreamingChatModel:
        del kwargs
        self.bound_tools = list(tools)
        return self

    async def astream(self, messages: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
        self.received_messages = list(messages)
        if self._error is not None:
            raise self._error
        for idx, chunk in enumerate(self._chunks):
            delay = self._first_chunk_delay_s if idx == 0 else self._subsequent_delay_s
            if delay > 0:
                await asyncio.sleep(delay)
            yield chunk


async def test_doubao_ark_adapter_preserves_reasoning_usage_and_network() -> None:
    secret = "ark-live-secret-token-777"
    endpoint = ProviderEndpointConfig(
        provider=ProviderName.DOUBAO_ARK,
        api_key=SecretStr(secret),
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        proxy_url=None,
        timeout_policy=TimeoutPolicy(
            connect_seconds=5.0, first_token_seconds=10.0, total_seconds=30.0
        ),
    )
    stub_model = _StubStreamingChatModel(
        chunks=[
            AIMessageChunk(
                content="",
                additional_kwargs={"reasoning_content": "先核对打卡工时，"},
            ),
            AIMessageChunk(
                content="已核实您当天工时为 8 小时。",
                additional_kwargs={"reasoning_content": "再核对补贴规则。"},
                usage_metadata={
                    "input_tokens": 1200,
                    "output_tokens": 350,
                    "total_tokens": 1550,
                    "input_token_details": {"cache_read": 200},
                    "output_token_details": {"reasoning": 180},
                },
            ),
        ]
    )

    captured_kwargs: dict[str, Any] = {}

    def _factory(inv: ProviderInvocation, cfg: ProviderEndpointConfig) -> Any:
        captured_kwargs.update(DoubaoArkAdapter.build_client_kwargs(inv, cfg))
        return stub_model

    adapter = DoubaoArkAdapter(endpoint_config=endpoint, client_factory=_factory)
    assert secret not in repr(adapter)

    invocation = ProviderInvocation(
        provider=ProviderName.DOUBAO_ARK,
        model_id="doubao-1-5-thinking-pro-250415",
        tier=ModelTier.REASONING,
        thinking_enabled=True,
        messages=[GatewayMessage(role="user", content="核对昨天考勤")],
    )
    resp = await adapter.invoke(invocation)

    assert resp.provider == ProviderName.DOUBAO_ARK
    assert resp.content == "已核实您当天工时为 8 小时。"
    assert resp.reasoning_content == "先核对打卡工时，再核对补贴规则。"
    assert resp.usage.input_tokens == 1200
    assert resp.usage.cached_input_tokens == 200
    assert resp.usage.output_tokens == 350
    assert resp.usage.reasoning_tokens == 180
    assert captured_kwargs["stream_usage"] is True
    assert captured_kwargs["openai_api_base"] == "https://ark.cn-beijing.volces.com/api/v3"
    assert captured_kwargs["extra_body"]["thinking"] == {"type": "enabled"}
    assert captured_kwargs["max_retries"] == 0


async def test_gemini_native_adapter_preserves_thought_signature_and_independent_proxy() -> None:
    secret = "AIzaSy-live-secret-gemini-888"
    endpoint = ProviderEndpointConfig(
        provider=ProviderName.GOOGLE_GEMINI,
        api_key=SecretStr(secret),
        base_url="https://generativelanguage.googleapis.com",
        proxy_url="http://127.0.0.1:7890",
        timeout_policy=TimeoutPolicy(
            connect_seconds=5.0, first_token_seconds=10.0, total_seconds=30.0
        ),
    )
    stub_model = _StubStreamingChatModel(
        chunks=[
            AIMessageChunk(
                content=[
                    {
                        "type": "thinking",
                        "thinking": "checking policy",
                        "signature": "enc_sig_out_42",
                    },
                    {"type": "text", "text": "符合上海地方用工规则。"},
                ],
                usage_metadata={
                    "input_tokens": 900,
                    "output_tokens": 120,
                    "total_tokens": 1020,
                    "input_token_details": {"cache_read": 100},
                },
            )
        ]
    )

    captured_kwargs: dict[str, Any] = {}

    def _factory(inv: ProviderInvocation, cfg: ProviderEndpointConfig) -> Any:
        captured_kwargs.update(GeminiNativeAdapter.build_client_kwargs(inv, cfg))
        return stub_model

    adapter = GeminiNativeAdapter(endpoint_config=endpoint, client_factory=_factory)
    assert secret not in repr(adapter)

    invocation = ProviderInvocation(
        provider=ProviderName.GOOGLE_GEMINI,
        model_id="gemini-2.5-pro",
        tier=ModelTier.REASONING,
        thinking_enabled=True,
        messages=[
            GatewayMessage(role="user", content="第一轮提问"),
            GatewayMessage(
                role="assistant",
                content="第一轮回答",
                provider_metadata={"thought_signature": "enc_sig_prev_11"},
            ),
            GatewayMessage(role="user", content="继续核对"),
        ],
    )
    resp = await adapter.invoke(invocation)

    assert resp.provider == ProviderName.GOOGLE_GEMINI
    assert resp.content == "符合上海地方用工规则。"
    assert resp.thought_signature == "enc_sig_out_42"
    assert resp.provider_metadata["thought_signature"] == "enc_sig_out_42"
    assert resp.usage.input_tokens == 900
    assert resp.usage.cached_input_tokens == 100
    assert captured_kwargs["base_url"] == "https://generativelanguage.googleapis.com"
    assert captured_kwargs["client_args"]["proxy"] == "http://127.0.0.1:7890"
    assert isinstance(captured_kwargs["client_args"]["timeout"], httpx.Timeout)
    # Outbound Gemini message retained the previous encrypted thought_signature
    assert stub_model.received_messages[1].additional_kwargs.get("thought_signature") == (
        "enc_sig_prev_11"
    )


async def test_adapters_enforce_segmented_timeouts_and_scrub_secrets() -> None:
    secret = "ark-secret-never-leak-999"
    endpoint = ProviderEndpointConfig(
        provider=ProviderName.DOUBAO_ARK,
        api_key=SecretStr(secret),
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        timeout_policy=TimeoutPolicy(
            connect_seconds=0.05,
            first_token_seconds=0.05,
            total_seconds=0.12,
        ),
    )

    # 1. Connect timeout
    connect_adapter = DoubaoArkAdapter(
        endpoint_config=endpoint,
        client_factory=lambda _i, _c: _StubStreamingChatModel(
            error=httpx.ConnectTimeout(f"connect failed with key {secret}")
        ),
    )
    with pytest.raises(ProviderTimeoutError) as conn_exc:
        await connect_adapter.invoke(
            ProviderInvocation(
                provider=ProviderName.DOUBAO_ARK,
                model_id="doubao-1-5-lite-32k-250115",
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="hi")],
                timeout_policy=endpoint.timeout_policy,
            )
        )
    assert conn_exc.value.timeout_stage == "connect"
    assert secret not in conn_exc.value.message

    # 2. First-token timeout
    ttft_adapter = DoubaoArkAdapter(
        endpoint_config=endpoint,
        client_factory=lambda _i, _c: _StubStreamingChatModel(
            chunks=[AIMessageChunk(content="late")],
            first_chunk_delay_s=0.2,
        ),
    )
    with pytest.raises(ProviderTimeoutError) as ttft_exc:
        await ttft_adapter.invoke(
            ProviderInvocation(
                provider=ProviderName.DOUBAO_ARK,
                model_id="doubao-1-5-lite-32k-250115",
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="hi")],
                timeout_policy=endpoint.timeout_policy,
            )
        )
    assert ttft_exc.value.timeout_stage == "first_token"

    # 3. Total timeout (first chunk fast, subsequent stream exceeds total)
    total_adapter = DoubaoArkAdapter(
        endpoint_config=endpoint,
        client_factory=lambda _i, _c: _StubStreamingChatModel(
            chunks=[
                AIMessageChunk(content="part1"),
                AIMessageChunk(content="part2"),
            ],
            first_chunk_delay_s=0.01,
            subsequent_delay_s=0.25,
        ),
    )
    with pytest.raises(ProviderTimeoutError) as total_exc:
        await total_adapter.invoke(
            ProviderInvocation(
                provider=ProviderName.DOUBAO_ARK,
                model_id="doubao-1-5-lite-32k-250115",
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="hi")],
                timeout_policy=endpoint.timeout_policy,
            )
        )
    assert total_exc.value.timeout_stage == "total"

    # 4. Generic upstream error scrubs raw API key before surfacing ProviderCallError
    err_adapter = DoubaoArkAdapter(
        endpoint_config=endpoint,
        client_factory=lambda _i, _c: _StubStreamingChatModel(
            error=RuntimeError(f"upstream rejected bearer {secret}")
        ),
    )
    with pytest.raises(ProviderCallError) as generic_exc:
        await err_adapter.invoke(
            ProviderInvocation(
                provider=ProviderName.DOUBAO_ARK,
                model_id="doubao-1-5-lite-32k-250115",
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="hi")],
                timeout_policy=endpoint.timeout_policy,
            )
        )
    assert secret not in generic_exc.value.message


async def test_from_settings_wires_live_adapters_degraded_mode_and_reserved_provider_error(
    tmp_path: Path,
) -> None:
    # Full dual-provider construction from settings
    settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        ark_api_key=SecretStr("ark-key-1"),
        gemini_api_key=SecretStr("gemini-key-1"),
    )
    gateway = ModelGateway.from_settings(settings, spend_reader=InMemorySpendReader())
    assert gateway.degraded_mode is False
    assert set(gateway.registered_providers) == {
        ProviderName.DOUBAO_ARK,
        ProviderName.GOOGLE_GEMINI,
    }

    # Reserved provider slot (e.g. openai) fails clearly if no custom adapter is provided
    routing_yaml = tmp_path / "model_routing.yaml"
    routing_yaml.write_text(
        """
routing_version: "2026-04-openai-test"
tiers:
  fast:
    primary:
      provider: "openai"
      model_id: "gpt-4.1-mini"
  standard:
    primary:
      provider: "openai"
      model_id: "gpt-4.1-mini"
  reasoning:
    primary:
      provider: "openai"
      model_id: "gpt-4.1-mini"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    pricing_yaml = tmp_path / "pricing_catalog.yaml"
    pricing_yaml.write_text(
        """
pricing_version: "2026-04-openai-test"
usd_to_cny_rate: 7.25
models:
  openai:
    gpt-4.1-mini:
      currency: "USD"
      input_per_1m_tokens: 0.40
      cached_input_per_1m_tokens: 0.10
      output_per_1m_tokens: 1.60
""".strip()
        + "\n",
        encoding="utf-8",
    )
    assert load_routing_config(routing_yaml).active_providers() == {ProviderName.OPENAI}
    reserved_settings = ModelGatewaySettings(
        config_dir=tmp_path,
        openai_api_key=SecretStr("sk-reserved-test"),
    )
    with pytest.raises(ConfigurationError) as exc_info:
        ModelGateway.from_settings(reserved_settings, spend_reader=InMemorySpendReader())
    assert "openai" in exc_info.value.message

    # Fake mode works zero-cost end-to-end
    fake_settings = ModelGatewaySettings(config_dir=REPO_CONFIG_DIR, use_fake_provider=True)
    fake_gw = ModelGateway.from_settings(fake_settings, spend_reader=InMemorySpendReader())
    resp = await fake_gw.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="ping")])
    )
    assert resp.content
