"""Create public.compliance_rules table with pg_trgm GIN index for deterministic rule retrieval.

Revision ID: 20260401_0003
Revises: 20260401_0002
Create Date: 2026-04-01 00:03:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0003"
down_revision: str | Sequence[str] | None = "20260401_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "compliance_rules",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("rule_code", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("jurisdiction", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("min_risk_level", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("citation_title", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("rewrite_guidance", sa.Text(), nullable=False),
        sa.Column(
            "match_patterns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "search_keywords",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "synonyms",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "numeric_params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("searchable_text", sa.Text(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("rule_set_version", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jurisdiction IN ('national', 'SH', 'SZ')",
            name="ck_compliance_rules_jurisdiction",
        ),
        sa.CheckConstraint(
            "min_risk_level IN ('low', 'medium', 'high')",
            name="ck_compliance_rules_min_risk_level",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_compliance_rules"),
        sa.UniqueConstraint("rule_code", "version", name="uq_compliance_rules_code_version"),
        schema="public",
    )

    op.create_index(
        "ix_compliance_rules_jurisdiction_category_active",
        "compliance_rules",
        ["jurisdiction", "category", "is_active"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_compliance_rules_searchable_text_trgm",
        "compliance_rules",
        ["searchable_text"],
        unique=False,
        schema="public",
        postgresql_using="gin",
        postgresql_ops={"searchable_text": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index(
        "ix_compliance_rules_searchable_text_trgm",
        table_name="compliance_rules",
        schema="public",
    )
    op.drop_index(
        "ix_compliance_rules_jurisdiction_category_active",
        table_name="compliance_rules",
        schema="public",
    )
    op.drop_table("compliance_rules", schema="public")
