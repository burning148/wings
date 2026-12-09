"""Delivery and audit module: Append-Only records, mandatory AI labels, OTel, and SpendReader.

Depends strictly on `wings.shared` (enforced by AST module DAG guard).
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
from wings.delivery_and_audit.repository import (
    DeliveryAuditRepository,
    TraceStatus,
    VersionAttribution,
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
    "GUARDRAIL_FAILURE_REASONS",
    "SUBSTANTIAL_EDIT_RATIO_THRESHOLD",
    "AgentRunTraceRecord",
    "AuditEventRecord",
    "DeliveryAuditBase",
    "DeliveryAuditRepository",
    "EditDiffResult",
    "HighSignalCategory",
    "InMemoryTelemetryExporter",
    "NoOpTelemetryExporter",
    "OtlpTelemetryExporter",
    "OutboundMessageRecord",
    "PostgresSpendReader",
    "SpanAttributeValue",
    "TelemetryExporter",
    "TelemetrySpan",
    "TraceStatus",
    "VersionAttribution",
    "compute_edit_diff",
    "compute_failure_mode_key",
    "format_outbound_content",
    "resolve_ai_label",
]
