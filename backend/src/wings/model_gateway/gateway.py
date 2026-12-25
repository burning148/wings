"""进程内 ModelGateway 门面：三层路由、跨厂商回退、消息清洗与预算熔断。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel

from wings.model_gateway.adapters import (
    DoubaoArkAdapter,
    FakeLLMProviderAdapter,
    GeminiNativeAdapter,
    LLMProviderAdapter,
)
from wings.model_gateway.budget import (
    BudgetGuard,
    BudgetPolicy,
    EmbeddingSpendRecorder,
    EmbeddingUsageRecord,
    InMemoryEmbeddingSpendRecorder,
    SpendReader,
)
from wings.model_gateway.circuit_breaker import (
    CircuitState,
    ProviderCircuitBreakerConfig,
    ProviderHealthCircuitBreaker,
    is_retryable_circuit_failure,
)
from wings.model_gateway.config import (
    ModelGatewaySettings,
    RouteSlot,
    RoutingConfig,
    validate_gateway_configuration,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.model_gateway.errors import ProviderCallError, StructuredOutputDegradationError
from wings.model_gateway.pricing import PricingCatalog
from wings.model_gateway.sanitization import strip_provider_thought_signatures
from wings.model_gateway.structured import (
    StructuredGatewayResponse,
    extract_json_object,
    validate_model_payload,
)
from wings.model_gateway.types import (
    RESERVED_PROVIDERS,
    BudgetStatus,
    GatewayAttempt,
    GatewayMessage,
    GatewayRequest,
    GatewayResponse,
    ModelTier,
    ProviderInvocation,
    ProviderName,
    StructuredMode,
    TimeoutPolicy,
    ToolDefinition,
)
from wings.shared import ConfigurationError


class ModelGateway:
    """深度进程内多模型网关（100% 零数据库依赖）。"""

    def __init__(
        self,
        *,
        routing: RoutingConfig,
        pricing: PricingCatalog,
        adapters: Mapping[ProviderName, LLMProviderAdapter],
        spend_reader: SpendReader,
        budget_policy: BudgetPolicy | None = None,
        timeout_policy: TimeoutPolicy | None = None,
        budget_guard: BudgetGuard | None = None,
        circuit_breaker: ProviderHealthCircuitBreaker | None = None,
        embedding_spend_recorder: EmbeddingSpendRecorder | None = None,
        degraded_mode: bool = False,
        degraded_warnings: tuple[str, ...] = (),
    ) -> None:
        pricing.validate_active_routes(routing)
        self._routing = routing
        self._pricing = pricing
        self._adapters: dict[ProviderName, LLMProviderAdapter] = dict(adapters)
        self._timeout_policy = timeout_policy or TimeoutPolicy()
        self._budget_guard = budget_guard or BudgetGuard(
            spend_reader=spend_reader,
            policy=budget_policy or BudgetPolicy(),
        )
        self._circuit_breaker = circuit_breaker or ProviderHealthCircuitBreaker()
        self._embedding_spend_recorder: EmbeddingSpendRecorder = (
            embedding_spend_recorder or InMemoryEmbeddingSpendRecorder()
        )
        self._degraded_mode = degraded_mode
        self._degraded_warnings = degraded_warnings

    @property
    def routing(self) -> RoutingConfig:
        return self._routing

    @property
    def pricing(self) -> PricingCatalog:
        return self._pricing

    @property
    def budget_policy(self) -> BudgetPolicy:
        return self._budget_guard.policy

    @property
    def circuit_breaker(self) -> ProviderHealthCircuitBreaker:
        return self._circuit_breaker

    @property
    def degraded_mode(self) -> bool:
        return self._degraded_mode

    @property
    def degraded_warnings(self) -> tuple[str, ...]:
        return self._degraded_warnings

    @property
    def registered_providers(self) -> frozenset[ProviderName]:
        return frozenset(self._adapters.keys())

    @classmethod
    def from_settings(
        cls,
        settings: ModelGatewaySettings,
        *,
        spend_reader: SpendReader,
        adapters: Mapping[ProviderName, LLMProviderAdapter] | None = None,
        budget_guard: BudgetGuard | None = None,
        circuit_breaker: ProviderHealthCircuitBreaker | None = None,
        embedding_spend_recorder: EmbeddingSpendRecorder | None = None,
    ) -> ModelGateway:
        """Fail-Fast 工厂方法：构造网关前先校验路由、定价与密钥配置。"""
        report = validate_gateway_configuration(settings)

        resolved_adapters: dict[ProviderName, LLMProviderAdapter] = {}
        if adapters is not None:
            resolved_adapters.update(adapters)
        elif settings.use_fake_provider:
            demo_handler = build_deterministic_demo_fake_handler()
            for provider in report.active_providers:
                resolved_adapters[provider] = FakeLLMProviderAdapter(
                    provider_name=provider,
                    handler=demo_handler,
                )
        else:
            missing_set = set(report.missing_providers)
            for provider in report.active_providers:
                if provider in missing_set:
                    continue
                endpoint = settings.endpoint_config(provider)
                if provider == ProviderName.DOUBAO_ARK:
                    resolved_adapters[provider] = DoubaoArkAdapter(endpoint_config=endpoint)
                elif provider == ProviderName.GOOGLE_GEMINI:
                    resolved_adapters[provider] = GeminiNativeAdapter(endpoint_config=endpoint)
                elif provider == ProviderName.FAKE:
                    resolved_adapters[provider] = FakeLLMProviderAdapter(
                        provider_name=ProviderName.FAKE,
                        handler=build_deterministic_demo_fake_handler(),
                    )
                elif provider in RESERVED_PROVIDERS:
                    raise ConfigurationError(
                        f"Provider '{provider.value}' is a reserved configuration slot in Phase 1 "
                        "and has no built-in adapter activated yet; inject a custom adapter or "
                        "route via doubao_ark / google_gemini.",
                        details={"provider": provider.value},
                    )

        budget_policy = BudgetPolicy(
            daily_budget_cny=settings.daily_llm_budget_cny,
            monthly_budget_cny=settings.monthly_llm_budget_cny,
            warning_threshold_ratio=settings.budget_warning_ratio,
            cache_ttl_seconds=settings.spend_cache_ttl_seconds,
        )

        resolved_circuit_breaker = circuit_breaker or ProviderHealthCircuitBreaker(
            config=ProviderCircuitBreakerConfig(
                failure_threshold=settings.provider_circuit_failure_threshold,
                cooldown_seconds=settings.provider_circuit_cooldown_seconds,
                half_open_max_probes=settings.provider_circuit_half_open_max_probes,
            )
        )

        return cls(
            routing=report.routing,
            pricing=report.pricing,
            adapters=resolved_adapters,
            spend_reader=spend_reader,
            budget_policy=budget_policy,
            timeout_policy=settings.timeout_policy,
            budget_guard=budget_guard,
            circuit_breaker=resolved_circuit_breaker,
            embedding_spend_recorder=embedding_spend_recorder,
            degraded_mode=report.degraded,
            degraded_warnings=report.warnings,
        )

    @property
    def embedding_spend_recorder(self) -> EmbeddingSpendRecorder:
        return self._embedding_spend_recorder

    def record_embedding_usage(
        self,
        *,
        provider: ProviderName,
        model_id: str,
        input_tokens: int,
    ) -> EmbeddingUsageRecord:
        """后台纯记账记录 Embedding Token 用量与估算费用（绝不触发预算拦截）。"""
        safe_tokens = max(input_tokens, 0)
        estimated_cost_cny = self._pricing.estimate_embedding_cost_cny(
            provider=provider,
            model_id=model_id,
            input_tokens=safe_tokens,
        )
        entry = EmbeddingUsageRecord(
            provider=provider,
            model_id=model_id,
            input_tokens=safe_tokens,
            estimated_cost_cny=estimated_cost_cny,
            pricing_version=self._pricing.pricing_version,
            recorded_at=datetime.now(UTC),
        )
        self._embedding_spend_recorder.record(entry)
        return entry

    async def get_budget_status(self) -> BudgetStatus:
        """返回当前日/月预算消耗及 80% 预警/熔断器状态。"""
        return await self._budget_guard.get_status()

    def _resolve_candidate_slots(
        self, tier: ModelTier
    ) -> list[tuple[Literal["primary", "fallback"], RouteSlot]]:
        tier_route = self._routing.tiers[tier]
        candidates: list[tuple[Literal["primary", "fallback"], RouteSlot]] = []
        if tier_route.primary.provider in self._adapters:
            candidates.append(("primary", tier_route.primary))
        if tier_route.fallback is not None and tier_route.fallback.provider in self._adapters:
            candidates.append(("fallback", tier_route.fallback))

        if not candidates:
            raise ConfigurationError(
                f"No registered LLMProviderAdapter available for tier '{tier.value}'",
                details={
                    "tier": tier.value,
                    "primary_provider": tier_route.primary.provider.value,
                    "fallback_provider": (
                        tier_route.fallback.provider.value
                        if tier_route.fallback is not None
                        else None
                    ),
                },
            )
        return candidates

    def _default_thinking_enabled(self, slot: RouteSlot, tier: ModelTier) -> bool | None:
        if slot.thinking_enabled is not None:
            return slot.thinking_enabled
        if slot.provider == ProviderName.DOUBAO_ARK:
            if tier == ModelTier.FAST:
                return False
            if tier == ModelTier.REASONING:
                return True
        if slot.provider == ProviderName.GOOGLE_GEMINI and tier == ModelTier.REASONING:
            return True
        return None

    async def invoke(
        self,
        request: GatewayRequest,
        *,
        structured_mode: StructuredMode = "none",
        response_schema_name: str | None = None,
        response_json_schema: dict[str, object] | None = None,
    ) -> GatewayResponse:
        """严格按 ModelTier 调用 LLM，内置预算守卫、回退与成本核算。"""
        await self._budget_guard.check_before_call()

        candidates = self._resolve_candidate_slots(request.tier)
        attempts: list[GatewayAttempt] = []
        previous_provider: ProviderName | None = None
        last_error: ProviderCallError | None = None

        for idx, (role, slot) in enumerate(candidates):
            # 供应商健康熔断器检查：冷却期内或探测名额已满时直接跳过并留痕
            if not self._circuit_breaker.allow_request(slot.provider):
                snap = self._circuit_breaker.get_snapshot(slot.provider)
                attempts.append(
                    GatewayAttempt(
                        provider=slot.provider,
                        model_id=slot.model_id,
                        role=role,
                        succeeded=False,
                        skipped_by_circuit_breaker=True,
                        circuit_state=snap.state.value,
                        error_code="provider_circuit_open",
                        error_message=(
                            f"Skipped provider '{slot.provider.value}' due to circuit breaker "
                            f"state '{snap.state.value}'"
                        ),
                        stripped_thought_signatures=False,
                    )
                )
                previous_provider = slot.provider
                continue

            messages_to_send: list[GatewayMessage] = list(request.messages)
            stripped_signatures = False
            if idx > 0 and previous_provider is not None and slot.provider != previous_provider:
                messages_to_send, stripped_signatures = strip_provider_thought_signatures(
                    messages_to_send
                )

            invocation = ProviderInvocation(
                provider=slot.provider,
                model_id=slot.model_id,
                tier=request.tier,
                messages=messages_to_send,
                tools=list(request.tools),
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                thinking_enabled=self._default_thinking_enabled(slot, request.tier),
                structured_mode=structured_mode,
                response_schema_name=response_schema_name,
                response_json_schema=response_json_schema,
                timeout_policy=self._timeout_policy,
                metadata=dict(request.metadata),
                on_text_delta=request.on_text_delta,
                on_reasoning_delta=request.on_reasoning_delta,
            )

            adapter = self._adapters[slot.provider]
            previous_provider = slot.provider

            try:
                provider_resp = await adapter.invoke(invocation)
            except ProviderCallError as exc:
                self._circuit_breaker.record_failure(
                    slot.provider,
                    retryable=is_retryable_circuit_failure(
                        retryable=exc.retryable,
                        status_code=exc.status_code,
                    ),
                )
                last_error = exc
                attempts.append(
                    GatewayAttempt(
                        provider=slot.provider,
                        model_id=slot.model_id,
                        role=role,
                        succeeded=False,
                        circuit_state=self._circuit_breaker.get_state(slot.provider).value,
                        error_code=exc.code,
                        error_message=exc.message,
                        stripped_thought_signatures=stripped_signatures,
                    )
                )
                continue
            finally:
                # 所有退出路径都释放半开探测占用，避免取消或未知异常卡死 HALF_OPEN
                self._circuit_breaker.release_half_open_probe(slot.provider)

            self._circuit_breaker.record_success(slot.provider)
            cost_cny = self._pricing.estimate_cost_cny(
                provider=slot.provider,
                model_id=slot.model_id,
                usage=provider_resp.usage,
            )
            self._budget_guard.record_local_spend(cost_cny)
            updated_budget_status = await self._budget_guard.get_status()

            attempts.append(
                GatewayAttempt(
                    provider=slot.provider,
                    model_id=slot.model_id,
                    role=role,
                    succeeded=True,
                    circuit_state=CircuitState.CLOSED.value,
                    latency_ms=provider_resp.latency_ms,
                    estimated_cost_cny=cost_cny,
                    stripped_thought_signatures=stripped_signatures,
                )
            )

            return GatewayResponse(
                tier=request.tier,
                provider=slot.provider,
                model_id=slot.model_id,
                content=provider_resp.content,
                tool_calls=list(provider_resp.tool_calls),
                reasoning_content=provider_resp.reasoning_content,
                thought_signature=provider_resp.thought_signature,
                provider_metadata=dict(provider_resp.provider_metadata),
                usage=provider_resp.usage,
                estimated_cost_cny=cost_cny,
                pricing_version=self._pricing.pricing_version,
                routing_version=self._routing.routing_version,
                ttft_ms=provider_resp.ttft_ms,
                latency_ms=provider_resp.latency_ms,
                fallback_used=idx > 0,
                attempts=attempts,
                budget_status=updated_budget_status,
                structured_payload=provider_resp.structured_payload,
            )

        if last_error is None:
            fallback_slot = candidates[-1][1]
            raise ProviderCallError(
                f"All provider circuits are open for tier '{request.tier.value}'",
                provider=fallback_slot.provider.value,
                model_id=fallback_slot.model_id,
                status_code=503,
                retryable=True,
                code="provider_circuit_open",
                details={
                    "tier": request.tier.value,
                    "attempts": [a.model_dump(mode="json") for a in attempts],
                },
            )
        raise ProviderCallError(
            f"All provider attempts failed for tier '{request.tier.value}': {last_error.message}",
            provider=last_error.provider,
            model_id=last_error.model_id,
            status_code=last_error.status_code,
            retryable=last_error.retryable,
            details={
                "tier": request.tier.value,
                "attempts": [a.model_dump(mode="json") for a in attempts],
            },
        ) from last_error

    def total_attempt_cost(self, attempts: list[GatewayAttempt]) -> Decimal:
        """汇总各次网关尝试的 estimated_cost_cny。"""
        return sum((a.estimated_cost_cny for a in attempts), Decimal("0"))

    async def invoke_structured[OutputModelT: BaseModel](
        self,
        request: GatewayRequest,
        output_model: type[OutputModelT],
    ) -> StructuredGatewayResponse[OutputModelT]:
        """在 Fail-Closed 报错前执行三阶段结构化输出降级。

        阶段 1：原生严格 JSON Schema（`strict_schema`）
        阶段 2：工具调用提取（`tool_calling`）
        阶段 3：受控 JSON 修复重试（`json_object`）
        """
        schema_name = output_model.__name__
        json_schema: dict[str, Any] = output_model.model_json_schema()
        extraction_tool_name = f"extract_{schema_name}"

        stages_tried: list[str] = []
        stage_responses: list[GatewayResponse] = []
        total_cost = Decimal("0")
        last_error = "no attempts executed"

        def _stage_request(
            *,
            extra_messages: list[GatewayMessage] | None = None,
            extra_tools: list[ToolDefinition] | None = None,
            forward_text_delta: bool = False,
        ) -> GatewayRequest:
            return request.model_copy(
                update={
                    "messages": [
                        *(m.model_copy(deep=True) for m in request.messages),
                        *(extra_messages or []),
                    ],
                    "tools": [
                        *(t.model_copy(deep=True) for t in request.tools),
                        *(extra_tools or []),
                    ],
                    "metadata": dict(request.metadata),
                    "turn_spent_cny": request.turn_spent_cny + total_cost,
                    "ticket_spent_cny": request.ticket_spent_cny + total_cost,
                    "on_text_delta": request.on_text_delta if forward_text_delta else None,
                    "on_reasoning_delta": request.on_reasoning_delta,
                },
                deep=False,
            )

        # 阶段 1：原生严格 Schema
        stages_tried.append("strict_schema")
        resp1 = await self.invoke(
            _stage_request(forward_text_delta=True),
            structured_mode="strict_schema",
            response_schema_name=schema_name,
            response_json_schema=json_schema,
        )
        stage_responses.append(resp1)
        total_cost += resp1.estimated_cost_cny
        try:
            payload1 = (
                resp1.structured_payload
                if resp1.structured_payload is not None
                else extract_json_object(resp1.content)
            )
            parsed1 = validate_model_payload(output_model, payload1)
            return StructuredGatewayResponse(
                parsed=parsed1,
                degradation_stage="strict_schema",
                gateway_response=resp1,
                total_estimated_cost_cny=total_cost,
                stage_responses=tuple(stage_responses),
            )
        except ValueError as exc:
            last_error = f"strict_schema validation failed: {exc}"

        # 阶段 2：工具调用提取
        stages_tried.append("tool_calling")
        extraction_tool = ToolDefinition(
            name=extraction_tool_name,
            description=f"Extract structured payload conforming strictly to {schema_name}.",
            parameters_schema=json_schema,
        )
        resp2 = await self.invoke(
            _stage_request(extra_tools=[extraction_tool], forward_text_delta=False),
            structured_mode="tool_calling",
            response_schema_name=schema_name,
            response_json_schema=json_schema,
        )
        stage_responses.append(resp2)
        total_cost += resp2.estimated_cost_cny
        matching_call = next(
            (call for call in resp2.tool_calls if call.name == extraction_tool_name),
            resp2.tool_calls[0] if resp2.tool_calls else None,
        )
        if matching_call is not None:
            try:
                parsed2 = validate_model_payload(output_model, matching_call.arguments)
                return StructuredGatewayResponse(
                    parsed=parsed2,
                    degradation_stage="tool_calling",
                    gateway_response=resp2,
                    total_estimated_cost_cny=total_cost,
                    stage_responses=tuple(stage_responses),
                )
            except ValueError as exc:
                last_error = f"tool_calling validation failed: {exc}"
        else:
            last_error = "tool_calling produced no extraction tool call"

        # 阶段 3：受控 JSON 修复重试（单次有界尝试）
        stages_tried.append("json_repair")
        repair_instruction = GatewayMessage(
            role="user",
            content=(
                f"Previous structured output for `{schema_name}` failed validation ({last_error}). "
                "Return ONLY a single valid JSON object matching this exact JSON Schema, with no "
                "extra commentary:\n"
                f"{json.dumps(json_schema, ensure_ascii=False)}"
            ),
        )
        resp3 = await self.invoke(
            _stage_request(extra_messages=[repair_instruction], forward_text_delta=True),
            structured_mode="json_object",
            response_schema_name=schema_name,
            response_json_schema=json_schema,
        )
        stage_responses.append(resp3)
        total_cost += resp3.estimated_cost_cny
        try:
            payload3 = extract_json_object(resp3.content)
            parsed3 = validate_model_payload(output_model, payload3)
            return StructuredGatewayResponse(
                parsed=parsed3,
                degradation_stage="json_repair",
                gateway_response=resp3,
                total_estimated_cost_cny=total_cost,
                stage_responses=tuple(stage_responses),
            )
        except ValueError as exc:
            last_error = f"json_repair validation failed: {exc}"

        raise StructuredOutputDegradationError(
            f"Structured output degradation exhausted for {schema_name} after 3 stages; "
            "caller must Fail-Closed to ApprovalRequest.",
            schema_name=schema_name,
            stages_tried=stages_tried,
            last_error=last_error,
            details={"total_estimated_cost_cny": str(total_cost)},
        )
