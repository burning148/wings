"""交付与审计模块：只追加写记录、强制 AI 显式标识、OTel 遥测与 SpendReader。

严格依赖 `wings.shared`（由 AST 模块依赖有向无环图守卫强制约束）。
"""

from wings.delivery_and_audit.diff import (
    GUARDRAIL_FAILURE_REASONS,
    SUBSTANTIAL_EDIT_RATIO_THRESHOLD,
    EditDiffResult,
    HighSignalCategory,
    compute_edit_diff,
    compute_failure_mode_key,
)
from wings.delivery_and_audit.labels import (
    AI_ORIGIN_LABELS,
    format_outbound_content,
    resolve_ai_label,
)
from wings.delivery_and_audit.models import (
    AgentRunTraceRecord,
    AuditEventRecord,
    DeliveryAuditBase,
    OutboundMessageRecord,
)
from wings.delivery_and_audit.ops_metrics import (
    HumanOpsTelemetrySummary,
    RoleOpsTelemetry,
    compute_human_ops_telemetry,
)
from wings.delivery_and_audit.repository import (
    DeliveryAuditRepository,
    SecurityAuditPage,
    TraceStatus,
    VersionAttribution,
)
from wings.delivery_and_audit.sandbox_reset import reset_sandbox_audit_and_traces
from wings.delivery_and_audit.security_audit import (
    EVENT_SECURITY_ACCESS_DENIED,
    EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED,
    EVENT_SECURITY_BULK_QUERY,
    EVENT_SECURITY_PERMISSION_CHANGED,
    SECURITY_AUDIT_EVENT_TYPES,
    SecurityAuditCategory,
    SecurityAuditService,
    compute_field_diff,
    security_audit_logger,
)
from wings.delivery_and_audit.spend_reader import PostgresSpendReader
from wings.delivery_and_audit.telemetry import (
    InMemoryTelemetryExporter,
    NoOpTelemetryExporter,
    OtlpTelemetryExporter,
    SpanAttributeValue,
    TelemetryExporter,
    TelemetrySpan,
)

__all__ = [
    "AI_ORIGIN_LABELS",
    "EVENT_SECURITY_ACCESS_DENIED",
    "EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED",
    "EVENT_SECURITY_BULK_QUERY",
    "EVENT_SECURITY_PERMISSION_CHANGED",
    "GUARDRAIL_FAILURE_REASONS",
    "SECURITY_AUDIT_EVENT_TYPES",
    "SUBSTANTIAL_EDIT_RATIO_THRESHOLD",
    "AgentRunTraceRecord",
    "AuditEventRecord",
    "DeliveryAuditBase",
    "DeliveryAuditRepository",
    "EditDiffResult",
    "HighSignalCategory",
    "HumanOpsTelemetrySummary",
    "InMemoryTelemetryExporter",
    "NoOpTelemetryExporter",
    "OtlpTelemetryExporter",
    "OutboundMessageRecord",
    "PostgresSpendReader",
    "RoleOpsTelemetry",
    "SecurityAuditCategory",
    "SecurityAuditPage",
    "SecurityAuditService",
    "SpanAttributeValue",
    "TelemetryExporter",
    "TelemetrySpan",
    "TraceStatus",
    "VersionAttribution",
    "compute_edit_diff",
    "compute_failure_mode_key",
    "compute_field_diff",
    "compute_human_ops_telemetry",
    "format_outbound_content",
    "reset_sandbox_audit_and_traces",
    "resolve_ai_label",
    "security_audit_logger",
]
