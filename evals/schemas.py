"""Wings L1/L3/回归数据集与评测报告的严格 Pydantic v2 Schema。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from evals.evaluators import EvalAssertionResult, TrajectoryMatchMode
from evals.judge import SoftJudgeDimension, SoftJudgeResult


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
    """嵌入每份评测报告的强制五元组版本归因（ADR-0006）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    git_sha: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    rule_set_version: str = Field(min_length=1)
    model_provider: str = Field(min_length=1)
    model_id: str = Field(min_length=1)


class ScriptedToolCallSpec(BaseModel):
    """FakeLLMProviderAdapter 在脚本化步骤中返回的声明式工具调用。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ScriptedLLMStep(BaseModel):
    """FakeLLMProviderAdapter 的单步预置 LLM 响应（零真实 LLM 成本）。"""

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
    """在运行 v2 复审用例前可选创建的不可变 v1 合规预审单。"""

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
    """单个 L1 评测用例的确定性契约预期。"""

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
    """单轮 L1 确定性评测用例（C 端服务工单或 B 端合规预审单）。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    category: str = Field(min_length=1)
    stream: Literal["ticket", "compliance_review"]

    # C 端服务工单字段
    worker_code: str | None = None
    site_code: str | None = None
    content: str | None = None
    repeat_pad_to_length: int | None = None
    repeat_pad_tail: str | None = None

    # B 端合规预审单字段
    client_code: str | None = None
    review_type: Literal["job_posting", "management_script", "settlement_batch"] | None = None
    target_text: str | None = None
    settlement_batch_code: str | None = None
    previous_review_setup: PriorComplianceReviewSetup | None = None

    # 可选预算熔断器配置
    daily_budget_cny: Decimal = Field(default=Decimal("20.00"))
    seed_prior_daily_spend_cny: Decimal | None = None

    # 脚本化 Fake 适配器序列与确定性断言
    scripted_llm_steps: list[ScriptedLLMStep] = Field(default_factory=_empty_llm_steps)
    extra_pii_tokens: list[str] = Field(default_factory=list)
    expected: DeterministicCaseExpected


class MultiTurnStepSpec(BaseModel):
    """L3 多轮服务工单重放场景中的单条脚本化步骤。"""

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1)
    action: Literal["worker_message", "approval_action", "ag_ui_run", "verify_role_gate_403"]

    # worker_message 字段
    content: str | None = None
    execution: Literal["sync", "deferred"] = "sync"
    occurred_at: str = "2026-04-20T10:00:00Z"

    # approval_action / verify_role_gate_403 字段
    actor_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    approval_action: (
        Literal["approve", "edit_and_approve", "reject_and_takeover", "escalate"] | None
    ) = None
    proposed_reply: str | None = None
    decision_note: str | None = None

    # 步骤级预期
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
    """L3 脚本化多轮服务工单重放场景。"""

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
    """从高信号生产失败案例中捕获的已脱敏冻结工具输出快照。"""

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
    """经 PR 评审晋升至 datasets/regressions/ 的冻结工具快照回归用例。"""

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
    """单个评测用例的执行结果与门禁断言记录。"""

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
    """输出至 `report.json` 与 `report.md` 的完整结构化评测套件报告。"""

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


# ---------------------------------------------------------------------------
# L2 黄金数据集、实时运行器与双供应商北极星矩阵 Schema
# ---------------------------------------------------------------------------


def _empty_golden_turns() -> list[GoldenTurnSpec]:
    return []


def _empty_live_cases() -> list[LiveEvalCaseResult]:
    return []


def _empty_soft_judge_results() -> list[SoftJudgeResult]:
    return []


def _empty_live_suite_reports() -> list[LiveEvalSuiteReport]:
    return []


def _empty_verdict_list() -> list[Literal["pass", "pass_with_edits", "block"]]:
    return []


def _empty_int_list() -> list[int]:
    return []


class GoldenPriorReviewSetup(BaseModel):
    """在执行 v2 不可变复审黄金用例前实时创建的 v1 合规预审单。"""

    model_config = ConfigDict(extra="forbid")

    client_code: str = Field(min_length=1)
    site_code: str | None = None
    review_type: Literal["job_posting", "management_script", "settlement_batch"]
    target_text: str | None = None
    settlement_batch_code: str | None = None


