"""工作会话（WorkThread）、Copilot 与 ThreadCommand 的纯 Pydantic DTO（ADR-0008）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from wings.platform.agent_runtime import ActionProposalPayload
from wings.shared import ActorRole, RiskLevel

ThreadCategory = Literal["Ticket", "ComplianceReview", "Copilot"]
ThreadListView = Literal["active", "archived"]
ThreadStatus = Literal[
    "pending",
    "resolved",
    "auto_closed",
    "human_takeover",
    "chatting",
]
ThreadRiskLevel = Literal["low", "medium", "high", "neutral"]
ThreadMessageSender = Literal["user", "ai", "incoming", "system"]
TraceStepStatus = Literal["running", "done"]
TraceStepKind = Literal["thinking", "tool", "writing"]
TraceFinishReason = Literal[
    "completed",
    "stopped",
    "interrupted_by_restart",
    "worker_crashed",
]
WorkThreadRunStatus = Literal["idle", "running", "stopping"]
DraftKind = Literal["outbound_reply", "compliance_rewrite", "settlement_block"]
ThreadCommandIntent = Literal[
    "rewrite_draft",
    "read_only_followup",
    "takeover",
    "amend",
]


def _empty_summaries() -> list[WorkThreadSummary]:
    return []


def _empty_messages() -> list[WorkThreadMessageView]:
    return []


def _empty_evidence() -> list[WorkspaceEvidenceItem]:
    return []


def _empty_fact_pairs() -> list[WorkspaceFactPair]:
    return []


def _empty_sent_messages() -> list[str]:
    return []


def _empty_copilot_fact_pairs() -> list[CopilotFactPair]:
    return []


def _empty_copilot_diffs() -> list[CopilotDiffItem]:
    return []


def _empty_copilot_evidence() -> list[CopilotEvidenceItem]:
    return []


def _empty_trace_steps() -> list[WorkThreadTraceStep]:
    return []


class WorkThreadTraceStep(BaseModel):
    """持久化至消息轨迹的脱敏、业务可读执行步骤。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    status: TraceStepStatus
    kind: TraceStepKind
    detail: str | None = None


class WorkThreadTrace(BaseModel):
    """随 AI 消息落盘并用于刷新回看的执行轨迹摘要。"""

    model_config = ConfigDict(extra="forbid")

    steps: list[WorkThreadTraceStep] = Field(default_factory=_empty_trace_steps)
    duration_seconds: float = Field(ge=0.0)
    finish_reason: TraceFinishReason = "completed"


class CopilotFactPair(BaseModel):
    """会话内嵌事实卡片中的单个键值对条目。"""

    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    emphasis: bool = False


class CopilotFactCard(BaseModel):
    """嵌入 Copilot AI 消息中的结构化事实摘要卡片。"""

    model_config = ConfigDict(extra="forbid")

    title: str
    items: list[CopilotFactPair] = Field(default_factory=_empty_copilot_fact_pairs)


class CopilotDiffItem(BaseModel):
    """即席合规预审的前后合规改写对比行。"""

    model_config = ConfigDict(extra="forbid")

    original: str
    rewritten: str
    reason: str


class CopilotEvidenceItem(BaseModel):
    """不含原始 JSON/轨迹字段的清晰业务可读证据引证。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    title: str
    detail: str


class CopilotDraftPayload(BaseModel):
    """可复制和编辑的即席合规改写卡片（零数据库写副作用）。"""

    model_config = ConfigDict(extra="forbid")

    title: str
    verdict: Literal["pass", "pass_with_edits", "block"]
    verdict_label: str
    risk_level: RiskLevel
    diffs: list[CopilotDiffItem] = Field(default_factory=_empty_copilot_diffs)
    rewritten_text: str
    guardrail_note: str


class CopilotTurnResult(BaseModel):
    """返回给 CopilotSessionService 的最终 PII 脱敏、零泄漏结果。"""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["factual_lookup", "ad_hoc_compliance"]
    subtitle: str
    reply_text: str
    fact_summary_card: CopilotFactCard | None = None
    evidence_summary: str = ""
    evidence_items: list[CopilotEvidenceItem] = Field(default_factory=_empty_copilot_evidence)
    copilot_draft: CopilotDraftPayload | None = None
    redacted_user_message: str
    suggested_title: str
    pending_proposal: ActionProposalPayload | None = None


class ThreadCommandActionConfirm(BaseModel):
    """已准备好的内联动作确认卡片（尚未执行）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["takeover", "amend"]
    title: str
    description: str
    confirm_label: str
    resolved: bool = False
    meta: dict[str, str] = Field(default_factory=dict)


