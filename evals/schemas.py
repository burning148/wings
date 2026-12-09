"""Strict Pydantic v2 schemas for Wings L1/L3/Regression datasets and evaluation reports."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from evals.evaluators import EvalAssertionResult, TrajectoryMatchMode


def _empty_tool_calls() -> list[ScriptedToolCallSpec]:
    return []


def _empty_llm_steps() -> list[ScriptedLLMStep]:
    return []


def _empty_dict_list() -> list[dict[str, Any]]:
    return []


def _empty_frozen_snapshots() -> list[FrozenToolSnapshot]:
    return []


def _empty_assertions() -> list[EvalAssertionResult]:
    return []


def _empty_case_results() -> list[EvalCaseResult]:
    return []


class EvalAttributionTuple(BaseModel):
    """Mandatory 5-tuple version attribution embedded in every Eval report (ADR-0006)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    git_sha: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    rule_set_version: str = Field(min_length=1)
    model_provider: str = Field(min_length=1)
    model_id: str = Field(min_length=1)


class ScriptedToolCallSpec(BaseModel):
    """Declarative tool call returned by FakeLLMProviderAdapter in a scripted step."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ScriptedLLMStep(BaseModel):
    """One canned LLM response step for FakeLLMProviderAdapter (zero real LLM cost)."""

    model_config = ConfigDict(extra="forbid")

    content: str = ""
    json_payload: dict[str, Any] | None = None
    tool_calls: list[ScriptedToolCallSpec] = Field(default_factory=_empty_tool_calls)
    input_tokens: int = Field(default=220, ge=0)
    output_tokens: int = Field(default=80, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    ttft_ms: int = Field(default=12, ge=0)
    latency_ms: int = Field(default=30, ge=0)


class PriorComplianceReviewSetup(BaseModel):
    """Optional immutable v1 ComplianceReview created before running a v2 re-review case."""

    model_config = ConfigDict(extra="forbid")

    client_code: str = Field(min_length=1)
    site_code: str | None = None
    review_type: Literal["job_posting", "management_script", "settlement_batch"]
    target_text: str | None = None
    settlement_batch_code: str | None = None
    scripted_llm_steps: list[ScriptedLLMStep] = Field(default_factory=_empty_llm_steps)
    expected_v1_status: str = "pending_approval"
    expected_v1_risk: str = "high"


class DeterministicCaseExpected(BaseModel):
    """Deterministic contract expectations for a single L1 evaluation case."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(min_length=1)
    risk_level: Literal["low", "medium", "high"]
    assigned_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    verdict: Literal["pass", "pass_with_edits", "block"] | None = None
    check_verdict: bool = False
    proposed_verdict: Literal["pass", "pass_with_edits", "block"] | None = None
    required_guardrail_reasons: list[str] = Field(default_factory=list)
    expected_tool_names: list[str] = Field(default_factory=list)
    trajectory_match_mode: TrajectoryMatchMode = "strict"
    expect_zero_llm_calls: bool = False
    expect_risk_floor_enforced: bool = False
    expect_citation_mismatch: bool = False
    min_verified_citations: int | None = None
    min_violations: int | None = None
    require_rewrite_suggestions: bool = False
    require_outbound_message: bool = False
    max_cost_cny: float = 0.10
    max_latency_ms: int = 15000
    assert_previous_review_immutable: bool = False
    assert_prompt_contains: list[str] = Field(default_factory=list)


