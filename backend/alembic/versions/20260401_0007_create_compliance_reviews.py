"""Create compliance_reviews table in public schema with immutable revision self-FK.

Revision ID: 20260401_0007
Revises: 20260401_0006
Create Date: 2026-04-01 00:07:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0007"
down_revision: str | Sequence[str] | None = "20260401_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "compliance_reviews",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("review_code", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=True),
        sa.Column("review_type", sa.String(length=32), nullable=False),
        sa.Column("target_text_redacted", sa.Text(), nullable=True),
        sa.Column("settlement_batch_code", sa.String(length=64), nullable=True),
        sa.Column("previous_review_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("verdict", sa.String(length=32), nullable=True),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("prescreen_risk_level", sa.String(length=16), nullable=False),
        sa.Column("city_code", sa.String(length=32), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column(
            "latest_prescreen_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "guardrail_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "violations_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("run_claimed_turn_no", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "cumulative_cost_cny",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("is_high_signal", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("high_signal_reason", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "review_type IN ('job_posting', 'management_script', 'settlement_batch')",
            name="ck_compliance_reviews_review_type",
        ),
        sa.CheckConstraint(
            "status IN ('processing', 'pending_approval', 'completed', 'human_takeover')",
            name="ck_compliance_reviews_status",
        ),
        sa.CheckConstraint(
            "verdict IS NULL OR verdict IN ('pass', 'pass_with_edits', 'block')",
            name="ck_compliance_reviews_verdict",
        ),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_compliance_reviews_risk_level",
        ),
        sa.CheckConstraint(
            "prescreen_risk_level IN ('low', 'medium', 'high')",
            name="ck_compliance_reviews_prescreen_risk_level",
        ),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_id"], ["public.sites.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["previous_review_id"],
            ["public.compliance_reviews.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_compliance_reviews"),
        sa.UniqueConstraint("review_code", name="uq_compliance_reviews_review_code"),
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_review_code",
        "compliance_reviews",
        ["review_code"],
        unique=True,
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_client_id",
        "compliance_reviews",
        ["client_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_site_id",
        "compliance_reviews",
        ["site_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_settlement_batch_code",
        "compliance_reviews",
        ["settlement_batch_code"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_previous_review_id",
        "compliance_reviews",
        ["previous_review_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_thread_id",
        "compliance_reviews",
        ["thread_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_compliance_reviews_status_risk",
        "compliance_reviews",
        ["status", "risk_level"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("compliance_reviews", schema="public")
