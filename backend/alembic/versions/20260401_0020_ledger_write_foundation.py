"""为受控台账写入新增版本、更新时间与人工审批拟议动作。"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0020"
down_revision: str | Sequence[str] | None = "20260401_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("clients", "shift_records", "payout_items", "settlement_batches"):
        op.add_column(table, sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
        if table != "clients":
            op.add_column(table, sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
            op.execute(f"UPDATE {table} SET updated_at = created_at")
            op.alter_column(table, "updated_at", nullable=False, server_default=sa.func.now())
    op.add_column(
        "disposition_plans",
        sa.Column("action_proposals", postgresql.JSONB(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "approval_requests",
        sa.Column("high_impact_flags", postgresql.JSONB(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("approval_requests", "high_impact_flags")
    op.drop_column("disposition_plans", "action_proposals")
    for table in ("settlement_batches", "payout_items", "shift_records", "clients"):
        if table != "clients":
            op.drop_column(table, "updated_at")
        op.drop_column(table, "version")