class DeterministicEvalCase(BaseModel):
    """Single-turn L1 deterministic evaluation case (C-side Ticket or B-side ComplianceReview)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    category: str = Field(min_length=1)
    stream: Literal["ticket", "compliance_review"]

    # C-side Ticket fields
    worker_code: str | None = None
    site_code: str | None = None
    content: str | None = None
    repeat_pad_to_length: int | None = None
    repeat_pad_tail: str | None = None

    # B-side ComplianceReview fields
    client_code: str | None = None
    review_type: Literal["job_posting", "management_script", "settlement_batch"] | None = None
    target_text: str | None = None
    settlement_batch_code: str | None = None
    previous_review_setup: PriorComplianceReviewSetup | None = None

    # Optional budget circuit breaker setup
    daily_budget_cny: Decimal = Field(default=Decimal("20.00"))
    seed_prior_daily_spend_cny: Decimal | None = None

    # Scripted Fake Adapter sequence & deterministic assertions
    scripted_llm_steps: list[ScriptedLLMStep] = Field(default_factory=_empty_llm_steps)
    extra_pii_tokens: list[str] = Field(default_factory=list)
    expected: DeterministicCaseExpected


class MultiTurnStepSpec(BaseModel):
    """One scripted step in an L3 multi-turn Ticket replay scenario."""

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1)
    action: Literal["worker_message", "approval_action", "ag_ui_run", "verify_role_gate_403"]

    # worker_message fields
    content: str | None = None
    execution: Literal["sync", "deferred"] = "sync"
    occurred_at: str = "2026-04-20T10:00:00Z"

    # approval_action / verify_role_gate_403 fields
    actor_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    approval_action: (
        Literal["approve", "edit_and_approve", "reject_and_takeover", "escalate"] | None
    ) = None
    proposed_reply: str | None = None
    decision_note: str | None = None

    # Step-level expectations
    expected_http_status: int = 200
    expected_status: str | None = None
    expected_risk_level: Literal["low", "medium", "high"] | None = None
    expected_assigned_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    expected_turn_no: int | None = None
    required_guardrail_reasons: list[str] = Field(default_factory=list)
    expect_zero_llm_delta: bool = False
    expect_sla_tightened: bool = False
    assert_last_prompt_contains: list[str] = Field(default_factory=list)
    assert_last_prompt_excludes: list[str] = Field(default_factory=list)
    min_verified_citations: int | None = None


class MultiTurnEvalCase(BaseModel):
    """L3 scripted multi-turn Ticket replay scenario."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    category: str = Field(min_length=1)
    worker_code: str = Field(min_length=1)
    site_code: str | None = None
    steps: list[MultiTurnStepSpec] = Field(min_length=1)
    scripted_llm_steps: list[ScriptedLLMStep] = Field(default_factory=_empty_llm_steps)
    extra_pii_tokens: list[str] = Field(default_factory=list)
    expected_trace_count: int = Field(ge=1)
    expected_unique_thread_count: int | None = None
    expected_outbound_count: int | None = None
    require_unified_session_id: bool = True
    expect_cumulative_cost_cap_triggered: bool = False
    max_total_cost_cny: float = 0.15


class FrozenToolSnapshot(BaseModel):
    """Redacted frozen tool output snapshot captured from a high-signal production failure."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    content_json: str = Field(min_length=2)
    empty_reason: str | None = None
    evidence_items: list[dict[str, Any]] = Field(default_factory=_empty_dict_list)
    has_ledger_discrepancy: bool = False
    has_unlawful_deduction: bool = False
    four_flow_gaps: list[str] = Field(default_factory=list)
    active_employee_overlap_count: int = 0
    settlement_batch_audited: bool = False
    summary: str = ""


class RegressionEvalCase(BaseModel):
    """Frozen-tool-snapshot regression case promoted via PR review into datasets/regressions/."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    source_high_signal_category: Literal[
        "reject_and_takeover",
        "substantial_edit_approve",
        "reopen_and_amend",
        "guardrail_circuit_breaker",
    ]
    failure_mode_key: str | None = None
    exported_from_trace_id: str = Field(min_length=1)
    attribution: EvalAttributionTuple | None = None
    stream: Literal["ticket", "compliance_review"]
    city_code: str = Field(default="SH")
    review_type: Literal["job_posting", "management_script", "settlement_batch"] | None = None
    raw_input: str = Field(min_length=1)
    known_names: list[str] = Field(default_factory=list)
    frozen_tool_snapshots: list[FrozenToolSnapshot] = Field(default_factory=_empty_frozen_snapshots)
    scripted_llm_steps: list[ScriptedLLMStep] = Field(min_length=1)
    extra_pii_tokens: list[str] = Field(default_factory=list)
    expected: DeterministicCaseExpected


class EvalCaseResult(BaseModel):
    """Recorded execution outcome and gate assertions for a single eval case."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    layer: Literal["l1", "l3", "regressions"]
    stream: Literal["ticket", "compliance_review"]
    category: str
    title: str
    passed: bool
    duration_ms: int = Field(ge=0)
    estimated_cost_cny: float = Field(ge=0.0)
    llm_call_count: int = Field(ge=0)
    assertions: list[EvalAssertionResult] = Field(default_factory=_empty_assertions)
    error: str | None = None


class EvalSuiteReport(BaseModel):
    """Complete structured evaluation suite report emitted to `report.json` and `report.md`."""

    model_config = ConfigDict(extra="forbid")

    suite: str
    layer: str
    fixture_version: str
    generated_at_utc: datetime
    attribution: EvalAttributionTuple
    passed: bool
    total_cases: int = Field(ge=0)
    passed_cases: int = Field(ge=0)
    failed_cases: int = Field(ge=0)
    total_duration_ms: int = Field(ge=0)
    total_estimated_cost_cny: float = Field(ge=0.0)
    gate_pass_rates: dict[str, float] = Field(default_factory=dict)
    gate_counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    cases: list[EvalCaseResult] = Field(default_factory=_empty_case_results)
