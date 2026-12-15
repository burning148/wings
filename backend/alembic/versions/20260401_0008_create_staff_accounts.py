"""Create staff_accounts table in public schema for real internal staff authentication.

Revision ID: 20260401_0008
Revises: 20260401_0007
Create Date: 2026-04-01 00:08:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260401_0008"
down_revision: str | Sequence[str] | None = "20260401_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "staff_accounts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=128), nullable=False),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("display_name", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('CaseSpecialist', 'ComplianceReviewer')",
            name="ck_staff_accounts_role",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_staff_accounts"),
        sa.UniqueConstraint("email", name="uq_staff_accounts_email"),
        sa.UniqueConstraint("phone", name="uq_staff_accounts_phone"),
        schema="public",
    )
    op.create_index(
        "ix_staff_accounts_email",
        "staff_accounts",
        ["email"],
        unique=True,
        schema="public",
    )
    op.create_index(
        "ix_staff_accounts_phone",
        "staff_accounts",
        ["phone"],
        unique=True,
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("staff_accounts", schema="public")
