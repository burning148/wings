"""Unified run metrics accumulation, trace persistence, and OTel span export (ADR-0009)."""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    DeliveryAuditRepository,
    NoOpTelemetryExporter,
    TelemetryExporter,
    TelemetrySpan,
    TraceStatus,
    VersionAttribution,
)
from wings.model_gateway import GatewayResponse, StructuredGatewayResponse
from wings.shared import IdempotencyKey


def _empty_spans() -> list[dict[str, Any]]:
    return []


@dataclass
class RunMetricsAccumulator:
    """Mutable per-run metrics & redacted step spans collected by AgentLoopRunner."""

    ttft_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    estimated_cost_cny: Decimal = Decimal("0")
    last_provider: str = "none"
    last_model_id: str = "deterministic"
    tool_calls_used: int = 0
    step_spans: list[dict[str, Any]] = field(default_factory=_empty_spans)
    started_at_ns: int = field(default_factory=time.time_ns)

    def record_llm_response(
        self,
        step_name: str,
        resp: GatewayResponse,
        start_ns: int,
        end_ns: int,
    ) -> None:
        """Accumulate usage/cost/latency and append an LLM step span."""
        if self.ttft_ms == 0 and resp.ttft_ms > 0:
            self.ttft_ms = resp.ttft_ms
        self.estimated_cost_cny += resp.estimated_cost_cny
        self.input_tokens += resp.usage.input_tokens
        self.output_tokens += resp.usage.output_tokens
        self.cached_input_tokens += resp.usage.cached_input_tokens
        self.last_provider = resp.provider.value
        self.last_model_id = resp.model_id
        self.step_spans.append(
            {
                "name": step_name,
                "status": "ok",
                "start_time_ns": start_ns,
                "end_time_ns": end_ns,
                "provider": resp.provider.value,
                "model_id": resp.model_id,
                "tool_call_count": len(resp.tool_calls),
                "input_tokens": resp.usage.input_tokens,
                "output_tokens": resp.usage.output_tokens,
                "estimated_cost_cny": str(resp.estimated_cost_cny),
            }
        )

    def record_structured_extract(
        self,
        struct_resp: StructuredGatewayResponse[BaseModel],
        start_ns: int,
        end_ns: int,
    ) -> None:
        """Accumulate usage/cost from 3-stage structured output extraction."""
        self.estimated_cost_cny += struct_resp.total_estimated_cost_cny
        for s_resp in struct_resp.stage_responses:
            if self.ttft_ms == 0 and s_resp.ttft_ms > 0:
                self.ttft_ms = s_resp.ttft_ms
            self.input_tokens += s_resp.usage.input_tokens
            self.output_tokens += s_resp.usage.output_tokens
            self.cached_input_tokens += s_resp.usage.cached_input_tokens
            self.last_provider = s_resp.provider.value
            self.last_model_id = s_resp.model_id
        self.step_spans.append(
            {
                "name": "llm_structured_extract",
                "status": "ok",
                "start_time_ns": start_ns,
                "end_time_ns": end_ns,
                "degradation_stage": struct_resp.degradation_stage,
                "estimated_cost_cny": str(struct_resp.total_estimated_cost_cny),
            }
        )

    def record_tool_span(
        self,
        tool_name: str,
        safe_args: Mapping[str, Any],
        *,
        start_ns: int,
        end_ns: int,
        policy_decision: str,
        ok: bool,
        evidence_count: int,
        empty_reason: str | None,
        summary: str,
        snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        """Append a redacted tool execution or policy gate span."""
        span: dict[str, Any] = {
            "name": f"tool:{tool_name}",
            "status": "ok" if ok else "error",
            "start_time_ns": start_ns,
            "end_time_ns": end_ns,
            "policy_decision": policy_decision,
            "args": dict(safe_args),
            "empty_reason": empty_reason,
            "evidence_count": evidence_count,
            "summary": summary,
        }
        if snapshot is not None:
            span["tool_snapshot"] = dict(snapshot)
        self.step_spans.append(span)

    def record_error_span(
        self,
        name: str,
        reason: str,
        *,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        """Append a structured error or circuit-breaker span."""
        now_ns = time.time_ns()
        span: dict[str, Any] = {
            "name": name,
            "status": "error",
            "start_time_ns": now_ns,
            "end_time_ns": now_ns,
            "reason": reason,
        }
        if extra is not None:
            span.update(extra)
        self.step_spans.append(span)

    def elapsed_ms(self) -> int:
        """Return total elapsed wall-clock milliseconds since accumulator creation."""
        return max(int((time.time_ns() - self.started_at_ns) / 1_000_000), 0)


class TraceRecorder:
    """Persist redacted AgentRunTrace to PostgreSQL and export OTel spans."""

    def __init__(
        self,
        *,
        audit_repo: DeliveryAuditRepository | None = None,
        telemetry_exporter: TelemetryExporter | None = None,
    ) -> None:
        self._audit_repo = audit_repo or DeliveryAuditRepository()
        self._telemetry_exporter = telemetry_exporter or NoOpTelemetryExporter()

    async def persist_and_export(
        self,
        session: AsyncSession,
        *,
        thread_id: str,
        session_id: str,
        entity_type: str,
        entity_id: str,
        turn_no: int,
        status: TraceStatus,
        failure_reason: str | None,
        metrics: RunMetricsAccumulator,
        attribution: VersionAttribution,
        idempotency_key: IdempotencyKey,
        known_names: Sequence[str] = (),
    ) -> AgentRunTraceRecord:
        """Append an AgentRunTrace on the caller's session and export redacted OTel spans."""
        total_ms = metrics.elapsed_ms()
        record = await self._audit_repo.append_agent_run_trace(
            session,
            thread_id=thread_id,
            session_id=session_id,
            entity_type=entity_type,
            entity_id=entity_id,
            turn_no=turn_no,
            status=status,
            failure_reason=failure_reason,
            step_spans=metrics.step_spans,
            ttft_ms=metrics.ttft_ms,
            total_ms=total_ms,
            input_tokens=metrics.input_tokens,
            output_tokens=metrics.output_tokens,
            cached_input_tokens=metrics.cached_input_tokens,
            estimated_cost_cny=metrics.estimated_cost_cny,
            attribution=attribution,
            idempotency_key=idempotency_key,
            known_names=known_names,
        )

        trace_id = hashlib.sha256(f"{thread_id}:{turn_no}".encode()).hexdigest()[:32]
        root_span_id = uuid.uuid4().hex[:16]
        root_end_ns = max(time.time_ns(), metrics.started_at_ns)
        otel_spans: list[TelemetrySpan] = [
            TelemetrySpan.create_redacted(
                trace_id=trace_id,
                span_id=root_span_id,
                parent_span_id=None,
                name=f"agent_run:{entity_type}",
                start_time_ns=metrics.started_at_ns,
                end_time_ns=root_end_ns,
                status="error" if status == "failed" else "ok",
                attributes={
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "turn_no": turn_no,
                    "status": status,
                    "model_provider": attribution.model_provider,
                    "model_id": attribution.model_id,
                    "input_tokens": metrics.input_tokens,
                    "output_tokens": metrics.output_tokens,
                },
                known_names=known_names,
            )
        ]
        for raw_span in metrics.step_spans:
            start_ns = int(raw_span.get("start_time_ns", metrics.started_at_ns))
            end_ns = int(raw_span.get("end_time_ns", start_ns))
            span_status = "error" if raw_span.get("status") == "error" else "ok"
            otel_spans.append(
                TelemetrySpan.create_redacted(
                    trace_id=trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    parent_span_id=root_span_id,
                    name=str(raw_span.get("name", "step")),
                    start_time_ns=start_ns,
                    end_time_ns=max(end_ns, start_ns),
                    status=span_status,
                    attributes=raw_span,
                    known_names=known_names,
                )
            )
        await self._telemetry_exporter.export_spans(otel_spans)
        return record
