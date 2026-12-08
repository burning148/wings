"""Append-Only ACID idempotent repository for wings.delivery_and_audit (ADR-0004 / ADR-0006)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit.labels import format_outbound_content
from wings.delivery_and_audit.models import (
    AgentRunTraceRecord,
    AuditEventRecord,
    OutboundMessageRecord,
)
from wings.shared import IdempotencyKey, OutboundOrigin, PiiRedactor

TraceStatus = Literal["completed", "interrupted", "human_takeover", "failed"]


@dataclass(frozen=True, slots=True)
class VersionAttribution:
    """Mandatory 5-tuple attribution attached to every AgentRunTrace (ADR-0006)."""

    git_sha: str
    prompt_version: str
    rule_set_version: str
    model_provider: str
    model_id: str


class DeliveryAuditRepository:
    """Append-Only persistence facade accepting caller-managed AsyncSession for single-TX ACID."""

    def __init__(self, *, redactor: PiiRedactor | None = None) -> None:
        self._redactor = redactor or PiiRedactor()

    async def append_outbound_message(
        self,
        session: AsyncSession,
        *,
        entity_type: str,
        entity_id: str,
        turn_no: int,
        origin: OutboundOrigin,
        body: str,
        idempotency_key: IdempotencyKey,
        known_names: Sequence[str] = (),
        amended_from_message_id: str | None = None,
        created_at: datetime | None = None,
    ) -> OutboundMessageRecord:
        """Idempotently append an OutboundMessage with mandatory code-level AI label."""
        storage_key = idempotency_key.storage_key
        existing = (
            await session.execute(
                select(OutboundMessageRecord).where(
                    OutboundMessageRecord.idempotency_key == storage_key
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        formatted_content, label = format_outbound_content(
            body,
            origin=origin,
            known_names=known_names,
        )
        now = created_at or datetime.now(tz=UTC)
        new_id = f"OUT-{uuid.uuid4().hex[:12]}"

        stmt = (
            pg_insert(OutboundMessageRecord)
            .values(
                id=new_id,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=turn_no,
                origin=origin.value,
                ai_label=label,
                content=formatted_content,
                amended_from_message_id=amended_from_message_id,
                idempotency_key=storage_key,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        await session.execute(stmt)
        await session.flush()

        record = (
            await session.execute(
                select(OutboundMessageRecord).where(
                    OutboundMessageRecord.idempotency_key == storage_key
                )
            )
        ).scalar_one()
        return record

    async def append_audit_event(
        self,
        session: AsyncSession,
        *,
        entity_type: str,
        entity_id: str,
        turn_no: int,
        event_type: str,
        actor_role: str | None,
        payload: Mapping[str, Any],
        idempotency_key: IdempotencyKey,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
    ) -> AuditEventRecord:
        """Idempotently append a redacted immutable AuditEvent."""
        storage_key = idempotency_key.storage_key
        existing = (
            await session.execute(
                select(AuditEventRecord).where(AuditEventRecord.idempotency_key == storage_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        redacted_payload = cast(
            dict[str, Any],
            self._redactor.redact_payload(dict(payload), known_names=known_names),
        )
        now = created_at or datetime.now(tz=UTC)
        new_id = f"AUD-{uuid.uuid4().hex[:12]}"

        stmt = (
            pg_insert(AuditEventRecord)
            .values(
                id=new_id,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=turn_no,
                event_type=event_type,
                actor_role=actor_role,
                payload=redacted_payload,
                idempotency_key=storage_key,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        await session.execute(stmt)
        await session.flush()

        record = (
            await session.execute(
                select(AuditEventRecord).where(AuditEventRecord.idempotency_key == storage_key)
            )
        ).scalar_one()
        return record

    async def append_agent_run_trace(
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
        step_spans: Sequence[Mapping[str, Any]],
        ttft_ms: int,
        total_ms: int,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int,
        estimated_cost_cny: Decimal,
        attribution: VersionAttribution,
        idempotency_key: IdempotencyKey,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
    ) -> AgentRunTraceRecord:
        """Idempotently append a redacted AgentRunTrace with full version attribution 5-tuple."""
        storage_key = idempotency_key.storage_key
        existing = (
            await session.execute(
                select(AgentRunTraceRecord).where(
                    AgentRunTraceRecord.idempotency_key == storage_key
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        redacted_spans = cast(
            list[dict[str, Any]],
            self._redactor.redact_payload(
                [dict(span) for span in step_spans],
                known_names=known_names,
            ),
        )
        redacted_failure = (
            self._redactor.redact_text(failure_reason, known_names=known_names)
            if failure_reason is not None
            else None
        )
        now = created_at or datetime.now(tz=UTC)
        new_id = f"TRC-{uuid.uuid4().hex[:12]}"

        stmt = (
            pg_insert(AgentRunTraceRecord)
            .values(
                id=new_id,
                thread_id=thread_id,
                session_id=session_id,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=turn_no,
                status=status,
                failure_reason=redacted_failure,
                step_spans=redacted_spans,
                ttft_ms=max(ttft_ms, 0),
                total_ms=max(total_ms, 0),
                input_tokens=max(input_tokens, 0),
                output_tokens=max(output_tokens, 0),
                cached_input_tokens=max(cached_input_tokens, 0),
                estimated_cost_cny=estimated_cost_cny,
                git_sha=attribution.git_sha,
                prompt_version=attribution.prompt_version,
                rule_set_version=attribution.rule_set_version,
                model_provider=attribution.model_provider,
                model_id=attribution.model_id,
                idempotency_key=storage_key,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        await session.execute(stmt)
        await session.flush()

        record = (
            await session.execute(
                select(AgentRunTraceRecord).where(
                    AgentRunTraceRecord.idempotency_key == storage_key
                )
            )
        ).scalar_one()
        return record
