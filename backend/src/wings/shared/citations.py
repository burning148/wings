"""跨领域模块共享的规范证据引证（EvidenceCitation）值对象（ADR-0004 / ADR-0005）。

零数据库且零 LLM 导入。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from wings.shared.enums import EvidenceSourceType, EvidenceVerificationStatus, RiskLevel

CitationFactValue = str | int | float | bool


class AllowedEvidenceItem(BaseModel):
    """由前置风控快筛规则或只读工具返回的权威证据锚点。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_type: EvidenceSourceType
    record_id: str = Field(min_length=1)
    verified_facts: dict[str, CitationFactValue] = Field(default_factory=dict)


class EvidenceCitation(BaseModel):
    """支撑拟议处置方案（DispositionPlan）结论的可追溯证据引证（GLOSSARY.md）。"""

    model_config = ConfigDict(extra="forbid")

    source_type: EvidenceSourceType
    record_id: str = Field(min_length=1)
    verified_facts: dict[str, CitationFactValue] = Field(default_factory=dict)
    verification_status: EvidenceVerificationStatus = EvidenceVerificationStatus.VERIFIED


class ComplianceViolation(BaseModel):
    """面向合规预审单（ComplianceReview）的结构化违规条目与改写建议。"""

    model_config = ConfigDict(extra="forbid")

    excerpt: str = Field(min_length=1)
    rule_ref: str = Field(min_length=1)
    severity: RiskLevel
    reason: str = Field(min_length=1)
    rewrite_suggestion: str = Field(min_length=1)


class PreviousViolationCheck(BaseModel):
    """针对关联前序合规预审单（ComplianceReview）的逐项整改核验结果。"""

    model_config = ConfigDict(extra="forbid")

    previous_rule_ref: str = Field(min_length=1)
    previous_excerpt: str = Field(min_length=1)
    status: Literal["resolved", "unresolved", "partially_resolved"]
    note: str = Field(min_length=1)
