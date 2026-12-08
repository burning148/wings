"""Canonical EvidenceCitation value objects shared across domain modules (ADR-0004 / ADR-0005).

Zero DB and zero LLM imports.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from wings.shared.enums import EvidenceSourceType, EvidenceVerificationStatus

CitationFactValue = str | int | float | bool


class AllowedEvidenceItem(BaseModel):
    """Authoritative evidence anchor returned by prescreen rules or read-only tools."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_type: EvidenceSourceType
    record_id: str = Field(min_length=1)
    verified_facts: dict[str, CitationFactValue] = Field(default_factory=dict)


class EvidenceCitation(BaseModel):
    """Traceable citation supporting a DispositionPlan conclusion (GLOSSARY.md)."""

    model_config = ConfigDict(extra="forbid")

    source_type: EvidenceSourceType
    record_id: str = Field(min_length=1)
    verified_facts: dict[str, CitationFactValue] = Field(default_factory=dict)
    verification_status: EvidenceVerificationStatus = EvidenceVerificationStatus.VERIFIED
