"""单库 PostgreSQL 轻量频次限流窗口计数表 ORM 模型（ADR-0017）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, PrimaryKeyConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from wings.platform.db import WingsOrmBase


class PlatformRateLimitBucket(WingsOrmBase):
    """持久化固定时间窗口限流计数桶，通过复合主键与原子 upsert 支持多 Worker 无竞态共享。"""

    __tablename__ = "platform_rate_limit_buckets"
    __table_args__ = (
        PrimaryKeyConstraint("bucket_key", "window_start", name="pk_platform_rate_limit_buckets"),
        CheckConstraint("hit_count >= 1", name="ck_platform_rate_limit_buckets_hit_count"),
        Index("ix_platform_rate_limit_buckets_expires_at", "expires_at"),
        {"schema": "public"},
    )

    bucket_key: Mapped[str] = mapped_column(String(256), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
