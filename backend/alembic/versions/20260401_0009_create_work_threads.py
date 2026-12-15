"""Create work_threads and work_thread_messages tables in public schema.

Revision ID: 20260401_0009
Revises: 20260401_0008
Create Date: 2026-04-01 00:09:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0009"
down_revision: str | Sequence[str] | None = "20260401_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "work_threads",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=True),
        sa.Column("entity_id", sa.String(length=64), nullable=True),
        sa.Column("owner_staff_id", sa.String(length=64), nullable=True),
        sa.Column("assigned_role", sa.String(length=32), nullable=True),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("subtitle", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('Ticket', 'ComplianceReview', 'Copilot')",
            name="ck_work_threads_category",
        ),
        sa.CheckConstraint(
            "assigned_role IS NULL OR assigned_role IN ('CaseSpecialist', 'ComplianceReviewer')",
            name="ck_work_threads_assigned_role",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'resolved', 'auto_closed', 'escalated', "
            "'human_takeover', 'chatting')",
            name="ck_work_threads_status",
        ),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high', 'neutral')",
            name="ck_work_threads_risk_level",
        ),
        sa.ForeignKeyConstraint(
            ["owner_staff_id"],
            ["public.staff_accounts.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_work_threads"),
        schema="public",
    )
    op.create_index(
        "ix_work_threads_entity_id",
        "work_threads",
        ["entity_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_work_threads_owner_staff_id",
        "work_threads",
        ["owner_staff_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_work_threads_entity_type_id",
        "work_threads",
        ["entity_type", "entity_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_work_threads_status_role",
        "work_threads",
        ["status", "assigned_role"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_work_threads_updated_at",
        "work_threads",
        ["updated_at"],
        unique=False,
        schema="public",
    )

    op.create_table(
        "work_thread_messages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=64), nullable=False),
        sa.Column("sender_type", sa.String(length=32), nullable=False),
        sa.Column("sender_name", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("fact_card_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("action_confirm_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "sender_type IN ('user', 'ai', 'incoming', 'system')",
            name="ck_work_thread_messages_sender_type",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["public.work_threads.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_work_thread_messages"),
        schema="public",
    )
    op.create_index(
        "ix_work_thread_messages_thread_id",
        "work_thread_messages",
        ["thread_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_work_thread_messages_thread_created",
        "work_thread_messages",
        ["thread_id", "created_at"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("work_thread_messages", schema="public")
    op.drop_table("work_threads", schema="public")