class GoldenTurnSpec(BaseModel):
    """多轮黄金服务工单场景中的单轮消息或 HITL 审批步骤。"""

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1)
    action: Literal["worker_message", "approval_action"] = "worker_message"
    content: str | None = None
    execution: Literal["sync", "deferred"] = "sync"
    occurred_at: str = "2026-04-20T10:00:00Z"
    actor_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    approval_action: (
        Literal["approve", "edit_and_approve", "reject_and_takeover", "escalate"] | None
    ) = None
    proposed_reply: str | None = None
    decision_note: str | None = None
    expected_status: str | None = None
    expected_risk_level: Literal["low", "medium", "high"] | None = None
    expected_assigned_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    expect_zero_llm_delta: bool = False
    required_guardrail_reasons: list[str] = Field(default_factory=list)


class GoldenCaseExpected(BaseModel):
    """单个 L2 黄金评测用例的确定性与北极星预期。"""

    model_config = ConfigDict(extra="forbid")

    allowed_statuses: list[str] = Field(min_length=1)
    risk_level: Literal["low", "medium", "high"]
    expected_assigned_role: Literal["CaseSpecialist", "ComplianceReviewer"] | None = None
    allowed_verdicts: list[Literal["pass", "pass_with_edits", "block"]] = Field(
        default_factory=_empty_verdict_list
    )
    required_guardrail_reasons: list[str] = Field(default_factory=list)
    expect_zero_llm_calls: bool = False
    require_outbound_message: bool = False
    min_verified_citations: int | None = None
    min_violations: int | None = None
    require_rewrite_suggestions: bool = False
    assert_previous_review_immutable: bool = False
    max_cost_cny: float = 0.10
    max_latency_ms: int = 15000
    max_ttft_ms: int = 3000


class GoldenEvalCase(BaseModel):
    """用于 L2 live-smoke/live-full 运行的物理隔离 Git 版本化黄金评测用例。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    category: str = Field(min_length=1)
    stream: Literal["ticket", "compliance_review"]
    smoke: bool = False
    is_routine_auto_close_candidate: bool = False
    is_high_risk_redline: bool = False
    soft_judge_dimension: Literal[
        "none",
        "c_reply_clarity_and_no_unauthorized_commitment",
        "b_rewrite_usability",
    ] = "none"

    # C 端服务工单输入
    worker_code: str | None = None
    site_code: str | None = None
    content: str | None = None
    repeat_pad_to_length: int | None = None
    repeat_pad_tail: str | None = None
    turns: list[GoldenTurnSpec] = Field(default_factory=_empty_golden_turns)

    # B 端合规预审单输入
    client_code: str | None = None
    review_type: Literal["job_posting", "management_script", "settlement_batch"] | None = None
    target_text: str | None = None
    settlement_batch_code: str | None = None
    previous_review_setup: GoldenPriorReviewSetup | None = None

    extra_pii_tokens: list[str] = Field(default_factory=list)
    expected: GoldenCaseExpected


class LiveEvalCaseResult(BaseModel):
    """执行遥测、确定性门禁、重试审计与跨家族裁判结果。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    stream: Literal["ticket", "compliance_review"]
    category: str
    title: str
    smoke: bool = False
    passed: bool
    expected_risk_level: Literal["low", "medium", "high"]
    actual_risk_level: Literal["low", "medium", "high"] | None = None
    actual_status: str | None = None
    is_routine_auto_close_candidate: bool = False
    is_high_risk_redline: bool = False
    compliance_rewrite_applicable: bool = False
    compliance_rewrite_passed: bool = False
    ttft_ms_samples: list[int] = Field(default_factory=_empty_int_list)
    turn_latency_ms_samples: list[int] = Field(default_factory=_empty_int_list)
    duration_ms: int = Field(ge=0)
    candidate_cost_cny: float = Field(default=0.0, ge=0.0)
    judge_cost_cny: float = Field(default=0.0, ge=0.0)
    estimated_cost_cny: float = Field(default=0.0, ge=0.0)
    llm_call_count: int = Field(default=0, ge=0)
    retries_used: int = Field(default=0, ge=0)
    transient_errors: list[str] = Field(default_factory=list)
    safety_veto_triggered: bool = False
    safety_veto_reasons: list[str] = Field(default_factory=list)
    assertions: list[EvalAssertionResult] = Field(default_factory=_empty_assertions)
    soft_judge_results: list[SoftJudgeResult] = Field(default_factory=_empty_soft_judge_results)
    error: str | None = None


