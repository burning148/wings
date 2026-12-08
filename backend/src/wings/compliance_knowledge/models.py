"""SQLAlchemy 2.0 ORM model for versioned ComplianceRule storage in public schema."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class ComplianceKnowledgeBase(DeclarativeBase):
    """Declarative base scoped exclusively to wings.compliance_knowledge."""


class ComplianceRuleRecord(ComplianceKnowledgeBase):
    """Persisted versioned ComplianceRule entry in public.compliance_rules."""

    __tablename__ = "compliance_rules"
    __table_args__ = (
        UniqueConstraint("rule_code", "version", name="uq_compliance_rules_code_version"),
        CheckConstraint(
            "jurisdiction IN ('national', 'SH', 'SZ')",
            name="ck_compliance_rules_jurisdiction",
        ),
        CheckConstraint(
            "min_risk_level IN ('low', 'medium', 'high')",
            name="ck_compliance_rules_min_risk_level",
        ),
        Index(
            "ix_compliance_rules_jurisdiction_category_active",
            "jurisdiction",
            "category",
            "is_active",
        ),
        Index(
            "ix_compliance_rules_searchable_text_trgm",
            "searchable_text",
            postgresql_using="gin",
            postgresql_ops={"searchable_text": "gin_trgm_ops"},
        ),
        {"schema": "public"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    min_risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    citation_title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    rewrite_guidance: Mapped[str] = mapped_column(Text, nullable=False)
    match_patterns: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    search_keywords: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    synonyms: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    numeric_params: Mapped[dict[str, str | int | float | bool]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    searchable_text: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    rule_set_version: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
