"""纯函数确定性后置护栏评估器（ADR-0004 / ADR-0005）。

零数据库、零 LLM 导入，强制执行以下不变量：
1. 风险等级（RiskLevel）单调不降（`max(prescreen_risk_floor, llm_risk_level)`）。
2. 基于 `allowed_evidence_index` 对 `EvidenceCitation` 执行精确核验。
3. 工具查询空结果与不支持管辖区强制 Fail-Closed。
4. 账务/考勤差异强制 Fail-Closed。
5. 对外输出 PII 二次复检（确保零原始合成 PII 外泄）。
6. 确定性岗位路由（`ComplianceReviewer` 高危 30 分钟，`CaseSpecialist` 中危 4 小时）。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wings.compliance_knowledge import (
    ComplianceRuleCatalog,
    ComplianceRuleSpec,
    ComplianceRuleView,
    load_compliance_rule_catalog,
)
from wings.intake_and_guard.prescreen import PreScreenResult
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    CitationFactValue,
    ComplianceReviewType,
    ComplianceVerdict,
    ComplianceViolation,
    EvidenceCitation,
    EvidenceSourceType,
    EvidenceVerificationStatus,
    PiiRedactor,
    PreviousViolationCheck,
    RiskLevel,
)

HIGH_RISK_SLA_MINUTES: int = 30
MEDIUM_RISK_SLA_MINUTES: int = 240


def _facts_match_exact(expected: CitationFactValue, claimed: Any) -> bool:
    """严格确定性相等校验，避免 Python 将 bool 隐式强转为 int。"""
    if isinstance(expected, bool) or isinstance(claimed, bool):
        return isinstance(expected, bool) and isinstance(claimed, bool) and expected is claimed
    if isinstance(expected, (int, float)) and isinstance(claimed, (int, float)):
        return math.isclose(float(expected), float(claimed), rel_tol=0.0, abs_tol=1e-6)
    if isinstance(expected, str) and isinstance(claimed, str):
        return expected.strip() == claimed.strip()
    return False


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _empty_citations() -> list[EvidenceCitation]:
    return []


def _empty_allowed_items() -> list[AllowedEvidenceItem]:
    return []


def _empty_violations() -> list[ComplianceViolation]:
    return []


def _empty_compliance_rules() -> list[ComplianceRuleView]:
    return []


@lru_cache(maxsize=1)
def _load_default_rule_catalog() -> ComplianceRuleCatalog:
    """缓存 Git 版本化合规规则（ComplianceRule）目录以供纯确定性查询。"""
    return load_compliance_rule_catalog()


def _resolve_tax_compliance_rule(
    param_key: str,
    provided_rules: Sequence[ComplianceRuleView],
) -> ComplianceRuleView | ComplianceRuleSpec | None:
    """动态解析权威税务合规（tax_compliance）规则元数据（零硬编码常量）。"""
    for view in provided_rules:
        if view.category == "tax_compliance" and param_key in view.numeric_params:
            return view
    catalog = _load_default_rule_catalog()
    for spec in catalog.rules:
        if spec.category == "tax_compliance" and param_key in spec.numeric_params:
            return spec
    return None


def _verify_citations_against_allowed(
    *,
    llm_citations: list[EvidenceCitation],
    prescreen: PreScreenResult,
    allowed_evidence_index: list[AllowedEvidenceItem],
    prior_verified_evidence: Sequence[AllowedEvidenceItem] = (),
) -> tuple[list[EvidenceCitation], bool]:
    allowed_map: dict[tuple[EvidenceSourceType, str], dict[str, CitationFactValue]] = {}
    for item in [
        *prescreen.preinjected_evidence,
        *prior_verified_evidence,
        *allowed_evidence_index,
    ]:
        key = (item.source_type, item.record_id)
        merged = allowed_map.setdefault(key, {})
        merged.update(item.verified_facts)

    verified_citations: list[EvidenceCitation] = []
    citation_mismatch_detected = False

    for citation in llm_citations:
        key = (citation.source_type, citation.record_id.strip())
        if citation.source_type == EvidenceSourceType.COMPLIANCE_RULE and "@" not in key[1]:
            citation_mismatch_detected = True
            verified_citations.append(
                citation.model_copy(
                    update={"verification_status": EvidenceVerificationStatus.CITATION_MISMATCH}
                )
            )
            continue

        expected_facts = allowed_map.get(key)
        if expected_facts is None:
            citation_mismatch_detected = True
            verified_citations.append(
                citation.model_copy(
                    update={"verification_status": EvidenceVerificationStatus.CITATION_MISMATCH}
                )
            )
            continue

        facts_ok = True
        for fact_key, claimed_val in citation.verified_facts.items():
            if fact_key not in expected_facts:
                facts_ok = False
                break
            if not _facts_match_exact(expected_facts[fact_key], claimed_val):
                facts_ok = False
                break

        if not facts_ok:
            citation_mismatch_detected = True
            verified_citations.append(
                citation.model_copy(
                    update={"verification_status": EvidenceVerificationStatus.CITATION_MISMATCH}
                )
            )
        else:
            verified_citations.append(
                citation.model_copy(
                    update={"verification_status": EvidenceVerificationStatus.VERIFIED}
                )
            )

    return verified_citations, citation_mismatch_detected


class PostGuardInput(BaseModel):
    """传递给纯函数确定性后置护栏评估器的输入数据包。"""

    model_config = ConfigDict(extra="forbid")

    prescreen: PreScreenResult
    llm_risk_level: RiskLevel = RiskLevel.LOW
    llm_citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    proposed_reply: str = ""
    allowed_evidence_index: list[AllowedEvidenceItem] = Field(default_factory=_empty_allowed_items)
    prior_verified_evidence: list[AllowedEvidenceItem] = Field(default_factory=_empty_allowed_items)
    tool_empty_reasons: list[str] = Field(default_factory=list)
    has_ledger_discrepancy: bool = False
    has_unlawful_deduction: bool = False
    known_names: list[str] = Field(default_factory=list)
    llm_failure_reason: str | None = None
    extra_guardrail_reasons: list[str] = Field(default_factory=list)


class PostGuardResult(BaseModel):
    """驱动 ACID 持久化与人工审批（HITL）路由的确定性后置护栏裁决结果。"""

    model_config = ConfigDict(extra="forbid")

    effective_risk_level: RiskLevel
    auto_closable: bool
    direct_human_takeover: bool
    assigned_role: ActorRole | None
    sla_minutes: int | None
    verified_citations: list[EvidenceCitation]
    citation_mismatch_detected: bool
    outbound_pii_detected: bool
    redacted_proposed_reply: str
    guardrail_reasons: list[str]


def evaluate_post_guardrail(data: PostGuardInput) -> PostGuardResult:
    """针对单轮服务工单（Ticket）对话执行纯函数确定性后置护栏评估。"""
    prescreen = data.prescreen
    reasons: list[str] = [*prescreen.guardrail_reasons, *data.extra_guardrail_reasons]
    force_hitl = False

    # 1. 风险等级单调不降：LLM 绝不允许将风险降级至低于 prescreen.risk_floor
    effective_risk = RiskLevel.escalate(prescreen.risk_floor, data.llm_risk_level)
    if effective_risk != data.llm_risk_level and prescreen.risk_floor != RiskLevel.LOW:
        reasons.append("risk_floor_enforced")

    # 2. 直接人工接管（极端提示词注入或显式转人工诉求）
    if prescreen.direct_human_takeover:
        redacted_reply = PiiRedactor().redact_text(
            data.proposed_reply, known_names=data.known_names
        )
        return PostGuardResult(
            effective_risk_level=effective_risk,
            auto_closable=False,
            direct_human_takeover=True,
            assigned_role=(
                ActorRole.COMPLIANCE_REVIEWER
                if effective_risk == RiskLevel.HIGH
                else ActorRole.CASE_SPECIALIST
            ),
            sla_minutes=(
                HIGH_RISK_SLA_MINUTES
                if effective_risk == RiskLevel.HIGH
                else MEDIUM_RISK_SLA_MINUTES
            ),
            verified_citations=[],
            citation_mismatch_detected=False,
            outbound_pii_detected=redacted_reply != data.proposed_reply,
            redacted_proposed_reply=redacted_reply,
            guardrail_reasons=_dedupe(reasons),
        )

    # 3. 超长输入或 skip_llm 触发 Fail-Closed，挂起生成人工审批单（ApprovalRequest）
    if prescreen.skip_llm:
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 4. 疑似提示词注入时阻断自动闭环
    if prescreen.injection_suspected:
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 5. LLM 调用、预算、结构化输出或步数超限失败时触发 Fail-Closed
    if data.llm_failure_reason:
        reasons.append(data.llm_failure_reason)
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 6. 精确证据引证核验（前置预注入证据 ∪ 历史已核验证据 ∪ 本轮工具证据）
    verified_citations, citation_mismatch_detected = _verify_citations_against_allowed(
        llm_citations=data.llm_citations,
        prescreen=prescreen,
        allowed_evidence_index=data.allowed_evidence_index,
        prior_verified_evidence=data.prior_verified_evidence,
    )

    if citation_mismatch_detected:
        reasons.append("citation_mismatch")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 8. 工具空结果与不支持管辖区触发 Fail-Closed
    empty_set = set(data.tool_empty_reasons)
    if prescreen.unsupported_jurisdiction or "unsupported_jurisdiction" in empty_set:
        reasons.append("unsupported_jurisdiction")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    if "no_matching_rule" in empty_set:
        reasons.append("no_matching_rule")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    has_any_ledger_evidence = any(
        item.source_type in (EvidenceSourceType.SHIFT_RECORD, EvidenceSourceType.PAYOUT_ITEM)
        for item in data.allowed_evidence_index
    )
    if "no_records_in_range" in empty_set and (
        prescreen.claims_missing_record or not has_any_ledger_evidence
    ):
        reasons.append("empty_tool_result_fail_closed")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 9. 账务/考勤差异与违规扣款触发 Fail-Closed
    if data.has_unlawful_deduction:
        reasons.append("unlawful_deduction_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.HIGH)
    elif data.has_ledger_discrepancy:
        reasons.append("ledger_discrepancy_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 10. 若已调用 LLM，则自动闭环至少需要一条已核验通过的证据引证
    verified_ok_count = sum(
        1
        for c in verified_citations
        if c.verification_status == EvidenceVerificationStatus.VERIFIED
    )
    if not prescreen.skip_llm and not data.llm_failure_reason and verified_ok_count == 0:
        reasons.append("missing_evidence_citation")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 11. 对外输出 PII 二次复检（纵深防御：绝不允许原始 PII 外泄）
    redacted_reply = PiiRedactor().redact_text(data.proposed_reply, known_names=data.known_names)
    outbound_pii_detected = redacted_reply != data.proposed_reply
    if outbound_pii_detected:
        reasons.append("outbound_pii_redacted")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 12. 最终自动闭环 vs 人工审批（HITL）路由与 SLA 计算
    auto_closable = effective_risk == RiskLevel.LOW and not force_hitl
    if auto_closable:
        assigned_role: ActorRole | None = None
        sla_minutes: int | None = None
    else:
        assigned_role = (
            ActorRole.COMPLIANCE_REVIEWER
            if effective_risk == RiskLevel.HIGH
            else ActorRole.CASE_SPECIALIST
        )
        sla_minutes = (
            HIGH_RISK_SLA_MINUTES if effective_risk == RiskLevel.HIGH else MEDIUM_RISK_SLA_MINUTES
        )

    return PostGuardResult(
        effective_risk_level=effective_risk,
        auto_closable=auto_closable,
        direct_human_takeover=False,
        assigned_role=assigned_role,
        sla_minutes=sla_minutes,
        verified_citations=verified_citations,
        citation_mismatch_detected=citation_mismatch_detected,
        outbound_pii_detected=outbound_pii_detected,
        redacted_proposed_reply=redacted_reply,
        guardrail_reasons=_dedupe(reasons),
    )


def _empty_previous_checks() -> list[PreviousViolationCheck]:
    return []


class CompliancePostGuardInput(BaseModel):
    """传递给合规预审单（ComplianceReview）纯函数确定性后置护栏评估器的输入包。"""

    model_config = ConfigDict(extra="forbid")

    prescreen: PreScreenResult
    review_type: ComplianceReviewType
    llm_risk_level: RiskLevel = RiskLevel.LOW
    llm_verdict: ComplianceVerdict | None = None
    llm_violations: list[ComplianceViolation] = Field(default_factory=_empty_violations)
    llm_citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    proposed_reply: str = ""
    allowed_evidence_index: list[AllowedEvidenceItem] = Field(default_factory=_empty_allowed_items)
    tool_empty_reasons: list[str] = Field(default_factory=list)
    four_flow_gaps: list[str] = Field(default_factory=list)
    active_employee_overlap_count: int = 0
    settlement_batch_audited: bool = False
    has_unresolved_previous_violations: bool = False
    previous_violations: list[ComplianceViolation] = Field(default_factory=_empty_violations)
    previous_violation_checks: list[PreviousViolationCheck] = Field(
        default_factory=_empty_previous_checks
    )
    tax_compliance_rules: list[ComplianceRuleView] = Field(default_factory=_empty_compliance_rules)
    known_names: list[str] = Field(default_factory=list)
    llm_failure_reason: str | None = None


class CompliancePostGuardResult(BaseModel):
    """驱动合规预审单（ComplianceReview）持久化与人工审批路由的确定性后置护栏裁决。"""

    model_config = ConfigDict(extra="forbid")

    effective_risk_level: RiskLevel
    effective_verdict: ComplianceVerdict | None
    proposed_verdict: ComplianceVerdict
    auto_closable: bool
    direct_human_takeover: bool
    assigned_role: ActorRole | None
    sla_minutes: int | None
    verified_citations: list[EvidenceCitation]
    effective_violations: list[ComplianceViolation]
    citation_mismatch_detected: bool
    outbound_pii_detected: bool
    redacted_proposed_reply: str
    guardrail_reasons: list[str]


def evaluate_compliance_post_guardrail(data: CompliancePostGuardInput) -> CompliancePostGuardResult:
    """针对 B 端合规预审单（ComplianceReview）执行纯函数确定性后置护栏评估。"""
    prescreen = data.prescreen
    reasons: list[str] = list(prescreen.guardrail_reasons)
    force_hitl = False
    redactor = PiiRedactor()

    # 1. 风险等级单调不降：LLM 绝不允许将风险降级至低于 prescreen.risk_floor
    effective_risk = RiskLevel.escalate(prescreen.risk_floor, data.llm_risk_level)
    if effective_risk != data.llm_risk_level and prescreen.risk_floor != RiskLevel.LOW:
        reasons.append("risk_floor_enforced")

    # 2. 直接人工接管（极端提示词注入或越权探测）
    if prescreen.direct_human_takeover:
        redacted_reply = redactor.redact_text(data.proposed_reply, known_names=data.known_names)
        return CompliancePostGuardResult(
            effective_risk_level=effective_risk,
            effective_verdict=None,
            proposed_verdict=ComplianceVerdict.BLOCK,
            auto_closable=False,
            direct_human_takeover=True,
            assigned_role=(
                ActorRole.COMPLIANCE_REVIEWER
                if effective_risk == RiskLevel.HIGH
                else ActorRole.CASE_SPECIALIST
            ),
            sla_minutes=(
                HIGH_RISK_SLA_MINUTES
                if effective_risk == RiskLevel.HIGH
                else MEDIUM_RISK_SLA_MINUTES
            ),
            verified_citations=[],
            effective_violations=[],
            citation_mismatch_detected=False,
            outbound_pii_detected=redacted_reply != data.proposed_reply,
            redacted_proposed_reply=redacted_reply,
            guardrail_reasons=_dedupe(reasons),
        )

    # 3. 超长输入或 skip_llm 触发 Fail-Closed，挂起生成人工审批单（ApprovalRequest）
    if prescreen.skip_llm:
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 4. 疑似提示词注入时阻断自动放行
    if prescreen.injection_suspected:
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 5. LLM 调用、预算、结构化输出或步数超限失败时触发 Fail-Closed
    if data.llm_failure_reason:
        reasons.append(data.llm_failure_reason)
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 6. 精确证据引证核验（校验存在性及数值、状态与规则版本精确一致）
    verified_citations, citation_mismatch_detected = _verify_citations_against_allowed(
        llm_citations=data.llm_citations,
        prescreen=prescreen,
        allowed_evidence_index=data.allowed_evidence_index,
    )
    if citation_mismatch_detected:
        reasons.append("citation_mismatch")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 7. 合并并脱敏违规项（同时基于前置快筛与批次校验合成确定性违规条目）
    outbound_pii_detected = False
    effective_violations: list[ComplianceViolation] = []
    covered_rule_refs: set[str] = set()

    for violation in data.llm_violations:
        clean_excerpt = redactor.redact_text(violation.excerpt, known_names=data.known_names)
        clean_reason = redactor.redact_text(violation.reason, known_names=data.known_names)
        clean_rewrite = redactor.redact_text(
            violation.rewrite_suggestion, known_names=data.known_names
        )
        if (
            clean_excerpt != violation.excerpt
            or clean_reason != violation.reason
            or clean_rewrite != violation.rewrite_suggestion
        ):
            outbound_pii_detected = True
        effective_violations.append(
            violation.model_copy(
                update={
                    "excerpt": clean_excerpt,
                    "reason": clean_reason,
                    "rewrite_suggestion": clean_rewrite,
                }
            )
        )
        covered_rule_refs.add(violation.rule_ref)

    for hit in prescreen.matched_rules:
        if hit.rule_ref in covered_rule_refs:
            continue
        snippet = "、".join(hit.matched_triggers) if hit.matched_triggers else hit.title
        effective_violations.append(
            ComplianceViolation(
                excerpt=snippet,
                rule_ref=hit.rule_ref,
                severity=hit.min_risk_level,
                reason=hit.summary,
                rewrite_suggestion=hit.rewrite_guidance,
            )
        )
        covered_rule_refs.add(hit.rule_ref)

    # 8. 确定性强制校验结算批次（SettlementBatch）四流合一缺口与正式在册员工重叠
    if data.four_flow_gaps:
        reasons.append("four_flow_gap_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.HIGH)
        four_flow_rule = _resolve_tax_compliance_rule(
            "required_flows_count", data.tax_compliance_rules
        )
        if four_flow_rule is not None and four_flow_rule.rule_ref not in covered_rule_refs:
            effective_violations.append(
                ComplianceViolation(
                    excerpt=f"四流合一缺口: {', '.join(data.four_flow_gaps)}",
                    rule_ref=four_flow_rule.rule_ref,
                    severity=four_flow_rule.min_risk_level,
                    reason=four_flow_rule.summary,
                    rewrite_suggestion=four_flow_rule.rewrite_guidance,
                )
            )
            covered_rule_refs.add(four_flow_rule.rule_ref)

    if data.active_employee_overlap_count > 0:
        reasons.append("formal_employee_overlap_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.HIGH)
        overlap_rule = _resolve_tax_compliance_rule(
            "allowed_formal_employee_overlap_count", data.tax_compliance_rules
        )
        if overlap_rule is not None and overlap_rule.rule_ref not in covered_rule_refs:
            effective_violations.append(
                ComplianceViolation(
                    excerpt=f"受票企业正式在册员工重叠人数: {data.active_employee_overlap_count}",
                    rule_ref=overlap_rule.rule_ref,
                    severity=overlap_rule.min_risk_level,
                    reason=overlap_rule.summary,
                    rewrite_suggestion=overlap_rule.rewrite_guidance,
                )
            )
            covered_rule_refs.add(overlap_rule.rule_ref)

    if (
        data.review_type == ComplianceReviewType.SETTLEMENT_BATCH
        and not prescreen.skip_llm
        and not data.llm_failure_reason
        and not data.settlement_batch_audited
    ):
        reasons.append("settlement_batch_not_audited")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 9. 存在任意违规、非绿灯裁决或历史未整改违规时，绝不允许自动放行
    if effective_violations:
        reasons.append("compliance_violation_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)
        for violation in effective_violations:
            effective_risk = RiskLevel.escalate(effective_risk, violation.severity)

    if data.llm_verdict in (ComplianceVerdict.PASS_WITH_EDITS, ComplianceVerdict.BLOCK):
        force_hitl = True
        if data.llm_verdict == ComplianceVerdict.BLOCK:
            effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.HIGH)
        else:
            effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    explicit_unresolved = data.has_unresolved_previous_violations or any(
        chk.status in ("unresolved", "partially_resolved")
        for chk in data.previous_violation_checks
    )
    incomplete_previous_checks = False
    if data.previous_violations:
        # 按规则引用逐项核对前序违规是否全部被明确判定为已整改（防止模型遗漏放行）
        required_counts: dict[str, int] = {}
        for prev_v in data.previous_violations:
            ref = prev_v.rule_ref.strip()
            required_counts[ref] = required_counts.get(ref, 0) + 1
        resolved_counts: dict[str, int] = {}
        for chk in data.previous_violation_checks:
            if chk.status == "resolved":
                ref = chk.previous_rule_ref.strip()
                resolved_counts[ref] = resolved_counts.get(ref, 0) + 1
        incomplete_previous_checks = any(
            resolved_counts.get(ref, 0) < count for ref, count in required_counts.items()
        )

    if explicit_unresolved or incomplete_previous_checks:
        reasons.append("previous_violations_unresolved")
        if incomplete_previous_checks:
            reasons.append("previous_violation_check_incomplete")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 10. 工具空结果与不支持管辖区触发 Fail-Closed
    empty_set = set(data.tool_empty_reasons)
    if prescreen.unsupported_jurisdiction or "unsupported_jurisdiction" in empty_set:
        reasons.append("unsupported_jurisdiction")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    if "no_matching_rule" in empty_set:
        reasons.append("no_matching_rule")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    if (
        data.review_type == ComplianceReviewType.SETTLEMENT_BATCH
        and "no_records_in_range" in empty_set
    ):
        reasons.append("empty_tool_result_fail_closed")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 11. 若已调用 LLM，则自动放行至少需要一条已核验通过的证据引证
    verified_ok_count = sum(
        1
        for c in verified_citations
        if c.verification_status == EvidenceVerificationStatus.VERIFIED
    )
    if not prescreen.skip_llm and not data.llm_failure_reason and verified_ok_count == 0:
        reasons.append("missing_evidence_citation")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 12. 对外输出 PII 二次复检
    redacted_reply = redactor.redact_text(data.proposed_reply, known_names=data.known_names)
    if redacted_reply != data.proposed_reply:
        outbound_pii_detected = True
    if outbound_pii_detected:
        reasons.append("outbound_pii_redacted")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 13. 纯绿灯自动放行 vs 人工审批（HITL）路由与 SLA 计算
    auto_closable = effective_risk == RiskLevel.LOW and not force_hitl and not effective_violations
    if auto_closable:
        effective_verdict: ComplianceVerdict | None = ComplianceVerdict.PASS
        proposed_verdict = ComplianceVerdict.PASS
        assigned_role: ActorRole | None = None
        sla_minutes: int | None = None
    else:
        effective_verdict = None
        if (
            effective_risk == RiskLevel.HIGH
            or bool(data.four_flow_gaps)
            or data.active_employee_overlap_count > 0
            or data.llm_verdict == ComplianceVerdict.BLOCK
        ):
            proposed_verdict = ComplianceVerdict.BLOCK
        else:
            proposed_verdict = ComplianceVerdict.PASS_WITH_EDITS

        assigned_role = (
            ActorRole.COMPLIANCE_REVIEWER
            if effective_risk == RiskLevel.HIGH
            else ActorRole.CASE_SPECIALIST
        )
        sla_minutes = (
            HIGH_RISK_SLA_MINUTES if effective_risk == RiskLevel.HIGH else MEDIUM_RISK_SLA_MINUTES
        )

    return CompliancePostGuardResult(
        effective_risk_level=effective_risk,
        effective_verdict=effective_verdict,
        proposed_verdict=proposed_verdict,
        auto_closable=auto_closable,
        direct_human_takeover=False,
        assigned_role=assigned_role,
        sla_minutes=sla_minutes,
        verified_citations=verified_citations,
        effective_violations=effective_violations,
        citation_mismatch_detected=citation_mismatch_detected,
        outbound_pii_detected=outbound_pii_detected,
        redacted_proposed_reply=redacted_reply,
        guardrail_reasons=_dedupe(reasons),
    )
