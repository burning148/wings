"""wings.compliance_knowledge 的领域 Schema 与值对象定义。"""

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
    """与 Phase 1 领域范围对齐的规范合规规则（ComplianceRule）分类。"""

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
    """归一化受支持的管辖区别名；当原始输入为空或 None 时返回 None。

    对于显式传入的不受支持管辖区抛出 ValueError，以便调用方执行 Fail-Closed
    （`unsupported_jurisdiction`）。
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
    """合规规则（ComplianceRule）的确定性关键词与正则匹配配置。"""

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
    """经校验的 Git 版本化合规规则（ComplianceRule）声明。"""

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
        """规范的证据引证（EvidenceCitation）record_id 格式：RULE_CODE@version。"""
        return f"{self.rule_code}@{self.version}"

    def build_searchable_text(self) -> str:
        """构建针对 PostgreSQL pg_trgm GIN 索引优化的空格分隔检索文本。"""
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
        # 在保持确定性顺序的同时过滤空词元
        return " ".join(token.strip() for token in parts if token and token.strip())


class ComplianceRuleCatalog(BaseModel):
    """从 config/compliance_rules/ 加载并校验后的聚合规则目录。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    catalog_version: str
    rule_set_version: str
    rules: list[ComplianceRuleSpec]


class EvidenceIndexEntry(BaseModel):
    """由确定性工具与前置风控快筛返回的统一证据引证（EvidenceCitation）封套条目。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_type: Literal[EvidenceSourceType.COMPLIANCE_RULE] = EvidenceSourceType.COMPLIANCE_RULE
    record_id: str
    verified_facts: dict[str, ScalarFactValue]


class ComplianceRuleView(BaseModel):
    """已持久化合规规则（ComplianceRule）的只读权威视图。"""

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
        """返回用于证据引证（EvidenceCitation）与确定性核验的扁平标量事实字典。"""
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
        """为当前合规规则（ComplianceRule）构建可预注入的 EvidenceIndexEntry。"""
        return EvidenceIndexEntry(
            source_type=EvidenceSourceType.COMPLIANCE_RULE,
            record_id=self.rule_ref,
            verified_facts=self.to_verified_facts(),
        )


class SyncResult(BaseModel):
    """合规规则（ComplianceRule）目录幂等同步的结果摘要。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_set_version: str
    total_loaded: int
    inserted: int
    updated: int
    deactivated: int


class PrescreenMatchItem(BaseModel):
    """确定性前置风控快筛命中的单条合规规则（ComplianceRule）条目。"""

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
    """确定性前置风控快筛匹配输出，包含强制风险等级（RiskLevel）底线与证据引证。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    matched_rules: list[PrescreenMatchItem]
    risk_floor: RiskLevel
    evidence_index: list[EvidenceIndexEntry]
    rule_set_version: str


class RuleSearchHit(BaseModel):
    """search_compliance_rules 载荷中返回的按相关性排序的合规规则命中项。"""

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
    """search_compliance_rules 返回的统一只读工具封套。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: Literal["search_compliance_rules"] = "search_compliance_rules"
    as_of: str
    data: list[RuleSearchHit]
    empty_reason: SearchEmptyReason | None = None
    evidence_index: list[EvidenceIndexEntry]
    rule_set_version: str


class FieldMismatch(BaseModel):
    """确定性引证核验过程中发现的单个字段不匹配详情。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expected: ScalarFactValue | None
    claimed: ScalarFactValue | None
    reason: str


class CitationVerificationResult(BaseModel):
    """rule_code@version 与数值参数的确定性核验结果。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_ref: str
    status: EvidenceVerificationStatus
    exists: bool
    mismatched_fields: dict[str, FieldMismatch] = Field(default_factory=dict)
    verified_facts: dict[str, ScalarFactValue] = Field(default_factory=dict)
    detail: str


class CityParametersSummary(BaseModel):
    """指定支持城市（SH / SZ）的有效地方用工参数汇总。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    city_code: Literal["SH", "SZ"]
    city_name: str
    rule_set_version: str
    parameters: dict[str, ScalarFactValue]
    rule_refs: list[str]
    rules: list[ComplianceRuleView]
