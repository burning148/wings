"""Domain schemas and value objects for wings.compliance_knowledge."""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from wings.shared import (
    EvidenceSourceType,
    EvidenceVerificationStatus,
    RiskLevel,
)

ScalarFactValue = str | int | float | bool
SupportedJurisdiction = Literal["national", "SH", "SZ"]
SearchEmptyReason = Literal["unsupported_jurisdiction", "no_matching_rule"]

SUPPORTED_CITIES: dict[str, str] = {
    "SH": "上海市",
    "SZ": "深圳市",
}

_JURISDICTION_ALIASES: dict[str, SupportedJurisdiction] = {
    "national": "national",
    "cn": "national",
    "全国": "national",
    "国家": "national",
    "sh": "SH",
    "shanghai": "SH",
    "上海": "SH",
    "上海市": "SH",
    "沪": "SH",
    "sz": "SZ",
    "shenzhen": "SZ",
    "深圳": "SZ",
    "深圳市": "SZ",
}


class RuleCategory(StrEnum):
    """Canonical ComplianceRule categories aligned with Phase 1 domain scope."""

    LABOR_RELATIONSHIP = "labor_relationship"
    EMPLOYMENT_DISCRIMINATION = "employment_discrimination"
    ILLEGAL_FEES = "illegal_fees"
    WORK_INJURY = "work_injury"
    WAGE_DISPUTE = "wage_dispute"
    DISPUTE_ESCALATION = "dispute_escalation"
    TAX_COMPLIANCE = "tax_compliance"
    MINIMUM_WAGE = "minimum_wage"
    OVERTIME_AND_REST = "overtime_and_rest"
    PAYOUT_DEDUCTION = "payout_deduction"
    PRIVACY_AND_AI = "privacy_and_ai"


def normalize_jurisdiction(raw_city_code: str | None) -> SupportedJurisdiction | None:
    """Normalize supported jurisdiction aliases; return None when raw input is empty/None.

    Raises ValueError for explicitly supplied unsupported jurisdictions so callers can
    enforce Fail-Closed (`unsupported_jurisdiction`).
    """
    if raw_city_code is None:
        return None
    cleaned = raw_city_code.strip()
    if not cleaned:
        return None
    normalized = _JURISDICTION_ALIASES.get(cleaned.lower())
    if normalized is None:
        normalized = _JURISDICTION_ALIASES.get(cleaned)
    if normalized is None:
        raise ValueError(f"Unsupported jurisdiction: {cleaned}")
    return normalized


