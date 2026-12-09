"""SQLAlchemy 2.0 Append-Only ORM models for wings.delivery_and_audit (ADR-0006).

Depends strictly on wings.shared and SQLAlchemy (ZERO imports of domain_ledger or model_gateway).
All tables reside in PostgreSQL `public` schema and are strictly Append-Only.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class DeliveryAuditBase(DeclarativeBase):
    """Declarative base for delivery_and_audit Append-Only tables in `public` schema."""


_JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class OutboundMessageRecord(DeliveryAuditBase):
    """Append-Only formal communication delivered to Worker/Client (`OutboundMessage`)."""

    __tablename__ = "outbound_messages"
    __table_args__ = (
        CheckConstraint(
            "origin IN ('ai_auto', 'ai_approved', 'ai_edited_approved', "
            "'human_takeover', 'human_amend')",
            name="ck_outbound_messages_origin",
        ),
        Index("ix_outbound_messages_entity_turn", "entity_type", "entity_id", "turn_no"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    ai_label: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    amended_from_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditEventRecord(DeliveryAuditBase):
    """Append-Only immutable compliance & dispute evidence trail (`AuditEvent`)."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_entity_turn", "entity_type", "entity_id", "turn_no"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    high_signal_tag: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSONB_VARIANT, nullable=False, default=dict)
    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AgentRunTraceRecord(DeliveryAuditBase):
    """Append-Only single-turn execution trace with redacted spans & 5-tuple attribution."""

    __tablename__ = "agent_run_traces"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'interrupted', 'human_takeover', 'failed')",
            name="ck_agent_run_traces_status",
        ),
        Index("ix_agent_run_traces_entity_turn", "entity_type", "entity_id", "turn_no"),
        Index("ix_agent_run_traces_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    failure_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)

    step_spans: Mapped[list[dict[str, Any]]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    ttft_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_cny: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )

    # Mandatory version attribution 5-tuple (ADR-0006)
    git_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_set_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)

    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
