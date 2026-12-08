"""Versioned structured ComplianceRule knowledge module (depends only on wings.shared)."""

from wings.compliance_knowledge.loader import load_compliance_rule_catalog, resolve_rules_dir
from wings.compliance_knowledge.models import ComplianceKnowledgeBase, ComplianceRuleRecord
from wings.compliance_knowledge.schemas import (
    SUPPORTED_CITIES,
    CitationVerificationResult,
    CityParametersSummary,
    ComplianceRuleCatalog,
    ComplianceRuleSpec,
    ComplianceRuleView,
    EvidenceIndexEntry,
    FieldMismatch,
    MatchPatternsSpec,
    PrescreenMatchItem,
    PrescreenMatchResult,
    RuleCategory,
    RuleSearchHit,
    RuleSearchResult,
    SyncResult,
    normalize_jurisdiction,
)
from wings.compliance_knowledge.service import ComplianceKnowledgeService
from wings.compliance_knowledge.sync import sync_compliance_rules, sync_compliance_rules_sync

__all__ = [
    "SUPPORTED_CITIES",
    "CitationVerificationResult",
    "CityParametersSummary",
    "ComplianceKnowledgeBase",
    "ComplianceKnowledgeService",
    "ComplianceRuleCatalog",
    "ComplianceRuleRecord",
    "ComplianceRuleSpec",
    "ComplianceRuleView",
    "EvidenceIndexEntry",
    "FieldMismatch",
    "MatchPatternsSpec",
    "PrescreenMatchItem",
    "PrescreenMatchResult",
    "RuleCategory",
    "RuleSearchHit",
    "RuleSearchResult",
    "SyncResult",
    "load_compliance_rule_catalog",
    "normalize_jurisdiction",
    "resolve_rules_dir",
    "sync_compliance_rules",
    "sync_compliance_rules_sync",
]
