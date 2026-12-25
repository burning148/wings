"""扩宽 staff_accounts.role 与 audit_events.actor_role 至 64 字符以匹配 roles.code 上限。

Revision ID: 20260401_0017
Revises: 20260401_0016
Create Date: 2026-04-01 00:17:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260401_0017"
down_revision: str | Sequence[str] | None = "20260401_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "staff_accounts",
        "role",
        existing_type=sa.String(length=32),
        type_=sa.String(length=64),
        existing_nullable=False,
        schema="public",
    )
    op.alter_column(
        "audit_events",
        "actor_role",
        existing_type=sa.String(length=32),
        type_=sa.String(length=64),
        existing_nullable=True,
        schema="public",
    )


def downgrade() -> None:
    op.alter_column(
        "audit_events",
        "actor_role",
        existing_type=sa.String(length=64),
        type_=sa.String(length=32),
        existing_nullable=True,
        schema="public",
    )
    op.alter_column(
        "staff_accounts",
        "role",
        existing_type=sa.String(length=64),
        type_=sa.String(length=32),
        existing_nullable=False,
        schema="public",
    )
