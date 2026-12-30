"""创建按拟议动作幂等的只追加台账调整记录。"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260401_0021"
down_revision: str | Sequence[str] | None = "20260401_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ledger_adjustments",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("target_entity_type", sa.String(32), nullable=False),
        sa.Column("target_entity_id", sa.String(64), nullable=False),
        sa.Column("worker_id", sa.String(64), nullable=False),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("site_id", sa.String(64), nullable=False),
        sa.Column("settlement_batch_id", sa.String(64)),
        sa.Column("adjustment_type", sa.String(32), nullable=False),
        sa.Column("delta_hours", sa.Numeric(8, 2)),
        sa.Column("delta_amount_cny", sa.Numeric(12, 2), nullable=False),
        sa.Column("deduction_category", sa.String(64)),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("proposal_id", sa.String(64), nullable=False, unique=True),
        sa.Column("approval_request_id", sa.String(64)),
        sa.Column("source_work_item_type", sa.String(32)),
        sa.Column("source_work_item_id", sa.String(64)),
        sa.Column("source_thread_id", sa.String(128)),
        sa.Column("audit_event_id", sa.String(64)),
        sa.Column("reversal_of_audit_event_id", sa.String(64)),
        sa.Column("reversal_of_adjustment_id", sa.String(64)),
        sa.Column("created_by_staff_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "target_entity_type IN ('ShiftRecord', 'PayoutItem')",
            name="ck_ledger_adjustments_target_entity_type",
        ),
    )
    op.create_index(
        "ix_ledger_adjustments_target",
        "ledger_adjustments",
        ["target_entity_type", "target_entity_id"],
    )
    op.create_index(
        "uq_ledger_adjustments_reversal_audit",
        "ledger_adjustments",
        ["reversal_of_audit_event_id"],
        unique=True,
        postgresql_where=sa.text("reversal_of_audit_event_id IS NOT NULL"),
    )
    op.create_index(
        "uq_ledger_adjustments_reversal_adjustment",
        "ledger_adjustments",
        ["reversal_of_adjustment_id"],
        unique=True,
        postgresql_where=sa.text("reversal_of_adjustment_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("ledger_adjustments")
