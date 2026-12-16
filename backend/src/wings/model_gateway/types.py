"""Core value objects and contracts for wings.model_gateway (zero DB dependencies)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ModelTier(StrEnum):
    """Capability routing tiers exposed to business modules (never raw model IDs)."""

    FAST = "fast"
    STANDARD = "standard"
    REASONING = "reasoning"


class ProviderName(StrEnum):
    """Supported and reserved model provider identifiers."""

    DOUBAO_ARK = "doubao_ark"
    GOOGLE_GEMINI = "google_gemini"
    FAKE = "fake"
    # Reserved configuration slots for future activation (ADR-0002)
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
    """Segmented hard timeouts enforced on every single LLM call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connect_seconds: float = Field(default=5.0, gt=0)
    first_token_seconds: float = Field(default=10.0, gt=0)
    total_seconds: float = Field(default=30.0, gt=0)


class TokenUsage(BaseModel):
    """Normalized token accounting returned by provider adapters."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ToolDefinition(BaseModel):
    """Read-only tool specification forwarded to an LLM provider."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    parameters_schema: dict[str, Any] = Field(default_factory=dict)


class ToolCall(BaseModel):
    """Structured tool invocation emitted by an LLM provider."""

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
    """Normalized chat message passed through ModelGateway."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=_empty_tool_calls)
    reasoning_content: str | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)


class BudgetStatus(BaseModel):
    """Snapshot of global daily/monthly budget consumption and warning/breaker state."""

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
    """Business-facing LLM invocation request (strictly tier-based, no raw model IDs)."""

    model_config = ConfigDict(extra="forbid")

    tier: ModelTier
    messages: list[GatewayMessage] = Field(min_length=1)
    tools: list[ToolDefinition] = Field(default_factory=_empty_tools)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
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
    """Adapter-level invocation payload crossing the LLMProviderAdapter seam."""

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
    """Adapter-level normalized output returned across the LLMProviderAdapter seam."""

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
    """Audit record of a single provider attempt inside ModelGateway."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    model_id: str
    role: Literal["primary", "fallback"]
    succeeded: bool
    error_code: str | None = None
    error_message: str | None = None
    latency_ms: int = Field(default=0, ge=0)
    estimated_cost_cny: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    stripped_thought_signatures: bool = False


class GatewayResponse(BaseModel):
    """Business-facing LLM response with normalized usage, cost, and fallback audit trail."""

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
