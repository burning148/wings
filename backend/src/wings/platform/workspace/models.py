"""平台工作空间 ORM 模型（员工账号、工作会话、会话消息与视图状态）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wings.platform.db import JSONB_VARIANT, WingsOrmBase


class StaffAccount(WingsOrmBase):
    """绑定到固定 ActorRole 的已认证内部员工账号凭证。"""

    __tablename__ = "staff_accounts"
    __table_args__ = (
        CheckConstraint(
            "role IN ('CaseSpecialist', 'ComplianceReviewer')",
            name="ck_staff_accounts_role",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WorkThread(WingsOrmBase):
    """统一的内部工作空间对话台账（工作会话 / `WorkThread`）。"""

    __tablename__ = "work_threads"
    __table_args__ = (
        CheckConstraint(
            "category IN ('Ticket', 'ComplianceReview', 'Copilot')",
            name="ck_work_threads_category",
        ),
        CheckConstraint(
            "assigned_role IS NULL OR assigned_role IN ('CaseSpecialist', 'ComplianceReviewer')",
            name="ck_work_threads_assigned_role",
        ),
        CheckConstraint(
            "status IN ('pending', 'resolved', 'auto_closed', 'escalated', "
            "'human_takeover', 'chatting')",
            name="ck_work_threads_status",
        ),
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high', 'neutral')",
            name="ck_work_threads_risk_level",
        ),
        Index("ix_work_threads_entity_type_id", "entity_type", "entity_id"),
        Index("ix_work_threads_status_role", "status", "assigned_role"),
        Index("ix_work_threads_updated_at", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    owner_staff_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("staff_accounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    assigned_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    subtitle: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="chatting")
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="neutral")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    messages: Mapped[list[WorkThreadMessage]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
    )


class WorkThreadMessage(WingsOrmBase):
    """工作会话（WorkThread）对话中的单条消息轮次。"""

    __tablename__ = "work_thread_messages"
    __table_args__ = (
        CheckConstraint(
            "sender_type IN ('user', 'ai', 'incoming', 'system')",
            name="ck_work_thread_messages_sender_type",
        ),
        Index("ix_work_thread_messages_thread_created", "thread_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("work_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sender_name: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    fact_card_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB_VARIANT, nullable=True)
    evidence_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB_VARIANT, nullable=True
    )
    action_confirm_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB_VARIANT, nullable=True
    )
    trace_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB_VARIANT, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    thread: Mapped[WorkThread] = relationship(back_populates="messages")


class StaffThreadState(WingsOrmBase):
    """员工账号级会话视图状态（ThreadViewState），按 `(staff_id, thread_id)` 隔离。"""

    __tablename__ = "staff_thread_states"
    __table_args__ = (
        UniqueConstraint(
            "staff_id",
            "thread_id",
            name="uq_staff_thread_states_staff_thread",
        ),
        Index(
            "ix_staff_thread_states_staff_archived_deleted",
            "staff_id",
            "archived_at",
            "deleted_at",
        ),
        Index("ix_staff_thread_states_staff_pinned", "staff_id", "pinned_at"),
        Index("ix_staff_thread_states_thread_id", "thread_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    staff_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("staff_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    thread_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("work_threads.id", ondelete="CASCADE"),
        nullable=False,
    )
    custom_title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    title_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ActiveThreadRunRecord(WingsOrmBase):
    """跨 Worker 工作会话运行租约表（`public.active_thread_runs`，ADR-0016）。"""

    __tablename__ = "active_thread_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('reserved', 'running', 'cancelling', 'completed', "
            "'stopped', 'interrupted_by_restart', 'worker_crashed', 'failed')",
            name="ck_active_thread_runs_status",
        ),
        Index(
            "uq_active_thread_runs_active_thread",
            "thread_id",
            unique=True,
            postgresql_where=text("status IN ('reserved', 'running', 'cancelling')"),
        ),
        Index("ix_active_thread_runs_staff_status", "staff_id", "status"),
        Index("ix_active_thread_runs_heartbeat_at", "heartbeat_at"),
        Index("ix_active_thread_runs_finished_at", "finished_at"),
        Index("ix_active_thread_runs_thread_created", "thread_id", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    staff_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    worker_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB_VARIANT, nullable=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reserved_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunStreamEventRecord(WingsOrmBase):
    """跨 Worker 持久化运行事件表（`public.run_stream_events`，ADR-0016）。"""

    __tablename__ = "run_stream_events"
    __table_args__ = (
        PrimaryKeyConstraint("run_id", "seq", name="pk_run_stream_events"),
        CheckConstraint(
            "event_type IN ('thread_created', 'progress', 'interrupt', 'delta', 'done', 'error')",
            name="ck_run_stream_events_event_type",
        ),
        Index("ix_run_stream_events_thread_created", "thread_id", "created_at"),
        Index("ix_run_stream_events_created_at", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB_VARIANT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
