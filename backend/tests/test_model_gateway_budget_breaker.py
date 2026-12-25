"""粗粒度日/月预算安全阀、0 关闭开关、5 秒 TTL 缓存及 Embedding 纯记账行为测试。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from wings.api.config import AppSettings
from wings.model_gateway import (
    BudgetCircuitOpenError,
    BudgetGuard,
    BudgetPolicy,
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    InMemorySpendReader,
    ModelGateway,
    ModelGatewaySettings,
    ModelTier,
    ProviderName,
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


def _make_budget_gateway(
    *,
    spend_reader: InMemorySpendReader,
    policy: BudgetPolicy | None = None,
    clock: _ManualClock | None = None,
    doubao_script: list[ScriptedResponse] | None = None,
) -> tuple[ModelGateway, FakeLLMProviderAdapter]:
    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")
    doubao = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=doubao_script
        or [
            ScriptedResponse(
                content="ok",
                usage=TokenUsage(input_tokens=1_000, output_tokens=500),
            )
        ],
    )
    gemini = FakeLLMProviderAdapter(provider_name=ProviderName.GOOGLE_GEMINI)
    guard = BudgetGuard(
        spend_reader=spend_reader,
        policy=policy or BudgetPolicy(),
        clock=clock or _ManualClock(),
    )
    gateway = ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: doubao,
            ProviderName.GOOGLE_GEMINI: gemini,
        },
        spend_reader=spend_reader,
        budget_guard=guard,
    )
    return gateway, doubao


def test_coarse_budget_defaults_and_zero_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DAILY_LLM_BUDGET_CNY", raising=False)
    monkeypatch.delenv("MONTHLY_LLM_BUDGET_CNY", raising=False)

    policy = BudgetPolicy()
    assert policy.daily_budget_cny == Decimal("200.00")
    assert policy.monthly_budget_cny == Decimal("3000.00")
    assert not hasattr(policy, "per_turn_cap_cny")
    assert not hasattr(policy, "per_ticket_cap_cny")

    # pydantic-settings 运行时支持 `_env_file`，隔离开发者本地 .env 对默认值的覆盖
    gw_settings = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        _env_file=None,  # pyright: ignore[reportCallIssue]
    )
    assert gw_settings.daily_llm_budget_cny == Decimal("200.00")
    assert gw_settings.monthly_llm_budget_cny == Decimal("3000.00")
    assert not hasattr(gw_settings, "per_turn_budget_cny")
    assert not hasattr(gw_settings, "per_ticket_budget_cny")

    gw_zero = ModelGatewaySettings(
        config_dir=REPO_CONFIG_DIR,
        daily_llm_budget_cny=Decimal("0"),
        monthly_llm_budget_cny=Decimal("0"),
        _env_file=None,  # pyright: ignore[reportCallIssue]
    )
    assert gw_zero.daily_llm_budget_cny == Decimal("0")
    assert gw_zero.monthly_llm_budget_cny == Decimal("0")

    with pytest.raises(ValidationError):
        ModelGatewaySettings(
            config_dir=REPO_CONFIG_DIR,
            daily_llm_budget_cny=Decimal("-1"),
            _env_file=None,  # pyright: ignore[reportCallIssue]
        )
    with pytest.raises(ValidationError):
        ModelGatewaySettings(
            config_dir=REPO_CONFIG_DIR,
            monthly_llm_budget_cny=Decimal("-0.01"),
            _env_file=None,  # pyright: ignore[reportCallIssue]
        )

    app_settings = AppSettings(
        config_dir=REPO_CONFIG_DIR,
        frontend_dist_dir=None,
        _env_file=None,  # pyright: ignore[reportCallIssue]
    )
    assert app_settings.daily_llm_budget_cny == Decimal("200.00")
    assert app_settings.monthly_llm_budget_cny == Decimal("3000.00")

    app_zero = AppSettings(
        config_dir=REPO_CONFIG_DIR,
        frontend_dist_dir=None,
        daily_llm_budget_cny=Decimal("0"),
        monthly_llm_budget_cny=Decimal("0"),
        _env_file=None,  # pyright: ignore[reportCallIssue]
    )
    assert app_zero.to_model_gateway_settings().daily_llm_budget_cny == Decimal("0")
    assert app_zero.to_model_gateway_settings().monthly_llm_budget_cny == Decimal("0")


async def test_high_per_turn_and_per_ticket_spend_no_longer_aborts_calls() -> None:
    reader = InMemorySpendReader(daily_spend_cny=Decimal("1.00"), monthly_spend_cny=Decimal("10.0"))
    gateway, doubao = _make_budget_gateway(spend_reader=reader)

    # 即使单轮与单工单累计费用远超旧阈值（¥0.04 / ¥0.08 / ¥0.10），也不再被细粒度熔断拦截
    resp = await gateway.invoke(
        GatewayRequest(
            tier=ModelTier.FAST,
            messages=[GatewayMessage(role="user", content="complex long investigation")],
            turn_spent_cny=Decimal("0.50"),
            ticket_spent_cny=Decimal("2.00"),
        )
    )
    assert resp.content == "ok"
    assert len(doubao.recorded_invocations) == 1


async def test_global_daily_and_monthly_caps_trip_fail_closed_circuit_breaker() -> None:
    # 达到每日默认预算上限（¥200.00）
    daily_reader = InMemorySpendReader(
        daily_spend_cny=Decimal("200.00"),
        monthly_spend_cny=Decimal("250.00"),
    )
    daily_gw, daily_doubao = _make_budget_gateway(spend_reader=daily_reader)
    with pytest.raises(BudgetCircuitOpenError) as daily_exc:
        await daily_gw.invoke(
            GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="x")])
        )
    assert daily_exc.value.reason == "budget_circuit_open"
    assert daily_exc.value.scope == "daily"
    assert daily_exc.value.budget_status is not None
    assert daily_exc.value.budget_status.circuit_open is True
    assert len(daily_doubao.recorded_invocations) == 0

    # 即使当日支出较低，仍达到每月默认预算上限（¥3000.00）
    monthly_reader = InMemorySpendReader(
        daily_spend_cny=Decimal("20.00"),
        monthly_spend_cny=Decimal("3000.00"),
    )
    monthly_gw, monthly_doubao = _make_budget_gateway(spend_reader=monthly_reader)
    with pytest.raises(BudgetCircuitOpenError) as monthly_exc:
        await monthly_gw.invoke(
            GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="x")])
        )
    assert monthly_exc.value.reason == "budget_circuit_open"
    assert monthly_exc.value.scope == "monthly"
    assert monthly_exc.value.budget_status is not None
    assert monthly_exc.value.budget_status.circuit_open is True
    assert len(monthly_doubao.recorded_invocations) == 0


async def test_zero_daily_or_monthly_budget_explicitly_disables_dimension() -> None:
    # 日预算为 0 时关闭日拦截与日预警，但月预算仍生效
    reader_daily_off = InMemorySpendReader(
        daily_spend_cny=Decimal("999.00"),
        monthly_spend_cny=Decimal("500.00"),
    )
    gw_daily_off, doubao_daily_off = _make_budget_gateway(
        spend_reader=reader_daily_off,
        policy=BudgetPolicy(daily_budget_cny=Decimal("0"), monthly_budget_cny=Decimal("3000.00")),
    )
    status = await gw_daily_off.get_budget_status()
    assert status.daily_warning is False
    assert status.monthly_warning is False
    assert status.warning_active is False
    assert status.circuit_open is False
    resp = await gw_daily_off.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="ok")])
    )
    assert resp.content == "ok"
    assert len(doubao_daily_off.recorded_invocations) == 1

    # 日预算为 0 但月预算非零且超限 -> 仍触发月度熔断
    reader_monthly_hit = InMemorySpendReader(
        daily_spend_cny=Decimal("999.00"),
        monthly_spend_cny=Decimal("3000.00"),
    )
    gw_monthly_hit, doubao_monthly_hit = _make_budget_gateway(
        spend_reader=reader_monthly_hit,
        policy=BudgetPolicy(daily_budget_cny=Decimal("0"), monthly_budget_cny=Decimal("3000.00")),
    )
    with pytest.raises(BudgetCircuitOpenError) as exc_m:
        await gw_monthly_hit.invoke(
            GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="x")])
        )
    assert exc_m.value.scope == "monthly"
    assert len(doubao_monthly_hit.recorded_invocations) == 0

    # 月预算为 0 时关闭月拦截与月预警，但日预算仍生效
    reader_monthly_off = InMemorySpendReader(
        daily_spend_cny=Decimal("50.00"),
        monthly_spend_cny=Decimal("99999.00"),
    )
    gw_monthly_off, _ = _make_budget_gateway(
        spend_reader=reader_monthly_off,
        policy=BudgetPolicy(daily_budget_cny=Decimal("200.00"), monthly_budget_cny=Decimal("0")),
    )
    status_m = await gw_monthly_off.get_budget_status()
    assert status_m.daily_warning is False
    assert status_m.monthly_warning is False
    assert status_m.circuit_open is False

    # 两者均为 0 -> 完全关闭预算熔断与预警
    reader_both_off = InMemorySpendReader(
        daily_spend_cny=Decimal("99999.00"),
        monthly_spend_cny=Decimal("999999.00"),
    )
    gw_both_off, doubao_both_off = _make_budget_gateway(
        spend_reader=reader_both_off,
        policy=BudgetPolicy(daily_budget_cny=Decimal("0"), monthly_budget_cny=Decimal("0")),
    )
    status_both = await gw_both_off.get_budget_status()
    assert status_both.warning_active is False
    assert status_both.circuit_open is False
    resp_both = await gw_both_off.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="go")])
    )
    assert resp_both.content == "ok"
    assert len(doubao_both_off.recorded_invocations) == 1


async def test_exposes_80_percent_warning_threshold_before_circuit_opens() -> None:
    # 每日预算 ¥200.00 的 80% = ¥160.00
    reader = InMemorySpendReader(
        daily_spend_cny=Decimal("160.00"),
        monthly_spend_cny=Decimal("1000.00"),
    )
    gateway, _ = _make_budget_gateway(spend_reader=reader)

    status = await gateway.get_budget_status()
    assert status.daily_warning is True
    assert status.monthly_warning is False
    assert status.warning_active is True
    assert status.circuit_open is False
    assert status.circuit_reason is None

    # 低于 100% 时调用仍可继续，并返回 warning_active=True 的更新后 budget_status
    resp = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="hi")])
    )
    assert resp.budget_status.warning_active is True
    assert resp.budget_status.circuit_open is False


async def test_spend_reader_is_cached_for_5_seconds_and_refreshes_after_ttl() -> None:
    clock = _ManualClock(start=1000.0)
    reader = InMemorySpendReader(
        daily_spend_cny=Decimal("50.00"),
        monthly_spend_cny=Decimal("500.00"),
    )
    gateway, _ = _make_budget_gateway(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
        doubao_script=[
            ScriptedResponse(content="r1", usage=TokenUsage(input_tokens=1_000, output_tokens=500)),
            ScriptedResponse(content="r2", usage=TokenUsage(input_tokens=1_000, output_tokens=500)),
            ScriptedResponse(content="r3", usage=TokenUsage(input_tokens=1_000, output_tokens=500)),
        ],
    )

    # 首次调用填充 TTL 缓存（1 次日支出读取 + 1 次月支出读取）
    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="c1")])
    )
    assert reader.daily_calls == 1
    assert reader.monthly_calls == 1

    # 模拟 5 秒窗口内底层存储支出激增 -> 命中缓存，避免查询数据库
    reader.daily_spend_cny = Decimal("250.00")
    clock.advance(4.9)
    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="c2")])
    )
    assert reader.daily_calls == 1
    assert reader.monthly_calls == 1

    # 超过 5 秒 TTL 后 -> 刷新 SpendReader 并触发 Fail-Closed 熔断器
    clock.advance(0.2)
    with pytest.raises(BudgetCircuitOpenError) as exc_info:
        await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="c3")],
            )
        )
    assert exc_info.value.scope == "daily"
    assert reader.daily_calls == 2
    assert reader.monthly_calls == 2


class _BlockingSpendReader(InMemorySpendReader):
    """可暂停读取的 SpendReader，用于模拟刷新期间的并发记账。"""

    def __init__(self) -> None:
        super().__init__()
        self.read_started = asyncio.Event()
        self.read_release = asyncio.Event()
        self._read_count = 0

    async def get_daily_spend_cny(self, now: datetime) -> Decimal:
        self._read_count += 1
        if self._read_count == 2:
            self.read_started.set()
            await self.read_release.wait()
        return await super().get_daily_spend_cny(now)


class _FlakySpendReader(InMemorySpendReader):
    """首次读取失败的 SpendReader，用于验证刷新异常不丢失本地费用。"""

    def __init__(self) -> None:
        super().__init__()
        self.failed_once = False

    async def get_daily_spend_cny(self, now: datetime) -> Decimal:
        if not self.failed_once:
            self.failed_once = True
            raise RuntimeError("spend reader unavailable")
        return await super().get_daily_spend_cny(now)


async def test_refresh_keeps_spend_recorded_before_ttl_expiry() -> None:
    clock = _ManualClock()
    reader = InMemorySpendReader()
    guard = BudgetGuard(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
    )

    await guard.get_status()
    guard.record_local_spend(Decimal("2.00"))
    clock.advance(5.0)

    status = await guard.get_status()
    assert status.daily_spent_cny == Decimal("2.00")
    assert status.monthly_spent_cny == Decimal("2.00")


async def test_refresh_keeps_spend_recorded_during_reader_await() -> None:
    clock = _ManualClock()
    reader = _BlockingSpendReader()
    guard = BudgetGuard(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
    )

    await guard.get_status()
    clock.advance(5.0)
    refresh_task = asyncio.create_task(guard.get_status())
    await reader.read_started.wait()
    guard.record_local_spend(Decimal("3.00"))
    reader.read_release.set()

    status = await refresh_task
    assert status.daily_spent_cny == Decimal("3.00")
    assert status.monthly_spent_cny == Decimal("3.00")


async def test_refresh_deducts_db_confirmed_local_spend_without_double_counting() -> None:
    clock = _ManualClock()
    reader = InMemorySpendReader()
    guard = BudgetGuard(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
    )

    await guard.get_status()
    guard.record_local_spend(Decimal("2.00"))
    reader.add_spend(Decimal("2.00"))
    clock.advance(5.0)

    status = await guard.get_status()
    assert status.daily_spent_cny == Decimal("2.00")
    assert status.monthly_spent_cny == Decimal("2.00")


async def test_refresh_failure_preserves_unconfirmed_local_spend() -> None:
    clock = _ManualClock()
    reader = _FlakySpendReader()
    guard = BudgetGuard(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
    )

    with pytest.raises(RuntimeError):
        await guard.get_status()
    guard.record_local_spend(Decimal("2.00"))
    clock.advance(5.0)

    status = await guard.get_status()
    assert status.daily_spent_cny == Decimal("2.00")
    assert status.monthly_spent_cny == Decimal("2.00")


async def test_concurrent_refresh_reads_spend_reader_once() -> None:
    clock = _ManualClock()
    reader = InMemorySpendReader()
    guard = BudgetGuard(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
    )

    first, second = await asyncio.gather(guard.get_status(), guard.get_status())
    assert first.daily_spent_cny == second.daily_spent_cny
    assert reader.daily_calls == 1
    assert reader.monthly_calls == 1


async def test_invalidate_cache_keeps_unconfirmed_local_spend() -> None:
    clock = _ManualClock()
    reader = InMemorySpendReader()
    guard = BudgetGuard(
        spend_reader=reader,
        policy=BudgetPolicy(cache_ttl_seconds=5.0),
        clock=clock,
    )

    await guard.get_status()
    guard.record_local_spend(Decimal("4.00"))
    guard.invalidate_cache()

    status = await guard.get_status()
    assert status.daily_spent_cny == Decimal("4.00")
    assert status.monthly_spent_cny == Decimal("4.00")
