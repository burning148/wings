"""新增跨 Worker 运行租约表 active_thread_runs 与事件流表 run_stream_events（ADR-0016）。

Revision ID: 20260401_0014
Revises: 20260401_0013
Create Date: 2026-04-01 00:14:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0014"
down_revision: str | Sequence[str] | None = "20260401_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "active_thread_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=64), nullable=False),
        sa.Column("staff_id", sa.String(length=64), nullable=False),
        sa.Column("user_message_id", sa.String(length=64), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "cancel_requested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reserved_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('reserved', 'running', 'cancelling', 'completed', "
            "'stopped', 'interrupted_by_restart', 'worker_crashed', 'failed')",
            name="ck_active_thread_runs_status",
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_active_thread_runs"),
        schema="public",
    )
    op.create_index(
        "uq_active_thread_runs_active_thread",
        "active_thread_runs",
        ["thread_id"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("status IN ('reserved', 'running', 'cancelling')"),
    )
    op.create_index(
        "ix_active_thread_runs_staff_status",
        "active_thread_runs",
        ["staff_id", "status"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_active_thread_runs_heartbeat_at",
        "active_thread_runs",
        ["heartbeat_at"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_active_thread_runs_finished_at",
        "active_thread_runs",
        ["finished_at"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_active_thread_runs_thread_created",
        "active_thread_runs",
        ["thread_id", "created_at"],
        unique=False,
        schema="public",
    )

    op.create_table(
        "run_stream_events",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("thread_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('thread_created', 'progress', 'interrupt', 'delta', 'done', 'error')",
            name="ck_run_stream_events_event_type",
        ),
        sa.PrimaryKeyConstraint("run_id", "seq", name="pk_run_stream_events"),
        schema="public",
    )
    op.create_index(
        "ix_run_stream_events_thread_created",
        "run_stream_events",
        ["thread_id", "created_at"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_run_stream_events_created_at",
        "run_stream_events",
        ["created_at"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_run_stream_events_created_at",
        table_name="run_stream_events",
        schema="public",
    )
    op.drop_index(
        "ix_run_stream_events_thread_created",
        table_name="run_stream_events",
        schema="public",
    )
    op.drop_table("run_stream_events", schema="public")

    op.drop_index(
        "ix_active_thread_runs_thread_created",
        table_name="active_thread_runs",
        schema="public",
    )
    op.drop_index(
        "ix_active_thread_runs_finished_at",
        table_name="active_thread_runs",
        schema="public",
    )
    op.drop_index(
        "ix_active_thread_runs_heartbeat_at",
        table_name="active_thread_runs",
        schema="public",
    )
    op.drop_index(
        "ix_active_thread_runs_staff_status",
        table_name="active_thread_runs",
        schema="public",
    )
    op.drop_index(
        "uq_active_thread_runs_active_thread",
        table_name="active_thread_runs",
        schema="public",
    )
    op.drop_table("active_thread_runs", schema="public")
