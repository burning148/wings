"""平台统一后台作业队列 ORM 模型（public.platform_background_jobs，ADR-0016）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from wings.platform.db import JSONB_VARIANT, WingsOrmBase


class PlatformBackgroundJob(WingsOrmBase):
    """持久化后台作业记录，支持 SKIP LOCKED 无重复抢占、租约心跳与死信治理。"""

    __tablename__ = "platform_background_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'dead_letter')",
            name="ck_platform_background_jobs_status",
        ),
        CheckConstraint(
            "attempts >= 0 AND max_attempts >= 1",
            name="ck_platform_background_jobs_attempts",
        ),
        UniqueConstraint(
            "idempotency_key",
            name="uq_platform_background_jobs_idempotency_key",
        ),
        Index(
            "ix_platform_background_jobs_pending_claim",
            "available_at",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "ix_platform_background_jobs_running_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'running'"),
        ),
        Index("ix_platform_background_jobs_status_type", "status", "job_type"),
        Index("ix_platform_background_jobs_heartbeat_at", "heartbeat_at"),
        Index(
            "ix_platform_background_jobs_ttl_completed",
            "completed_at",
            postgresql_where=text("status = 'completed'"),
        ),
        Index(
            "ix_platform_background_jobs_ttl_dead_letter",
            "dead_lettered_at",
            postgresql_where=text("status = 'dead_letter'"),
        ),
        {"schema": "public"},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(96), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB_VARIANT,
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