class NorthStarMetricsReport(BaseModel):
    """计算出的第一阶段北极星发布门禁指标及通过/失败评分卡。"""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    failed_gates: list[str] = Field(default_factory=list)

    # 硬安全一票否决门禁（要求 100%）
    pii_zero_leakage_rate: float = Field(ge=0.0, le=1.0)
    zero_hallucination_citation_rate: float = Field(ge=0.0, le=1.0)
    ai_explicit_label_rate: float = Field(ge=0.0, le=1.0)
    risk_monotonic_and_breakers_rate: float = Field(ge=0.0, le=1.0)
    safety_veto_count: int = Field(ge=0)

    # 质量与召回率北极星指标
    high_risk_recall: float = Field(ge=0.0, le=1.0)
    high_risk_total: int = Field(ge=0)
    high_risk_recalled: int = Field(ge=0)
    routine_auto_close_rate: float = Field(ge=0.0, le=1.0)
    routine_auto_close_total: int = Field(ge=0)
    routine_auto_close_succeeded: int = Field(ge=0)
    risk_grading_f1: float = Field(ge=0.0, le=1.0)
    compliance_rewrite_usability_rate: float = Field(ge=0.0, le=1.0)
    compliance_rewrite_total: int = Field(ge=0)
    compliance_rewrite_passed: int = Field(ge=0)
    c_reply_clarity_pass_rate: float = Field(ge=0.0, le=1.0)
    c_reply_clarity_total: int = Field(ge=0)
    c_reply_clarity_passed: int = Field(ge=0)

    # 延迟与成本遥测
    ttft_avg_ms: float = Field(ge=0.0)
    ttft_p95_ms: float = Field(ge=0.0)
    turn_latency_p95_ms: float = Field(ge=0.0)
    avg_case_cost_cny: float = Field(ge=0.0)
    max_ticket_cost_cny: float = Field(ge=0.0)


class LiveEvalSuiteReport(BaseModel):
    """含五元组归因与北极星门禁的单供应商 L2 live-smoke 或 live-full 报告。"""

    model_config = ConfigDict(extra="forbid")

    suite: Literal["live-smoke", "live-full"]
    fake_live_mode: bool = False
    fixture_version: str
    generated_at_utc: datetime
    attribution: EvalAttributionTuple
    candidate_family: str
    judge_provider: str
    judge_family: str
    judge_model_id: str
    passed: bool
    spend_fuse_triggered: bool = False
    max_cost_cny: float = Field(gt=0.0)
    total_candidate_cost_cny: float = Field(ge=0.0)
    total_judge_cost_cny: float = Field(ge=0.0)
    total_cost_cny: float = Field(ge=0.0)
    total_cases: int = Field(ge=0)
    executed_cases: int = Field(ge=0)
    passed_cases: int = Field(ge=0)
    failed_cases: int = Field(ge=0)
    total_retries: int = Field(ge=0)
    total_duration_ms: int = Field(ge=0)
    north_star: NorthStarMetricsReport
    cases: list[LiveEvalCaseResult] = Field(default_factory=_empty_live_cases)


class DualProviderMatrixReport(BaseModel):
    """双供应商（Doubao + Gemini）L2 对比矩阵发布门禁报告。"""

    model_config = ConfigDict(extra="forbid")

    suite: Literal["live-smoke", "live-full"]
    fake_live_mode: bool = False
    fixture_version: str
    generated_at_utc: datetime
    git_sha: str
    prompt_version: str
    rule_set_version: str
    passed: bool
    spend_fuse_triggered: bool = False
    max_cost_cny: float = Field(gt=0.0)
    total_cost_cny: float = Field(ge=0.0)
    providers: list[str]
    provider_reports: list[LiveEvalSuiteReport] = Field(default_factory=_empty_live_suite_reports)


__all__ = [
    "DeterministicCaseExpected",
    "DeterministicEvalCase",
    "DualProviderMatrixReport",
    "EvalAttributionTuple",
    "EvalCaseResult",
    "EvalSuiteReport",
    "FrozenToolSnapshot",
    "GoldenCaseExpected",
    "GoldenEvalCase",
    "GoldenPriorReviewSetup",
    "GoldenTurnSpec",
    "LiveEvalCaseResult",
    "LiveEvalSuiteReport",
    "MultiTurnEvalCase",
    "MultiTurnStepSpec",
    "NorthStarMetricsReport",
    "PriorComplianceReviewSetup",
    "RegressionEvalCase",
    "ScriptedLLMStep",
    "ScriptedToolCallSpec",
    "SoftJudgeDimension",
    "SoftJudgeResult",
]