class ThreadCommandResult(BaseModel):
    """返回给 WorkspaceActionService 的最终 PII 脱敏且通过护栏校验的结果。"""

    model_config = ConfigDict(extra="forbid")

    intent: ThreadCommandIntent
    reply_text: str
    redacted_user_message: str
    rewritten_draft: str | None = None
    pii_redacted: bool = False
    fact_summary_card: CopilotFactCard | None = None
    evidence_items: list[CopilotEvidenceItem] = Field(default_factory=_empty_copilot_evidence)
    action_confirm: ThreadCommandActionConfirm | None = None
    pending_proposal: ActionProposalPayload | None = None


class WorkspaceFactPair(BaseModel):
    """展示在会话事实卡片中的单个键值对。"""

    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    emphasis: bool = False


class WorkspaceFactCard(BaseModel):
    """嵌入 AI 消息中的结构化事实摘要卡片。"""

    model_config = ConfigDict(extra="forbid")

    title: str
    items: list[WorkspaceFactPair] = Field(default_factory=_empty_fact_pairs)


class WorkspaceActionConfirm(BaseModel):
    """由后端拟议动作（ActionProposal）元数据驱动的轻量内联确认卡片。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    title: str
    description: str
    confirm_label: str
    resolved: bool = False
    success_message: str | None = None
    proposal: ActionProposalPayload | None = None
    status: Literal["pending", "approved", "rejected", "cancelled"] | None = None
    execution_result: dict[str, Any] | None = None


def build_ledger_action_card(proposal: ActionProposalPayload, staff_id: str) -> dict[str, Any]:
    """构建持久化拟议动作确认卡，批准前保留完整预检快照。"""
    return WorkspaceActionConfirm(
        id=proposal.proposal_id,
        kind="ledger_write",
        title=proposal.title,
        description=proposal.description,
        confirm_label="批准并执行",
        proposal=proposal,
        status="pending",
    ).model_dump(mode="json") | {"_proposed_by_staff_id": staff_id}


class WorkspaceDiffItem(BaseModel):
    """合规改写前后对比行。"""

    model_config = ConfigDict(extra="forbid")

    original: str
    rewritten: str
    reason: str


class WorkspaceEvidenceItem(BaseModel):
    """清晰业务可读的证据引证（零原始技术/轨迹字段）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    title: str
    detail: str


class WorkspaceDraftView(BaseModel):
    """等待人工显式确认的可编辑草稿卡片。"""

    model_config = ConfigDict(extra="forbid")

    kind: DraftKind
    recipient_label: str
    primary_action_label: str
    content: str
    approval_id: str
    guardrail_note: str
    diffs: list[WorkspaceDiffItem] | None = None
    batch_metrics: list[WorkspaceFactPair] | None = None
    edited_by_human: bool = False
    action_proposals: list[ActionProposalPayload] = Field(
        default_factory=list[ActionProposalPayload]
    )
    high_impact_flags: list[str] = Field(default_factory=list)


class WorkThreadMessageView(BaseModel):
    """工作会话（WorkThread）对话流中的单条消息轮次。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    sender: ThreadMessageSender
    sender_name: str
    timestamp: str
    text: str
    fact_summary_card: WorkspaceFactCard | None = None
    action_confirm: WorkspaceActionConfirm | None = None
    trace: WorkThreadTrace | None = None
    created_at: datetime


class WorkThreadSummary(BaseModel):
    """侧边栏「待你确认」或「近期记录」分组下的工作会话条目。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    category: ThreadCategory
    entity_type: Literal["Ticket", "ComplianceReview"] | None = None
    entity_id: str | None = None
    assigned_role: ActorRole | None = None
    title: str
    subtitle: str
    status: ThreadStatus
    risk_level: ThreadRiskLevel
    risk_label: str
    updated_at: datetime
    updated_at_label: str
    custom_title: str | None = None
    title_locked: bool = False
    is_pinned: bool = False
    pinned_at: datetime | None = None
    is_archived: bool = False
    archived_at: datetime | None = None
    is_running: bool = False
    run_status: WorkThreadRunStatus = "idle"
    match_snippet: str | None = None
    uncovered_scope_warning: bool = False
    uncovered_scope_message: str | None = None


