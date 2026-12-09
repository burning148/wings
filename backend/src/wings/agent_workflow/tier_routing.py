"""Deterministic capability-tier routing (`fast` / `standard` / `reasoning`) for live workflows.

Enforces ADR-0002: business workflows route strictly by capability tier (`ModelTier`) according
to case risk, turn depth, tool verification complexity, and prior compliance violations — never
by raw provider model IDs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from wings.intake_and_guard import PreScreenResult
from wings.model_gateway import ModelTier
from wings.shared import ComplianceReviewType, RiskLevel


def select_ticket_model_tier(
    *,
    prescreen: PreScreenResult,
    turn_no: int,
    tool_calls_used: int = 0,
    has_ledger_discrepancy: bool = False,
    has_unlawful_deduction: bool = False,
) -> ModelTier:
    """Select `fast`, `standard`, or `reasoning` tier for a Ticket reasoning step.

    - `REASONING`: high-risk escalations, unlawful deductions, or multi-turn (`turn_no >= 2`)
      reasoning where cross-turn reconciliation is required.
    - `STANDARD`: medium-risk flows, suspected injection, unsupported jurisdiction, missing-record
      claims, ledger discrepancies, or multi-tool (`>= 2`) synthesis steps.
    - `FAST`: routine low-risk first-turn classification/lookup with no redlines or discrepancies.
    """
    if prescreen.risk_floor == RiskLevel.HIGH or has_unlawful_deduction or turn_no >= 2:
        return ModelTier.REASONING

    if (
        prescreen.risk_floor == RiskLevel.MEDIUM
        or prescreen.injection_suspected
        or prescreen.unsupported_jurisdiction
        or prescreen.claims_missing_record
        or has_ledger_discrepancy
        or tool_calls_used >= 1
    ):
        return ModelTier.STANDARD

    return ModelTier.FAST


def select_compliance_model_tier(
    *,
    prescreen: PreScreenResult,
    review_type: ComplianceReviewType,
    previous_review_context: Mapping[str, Any] | None = None,
    tool_calls_used: int = 0,
    four_flow_gaps: Sequence[str] = (),
    active_employee_overlap_count: int = 0,
) -> ModelTier:
    """Select `fast`, `standard`, or `reasoning` tier for a ComplianceReview reasoning step.

    - `REASONING`: high-risk redlines, `SettlementBatch` 4-flow/employee-overlap audits,
      or `previous_review_id` re-reviews with prior violations.
    - `STANDARD`: medium-risk flows, matched rules, suspected injection, unsupported jurisdiction,
      clean re-reviews, or multi-tool (`>= 2`) verification synthesis.
    - `FAST`: green-light initial `job_posting`/`management_script` classification/lookup when
      no redlines or prior violations exist.
    """
    has_prior_violations = bool(
        previous_review_context is not None and previous_review_context.get("previous_violations")
    )
    if (
        prescreen.risk_floor == RiskLevel.HIGH
        or review_type == ComplianceReviewType.SETTLEMENT_BATCH
        or bool(four_flow_gaps)
        or active_employee_overlap_count > 0
        or has_prior_violations
    ):
        return ModelTier.REASONING

    if (
        prescreen.risk_floor == RiskLevel.MEDIUM
        or bool(prescreen.matched_rules)
        or prescreen.injection_suspected
        or prescreen.unsupported_jurisdiction
        or previous_review_context is not None
        or tool_calls_used >= 1
    ):
        return ModelTier.STANDARD

    return ModelTier.FAST
