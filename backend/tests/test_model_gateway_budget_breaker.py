"""Behavior tests for 3-layer cost & budget circuit breaker and 5s TTL-cached SpendReader."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from wings.model_gateway import (
    BudgetCircuitOpenError,
    BudgetGuard,
    BudgetPolicy,
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    InMemorySpendReader,
    ModelGateway,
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


async def test_per_turn_and_per_ticket_caps_fail_closed_before_calling_provider() -> None:
    reader = InMemorySpendReader(daily_spend_cny=Decimal("1.00"), monthly_spend_cny=Decimal("10.0"))
    gateway, doubao = _make_budget_gateway(spend_reader=reader)

    # Layer 1: Per-turn cap (default ¥0.04)
    with pytest.raises(BudgetCircuitOpenError) as turn_exc:
        await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="check")],
                turn_spent_cny=Decimal("0.04"),
                ticket_spent_cny=Decimal("0.04"),
            )
        )
    assert turn_exc.value.reason == "budget_circuit_open"
    assert turn_exc.value.code == "budget_circuit_open"
    assert turn_exc.value.scope == "turn"
    assert len(doubao.recorded_invocations) == 0

    # Layer 2: Per-Ticket cumulative cap (default ¥0.08)
    with pytest.raises(BudgetCircuitOpenError) as ticket_exc:
        await gateway.invoke(
            GatewayRequest(
                tier=ModelTier.FAST,
                messages=[GatewayMessage(role="user", content="check")],
                turn_spent_cny=Decimal("0.01"),
                ticket_spent_cny=Decimal("0.08"),
            )
        )
    assert ticket_exc.value.reason == "budget_circuit_open"
    assert ticket_exc.value.scope == "ticket"
    assert len(doubao.recorded_invocations) == 0


async def test_global_daily_and_monthly_caps_trip_fail_closed_circuit_breaker() -> None:
    # Daily cap reached (¥20.00)
    daily_reader = InMemorySpendReader(
        daily_spend_cny=Decimal("20.00"),
        monthly_spend_cny=Decimal("50.00"),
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

    # Monthly cap reached (¥300.00) even though daily spend is low
    monthly_reader = InMemorySpendReader(
        daily_spend_cny=Decimal("2.00"),
        monthly_spend_cny=Decimal("300.00"),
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


async def test_exposes_80_percent_warning_threshold_before_circuit_opens() -> None:
    # 80% of ¥20.00 daily budget = ¥16.00
    reader = InMemorySpendReader(
        daily_spend_cny=Decimal("16.00"),
        monthly_spend_cny=Decimal("100.00"),
    )
    gateway, _ = _make_budget_gateway(spend_reader=reader)

    status = await gateway.get_budget_status()
    assert status.daily_warning is True
    assert status.monthly_warning is False
    assert status.warning_active is True
    assert status.circuit_open is False
    assert status.circuit_reason is None

    # Calls still proceed while below 100%, returning updated budget_status with warning_active=True
    resp = await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="hi")])
    )
    assert resp.budget_status.warning_active is True
    assert resp.budget_status.circuit_open is False


async def test_spend_reader_is_cached_for_5_seconds_and_refreshes_after_ttl() -> None:
    clock = _ManualClock(start=1000.0)
    reader = InMemorySpendReader(
        daily_spend_cny=Decimal("5.00"),
        monthly_spend_cny=Decimal("50.00"),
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

    # First call populates TTL cache (1 daily + 1 monthly read)
    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="c1")])
    )
    assert reader.daily_calls == 1
    assert reader.monthly_calls == 1

    # Simulate external spend spike in backing store within 5s window -> cache hit avoids DB query
    reader.daily_spend_cny = Decimal("25.00")
    clock.advance(4.9)
    await gateway.invoke(
        GatewayRequest(tier=ModelTier.FAST, messages=[GatewayMessage(role="user", content="c2")])
    )
    assert reader.daily_calls == 1
    assert reader.monthly_calls == 1

    # Advance past 5s TTL -> refreshes SpendReader and trips Fail-Closed breaker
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