class WorkThreadListResponse(BaseModel):
    """按角色作用域筛选的工作会话列表，支持置顶、待办、常规游标分页与检索片段。"""

    model_config = ConfigDict(extra="forbid")

    pending: list[WorkThreadSummary]
    pinned: list[WorkThreadSummary] = Field(default_factory=_empty_summaries)
    recent: list[WorkThreadSummary]
    next_cursor: str | None = None
    has_more: bool = False


class WorkThreadDetail(BaseModel):
    """Variant A 工作空间画布使用的统一会话详情视图。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    category: ThreadCategory
    entity_type: Literal["Ticket", "ComplianceReview"] | None = None
    entity_id: str | None = None
    owner_staff_id: str | None = None
    assigned_role: ActorRole | None = None
    title: str
    subtitle: str
    status: ThreadStatus
    risk_level: ThreadRiskLevel
    risk_label: str
    created_at: datetime
    updated_at: datetime
    updated_at_label: str
    messages: list[WorkThreadMessageView] = Field(default_factory=_empty_messages)
    evidence_summary: str = ""
    evidence_items: list[WorkspaceEvidenceItem] = Field(default_factory=_empty_evidence)
    draft: WorkspaceDraftView | None = None
    copilot_draft: CopilotDraftPayload | None = None
    sent_messages: list[str] = Field(default_factory=_empty_sent_messages)
    sent_summary: str | None = None
    read_only_reason: str | None = None
    custom_title: str | None = None
    title_locked: bool = False
    is_pinned: bool = False
    pinned_at: datetime | None = None
    is_archived: bool = False
    archived_at: datetime | None = None
    is_running: bool = False
    run_status: WorkThreadRunStatus = "idle"
    uncovered_scope_warning: bool = False
    uncovered_scope_message: str | None = None


class CreateWorkThreadRequest(BaseModel):
    """创建新 Copilot 工作会话（WorkThread）的可选请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=200)


class ConfirmWorkThreadRequest(BaseModel):
    """待确认工作会话（WorkThread）上单一主操作按钮的确认载荷。"""

    model_config = ConfigDict(extra="forbid")

    action_edits: dict[str, dict[str, Any]] = Field(default_factory=dict)
    edited_content: str | None = Field(default=None)
    decision_note: str | None = Field(default=None, max_length=1000)


class ResolveThreadActionRequest(BaseModel):
    """提交内联拟议动作的批准、拒绝或取消。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject", "cancel"] = "approve"
    edited_fields: dict[str, Any] = Field(default_factory=dict)
    decision_note: str | None = Field(default=None, max_length=1000)


class SendThreadMessageRequest(BaseModel):
    """服务工单或合规预审单会话上的自然语言对话操作指令。"""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=6000)


class WorkspaceThreadMutationResponse(BaseModel):
    """返回刷新后 WorkThreadDetail 的统一会话变更响应。"""

    model_config = ConfigDict(extra="forbid")

    thread: WorkThreadDetail


class CopilotMessageRequest(BaseModel):
    """在 Copilot 工作会话（WorkThread）中提交的用户消息。"""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=6000)


class CopilotMessageResponse(BaseModel):
    """更新后的 WorkThreadDetail 及可选的可复制即席合规草稿。"""

    model_config = ConfigDict(extra="forbid")

    thread: WorkThreadDetail
    copilot_draft: CopilotDraftPayload | None = None


class UpdateThreadViewStateRequest(BaseModel):
    """按员工账号更新工作会话（WorkThread）个人视图状态（ThreadViewState）的请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    custom_title: str | None = Field(default=None, max_length=256)
    pinned: bool | None = None
    archived: bool | None = None
    deleted: bool | None = None


class ThreadViewStateResponse(BaseModel):
    """更新后的账号级会话视图状态（ThreadViewState）响应。"""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    title: str
    custom_title: str | None = None
    title_locked: bool = False
    is_pinned: bool = False
    pinned_at: datetime | None = None
    is_archived: bool = False
    archived_at: datetime | None = None
    is_deleted: bool = False
    deleted_at: datetime | None = None