class MatchPatternsSpec(BaseModel):
    """Deterministic keyword and regex matching configuration for a ComplianceRule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    keywords: list[str] = Field(default_factory=list)
    regex: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)

    @field_validator("regex")
    @classmethod
    def _validate_regex_compiles(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid regex pattern '{pattern}': {exc}") from exc
        return patterns


class ComplianceRuleSpec(BaseModel):
    """Validated Git-versioned ComplianceRule declaration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_code: str = Field(min_length=3, max_length=64)
    version: str = Field(min_length=2, max_length=32)
    jurisdiction: SupportedJurisdiction
    category: RuleCategory
    min_risk_level: RiskLevel
    title: str = Field(min_length=2, max_length=200)
    citation_title: str = Field(min_length=2, max_length=255)
    summary: str = Field(min_length=4, max_length=600)
    rewrite_guidance: str = Field(min_length=4, max_length=1000)
    effective_from: date
    effective_to: date | None = None
    match_patterns: MatchPatternsSpec = Field(default_factory=MatchPatternsSpec)
    search_keywords: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)
    numeric_params: dict[str, ScalarFactValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_dates(self) -> ComplianceRuleSpec:
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if "@" in self.rule_code or "@" in self.version:
            raise ValueError("rule_code and version must not contain '@'")
        return self

    @property
    def rule_ref(self) -> str:
        """Canonical EvidenceCitation record_id format: RULE_CODE@version."""
        return f"{self.rule_code}@{self.version}"

    def build_searchable_text(self) -> str:
        """Build space-delimited searchable text optimized for PostgreSQL pg_trgm GIN."""
        jurisdiction_terms = (
            ["全国", "国家", "national"]
            if self.jurisdiction == "national"
            else [self.jurisdiction, SUPPORTED_CITIES[self.jurisdiction]]
        )
        parts: list[str] = [
            self.rule_code,
            self.rule_ref,
            self.category.value,
            *jurisdiction_terms,
            self.title,
            self.citation_title,
            *self.search_keywords,
            *self.synonyms,
            *self.match_patterns.keywords,
            self.summary,
            self.rewrite_guidance,
        ]
        # Deduplicate empty tokens while preserving deterministic order
        return " ".join(token.strip() for token in parts if token and token.strip())


class ComplianceRuleCatalog(BaseModel):
    """Aggregated validated catalog loaded from config/compliance_rules/."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    catalog_version: str
    rule_set_version: str
    rules: list[ComplianceRuleSpec]


class EvidenceIndexEntry(BaseModel):
    """Unified EvidenceCitation envelope entry returned by deterministic tools and prescreen."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_type: Literal[EvidenceSourceType.COMPLIANCE_RULE] = EvidenceSourceType.COMPLIANCE_RULE
    record_id: str
    verified_facts: dict[str, ScalarFactValue]


class ComplianceRuleView(BaseModel):
    """Read-only authoritative view of a persisted ComplianceRule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_code: str
    version: str
    rule_ref: str
    jurisdiction: SupportedJurisdiction
    category: str
    min_risk_level: RiskLevel
    title: str
    citation_title: str
    summary: str
    rewrite_guidance: str
    search_keywords: list[str]
    synonyms: list[str]
    numeric_params: dict[str, ScalarFactValue]
    effective_from: date
    effective_to: date | None
    is_active: bool
    rule_set_version: str

    def to_verified_facts(self) -> dict[str, ScalarFactValue]:
        """Return flat scalar facts used for EvidenceCitation and deterministic verification."""
        facts: dict[str, ScalarFactValue] = {
            "rule_code": self.rule_code,
            "version": self.version,
            "jurisdiction": self.jurisdiction,
            "category": self.category,
            "min_risk_level": self.min_risk_level.value,
            "citation_title": self.citation_title,
            "title": self.title,
        }
        for key, value in self.numeric_params.items():
            facts[key] = value
        return facts

    def to_evidence_entry(self) -> EvidenceIndexEntry:
        """Build a pre-injectable EvidenceIndexEntry for this ComplianceRule."""
        return EvidenceIndexEntry(
            source_type=EvidenceSourceType.COMPLIANCE_RULE,
            record_id=self.rule_ref,
            verified_facts=self.to_verified_facts(),
        )


class SyncResult(BaseModel):
    """Summary of an idempotent ComplianceRule catalog synchronization."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_set_version: str
    total_loaded: int
    inserted: int
    updated: int
    deactivated: int


class PrescreenMatchItem(BaseModel):
    """Single ComplianceRule hit from deterministic prescreen matching."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_code: str
    version: str
    rule_ref: str
    jurisdiction: SupportedJurisdiction
    category: str
    min_risk_level: RiskLevel
    title: str
    citation_title: str
    summary: str
    rewrite_guidance: str
    matched_triggers: list[str]
    numeric_params: dict[str, ScalarFactValue]


class PrescreenMatchResult(BaseModel):
    """Output of deterministic prescreen matching with forced RiskLevel floor and citations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    matched_rules: list[PrescreenMatchItem]
    risk_floor: RiskLevel
    evidence_index: list[EvidenceIndexEntry]
    rule_set_version: str


class RuleSearchHit(BaseModel):
    """Ranked ComplianceRule hit returned inside search_compliance_rules data payload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_ref: str
    rule_code: str
    version: str
    jurisdiction: SupportedJurisdiction
    category: str
    min_risk_level: RiskLevel
    title: str
    citation_title: str
    summary: str
    rewrite_guidance: str
    numeric_params: dict[str, ScalarFactValue]
    score: float


class RuleSearchResult(BaseModel):
    """Unified read-only tool envelope returned by search_compliance_rules."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: Literal["search_compliance_rules"] = "search_compliance_rules"
    as_of: str
    data: list[RuleSearchHit]
    empty_reason: SearchEmptyReason | None = None
    evidence_index: list[EvidenceIndexEntry]
    rule_set_version: str


class FieldMismatch(BaseModel):
    """Single mismatched field detail during deterministic citation verification."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expected: ScalarFactValue | None
    claimed: ScalarFactValue | None
    reason: str


class CitationVerificationResult(BaseModel):
    """Outcome of deterministic rule_code@version and numeric-parameter verification."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_ref: str
    status: EvidenceVerificationStatus
    exists: bool
    mismatched_fields: dict[str, FieldMismatch] = Field(default_factory=dict)
    verified_facts: dict[str, ScalarFactValue] = Field(default_factory=dict)
    detail: str


class CityParametersSummary(BaseModel):
    """Aggregated active municipal labor parameters for a supported city (SH / SZ)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    city_code: Literal["SH", "SZ"]
    city_name: str
    rule_set_version: str
    parameters: dict[str, ScalarFactValue]
    rule_refs: list[str]
    rules: list[ComplianceRuleView]
