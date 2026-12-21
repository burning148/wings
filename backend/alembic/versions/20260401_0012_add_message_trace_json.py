"""在 public.work_thread_messages 表新增脱敏执行轨迹字段 trace_json（JSONB）。

Revision ID: 20260401_0012
Revises: 20260401_0011
Create Date: 2026-04-01 00:12:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0012"
down_revision: str | Sequence[str] | None = "20260401_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "work_thread_messages",
        sa.Column("trace_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("work_thread_messages", "trace_json", schema="public")
