"""在 public Schema 中创建 staff_thread_states 表（员工账号级会话视图状态 / ThreadViewState）。

Revision ID: 20260401_0010
Revises: 20260401_0009
Create Date: 2026-04-01 00:10:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260401_0010"
down_revision: str | Sequence[str] | None = "20260401_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "staff_thread_states",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("staff_id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=64), nullable=False),
        sa.Column("custom_title", sa.String(length=256), nullable=True),
        sa.Column(
            "title_locked",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["staff_id"],
            ["public.staff_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["public.work_threads.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_staff_thread_states"),
        sa.UniqueConstraint(
            "staff_id",
            "thread_id",
            name="uq_staff_thread_states_staff_thread",
        ),
        schema="public",
    )
    op.create_index(
        "ix_staff_thread_states_staff_archived_deleted",
        "staff_thread_states",
        ["staff_id", "archived_at", "deleted_at"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_staff_thread_states_staff_pinned",
        "staff_thread_states",
        ["staff_id", "pinned_at"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_staff_thread_states_thread_id",
        "staff_thread_states",
        ["thread_id"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("staff_thread_states", schema="public")
