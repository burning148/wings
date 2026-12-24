"""新增单库 PostgreSQL 轻量频次限流窗口计数表 platform_rate_limit_buckets（ADR-0017）。

Revision ID: 20260401_0016
Revises: 20260401_0015
Create Date: 2026-04-01 00:16:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260401_0016"
down_revision: str | Sequence[str] | None = "20260401_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_rate_limit_buckets",
        sa.Column("bucket_key", sa.String(length=256), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "hit_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "hit_count >= 1",
            name="ck_platform_rate_limit_buckets_hit_count",
        ),
        sa.PrimaryKeyConstraint(
            "bucket_key",
            "window_start",
            name="pk_platform_rate_limit_buckets",
        ),
        schema="public",
    )
    op.create_index(
        "ix_platform_rate_limit_buckets_expires_at",
        "platform_rate_limit_buckets",
        ["expires_at"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_platform_rate_limit_buckets_expires_at",
        table_name="platform_rate_limit_buckets",
        schema="public",
    )
    op.drop_table("platform_rate_limit_buckets", schema="public")
