"""Structured human-edit diff calculation and high-signal feedback taxonomy (ADR-0006).

Depends strictly on Python stdlib, Pydantic, and `wings.shared` (zero DB / zero LLM imports).
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wings.shared import ComplianceVerdict, RiskLevel

SUBSTANTIAL_EDIT_RATIO_THRESHOLD: float = 0.15

GUARDRAIL_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "citation_mismatch",
        "outbound_pii_redacted",
        "budget_circuit_open",
        "ticket_cost_cap_exceeded",
        "extreme_prompt_injection",
        "injection_suspected",
        "structured_output_degradation",
        "structured_output_degradation_failed",
        "max_tool_calls_exceeded",
        "max_steps_exceeded",
        "max_turns_exceeded",
        "provider_call_error",
        "unsupported_jurisdiction",
    }
)


class HighSignalCategory(StrEnum):
    """Four canonical high-signal online feedback categories (ADR-0006)."""

    REJECT_AND_TAKEOVER = "reject_and_takeover"
    SUBSTANTIAL_EDIT_APPROVE = "substantial_edit_approve"
    REOPEN_AND_AMEND = "reopen_and_amend"
    GUARDRAIL_OR_CIRCUIT_FAILURE = "guardrail_or_circuit_failure"


def _empty_str_list() -> list[str]:
    return []


def _empty_field_diffs() -> dict[str, dict[str, Any]]:
    return {}


class EditDiffResult(BaseModel):
    """Structured diff between AI original DispositionPlan draft and human final output."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    original_reply: str
    final_reply: str
    unified_diff: list[str] = Field(default_factory=_empty_str_list)
    similarity_ratio: float = Field(ge=0.0, le=1.0)
    edit_ratio: float = Field(ge=0.0, le=1.0)
    char_delta: int
    changed_fields: list[str] = Field(default_factory=_empty_str_list)
    field_diffs: dict[str, dict[str, Any]] = Field(default_factory=_empty_field_diffs)
    is_substantial_edit: bool


def compute_edit_diff(
    *,
    original_reply: str,
    final_reply: str,
    original_risk_level: RiskLevel | None = None,
    final_risk_level: RiskLevel | None = None,
    original_reconcile_action: Mapping[str, Any] | None = None,
    final_reconcile_action: Mapping[str, Any] | None = None,
    original_rewrite_suggestions: Sequence[str] | None = None,
    final_rewrite_suggestions: Sequence[str] | None = None,
    original_verdict: ComplianceVerdict | None = None,
    final_verdict: ComplianceVerdict | None = None,
    substantial_threshold: float = SUBSTANTIAL_EDIT_RATIO_THRESHOLD,
) -> EditDiffResult:
    """Compute structured diff & substantial-edit classification for Edit & Approve audit events."""
    orig_clean = original_reply.strip()
    final_clean = final_reply.strip()

    matcher = difflib.SequenceMatcher(a=orig_clean, b=final_clean)
    similarity = round(matcher.ratio(), 4)
    edit_ratio = round(max(0.0, min(1.0, 1.0 - similarity)), 4)

    unified = list(
        difflib.unified_diff(
            orig_clean.splitlines(),
            final_clean.splitlines(),
            fromfile="ai_original_draft",
            tofile="human_final_reply",
            lineterm="",
        )
    )

    changed_fields: list[str] = []
    field_diffs: dict[str, dict[str, Any]] = {}

    if orig_clean != final_clean:
        changed_fields.append("proposed_reply")

    if (
        original_risk_level is not None
        and final_risk_level is not None
        and original_risk_level != final_risk_level
    ):
        changed_fields.append("risk_level")
        field_diffs["risk_level"] = {
            "before": original_risk_level.value,
            "after": final_risk_level.value,
        }

    orig_reconcile = dict(original_reconcile_action) if original_reconcile_action else None
    final_reconcile = dict(final_reconcile_action) if final_reconcile_action else None
    if final_reconcile_action is not None and orig_reconcile != final_reconcile:
        changed_fields.append("reconcile_action")
        field_diffs["reconcile_action"] = {
            "before": orig_reconcile,
            "after": final_reconcile,
        }

    if final_rewrite_suggestions is not None:
        orig_rewrites = list(original_rewrite_suggestions or [])
        final_rewrites = list(final_rewrite_suggestions)
        if orig_rewrites != final_rewrites:
            changed_fields.append("rewrite_suggestions")
            field_diffs["rewrite_suggestions"] = {
                "before": orig_rewrites,
                "after": final_rewrites,
            }

    if final_verdict is not None and original_verdict != final_verdict:
        changed_fields.append("verdict")
        field_diffs["verdict"] = {
            "before": original_verdict.value if original_verdict is not None else None,
            "after": final_verdict.value,
        }

    structural_change = any(
        field in changed_fields
        for field in ("risk_level", "reconcile_action", "rewrite_suggestions", "verdict")
    )
    is_substantial = edit_ratio >= substantial_threshold or structural_change

    return EditDiffResult(
        original_reply=orig_clean,
        final_reply=final_clean,
        unified_diff=unified,
        similarity_ratio=similarity,
        edit_ratio=edit_ratio,
        char_delta=len(final_clean) - len(orig_clean),
        changed_fields=changed_fields,
        field_diffs=field_diffs,
        is_substantial_edit=is_substantial,
    )


def compute_failure_mode_key(
    *,
    category: HighSignalCategory | str,
    reason: str | None,
    entity_type: str,
) -> str:
    """Build deterministic deduplication key for high-signal feedback triage."""
    cat_str = category.value if isinstance(category, HighSignalCategory) else str(category)
    norm_entity = entity_type.strip().lower() or "unknown"
    norm_reason = (reason or "unspecified").strip().lower().replace(" ", "_")
    return f"{norm_entity}:{cat_str.strip().lower()}:{norm_reason}"
