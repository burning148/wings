"""wings.delivery_and_audit 的只追加写 ACID 幂等仓储（ADR-0004 / ADR-0006）。"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from wings.delivery_and_audit.labels import format_outbound_content
from wings.delivery_and_audit.models import (
    AgentRunTraceRecord,
    AuditEventRecord,
    OutboundMessageRecord,
)
from wings.delivery_and_audit.ops_metrics import (
    HumanOpsTelemetrySummary,
    compute_human_ops_telemetry,
)
from wings.shared import ActorType, IdempotencyKey, OutboundOrigin, PiiRedactor

TraceStatus = Literal["completed", "interrupted", "human_takeover", "failed"]


@dataclass(frozen=True, slots=True)
class VersionAttribution:
    """每条 AgentRunTrace 强制附带的五元组版本归因（ADR-0006）。"""

    git_sha: str
    prompt_version: str
    rule_set_version: str
    model_provider: str
    model_id: str


@dataclass(frozen=True, slots=True)
class SecurityAuditPage:
    """高敏不可变审计事件（AuditEvent）分页检索结果。"""

    items: list[AuditEventRecord]
    total: int
    limit: int
    offset: int


class DeliveryAuditRepository:
    """接收调用方管理的 AsyncSession 以保证单事务 ACID 的只追加写持久化门面。"""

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
        """幂等追加一条携带强制代码级 AI 标识的对外答复（OutboundMessage）。"""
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

    async def find_audit_event_by_idempotency_key(
        self, session: AsyncSession, idempotency_key: IdempotencyKey
    ) -> AuditEventRecord | None:
        """按业务幂等键读取已持久化的审计事件。"""
        return (
            await session.execute(
                select(AuditEventRecord).where(
                    AuditEventRecord.idempotency_key == idempotency_key.storage_key
                )
            )
        ).scalar_one_or_none()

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
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        high_signal_tag: str | None = None,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
        event_id: str | None = None,
    ) -> AuditEventRecord:
        """幂等追加一条已脱敏的不可变审计事件（AuditEvent）。"""
        storage_key = idempotency_key.storage_key
        existing = await self.find_audit_event_by_idempotency_key(session, idempotency_key)
        if existing is not None:
            return existing

        legacy_actor_id = payload.get("actor_staff_id")
        if actor_type is None and isinstance(legacy_actor_id, str) and legacy_actor_id.strip():
            actor_type = ActorType.INTERNAL_STAFF
            actor_id = actor_id or legacy_actor_id.strip()

        redacted_payload = cast(
            dict[str, Any],
            self._redactor.redact_payload(dict(payload), known_names=known_names),
        )
        now = created_at or datetime.now(tz=UTC)
        new_id = (event_id or "").strip() or f"AUD-{uuid.uuid4().hex[:12]}"

        stmt = (
            pg_insert(AuditEventRecord)
            .values(
                id=new_id,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=turn_no,
                event_type=event_type,
                actor_type=actor_type or ActorType.SYSTEM_PIPELINE,
                actor_id=actor_id,
                actor_role=actor_role,
                high_signal_tag=high_signal_tag,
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

    async def append_agent_run_trace_with_status(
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
    ) -> tuple[AgentRunTraceRecord, bool]:
        """幂等追加一条 AgentRunTrace 并返回 `(record, newly_inserted)`。"""
        storage_key = idempotency_key.storage_key
        existing = (
            await session.execute(
                select(AgentRunTraceRecord).where(
                    AgentRunTraceRecord.idempotency_key == storage_key
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False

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
            .returning(AgentRunTraceRecord.id)
        )
        inserted_id = (await session.execute(stmt)).scalar_one_or_none()
        await session.flush()

        record = (
            await session.execute(
                select(AgentRunTraceRecord).where(
                    AgentRunTraceRecord.idempotency_key == storage_key
                )
            )
        ).scalar_one()
        return record, inserted_id is not None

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
        """幂等追加一条携带完整五元组版本归因的已脱敏 AgentRunTrace。"""
        record, _ = await self.append_agent_run_trace_with_status(
            session,
            thread_id=thread_id,
            session_id=session_id,
            entity_type=entity_type,
            entity_id=entity_id,
            turn_no=turn_no,
            status=status,
            failure_reason=failure_reason,
            step_spans=step_spans,
            ttft_ms=ttft_ms,
            total_ms=total_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            estimated_cost_cny=estimated_cost_cny,
            attribution=attribution,
            idempotency_key=idempotency_key,
            known_names=known_names,
            created_at=created_at,
        )
        return record

    async def list_outbound_messages(
        self,
        session: AsyncSession,
        *,
        entity_type: str,
        entity_id: str,
    ) -> list[OutboundMessageRecord]:
        """按时间正序列出指定实体的不可变对外答复（OutboundMessage）。"""
        rows = (
            await session.execute(
                select(OutboundMessageRecord)
                .where(
                    OutboundMessageRecord.entity_type == entity_type,
                    OutboundMessageRecord.entity_id == entity_id,
                )
                .order_by(OutboundMessageRecord.created_at.asc(), OutboundMessageRecord.id.asc())
            )
        ).scalars()
        return list(rows)

    async def get_latest_outbound_message(
        self,
        session: AsyncSession,
        *,
        entity_type: str,
        entity_id: str,
    ) -> OutboundMessageRecord | None:
        """返回指定实体的最新一条对外答复（OutboundMessage），若无则返回 None。"""
        return (
            await session.execute(
                select(OutboundMessageRecord)
                .where(
                    OutboundMessageRecord.entity_type == entity_type,
                    OutboundMessageRecord.entity_id == entity_id,
                )
                .order_by(OutboundMessageRecord.created_at.desc(), OutboundMessageRecord.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def get_outbound_message_by_id(
        self,
        session: AsyncSession,
        message_id: str,
    ) -> OutboundMessageRecord | None:
        """按 ID 查询单条对外答复（OutboundMessage）。"""
        return (
            await session.execute(
                select(OutboundMessageRecord).where(OutboundMessageRecord.id == message_id)
            )
        ).scalar_one_or_none()

    async def list_audit_events(
        self,
        session: AsyncSession,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
    ) -> list[AuditEventRecord]:
        """按时间正序列出指定实体或主体的不可变审计事件。"""
        stmt = select(AuditEventRecord)
        if entity_type is not None:
            stmt = stmt.where(AuditEventRecord.entity_type == entity_type)
        if entity_id is not None:
            stmt = stmt.where(AuditEventRecord.entity_id == entity_id)
        if actor_type is not None:
            stmt = stmt.where(AuditEventRecord.actor_type == actor_type)
        if actor_id is not None:
            stmt = stmt.where(AuditEventRecord.actor_id == actor_id)
        rows = await session.scalars(
            stmt.order_by(AuditEventRecord.created_at.asc(), AuditEventRecord.id.asc())
        )
        return list(rows)

    async def query_security_audit_events(
        self,
        session: AsyncSession,
        *,
        allowed_event_types: Sequence[str],
        category: str | None = None,
        event_type: str | None = None,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> SecurityAuditPage:
        """分页筛选 4 类高敏不可变审计事件（按时间倒序，保留脱敏字段级 Diff）。"""
        safe_limit = max(1, min(limit, 200))
        safe_offset = max(0, offset)
        filters: list[ColumnElement[bool]] = [
            AuditEventRecord.event_type.in_(list(allowed_event_types))
        ]
        if category:
            filters.append(AuditEventRecord.high_signal_tag == category)
        if event_type:
            filters.append(AuditEventRecord.event_type == event_type)
        if actor_staff_id:
            filters.append(AuditEventRecord.actor_type == ActorType.INTERNAL_STAFF)
            filters.append(AuditEventRecord.actor_id == actor_staff_id)
        if actor_type is not None:
            filters.append(AuditEventRecord.actor_type == actor_type)
        if actor_id is not None:
            filters.append(AuditEventRecord.actor_id == actor_id)
        if target_type:
            filters.append(AuditEventRecord.entity_type == target_type)
        if target_id:
            filters.append(AuditEventRecord.entity_id == target_id)
        if since is not None:
            filters.append(AuditEventRecord.created_at >= since)
        if until is not None:
            filters.append(AuditEventRecord.created_at <= until)

        total = int(
            (
                await session.scalar(
                    select(func.count(AuditEventRecord.id)).where(*filters)
                )
            )
            or 0
        )
        rows = list(
            (
                await session.scalars(
                    select(AuditEventRecord)
                    .where(*filters)
                    .order_by(AuditEventRecord.created_at.desc(), AuditEventRecord.id.desc())
                    .offset(safe_offset)
                    .limit(safe_limit)
                )
            ).all()
        )
        return SecurityAuditPage(
            items=rows,
            total=total,
            limit=safe_limit,
            offset=safe_offset,
        )

    async def list_traces(
        self,
        session: AsyncSession,
        *,
        entity_type: str,
        entity_id: str,
    ) -> list[AgentRunTraceRecord]:
        """按时间正序列出指定实体的不可变 AgentRunTrace。"""
        rows = (
            await session.execute(
                select(AgentRunTraceRecord)
                .where(
                    AgentRunTraceRecord.entity_type == entity_type,
                    AgentRunTraceRecord.entity_id == entity_id,
                )
                .order_by(AgentRunTraceRecord.turn_no.asc(), AgentRunTraceRecord.created_at.asc())
            )
        ).scalars()
        return list(rows)

    async def compute_human_ops_telemetry(
        self,
        session: AsyncSession,
        *,
        entity_type: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HumanOpsTelemetrySummary:
        """基于持久化审计事件（AuditEvent）聚合采纳率/修改率、改写差异与 AHT。"""
        stmt = select(AuditEventRecord).order_by(
            AuditEventRecord.created_at.asc(), AuditEventRecord.id.asc()
        )
        if entity_type is not None:
            stmt = stmt.where(AuditEventRecord.entity_type == entity_type)
        if since is not None:
            stmt = stmt.where(AuditEventRecord.created_at >= since)
        if until is not None:
            stmt = stmt.where(AuditEventRecord.created_at <= until)
        events = list((await session.execute(stmt)).scalars())
        return compute_human_ops_telemetry(events)
