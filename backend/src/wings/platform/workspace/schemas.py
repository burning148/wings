"""Pure Pydantic DTOs for WorkThreads, Copilot, and ThreadCommands (ADR-0008)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from wings.shared import ActorRole, RiskLevel

ThreadCategory = Literal["Ticket", "ComplianceReview", "Copilot"]
ThreadStatus = Literal[
    "pending",
    "resolved",
    "auto_closed",
    "escalated",
    "human_takeover",
    "chatting",
]
ThreadRiskLevel = Literal["low", "medium", "high", "neutral"]
ThreadMessageSender = Literal["user", "ai", "incoming", "system"]
DraftKind = Literal["outbound_reply", "compliance_rewrite", "settlement_block"]
ThreadCommandIntent = Literal[
    "rewrite_draft",
    "read_only_followup",
    "escalate",
    "takeover",
    "amend",
]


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


class CopilotFactPair(BaseModel):
    """Single key-value item inside an inline conversation fact card."""

    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    emphasis: bool = False


class CopilotFactCard(BaseModel):
    """Structured fact summary card embedded inside a Copilot AI message."""

    model_config = ConfigDict(extra="forbid")

    title: str
    items: list[CopilotFactPair] = Field(default_factory=_empty_copilot_fact_pairs)


class CopilotDiffItem(BaseModel):
    """Before/after compliance rewrite comparison row for ad-hoc pre-review."""

    model_config = ConfigDict(extra="forbid")

    original: str
    rewritten: str
    reason: str


class CopilotEvidenceItem(BaseModel):
    """Clean business-readable evidence citation without raw JSON/trace fields."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    title: str
    detail: str


class CopilotDraftPayload(BaseModel):
    """Copyable and editable ad-hoc compliance rewrite card (zero DB write side effects)."""

    model_config = ConfigDict(extra="forbid")

    title: str
    verdict: Literal["pass", "pass_with_edits", "block"]
    verdict_label: str
    risk_level: RiskLevel
    diffs: list[CopilotDiffItem] = Field(default_factory=_empty_copilot_diffs)
    rewritten_text: str
    guardrail_note: str


class CopilotTurnResult(BaseModel):
    """Final PII-scrubbed, zero-leak outcome returned to CopilotSessionService."""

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


class ThreadCommandActionConfirm(BaseModel):
    """Prepared inline action confirmation card (not yet executed)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["escalate", "takeover", "amend"]
    title: str
    description: str
    confirm_label: str
    resolved: bool = False
    meta: dict[str, str] = Field(default_factory=dict)


class ThreadCommandResult(BaseModel):
    """Final PII-scrubbed, guardrail-verified outcome returned to WorkspaceActionService."""

    model_config = ConfigDict(extra="forbid")

    intent: ThreadCommandIntent
    reply_text: str
    redacted_user_message: str
    rewritten_draft: str | None = None
    pii_redacted: bool = False
    fact_summary_card: CopilotFactCard | None = None
    evidence_items: list[CopilotEvidenceItem] = Field(default_factory=_empty_copilot_evidence)
    action_confirm: ThreadCommandActionConfirm | None = None


class WorkspaceFactPair(BaseModel):
    """Single key-value pair displayed inside a conversation fact card."""

    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    emphasis: bool = False


class WorkspaceFactCard(BaseModel):
    """Structured fact summary card embedded inside an AI message."""

    model_config = ConfigDict(extra="forbid")

    title: str
    items: list[WorkspaceFactPair] = Field(default_factory=_empty_fact_pairs)


class WorkspaceActionConfirm(BaseModel):
    """Lightweight inline confirmation card driven by backend ActionProposal metadata."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    title: str
    description: str
    confirm_label: str
    resolved: bool = False
    success_message: str | None = None


class WorkspaceDiffItem(BaseModel):
    """Before/after compliance rewrite comparison row."""

    model_config = ConfigDict(extra="forbid")

    original: str
    rewritten: str
    reason: str


class WorkspaceEvidenceItem(BaseModel):
    """Clean business-readable evidence citation (zero raw technical/trace fields)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    title: str
    detail: str


class WorkspaceDraftView(BaseModel):
    """Editable draft card waiting for explicit human confirmation."""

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


class WorkThreadMessageView(BaseModel):
    """Single message turn in a WorkThread conversation stream."""

    model_config = ConfigDict(extra="forbid")

    id: str
    sender: ThreadMessageSender
    sender_name: str
    timestamp: str
    text: str
    fact_summary_card: WorkspaceFactCard | None = None
    action_confirm: WorkspaceActionConfirm | None = None
    created_at: datetime


class WorkThreadSummary(BaseModel):
    """Sidebar thread item under 待你确认 or 近期记录."""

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


class WorkThreadListResponse(BaseModel):
    """Role-scoped thread list grouped into pending and recent sections."""

    model_config = ConfigDict(extra="forbid")

    pending: list[WorkThreadSummary]
    recent: list[WorkThreadSummary]


class WorkThreadDetail(BaseModel):
    """Unified conversation detail for Variant A workspace canvas."""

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


class CreateWorkThreadRequest(BaseModel):
    """Optional payload to create a new Copilot WorkThread."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=200)


class ConfirmWorkThreadRequest(BaseModel):
    """Payload for single primary CTA confirmation on a pending WorkThread."""

    model_config = ConfigDict(extra="forbid")

    edited_content: str | None = Field(default=None)
    decision_note: str | None = Field(default=None, max_length=1000)


class SendThreadMessageRequest(BaseModel):
    """Natural-language conversational action command on a Ticket or ComplianceReview thread."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=6000)


class WorkspaceThreadMutationResponse(BaseModel):
    """Unified thread mutation response returning refreshed WorkThreadDetail."""

    model_config = ConfigDict(extra="forbid")

    thread: WorkThreadDetail


class CopilotMessageRequest(BaseModel):
    """User message submitted inside a Copilot WorkThread."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=6000)


class CopilotMessageResponse(BaseModel):
    """Updated WorkThreadDetail plus optional copyable ad-hoc compliance draft."""

    model_config = ConfigDict(extra="forbid")

    thread: WorkThreadDetail
    copilot_draft: CopilotDraftPayload | None = None
