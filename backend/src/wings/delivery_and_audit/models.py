"""wings.delivery_and_audit 的 SQLAlchemy 2.0 只追加写 ORM 模型（ADR-0006）。

严格依赖 wings.shared 与 SQLAlchemy（零 domain_ledger 或 model_gateway 导入）。
所有表均位于 PostgreSQL `public` Schema 且严格遵循只追加写（Append-Only）约束。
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class DeliveryAuditBase(DeclarativeBase):
    """位于 `public` Schema 中只追加写表的声明式模型基类。"""


_JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class OutboundMessageRecord(DeliveryAuditBase):
    """面向零工或用工企业发出的只追加写正式对外答复（OutboundMessage）。"""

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
    """面向合规与劳资争议存证的只追加写不可变审计事件（AuditEvent）。"""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('internal_staff', 'system_pipeline', 'external_worker', "
            "'external_client')",
            name="ck_audit_events_actor_type",
        ),
        Index("ix_audit_events_entity_turn", "entity_type", "entity_id", "turn_no"),
        Index("ix_audit_events_actor_created_at", "actor_type", "actor_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor_type: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'system_pipeline'")
    )
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    high_signal_tag: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSONB_VARIANT, nullable=False, default=dict)
    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AgentRunTraceRecord(DeliveryAuditBase):
    """携带脱敏步级 Span 与五元组版本归因的只追加写单轮执行轨迹。"""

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

    # 强制版本归因五元组（ADR-0006）
    git_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_set_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)

    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
