"""Add HITL edited_disposition on approval_requests and high_signal_tag on audit_events.

Revision ID: 20260401_0006
Revises: 20260401_0004
Create Date: 2026-04-01 00:06:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0006"
down_revision: str | Sequence[str] | None = "20260401_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "approval_requests",
        sa.Column(
            "edited_disposition",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        schema="public",
    )
    op.add_column(
        "audit_events",
        sa.Column("high_signal_tag", sa.String(length=64), nullable=True),
        schema="public",
    )
    op.create_index(
        "ix_audit_events_high_signal_tag",
        "audit_events",
        ["high_signal_tag"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_index("ix_audit_events_high_signal_tag", table_name="audit_events", schema="public")
    op.drop_column("audit_events", "high_signal_tag", schema="public")
    op.drop_column("approval_requests", "edited_disposition", schema="public")
