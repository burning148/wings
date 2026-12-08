"""In-process multi-model gateway with native provider adapters and budget fuses.

Zero DB imports; reads global spend through injected SpendReader Protocol.
"""

from wings.model_gateway.adapters import (
    DoubaoArkAdapter,
    FakeLLMProviderAdapter,
    GeminiNativeAdapter,
    LLMProviderAdapter,
    ScriptedError,
    ScriptedOutcome,
    ScriptedResponse,
)
from wings.model_gateway.budget import (
    BudgetGuard,
    BudgetPolicy,
    InMemorySpendReader,
    SpendReader,
)
from wings.model_gateway.config import (
    GatewayValidationReport,
    ModelGatewaySettings,
    ProviderEndpointConfig,
    RouteSlot,
    RoutingConfig,
    TierRoute,
    load_routing_config,
    validate_gateway_configuration,
)
from wings.model_gateway.errors import (
    BudgetCircuitOpenError,
    ProviderCallError,
    ProviderTimeoutError,
    StructuredOutputDegradationError,
)
from wings.model_gateway.gateway import ModelGateway
from wings.model_gateway.pricing import ModelPrice, PricingCatalog, load_pricing_catalog
from wings.model_gateway.sanitization import strip_provider_thought_signatures
from wings.model_gateway.structured import DegradationStage, StructuredGatewayResponse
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
    ProviderResponse,
    TimeoutPolicy,
    TokenUsage,
    ToolCall,
    ToolDefinition,
)

__all__ = [
    "RESERVED_PROVIDERS",
    "BudgetCircuitOpenError",
    "BudgetGuard",
    "BudgetPolicy",
    "BudgetStatus",
    "DegradationStage",
    "DoubaoArkAdapter",
    "FakeLLMProviderAdapter",
    "GatewayAttempt",
    "GatewayMessage",
    "GatewayRequest",
    "GatewayResponse",
    "GatewayValidationReport",
    "GeminiNativeAdapter",
    "InMemorySpendReader",
    "LLMProviderAdapter",
    "ModelGateway",
    "ModelGatewaySettings",
    "ModelPrice",
    "ModelTier",
    "PricingCatalog",
    "ProviderCallError",
    "ProviderEndpointConfig",
    "ProviderInvocation",
    "ProviderName",
    "ProviderResponse",
    "ProviderTimeoutError",
    "RouteSlot",
    "RoutingConfig",
    "ScriptedError",
    "ScriptedOutcome",
    "ScriptedResponse",
    "SpendReader",
    "StructuredGatewayResponse",
    "StructuredOutputDegradationError",
    "TierRoute",
    "TimeoutPolicy",
    "TokenUsage",
    "ToolCall",
    "ToolDefinition",
    "load_pricing_catalog",
    "load_routing_config",
    "strip_provider_thought_signatures",
    "validate_gateway_configuration",
]
