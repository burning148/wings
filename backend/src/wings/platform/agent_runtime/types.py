"""统一 AgentRuntime、ToolRegistry 与 ToolPolicyGate 的核心领域类型（ADR-0009）。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wings.shared import ActorRole, AllowedEvidenceItem, RiskLevel


class CallerTrustScope(StrEnum):
    """调用工具时的信任边界作用域。"""

    SUBJECT_SCOPED = "subject_scoped"
    INTERNAL_STAFF = "internal_staff"


class ToolSideEffect(StrEnum):
    """标识已注册工具为只读还是会变更领域状态。"""

    READ_ONLY = "read_only"
    CONTROLLED_WRITE = "controlled_write"


class ToolRiskTier(StrEnum):
    """工具规格的基准操作风险等级。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PolicyDecision(StrEnum):
    """ToolPolicyGate 对单次工具调用的确定性判定结果。"""

    AUTO_ALLOW = "auto_allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


def _empty_dict() -> dict[str, Any]:
    return {}


def _empty_evidence_items() -> list[AllowedEvidenceItem]:
    return []


@dataclass(frozen=True, slots=True)
class ToolExecutionContext:
    """绑定到单次工具调用的确定性运行时上下文。"""

    trust_scope: CallerTrustScope
    actor_role: ActorRole | None = None
    staff_account_id: str | None = None
    worker_id: str | None = None
    client_id: str | None = None
    site_id: str | None = None
    work_item_type: str | None = None
    work_item_id: str | None = None
    thread_id: str | None = None
    turn_no: int = 1
    known_names: tuple[str, ...] = ()
    prescreen_risk_level: RiskLevel = RiskLevel.LOW
    guardrails_passed: bool = True


class ActionProposalPayload(BaseModel):
    """等待人工审批的待执行受控写操作载荷（拟议动作 / `ActionProposal`）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    action_type: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=_empty_dict)
    editable_fields: tuple[str, ...] = ()
    required_role: ActorRole
    continue_reasoning_after_approval: bool = False
    idempotency_key: str = Field(min_length=1)


class ToolInvocationResult(BaseModel):
    """ToolSpec 处理函数产出的结构化执行结果。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    tool_name: str = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=_empty_dict)
    evidence_items: list[AllowedEvidenceItem] = Field(default_factory=_empty_evidence_items)
    redacted: bool = True
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyVerdict:
    """ToolPolicyGate 评估产出的判定结论。"""

    decision: PolicyDecision
    reason: str
    required_role: ActorRole | None = None
    proposal: ActionProposalPayload | None = None
