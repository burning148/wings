"""统一 AgentRuntime、ToolRegistry 与 ToolPolicyGate 的核心领域类型（ADR-0009 / ADR-0017）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from wings.shared import (
    BUILTIN_ROLE_DEFINITIONS,
    ActorRole,
    AllowedEvidenceItem,
    DataScope,
    RiskLevel,
)

BulkQueryAuditCallback = Callable[
    [str, Mapping[str, Any], Mapping[str, Any], int],
    Awaitable[None],
]

_BUILTIN_ROLE_PERM_MAP: dict[str, frozenset[str]] = {
    role.code: frozenset(role.permission_codes) for role in BUILTIN_ROLE_DEFINITIONS
}


class CallerTrustScope(StrEnum):
    """调用工具时的信任边界作用域。"""

    SYSTEM_PIPELINE = "system_pipeline"
    INTERNAL_STAFF = "internal_staff"
    EXTERNAL_WORKER = "external_worker"
    EXTERNAL_CLIENT = "external_client"

    @property
    def is_external(self) -> bool:
        return self in (self.EXTERNAL_WORKER, self.EXTERNAL_CLIENT)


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
    staff_permissions: frozenset[str] | None = None
    data_scope: DataScope | None = None
    actor_role_label: str | None = None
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
    on_bulk_query: BulkQueryAuditCallback | None = None
    as_of: datetime | None = None
    approval_request_id: str | None = None
    proposal_id: str | None = None
    audit_event_id: str | None = None
    initiated_by_actor_type: str | None = None
    initiated_by_actor_id: str | None = None

    def resolve_effective_permissions(self) -> frozenset[str]:
        """解析调用者生效的功能权限点集合；显式传入时严格按集合校验。"""
        if self.staff_permissions is not None:
            return self.staff_permissions
        if self.actor_role is not None:
            return _BUILTIN_ROLE_PERM_MAP.get(self.actor_role.value, frozenset())
        return frozenset()

    def resolve_actor_role_label(self) -> str | None:
        """返回用于审计记录的角色编码字符串（兼容自定义角色）。"""
        if self.actor_role_label:
            return self.actor_role_label
        if self.actor_role is not None:
            return self.actor_role.value
        return None


class LedgerTargetScope(BaseModel):
    """锁定目标所在的数据域范围。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_id: str
    site_id: str | None = None


class PreconditionSnapshot(BaseModel):
    """预检读到的目标版本、实际数据域范围和可展示事实。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    entity_type: str
    entity_id: str
    expected_version: int
    target_scopes: tuple[LedgerTargetScope, ...]
    facts: dict[str, Any] = Field(default_factory=_empty_dict)
    worker_id: str | None = None

    def is_covered_by(self, data_scope: DataScope | None) -> bool:
        """要求数据域覆盖预检中定位的全部实际台账目标。"""
        return data_scope is not None and (
            data_scope.is_all or (
                bool(self.target_scopes)
                and all(
                    data_scope.covers(target.client_id, target.site_id)
                    for target in self.target_scopes
                )
            )
        )


@dataclass(frozen=True, slots=True)
class PreflightOutcome:
    """只读预检结论及审批使用的参数约束。"""

    decision: PolicyDecision
    required_permission: str | None = None
    high_impact_flags: tuple[str, ...] = ()
    denial_reason: str | None = None
    precondition_snapshot: PreconditionSnapshot | None = None
    preview: dict[str, Any] = field(default_factory=_empty_dict)


class LedgerChange(BaseModel):
    """登记台账实体的业务审计事实，供统一策略门禁存证。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    before: dict[str, Any]
    after: dict[str, Any]
    delta_hours: str | None = None
    delta_amount_cny: str | None = None
    reversal_of_audit_event_id: str | None = None
    reversal_of_adjustment_id: str | None = None
    adjustment_id: str | None = None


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
    required_permission: str | None = None
    continue_reasoning_after_approval: bool = False
    idempotency_key: str = Field(min_length=1)
    high_impact_flags: tuple[str, ...] = ()
    precondition_snapshot: PreconditionSnapshot | None = None
    preview: dict[str, Any] = Field(default_factory=_empty_dict)

    def can_view(self, data_scope: DataScope) -> bool:
        """仅向覆盖拟议动作实际目标的员工展示台账快照。"""
        return self.precondition_snapshot is None or self.precondition_snapshot.is_covered_by(
            data_scope
        )


class ToolInvocationResult(BaseModel):
    """ToolSpec 处理函数产出的结构化执行结果。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    tool_name: str = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=_empty_dict)
    evidence_items: list[AllowedEvidenceItem] = Field(default_factory=_empty_evidence_items)
    ledger_change: LedgerChange | None = Field(default=None, exclude=True)
    applied_high_impact_flags: tuple[str, ...] = Field(default=(), exclude=True)
    redacted: bool = True
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyVerdict:
    """ToolPolicyGate 评估产出的判定结论。"""

    decision: PolicyDecision
    reason: str
    required_role: ActorRole | None = None
    required_permission: str | None = None
    proposal: ActionProposalPayload | None = None
