"""Pluggable TelemetryExporter Protocol Seam (Aux Test Seam #3, ADR-0006).

Guarantees zero raw PII and zero auth-header leakage across No-Op, In-Memory, and OTLP exporters.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

from wings.shared import PiiRedactor

logger = logging.getLogger(__name__)

SpanAttributeValue = str | int | float | bool

_FORBIDDEN_ATTRIBUTE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-demo-access-token",
        "x-api-key",
        "api-key",
        "api_key",
        "cookie",
        "set-cookie",
        "secret",
        "token",
    }
)


def _is_forbidden_key(key: str) -> bool:
    lowered = key.strip().lower()
    if lowered in _FORBIDDEN_ATTRIBUTE_KEYS:
        return True
    return any(
        marker in lowered
        for marker in ("authorization", "api_key", "api-key", "access_token", "cookie", "password")
    )


def _sanitize_attributes(
    attributes: Mapping[str, Any],
    *,
    known_names: Sequence[str] = (),
) -> dict[str, SpanAttributeValue]:
    redactor = PiiRedactor()
    clean: dict[str, SpanAttributeValue] = {}
    for raw_key, raw_val in attributes.items():
        if _is_forbidden_key(raw_key):
            continue
        if isinstance(raw_val, (bool, int, float)):
            clean[raw_key] = raw_val
        elif isinstance(raw_val, str):
            clean[raw_key] = redactor.redact_text(raw_val, known_names=known_names)
        elif raw_val is not None:
            clean[raw_key] = redactor.redact_text(str(raw_val), known_names=known_names)
    return clean


class TelemetrySpan(BaseModel):
    """Immutable, PII-redacted, auth-stripped OTel-compatible span record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    trace_id: str = Field(min_length=16, max_length=64)
    span_id: str = Field(min_length=8, max_length=32)
    parent_span_id: str | None = None
    name: str = Field(min_length=1)
    start_time_ns: int = Field(ge=0)
    end_time_ns: int = Field(ge=0)
    status: Literal["ok", "error"] = "ok"
    attributes: dict[str, SpanAttributeValue] = Field(default_factory=dict)

    @classmethod
    def create_redacted(
        cls,
        *,
        trace_id: str,
        span_id: str,
        parent_span_id: str | None,
        name: str,
        start_time_ns: int,
        end_time_ns: int,
        status: Literal["ok", "error"] = "ok",
        attributes: Mapping[str, Any] | None = None,
        known_names: Sequence[str] = (),
    ) -> TelemetrySpan:
        """Build a TelemetrySpan after stripping auth keys and redacting strong PII."""
        attr_map: Mapping[str, Any] = attributes if attributes is not None else {}
        return cls(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            name=name,
            start_time_ns=start_time_ns,
            end_time_ns=max(end_time_ns, start_time_ns),
            status=status,
            attributes=_sanitize_attributes(attr_map, known_names=known_names),
        )


class TelemetryExporter(Protocol):
    """Aux Test Seam #3: pluggable OTel span exporter."""

    async def export_spans(self, spans: Sequence[TelemetrySpan]) -> None: ...


class NoOpTelemetryExporter:
    """Default zero-overhead telemetry exporter when OTLP observability is disabled."""

    async def export_spans(self, spans: Sequence[TelemetrySpan]) -> None:
        del spans


class InMemoryTelemetryExporter:
    """In-memory span collector for deterministic verification of redacted spans & 5-tuple."""

    def __init__(self) -> None:
        self.exported_spans: list[TelemetrySpan] = []

    async def export_spans(self, spans: Sequence[TelemetrySpan]) -> None:
        self.exported_spans.extend(spans)

    def clear(self) -> None:
        self.exported_spans.clear()


def _to_otlp_attribute(key: str, value: SpanAttributeValue) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": value}}


class OtlpTelemetryExporter:
    """Standard OTLP/HTTP JSON exporter targeting Arize Phoenix or Langfuse (zero auth capture)."""

    def __init__(
        self,
        *,
        endpoint: str,
        service_name: str = "wings-agent-platform",
        timeout_seconds: float = 3.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        trimmed = endpoint.rstrip("/")
        self._traces_url = trimmed if trimmed.endswith("/v1/traces") else f"{trimmed}/v1/traces"
        self._service_name = service_name
        self._timeout_seconds = timeout_seconds
        self._http_client = http_client

    def build_otlp_payload(self, spans: Sequence[TelemetrySpan]) -> dict[str, Any]:
        """Serialize redacted TelemetrySpans into standard OTLP/HTTP JSON resourceSpans."""
        otlp_spans: list[dict[str, Any]] = []
        for span in spans:
            safe_attrs = _sanitize_attributes(span.attributes)
            entry: dict[str, Any] = {
                "traceId": span.trace_id,
                "spanId": span.span_id,
                "name": span.name,
                "kind": 1,
                "startTimeUnixNano": str(span.start_time_ns),
                "endTimeUnixNano": str(span.end_time_ns),
                "attributes": [_to_otlp_attribute(k, v) for k, v in sorted(safe_attrs.items())],
                "status": {"code": 1 if span.status == "ok" else 2},
            }
            if span.parent_span_id is not None:
                entry["parentSpanId"] = span.parent_span_id
            otlp_spans.append(entry)

        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [_to_otlp_attribute("service.name", self._service_name)]
                    },
                    "scopeSpans": [
                        {
                            "scope": {"name": "wings.delivery_and_audit", "version": "0.1.0"},
                            "spans": otlp_spans,
                        }
                    ],
                }
            ]
        }

    async def export_spans(self, spans: Sequence[TelemetrySpan]) -> None:
        """Best-effort async export so observability outages never disrupt business flows."""
        if not spans:
            return
        payload = self.build_otlp_payload(spans)
        headers = {"Content-Type": "application/json"}
        try:
            if self._http_client is not None:
                await self._http_client.post(
                    self._traces_url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    await client.post(self._traces_url, json=payload, headers=headers)
        except Exception as exc:
            logger.warning("OTLP telemetry export failed (non-fatal): %s", exc)
