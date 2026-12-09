"""Pure deterministic post-guardrail evaluator (ADR-0004 / ADR-0005).

Zero DB, zero LLM imports. Enforces:
1. Risk monotonic non-decreasing (`max(prescreen_risk_floor, llm_risk_level)`).
2. Exact `EvidenceCitation` verification against `allowed_evidence_index`.
3. Empty tool result & unsupported jurisdiction Fail-Closed.
4. Ledger discrepancy Fail-Closed.
5. Outbound PII re-check (zero raw synthetic PII escapes).
6. Deterministic role routing (`ComplianceReviewer` high=30m, `CaseSpecialist` medium=4h).
"""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wings.intake_and_guard.prescreen import PreScreenResult
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    CitationFactValue,
    EvidenceCitation,
    EvidenceSourceType,
    EvidenceVerificationStatus,
    PiiRedactor,
    RiskLevel,
)

HIGH_RISK_SLA_MINUTES: int = 30
MEDIUM_RISK_SLA_MINUTES: int = 240


def _facts_match_exact(expected: CitationFactValue, claimed: Any) -> bool:
    """Strict deterministic equality without Python bool-as-int coercion."""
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


class PostGuardInput(BaseModel):
    """Input bundle to the pure deterministic post-guardrail evaluator."""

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
    """Deterministic post-guardrail verdict driving ACID persistence & HITL routing."""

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
    """Pure deterministic post-guardrail evaluation for a Ticket turn."""
    prescreen = data.prescreen
    reasons: list[str] = [*prescreen.guardrail_reasons, *data.extra_guardrail_reasons]
    force_hitl = False

    # 1. Risk monotonic non-decreasing: LLM may NEVER downgrade below prescreen.risk_floor
    effective_risk = RiskLevel.escalate(prescreen.risk_floor, data.llm_risk_level)
    if effective_risk != data.llm_risk_level and prescreen.risk_floor != RiskLevel.LOW:
        reasons.append("risk_floor_enforced")

    # 2. Direct human takeover (extreme injection / explicit human request)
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

    # 3. Overlength / skip_llm Fail-Closed to ApprovalRequest
    if prescreen.skip_llm:
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 4. Injection suspected blocks auto-close
    if prescreen.injection_suspected:
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 5. LLM / budget / structured output / step-limit failure Fail-Closed
    if data.llm_failure_reason:
        reasons.append(data.llm_failure_reason)
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 6. Build authoritative allowed evidence map (prescreen ∪ prior verified ∪ current tools)
    allowed_map: dict[tuple[EvidenceSourceType, str], dict[str, CitationFactValue]] = {}
    for item in [
        *prescreen.preinjected_evidence,
        *data.prior_verified_evidence,
        *data.allowed_evidence_index,
    ]:
        key = (item.source_type, item.record_id)
        merged = allowed_map.setdefault(key, {})
        merged.update(item.verified_facts)

    # 7. Exact EvidenceCitation verification (existence + exact key numeric/status/rule-version)
    verified_citations: list[EvidenceCitation] = []
    citation_mismatch_detected = False

    for citation in data.llm_citations:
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

    if citation_mismatch_detected:
        reasons.append("citation_mismatch")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 8. Empty tool results & unsupported jurisdiction Fail-Closed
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

    # 9. Ledger discrepancy & unlawful deduction Fail-Closed
    if data.has_unlawful_deduction:
        reasons.append("unlawful_deduction_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.HIGH)
    elif data.has_ledger_discrepancy:
        reasons.append("ledger_discrepancy_detected")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 10. Auto-close requires at least one verified citation when LLM ran
    verified_ok_count = sum(
        1
        for c in verified_citations
        if c.verification_status == EvidenceVerificationStatus.VERIFIED
    )
    if not prescreen.skip_llm and not data.llm_failure_reason and verified_ok_count == 0:
        reasons.append("missing_evidence_citation")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 11. Outbound PII re-check (defense in depth: never let raw PII escape)
    redacted_reply = PiiRedactor().redact_text(data.proposed_reply, known_names=data.known_names)
    outbound_pii_detected = redacted_reply != data.proposed_reply
    if outbound_pii_detected:
        reasons.append("outbound_pii_redacted")
        force_hitl = True
        effective_risk = RiskLevel.escalate(effective_risk, RiskLevel.MEDIUM)

    # 12. Final auto-close vs HITL routing & SLA calculation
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
