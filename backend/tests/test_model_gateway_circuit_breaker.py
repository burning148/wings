"""ModelGateway 供应商健康熔断器（Closed → Open → Half-Open）行为测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from wings.api.config import AppSettings
from wings.model_gateway import (
    CircuitState,
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    InMemorySpendReader,
    ModelGateway,
    ModelGatewaySettings,
    ModelTier,
    ProviderCallError,
    ProviderCircuitBreakerConfig,
    ProviderHealthCircuitBreaker,
    ProviderName,
    ProviderTimeoutError,
    ScriptedError,
    ScriptedOutcome,
    ScriptedResponse,
    TokenUsage,
    load_pricing_catalog,
    load_routing_config,
)

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


class _ManualClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _build_cb_gateway(
    *,
    doubao_script: list[ScriptedOutcome],
    gemini_script: list[ScriptedOutcome],
    clock: _ManualClock,
    cb_config: ProviderCircuitBreakerConfig | None = None,
) -> tuple[
    ModelGateway,
    FakeLLMProviderAdapter,
    FakeLLMProviderAdapter,
    ProviderHealthCircuitBreaker,
]:
    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")
    doubao = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=doubao_script,
    )
    gemini = FakeLLMProviderAdapter(
        provider_name=ProviderName.GOOGLE_GEMINI,
        script=gemini_script,
    )
    cb = ProviderHealthCircuitBreaker(
        config=cb_config or ProviderCircuitBreakerConfig(),
        clock=clock,
    )
    gateway = ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: doubao,
            ProviderName.GOOGLE_GEMINI: gemini,
        },
        spend_reader=InMemorySpendReader(),
        circuit_breaker=cb,
    )
    return gateway, doubao, gemini, cb


def test_circuit_breaker_default_settings_wired_from_app_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROVIDER_CIRCUIT_FAILURE_THRESHOLD", raising=False)
    monkeypatch.delenv("PROVIDER_CIRCUIT_COOLDOWN_SECONDS", raising=False)
    monkeypatch.delenv("PROVIDER_CIRCUIT_HALF_OPEN_MAX_PROBES", raising=False)

    # pydantic-settings 运行时支持 `_env_file`，隔离开发者本地 .env 对默认值的覆盖
    gw_settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        _env_file=None,  # pyright: ignore[reportCallIssue]
    )
    assert gw_settings.provider_circuit_failure_threshold == 3
    assert gw_settings.provider_circuit_cooldown_seconds == 60.0
    assert gw_settings.provider_circuit_half_open_max_probes == 1

    app_settings = AppSettings(
        config_dir=REPO_CONFIG_DIR,
        frontend_dist_dir=None,
        provider_circuit_failure_threshold=5,
        provider_circuit_cooldown_seconds=120.0,
        provider_circuit_half_open_max_probes=2,
        _env_file=None,  # pyright: ignore[reportCallIssue]
    )
    mapped = app_settings.to_model_gateway_settings()
    assert mapped.provider_circuit_failure_threshold == 5
    assert mapped.provider_circuit_cooldown_seconds == 120.0
    assert mapped.provider_circuit_half_open_max_probes == 2


async def test_consecutive_retryable_failures_trip_open_and_skip_primary_during_cooldown() -> None:
    clock = _ManualClock(start=1000.0)
    doubao_errors: list[ScriptedOutcome] = [
        ScriptedError(
            ProviderTimeoutError(
                "connect timeout",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                timeout_stage="connect",
            )
        ),
        ScriptedError(
            ProviderCallError(
                "upstream 503",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=503,
            )
        ),
        ScriptedError(
            ProviderCallError(
                "rate limited 429",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=429,
            )
        ),
        # 第 4 次仅在冷却期未生效时才会被调用（预期不应被调用）
        ScriptedResponse(content="should-not-hit-primary"),
    ]
    gemini_responses: list[ScriptedOutcome] = [
        ScriptedResponse(
            content=f"gemini-fallback-{i}",
            usage=TokenUsage(input_tokens=500, output_tokens=200),
        )
        for i in range(1, 5)
    ]

    gateway, doubao, gemini, cb = _build_cb_gateway(
        doubao_script=doubao_errors,
        gemini_script=gemini_responses,
        clock=clock,
    )

    # 前 3 次请求均经历主厂商失败 -> 回退备选成功，第 3 次后主厂商跳闸为 Open
    for expected_idx in (1, 2, 3):
        resp = await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content=f"req-{expected_idx}")],
            )
        )
        assert resp.provider == ProviderName.GOOGLE_GEMINI
        assert resp.content == f"gemini-fallback-{expected_idx}"
        assert resp.fallback_used is True

    assert len(doubao.recorded_invocations) == 3
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN
    assert cb.get_state(ProviderName.GOOGLE_GEMINI) == CircuitState.CLOSED

    # 冷却期内（推进 30s < 60s），第 4 次请求直接跳过不健康主厂商无感切备，且在 attempts 留痕
    clock.advance(30.0)
    resp4 = await gateway.invoke(
        GatewayRequest(
            tier=ModelTier.FAST,
            messages=[GatewayMessage(role="user", content="req-4")],
        )
    )
    assert resp4.provider == ProviderName.GOOGLE_GEMINI
    assert resp4.content == "gemini-fallback-4"
    assert resp4.fallback_used is True
    assert len(doubao.recorded_invocations) == 3  # 主厂商未被再次阻塞调用
    assert len(gemini.recorded_invocations) == 4
    assert len(resp4.attempts) == 2
    skipped_attempt = resp4.attempts[0]
    assert skipped_attempt.provider == ProviderName.DOUBAO_ARK
    assert skipped_attempt.role == "primary"
    assert skipped_attempt.succeeded is False
    assert skipped_attempt.skipped_by_circuit_breaker is True
    assert skipped_attempt.circuit_state == CircuitState.OPEN.value
    assert skipped_attempt.error_code == "provider_circuit_open"


async def test_non_retryable_client_error_does_not_trip_circuit_breaker() -> None:
    clock = _ManualClock(start=200.0)
    doubao_script: list[ScriptedOutcome] = [
        ScriptedError(
            ProviderCallError(
                "bad request 400",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=400,
                retryable=False,
            )
        )
        for _ in range(4)
    ]
    gemini_script: list[ScriptedOutcome] = [
        ScriptedResponse(content=f"gem-{i}") for i in range(4)
    ]
    gateway, doubao, _, cb = _build_cb_gateway(
        doubao_script=doubao_script,
        gemini_script=gemini_script,
        clock=clock,
    )

    for _ in range(4):
        resp = await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="req")],
            )
        )
        assert resp.provider == ProviderName.GOOGLE_GEMINI

    assert len(doubao.recorded_invocations) == 4
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.CLOSED


async def test_half_open_single_probe_recovers_to_closed_or_reopens_on_failure() -> None:
    clock = _ManualClock(start=500.0)
    doubao_script: list[ScriptedOutcome] = [
        # 触发 Open（阈值 = 2）
        ScriptedError(
            ProviderCallError(
                "502 #1",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=502,
            )
        ),
        ScriptedError(
            ProviderCallError(
                "502 #2",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=502,
            )
        ),
        # 第一次 Half-Open 探测失败 -> 必须重新回到 Open 并重置冷却计时
        ScriptedError(
            ProviderTimeoutError(
                "probe timeout",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                timeout_stage="first_token",
            )
        ),
        # 第二次 Half-Open 探测成功 -> 必须恢复 Closed
        ScriptedResponse(content="doubao-recovered"),
        ScriptedResponse(content="doubao-steady"),
    ]
    gemini_script: list[ScriptedOutcome] = [
        ScriptedResponse(content=f"gem-fb-{i}") for i in range(1, 6)
    ]
    gateway, doubao, _, cb = _build_cb_gateway(
        doubao_script=doubao_script,
        gemini_script=gemini_script,
        clock=clock,
        cb_config=ProviderCircuitBreakerConfig(
            failure_threshold=2,
            cooldown_seconds=60.0,
            half_open_max_probes=1,
        ),
    )

    # 2 次失败跳闸为 Open
    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="1")])
    )
    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="2")])
    )
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN

    # 冷却期满 -> 自动进入 Half-Open 放行单次探测，且并发多余请求被拒绝
    clock.advance(60.0)
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.HALF_OPEN
    assert cb.allow_request(ProviderName.DOUBAO_ARK) is True
    assert cb.allow_request(ProviderName.DOUBAO_ARK) is False
    # 模拟该次探测失败 -> 回到 Open 并重置 60s 冷却
    cb.record_failure(ProviderName.DOUBAO_ARK, retryable=True)
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN

    # 推进 59s 仍处于冷却期 -> 跳过主厂商
    clock.advance(59.0)
    r_still_open = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="3")])
    )
    assert r_still_open.provider == ProviderName.GOOGLE_GEMINI
    assert len(doubao.recorded_invocations) == 2

    # 再推进 1s -> 再次 Half-Open，端到端探测失败 -> 回退 Gemini 且重回 Open
    clock.advance(1.0)
    r_probe_fail = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="4")])
    )
    assert r_probe_fail.provider == ProviderName.GOOGLE_GEMINI
    assert len(doubao.recorded_invocations) == 3
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN

    # 再推进 60s -> Half-Open 探测成功 -> 恢复 Closed
    clock.advance(60.0)
    r_recovered = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="5")])
    )
    assert r_recovered.provider == ProviderName.DOUBAO_ARK
    assert r_recovered.content == "doubao-recovered"
    assert r_recovered.fallback_used is False
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.CLOSED
    snap = cb.get_snapshot(ProviderName.DOUBAO_ARK)
    assert snap.consecutive_failures == 0

    # 恢复后后续请求继续直达主厂商
    r_steady = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="6")])
    )
    assert r_steady.provider == ProviderName.DOUBAO_ARK
    assert r_steady.content == "doubao-steady"


async def test_raises_provider_unavailable_when_both_primary_and_fallback_are_open() -> None:
    clock = _ManualClock(start=800.0)
    cb = ProviderHealthCircuitBreaker(
        config=ProviderCircuitBreakerConfig(failure_threshold=1, cooldown_seconds=60.0),
        clock=clock,
    )
    cb.record_failure(ProviderName.DOUBAO_ARK, retryable=True)
    cb.record_failure(ProviderName.GOOGLE_GEMINI, retryable=True)
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN
    assert cb.get_state(ProviderName.GOOGLE_GEMINI) == CircuitState.OPEN

    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")
    doubao = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    gemini = FakeLLMProviderAdapter(provider_name=ProviderName.GOOGLE_GEMINI)
    gateway = ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: doubao,
            ProviderName.GOOGLE_GEMINI: gemini,
        },
        spend_reader=InMemorySpendReader(),
        circuit_breaker=cb,
    )

    with pytest.raises(ProviderCallError) as exc_info:
        await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="hi")],
            )
        )
    assert exc_info.value.code == "provider_circuit_open"
    assert exc_info.value.status_code == 503
    assert len(exc_info.value.details["attempts"]) == 2
    assert all(a["skipped_by_circuit_breaker"] is True for a in exc_info.value.details["attempts"])
    assert len(doubao.recorded_invocations) == 0
    assert len(gemini.recorded_invocations) == 0


async def test_embedding_circuit_breaker_forbids_cross_provider_fallback_and_emits_lexical_degraded(
) -> None:
    from wings.model_gateway import (
        EMBEDDING_DEGRADATION_SIGNAL,
        EmbeddingCircuitOpenError,
        EmbeddingGateway,
        EmbeddingInvocation,
        EmbeddingResponse,
        FakeEmbeddingAdapter,
        InMemoryEmbeddingSpendRecorder,
        load_pricing_catalog,
    )
    from wings.shared import ConfigurationError

    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")
    clock = _ManualClock(start=2000.0)

    # 红线 1：禁止显式开启 allow_cross_provider_fallback=True
    with pytest.raises(ConfigurationError):
        EmbeddingGateway(
            primary_provider=ProviderName.DOUBAO_ARK,
            primary_model_id="doubao-embedding-text-240715",
            adapter=FakeEmbeddingAdapter(provider_name=ProviderName.DOUBAO_ARK),
            pricing=pricing,
            allow_cross_provider_fallback=True,
        )

    primary = FakeEmbeddingAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedError(
                ProviderTimeoutError(
                    "embed timeout 1",
                    provider=ProviderName.DOUBAO_ARK.value,
                    model_id="doubao-embedding-text-240715",
                    timeout_stage="total",
                )
            ),
            ScriptedError(
                ProviderCallError(
                    "embed 503",
                    provider=ProviderName.DOUBAO_ARK.value,
                    model_id="doubao-embedding-text-240715",
                    status_code=503,
                )
            ),
            # 冷却期满 Half-Open 探测成功
            EmbeddingResponse(
                provider=ProviderName.DOUBAO_ARK,
                model_id="doubao-embedding-text-240715",
                vectors=((0.1, 0.2, 0.3),),
                input_tokens=10_000,
            ),
        ],
    )
    recorder = InMemoryEmbeddingSpendRecorder()
    emb_cb = ProviderHealthCircuitBreaker(
        config=ProviderCircuitBreakerConfig(failure_threshold=2, cooldown_seconds=60.0),
        clock=clock,
        allow_cross_provider_fallback=False,
    )
    emb_gw = EmbeddingGateway(
        primary_provider=ProviderName.DOUBAO_ARK,
        primary_model_id="doubao-embedding-text-240715",
        adapter=primary,
        pricing=pricing,
        circuit_breaker=emb_cb,
        spend_recorder=recorder,
    )
    assert emb_gw.allow_cross_provider_fallback is False
    assert emb_cb.allow_cross_provider_fallback is False

    # 连续 2 次可重试失败 -> 输出 lexical_degraded，且第 2 次后熔断跳闸为 Open
    out1 = await emb_gw.embed_with_degradation(["合规规则查询"])
    assert out1.degraded is True
    assert out1.degradation_signal == EMBEDDING_DEGRADATION_SIGNAL
    assert out1.degradation_signal == "lexical_degraded"
    assert out1.fallback_used is False
    assert emb_cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.CLOSED

    out2 = await emb_gw.embed_with_degradation(["加班工资规定"])
    assert out2.degraded is True
    assert out2.degradation_signal == "lexical_degraded"
    assert out2.fallback_used is False
    assert emb_cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN
    assert len(primary.recorded_invocations) == 2

    # 冷却期内：直接抛出 EmbeddingCircuitOpenError(degradation_signal="lexical_degraded")
    clock.advance(20.0)
    with pytest.raises(EmbeddingCircuitOpenError) as exc_info:
        await emb_gw.embed(["测试熔断期跳过"])
    assert exc_info.value.degradation_signal == "lexical_degraded"
    assert exc_info.value.code == "embedding_circuit_open"
    assert len(primary.recorded_invocations) == 2

    # embed_with_degradation 也确定性返回 lexical_degraded
    out_open = await emb_gw.embed_with_degradation(["测试降级返回值"])
    assert out_open.degraded is True
    assert out_open.degradation_signal == "lexical_degraded"
    assert out_open.circuit_state == CircuitState.OPEN
    assert out_open.fallback_used is False
    assert len(primary.recorded_invocations) == 2

    # 冷却期满 Half-Open 探测成功 -> 恢复 Closed 并自动纯记账 Embedding 费用
    clock.advance(40.0)
    out_ok = await emb_gw.embed_with_degradation(["恢复探测文本"])
    assert out_ok.degraded is False
    assert out_ok.degradation_signal is None
    assert out_ok.fallback_used is False
    assert out_ok.vectors == ((0.1, 0.2, 0.3),)
    assert emb_cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.CLOSED
    assert recorder.total_input_tokens == 10_000
    assert recorder.total_estimated_cost_cny > 0
    assert isinstance(primary.recorded_invocations[-1], EmbeddingInvocation)


def test_open_state_late_failure_does_not_extend_cooldown() -> None:
    clock = _ManualClock(start=1000.0)
    cb = ProviderHealthCircuitBreaker(
        config=ProviderCircuitBreakerConfig(failure_threshold=2, cooldown_seconds=60.0),
        clock=clock,
    )

    cb.record_failure(ProviderName.DOUBAO_ARK, retryable=True)
    cb.record_failure(ProviderName.DOUBAO_ARK, retryable=True)
    snap_opened = cb.get_snapshot(ProviderName.DOUBAO_ARK)
    assert snap_opened.state == CircuitState.OPEN
    assert snap_opened.cooldown_until == 1060.0

    # 在途并发请求在 OPEN 期间延迟失败：不得无限延长 cooldown_until
    clock.advance(25.0)
    cb.record_failure(ProviderName.DOUBAO_ARK, retryable=True)
    snap_after_late = cb.get_snapshot(ProviderName.DOUBAO_ARK)
    assert snap_after_late.state == CircuitState.OPEN
    assert snap_after_late.cooldown_until == 1060.0
    assert snap_after_late.opened_at == 1000.0
    assert snap_after_late.consecutive_failures == 3

    # 到期后按原定冷却窗口准时进入 Half-Open；探测失败才重新计时冷却
    clock.advance(35.0)
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.HALF_OPEN
    cb.record_failure(ProviderName.DOUBAO_ARK, retryable=True)
    snap_reopened = cb.get_snapshot(ProviderName.DOUBAO_ARK)
    assert snap_reopened.state == CircuitState.OPEN
    assert snap_reopened.cooldown_until == 1120.0


async def test_half_open_probe_non_retryable_error_releases_slot_for_next_probe() -> None:
    clock = _ManualClock(start=700.0)
    doubao_script: list[ScriptedOutcome] = [
        ScriptedError(
            ProviderCallError(
                "502 trip",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=502,
            )
        ),
        ScriptedError(
            ProviderCallError(
                "400 bad request",
                provider=ProviderName.DOUBAO_ARK.value,
                model_id="doubao-1-5-lite-32k-250115",
                status_code=400,
                retryable=False,
            )
        ),
        ScriptedResponse(content="doubao-recovered"),
    ]
    gateway, _, _, cb = _build_cb_gateway(
        doubao_script=doubao_script,
        gemini_script=[ScriptedResponse(content=f"gem-fb-{i}") for i in range(3)],
        clock=clock,
        cb_config=ProviderCircuitBreakerConfig(
            failure_threshold=1,
            cooldown_seconds=60.0,
            half_open_max_probes=1,
        ),
    )

    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="1")])
    )
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.OPEN

    clock.advance(60.0)
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.HALF_OPEN

    # 半开探测遇到不可重试错误：不得卡死 HALF_OPEN，且必须释放探测占用
    resp_400 = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="2")])
    )
    assert resp_400.provider == ProviderName.GOOGLE_GEMINI
    snap_after_400 = cb.get_snapshot(ProviderName.DOUBAO_ARK)
    assert snap_after_400.state == CircuitState.HALF_OPEN
    assert snap_after_400.half_open_in_flight == 0

    # 后续请求可以再次探测并成功恢复
    recovered = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="3")])
    )
    assert recovered.provider == ProviderName.DOUBAO_ARK
    assert recovered.content == "doubao-recovered"
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.CLOSED


async def test_half_open_probe_cancellation_releases_slot() -> None:
    clock = _ManualClock(start=900.0)
    gateway, _doubao, _, cb = _build_cb_gateway(
        doubao_script=[
            ScriptedError(
                ProviderCallError(
                    "502 trip",
                    provider=ProviderName.DOUBAO_ARK.value,
                    model_id="doubao-1-5-lite-32k-250115",
                    status_code=502,
                )
            ),
            ScriptedError(asyncio.CancelledError()),  # pyright: ignore[reportArgumentType]
            ScriptedResponse(content="doubao-recovered"),
        ],
        gemini_script=[ScriptedResponse(content="gem-fb")],
        clock=clock,
        cb_config=ProviderCircuitBreakerConfig(
            failure_threshold=1,
            cooldown_seconds=60.0,
            half_open_max_probes=1,
        ),
    )

    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="1")])
    )
    clock.advance(60.0)
    assert cb.get_state(ProviderName.DOUBAO_ARK) == CircuitState.HALF_OPEN

    with pytest.raises(asyncio.CancelledError):
        await gateway.invoke(
            GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="2")])
        )

    snap_after_cancel = cb.get_snapshot(ProviderName.DOUBAO_ARK)
    assert snap_after_cancel.state == CircuitState.HALF_OPEN
    assert snap_after_cancel.half_open_in_flight == 0
    assert cb.allow_request(ProviderName.DOUBAO_ARK) is True


