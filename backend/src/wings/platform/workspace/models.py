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
    """已认证内部员工账号（StaffAccount）凭证，支持多角色与实时会话失效。"""

    __tablename__ = "staff_accounts"
    __table_args__ = (
        CheckConstraint(
            "char_length(btrim(role)) > 0",
            name="ck_staff_accounts_role",
        ),
        CheckConstraint(
            "auth_version >= 1",
            name="ck_staff_accounts_auth_version",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auth_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PermissionRecord(WingsOrmBase):
    """标准原子级功能权限点（Permission）字典表。"""

    __tablename__ = "permissions"
    __table_args__ = (Index("ix_permissions_category", "category"),)

    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RoleRecord(WingsOrmBase):
    """权限角色（Role）表，含内置不可删除角色与自定义角色。"""

    __tablename__ = "roles"
    __table_args__ = (Index("ix_roles_code", "code", unique=True),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RolePermissionRecord(WingsOrmBase):
    """权限角色（Role）与功能权限点（Permission）多对多关联表。"""

    __tablename__ = "role_permissions"
    __table_args__ = (
        PrimaryKeyConstraint("role_id", "permission_code", name="pk_role_permissions"),
    )

    role_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    )
    permission_code: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("permissions.code", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StaffRoleRecord(WingsOrmBase):
    """员工账号（StaffAccount）与权限角色（Role）多对多关联表。"""

    __tablename__ = "staff_roles"
    __table_args__ = (
        PrimaryKeyConstraint("staff_id", "role_id", name="pk_staff_roles"),
        Index("ix_staff_roles_role_id", "role_id"),
    )

    staff_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("staff_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StaffDataScopeRecord(WingsOrmBase):
    """员工账号级数据域范围（DataScope）授权表，支持 all / client / site。"""

    __tablename__ = "staff_data_scopes"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('all', 'client', 'site')",
            name="ck_staff_data_scopes_type",
        ),
        CheckConstraint(
            "(scope_type = 'all' AND client_id IS NULL AND site_id IS NULL) OR "
            "(scope_type = 'client' AND client_id IS NOT NULL AND site_id IS NULL) OR "
            "(scope_type = 'site' AND site_id IS NOT NULL)",
            name="ck_staff_data_scopes_target",
        ),
        Index("ix_staff_data_scopes_staff_id", "staff_id"),
        Index(
            "uq_staff_data_scopes_all",
            "staff_id",
            unique=True,
            postgresql_where=text("scope_type = 'all'"),
        ),
        Index(
            "uq_staff_data_scopes_client",
            "staff_id",
            "client_id",
            unique=True,
            postgresql_where=text("scope_type = 'client'"),
        ),
        Index(
            "uq_staff_data_scopes_site",
            "staff_id",
            "site_id",
            unique=True,
            postgresql_where=text("scope_type = 'site'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    staff_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("staff_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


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
