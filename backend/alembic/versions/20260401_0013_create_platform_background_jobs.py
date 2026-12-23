"""在 public Schema 创建统一后台作业队列表 platform_background_jobs（ADR-0016）。

Revision ID: 20260401_0013
Revises: 20260401_0012
Create Date: 2026-04-01 00:13:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0013"
down_revision: str | Sequence[str] | None = "20260401_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_background_jobs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("job_type", sa.String(length=96), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'dead_letter')",
            name="ck_platform_background_jobs_status",
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND max_attempts >= 1",
            name="ck_platform_background_jobs_attempts",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_background_jobs"),
        sa.UniqueConstraint(
            "idempotency_key",
            name="uq_platform_background_jobs_idempotency_key",
        ),
        schema="public",
    )

    op.create_index(
        "ix_platform_background_jobs_pending_claim",
        "platform_background_jobs",
        ["available_at", "created_at"],
        schema="public",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_platform_background_jobs_running_lease",
        "platform_background_jobs",
        ["lease_expires_at"],
        schema="public",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "ix_platform_background_jobs_status_type",
        "platform_background_jobs",
        ["status", "job_type"],
        schema="public",
    )
    op.create_index(
        "ix_platform_background_jobs_heartbeat_at",
        "platform_background_jobs",
        ["heartbeat_at"],
        schema="public",
    )
    op.create_index(
        "ix_platform_background_jobs_ttl_completed",
        "platform_background_jobs",
        ["completed_at"],
        schema="public",
        postgresql_where=sa.text("status = 'completed'"),
    )
    op.create_index(
        "ix_platform_background_jobs_ttl_dead_letter",
        "platform_background_jobs",
        ["dead_lettered_at"],
        schema="public",
        postgresql_where=sa.text("status = 'dead_letter'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_platform_background_jobs_ttl_dead_letter",
        table_name="platform_background_jobs",
        schema="public",
    )
    op.drop_index(
        "ix_platform_background_jobs_ttl_completed",
        table_name="platform_background_jobs",
        schema="public",
    )
    op.drop_index(
        "ix_platform_background_jobs_heartbeat_at",
        table_name="platform_background_jobs",
        schema="public",
    )
    op.drop_index(
        "ix_platform_background_jobs_status_type",
        table_name="platform_background_jobs",
        schema="public",
    )
    op.drop_index(
        "ix_platform_background_jobs_running_lease",
        table_name="platform_background_jobs",
        schema="public",
    )
    op.drop_index(
        "ix_platform_background_jobs_pending_claim",
        table_name="platform_background_jobs",
        schema="public",
    )
    op.drop_table("platform_background_jobs", schema="public")
