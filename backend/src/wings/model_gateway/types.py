"""wings.model_gateway 核心值对象与契约（零数据库依赖）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ModelTier(StrEnum):
    """向业务模块暴露的能力路由层级（严禁直接使用原始模型 ID）。"""

    FAST = "fast"
    STANDARD = "standard"
    REASONING = "reasoning"


class ProviderName(StrEnum):
    """已支持及预留的模型厂商标识符。"""

    DOUBAO_ARK = "doubao_ark"
    GOOGLE_GEMINI = "google_gemini"
    FAKE = "fake"
    # 预留给后续阶段启用的厂商配置槽位（ADR-0002）
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    DEEPSEEK = "deepseek"


RESERVED_PROVIDERS: frozenset[ProviderName] = frozenset(
    {
        ProviderName.OPENAI,
        ProviderName.ANTHROPIC,
        ProviderName.DEEPSEEK,
    }
)


class TimeoutPolicy(BaseModel):
    """每次 LLM 调用强制执行的分段硬超时策略。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connect_seconds: float = Field(default=5.0, gt=0)
    first_token_seconds: float = Field(default=10.0, gt=0)
    total_seconds: float = Field(default=30.0, gt=0)


class TokenUsage(BaseModel):
    """由厂商适配器返回的标准化 Token 用量统计。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ToolDefinition(BaseModel):
    """转发给 LLM 厂商的只读工具规格定义。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    parameters_schema: dict[str, Any] = Field(default_factory=dict)


class ToolCall(BaseModel):
    """LLM 厂商返回的结构化工具调用指令。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


def _empty_tool_calls() -> list[ToolCall]:
    return []


def _empty_tools() -> list[ToolDefinition]:
    return []


def _empty_attempts() -> list[GatewayAttempt]:
    return []


class GatewayMessage(BaseModel):
    """经 ModelGateway 传递的标准化对话消息。"""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=_empty_tool_calls)
    reasoning_content: str | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)


class BudgetStatus(BaseModel):
    """全局日/月预算消耗及预警/熔断器状态快照。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    daily_spent_cny: Decimal
    daily_budget_cny: Decimal
    monthly_spent_cny: Decimal
    monthly_budget_cny: Decimal
    warning_threshold_ratio: Decimal = Decimal("0.80")
    daily_warning: bool = False
    monthly_warning: bool = False
    warning_active: bool = False
    circuit_open: bool = False
    circuit_reason: str | None = None


StructuredMode = Literal["none", "strict_schema", "tool_calling", "json_object"]


class GatewayRequest(BaseModel):
    """面向业务的 LLM 调用请求（严格基于层级路由，不含原始模型 ID）。"""

    model_config = ConfigDict(extra="forbid")

    tier: ModelTier
    messages: list[GatewayMessage] = Field(min_length=1)
    tools: list[ToolDefinition] = Field(default_factory=_empty_tools)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    # 已废弃兼容字段：不再触发单轮/单工单细粒度硬熔断（ADR-0017），保留避免旧调用方报错
    turn_spent_cny: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    ticket_spent_cny: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    metadata: dict[str, Any] = Field(default_factory=dict)
    on_text_delta: Callable[[str], Awaitable[None] | None] | None = Field(
        default=None, exclude=True
    )
    on_reasoning_delta: Callable[[str], Awaitable[None] | None] | None = Field(
        default=None, exclude=True
    )


class ProviderInvocation(BaseModel):
    """跨越 LLMProviderAdapter 接缝的适配器级调用载荷。"""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    model_id: str = Field(min_length=1)
    tier: ModelTier
    messages: list[GatewayMessage] = Field(min_length=1)
    tools: list[ToolDefinition] = Field(default_factory=_empty_tools)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    thinking_enabled: bool | None = None
    structured_mode: StructuredMode = "none"
    response_schema_name: str | None = None
    response_json_schema: dict[str, Any] | None = None
    timeout_policy: TimeoutPolicy = Field(default_factory=TimeoutPolicy)
    metadata: dict[str, Any] = Field(default_factory=dict)
    on_text_delta: Callable[[str], Awaitable[None] | None] | None = Field(
        default=None, exclude=True
    )
    on_reasoning_delta: Callable[[str], Awaitable[None] | None] | None = Field(
        default=None, exclude=True
    )


class ProviderResponse(BaseModel):
    """跨越 LLMProviderAdapter 接缝返回的适配器级标准化输出。"""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    model_id: str
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=_empty_tool_calls)
    reasoning_content: str | None = None
    thought_signature: str | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    ttft_ms: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    structured_payload: dict[str, Any] | None = None


class GatewayAttempt(BaseModel):
    """ModelGateway 内部单次厂商尝试的审计记录。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    model_id: str
    role: Literal["primary", "fallback"]
    succeeded: bool
    error_code: str | None = None
    error_message: str | None = None
    skipped_by_circuit_breaker: bool = False
    circuit_state: str | None = None
    latency_ms: int = Field(default=0, ge=0)
    estimated_cost_cny: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    stripped_thought_signatures: bool = False


class GatewayResponse(BaseModel):
    """面向业务的 LLM 响应，包含标准化用量、成本与回退审计轨迹。"""

    model_config = ConfigDict(extra="forbid")

    tier: ModelTier
    provider: ProviderName
    model_id: str
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=_empty_tool_calls)
    reasoning_content: str | None = None
    thought_signature: str | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)
    usage: TokenUsage
    estimated_cost_cny: Decimal
    pricing_version: str
    routing_version: str
    ttft_ms: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    fallback_used: bool = False
    attempts: list[GatewayAttempt] = Field(default_factory=_empty_attempts)
    budget_status: BudgetStatus
    structured_payload: dict[str, Any] | None = None
