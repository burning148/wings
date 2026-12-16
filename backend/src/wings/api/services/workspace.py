"""Unified WorkThread query & Copilot creation service for the Variant A workspace."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import CopilotDraftPayload
from wings.api.auth import AuthenticatedStaff
from wings.delivery_and_audit import AuditEventRecord, OutboundMessageRecord
from wings.domain_ledger import (
    ApprovalRequest,
    Client,
    ComplianceReview,
    DispositionPlan,
    SettlementBatch,
    Site,
    Ticket,
    TicketMessage,
    Worker,
    WorkThread,
    WorkThreadMessage,
)
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    ComplianceReviewStatus,
    EvidenceCitation,
    EvidenceSourceType,
    TicketStatus,
)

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

_CST_OFFSET = timedelta(hours=8)
_RISK_SORT_ORDER: dict[str, int] = {
    "high": 0,
    "medium": 1,
    "low": 2,
    "neutral": 3,
}

_REVIEW_TYPE_LABELS: dict[str, str] = {
    "job_posting": "招聘文案合规预审",
    "management_script": "管理话术合规预审",
    "settlement_batch": "结算批次合规预审",
}

_ATTENDANCE_LABELS: dict[str, str] = {
    "normal": "正常考勤",
    "overtime_unpaid": "存在待核延长工时",
    "missing_clock_out": "下班缺卡",
    "missing_clock_in": "上班缺卡",
    "late": "迟到",
}

_PAYOUT_STATUS_LABELS: dict[str, str] = {
    "paid": "已发放",
    "failed": "打款失败",
    "pending_settlement": "待结算",
    "processing": "处理中",
}


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_hhmm(dt: datetime) -> str:
    return (_to_utc(dt) + _CST_OFFSET).strftime("%H:%M")


def _truncate(text: str | None, limit: int = 44) -> str:
    if not text:
        return ""
    cleaned = " ".join(text.strip().split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 1]}…"


truncate_text = _truncate


def _make_entity_thread_id(
    entity_type: Literal["Ticket", "ComplianceReview"],
    entity_id: str,
) -> str:
    prefix = "tkt-" if entity_type == "Ticket" else "cr-"
    candidate = f"{prefix}{entity_id}"
    if len(candidate) <= 64:
        return candidate
    digest = hashlib.sha256(entity_id.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}{digest}"


make_entity_thread_id = _make_entity_thread_id


def _parse_entity_thread_id(
    thread_id: str,
) -> tuple[Literal["Ticket", "ComplianceReview"], str] | None:
    if thread_id.startswith("tkt-") and len(thread_id) > 4:
        return "Ticket", thread_id[4:]
    if thread_id.startswith("cr-") and len(thread_id) > 3:
        return "ComplianceReview", thread_id[3:]
    return None


parse_entity_thread_id = _parse_entity_thread_id


def _resolve_risk_label(status_val: ThreadStatus, risk_level: ThreadRiskLevel) -> str:
    if status_val == "auto_closed":
        return "AI 已闭环"
    if status_val == "resolved":
        return "已处理"
    if status_val == "escalated":
        return "已升级转交"
    if status_val == "human_takeover":
        return "人工接管"
    if status_val == "chatting":
        return "自由对话"
    if risk_level == "high":
        return "高危复核"
    if risk_level in ("medium", "low"):
        return "需确认"
    return "自由对话"


def _empty_messages() -> list[WorkThreadMessageView]:
    return []


def _empty_evidence() -> list[WorkspaceEvidenceItem]:
    return []


def _empty_fact_pairs() -> list[WorkspaceFactPair]:
    return []


def _empty_sent_messages() -> list[str]:
    return []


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
    """Lightweight inline confirmation card for escalate / takeover / amend actions."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["escalate", "takeover", "amend"]
    title: str
    description: str
    confirm_label: str
    resolved: bool = False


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


def _humanize_evidence(
    citations: Sequence[EvidenceCitation],
) -> tuple[str, list[WorkspaceEvidenceItem]]:
    """Convert EvidenceCitations into clean business-readable items without raw JSON/metadata."""
    if not citations:
        return "", []

    items: list[WorkspaceEvidenceItem] = []
    counts: dict[EvidenceSourceType, int] = {}

    for idx, cit in enumerate(citations, start=1):
        counts[cit.source_type] = counts.get(cit.source_type, 0) + 1
        facts = cit.verified_facts or {}

        if cit.source_type == EvidenceSourceType.SHIFT_RECORD:
            shift_date = str(facts.get("shift_date") or "近期班次")
            site_name = str(facts.get("site_name") or facts.get("site_code") or "用工站点")
            scheduled = facts.get("scheduled_hours", "-")
            approved = facts.get("approved_hours", "-")
            overtime = facts.get("overtime_hours", 0)
            rate = facts.get("hourly_rate_cny", "-")
            att_raw = str(facts.get("attendance_status") or "normal")
            att_label = _ATTENDANCE_LABELS.get(att_raw, "已核验")
            items.append(
                WorkspaceEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="班次记录",
                    title=f"{shift_date} · {site_name}",
                    detail=(
                        f"排班 {scheduled} 小时，核定 {approved} 小时，加班 {overtime} 小时"
                        f"（基础时薪 ¥{rate}，考勤状态：{att_label}）。"
                    ),
                )
            )
        elif cit.source_type == EvidenceSourceType.PAYOUT_ITEM:
            p_start = str(facts.get("period_start") or "")
            p_end = str(facts.get("period_end") or "")
            period_label = f"{p_start} ~ {p_end}".strip(" ~") or "本结算周期"
            net_amt = facts.get("net_amount_cny", "-")
            ded_amt = facts.get("deduction_amount_cny", 0)
            p_status_raw = str(facts.get("payout_status") or "")
            p_status = _PAYOUT_STATUS_LABELS.get(p_status_raw, "已登记")
            unlawful = bool(facts.get("has_unlawful_deduction", False))
            extra = "，检测到不合规扣款项" if unlawful else ""
            items.append(
                WorkspaceEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="结算明细",
                    title=f"{period_label} · 实发 ¥{net_amt}",
                    detail=f"发薪状态：{p_status}，扣款金额 ¥{ded_amt}{extra}。",
                )
            )
        elif cit.source_type == EvidenceSourceType.SETTLEMENT_BATCH:
            b_code = str(facts.get("batch_code") or cit.record_id)
            total_amt = facts.get("total_amount_cny", "-")
            w_count = facts.get("worker_count", "-")
            four_ok = bool(facts.get("four_flow_passed", False))
            overlap = facts.get("active_employee_overlap_count", 0)
            four_text = "四流一致" if four_ok else "四流合一存在缺口"
            items.append(
                WorkspaceEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="结算批次",
                    title=f"批次 {b_code} · 总额 ¥{total_amt}（{w_count} 人）",
                    detail=f"合规核验：{four_text}，在册员工重叠人数：{overlap} 人。",
                )
            )
        elif cit.source_type == EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY:
            masked_name = str(facts.get("masked_name") or "关联人员")
            dept = str(facts.get("department_tag") or "用工企业部门")
            ref_code = str(facts.get("employee_ref_code") or "-")
            items.append(
                WorkspaceEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="在册员工核验",
                    title=f"在册员工匹配 · {masked_name}（{dept}）",
                    detail=f"企业内部编号 {ref_code} 当前为在职状态，不可按灵活用工渠道重复发薪。",
                )
            )
        else:
            title = str(facts.get("citation_title") or facts.get("title") or "用工合规准则")
            category = str(facts.get("category") or "合规风控")
            jurisdiction = str(facts.get("jurisdiction") or "全国通用")
            items.append(
                WorkspaceEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="合规规则",
                    title=title,
                    detail=f"适用范围：{jurisdiction} · 规则分类：{category}。",
                )
            )

    summary_parts: list[str] = []
    label_order = (
        (EvidenceSourceType.SHIFT_RECORD, "条班次记录"),
        (EvidenceSourceType.PAYOUT_ITEM, "条结算明细"),
        (EvidenceSourceType.SETTLEMENT_BATCH, "份结算批次"),
        (EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY, "条在册人员核验"),
        (EvidenceSourceType.COMPLIANCE_RULE, "条合规规则"),
    )
    for src_type, suffix in label_order:
        cnt = counts.get(src_type, 0)
        if cnt > 0:
            summary_parts.append(f"{cnt} {suffix}")

    if not summary_parts:
        return f"已核对 {len(items)} 条业务与合规依据", items
    if len(summary_parts) == 1:
        return f"已核对 {summary_parts[0]}", items
    summary = "已核对 " + "、".join(summary_parts[:-1]) + f"与 {summary_parts[-1]}"
    return summary, items


def _build_guardrail_note(guardrail_reasons: Sequence[str]) -> str:
    if guardrail_reasons:
        return "已触发确定性合规护栏复核 · 仅在你确认后正式对外发出"
    return "已通过隐私脱敏与事实引证核验 · 仅在你确认后正式对外发出"


def _extract_diffs(
    *,
    cr_violations: Sequence[dict[str, Any]] | None,
    plan: DispositionPlan | None,
) -> list[WorkspaceDiffItem] | None:
    raw_list: list[dict[str, Any]] = []
    if cr_violations:
        raw_list.extend(cr_violations)
    elif plan is not None and isinstance(plan.reconcile_action, dict):
        reconcile_v = plan.reconcile_action.get("violations")
        if isinstance(reconcile_v, list):
            for v in cast(list[Any], reconcile_v):
                if isinstance(v, dict):
                    raw_list.append(cast(dict[str, Any], v))

    diffs: list[WorkspaceDiffItem] = []
    for item in raw_list:
        original = str(item.get("excerpt") or "").strip()
        rewritten = str(item.get("rewrite_suggestion") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if original and rewritten:
            diffs.append(
                WorkspaceDiffItem(
                    original=original,
                    rewritten=rewritten,
                    reason=reason,
                )
            )
    return diffs or None


def _build_batch_metrics(
    *,
    batch: SettlementBatch | None,
    citations: Sequence[EvidenceCitation],
) -> list[WorkspaceFactPair] | None:
    if batch is not None:
        four_flow_ok = bool(
            batch.contract_signed and batch.fulfillment_records_complete and batch.fund_flow_matched
        )
        overlap_count = 0
        for cit in citations:
            if cit.source_type == EvidenceSourceType.SETTLEMENT_BATCH:
                raw_ov = cit.verified_facts.get("active_employee_overlap_count")
                if isinstance(raw_ov, int):
                    overlap_count = raw_ov
                    break
        return [
            WorkspaceFactPair(label="批次人数", value=f"{batch.worker_count} 人"),
            WorkspaceFactPair(label="应发总额", value=f"¥{batch.total_amount_cny:,.2f}"),
            WorkspaceFactPair(
                label="四流合一",
                value="通过" if four_flow_ok else "存在缺口",
                emphasis=not four_flow_ok,
            ),
            WorkspaceFactPair(
                label="在册员工重叠",
                value=f"{overlap_count} 人",
                emphasis=overlap_count > 0,
            ),
        ]

    for cit in citations:
        if cit.source_type == EvidenceSourceType.SETTLEMENT_BATCH:
            facts = cit.verified_facts
            four_ok = bool(facts.get("four_flow_passed", False))
            overlap = facts.get("active_employee_overlap_count", 0)
            return [
                WorkspaceFactPair(label="批次人数", value=f"{facts.get('worker_count', '-')} 人"),
                WorkspaceFactPair(label="应发总额", value=f"¥{facts.get('total_amount_cny', '-')}"),
                WorkspaceFactPair(
                    label="四流合一",
                    value="通过" if four_ok else "存在缺口",
                    emphasis=not four_ok,
                ),
                WorkspaceFactPair(
                    label="在册员工重叠",
                    value=f"{overlap} 人",
                    emphasis=bool(overlap),
                ),
            ]
    return None


def _build_fact_summary_card(
    *,
    citations: Sequence[EvidenceCitation],
    batch: SettlementBatch | None = None,
    diffs: Sequence[WorkspaceDiffItem] | None = None,
) -> WorkspaceFactCard | None:
    """Build a concise business-readable verification summary card without technical metadata."""
    pairs: list[WorkspaceFactPair] = []
    seen_labels: set[str] = set()

    def _add_pair(label: str, value: str, *, emphasis: bool = False) -> None:
        if label not in seen_labels and value:
            seen_labels.add(label)
            pairs.append(WorkspaceFactPair(label=label, value=value, emphasis=emphasis))

    for cit in citations:
        facts = cit.verified_facts or {}
        if cit.source_type == EvidenceSourceType.SHIFT_RECORD:
            approved = facts.get("approved_hours")
            overtime = facts.get("overtime_hours")
            att_raw = str(facts.get("attendance_status") or "")
            if approved is not None:
                _add_pair("核定工时", f"{approved} 小时")
            if overtime is not None:
                ov_num = float(overtime) if isinstance(overtime, (int, float)) else 0.0
                _add_pair("加班工时", f"{overtime} 小时", emphasis=ov_num > 0)
            if att_raw:
                _add_pair(
                    "考勤状态",
                    _ATTENDANCE_LABELS.get(att_raw, "已核验"),
                    emphasis=att_raw != "normal",
                )
        elif cit.source_type == EvidenceSourceType.PAYOUT_ITEM:
            net_amt = facts.get("net_amount_cny")
            ded_amt = facts.get("deduction_amount_cny")
            unlawful = bool(facts.get("has_unlawful_deduction", False))
            if net_amt is not None:
                _add_pair("实发金额", f"¥{net_amt}")
            if ded_amt is not None:
                _add_pair(
                    "扣款核查",
                    f"¥{ded_amt}（异常扣款）" if unlawful else f"¥{ded_amt}",
                    emphasis=unlawful,
                )

    batch_metrics = _build_batch_metrics(batch=batch, citations=citations)
    if batch_metrics:
        for metric in batch_metrics:
            _add_pair(metric.label, metric.value, emphasis=metric.emphasis)

    if diffs:
        _add_pair("待调整条款", f"{len(diffs)} 处", emphasis=True)

    rule_count = sum(1 for c in citations if c.source_type == EvidenceSourceType.COMPLIANCE_RULE)
    if rule_count > 0:
        _add_pair("对照法规", f"{rule_count} 条")

    if not pairs:
        return None
    return WorkspaceFactCard(title="关键核实对照", items=pairs[:6])


def _resolve_entity_lifecycle(
    *,
    raw_status: str,
    raw_risk: str,
    latest_appr: ApprovalRequest | None,
    audits: Sequence[AuditEventRecord],
    staff_role: ActorRole,
    explicit_thread: WorkThread | None,
) -> tuple[ThreadStatus, ThreadRiskLevel, ActorRole | None, str | None, bool]:
    """Return `(thread_status, risk_level, assigned_role, read_only_reason, include_in_list)`."""
    risk_val = cast(
        ThreadRiskLevel,
        raw_risk if raw_risk in ("low", "medium", "high") else "medium",
    )
    was_escalated_by_me = any(
        ev.event_type == "approval_escalated" and ev.actor_role == staff_role.value
        for ev in audits
    )

    if (
        raw_status == "pending_approval"
        and latest_appr is not None
        and latest_appr.status == ApprovalStatus.PENDING.value
    ):
        assigned = ActorRole(latest_appr.assigned_role)
        risk_val = cast(ThreadRiskLevel, latest_appr.risk_level)
        if assigned == staff_role:
            return "pending", risk_val, assigned, None, True
        if was_escalated_by_me:
            return (
                "escalated",
                risk_val,
                assigned,
                "该事项已升级转交风控审核员，当前仅可只读跟进。",
                True,
            )
        role_zh = "风控审核员" if assigned == ActorRole.COMPLIANCE_REVIEWER else "处置专员"
        return (
            "pending",
            risk_val,
            assigned,
            f"该事项当前由{role_zh}负责，你仅可只读查看。",
            False,
        )

    if raw_status in (TicketStatus.RESOLVED.value, ComplianceReviewStatus.COMPLETED.value):
        if latest_appr is None:
            assigned_auto = (
                ActorRole(explicit_thread.assigned_role)
                if explicit_thread is not None and explicit_thread.assigned_role
                else (
                    ActorRole.COMPLIANCE_REVIEWER
                    if risk_val == "high"
                    else ActorRole.CASE_SPECIALIST
                )
            )
            relevant = assigned_auto == staff_role
            return "auto_closed", risk_val, assigned_auto, None, relevant

        assigned_done = ActorRole(latest_appr.assigned_role)
        relevant = (
            assigned_done == staff_role
            or latest_appr.decided_by_role == staff_role.value
            or was_escalated_by_me
        )
        escalated_ro = (
            "该事项已升级转交风控审核员处理，当前仅可只读跟进。"
            if was_escalated_by_me and assigned_done != staff_role
            else None
        )
        return "resolved", risk_val, assigned_done, escalated_ro, relevant

    if raw_status == TicketStatus.HUMAN_TAKEOVER.value:
        if latest_appr is not None:
            assigned_tk = ActorRole(latest_appr.assigned_role)
            relevant = (
                assigned_tk == staff_role
                or latest_appr.decided_by_role == staff_role.value
                or was_escalated_by_me
            )
            escalated_ro = (
                "该事项已升级转交风控审核员处理，当前仅可只读跟进。"
                if was_escalated_by_me and assigned_tk != staff_role
                else None
            )
            return "human_takeover", risk_val, assigned_tk, escalated_ro, relevant
        assigned_tk = (
            ActorRole.COMPLIANCE_REVIEWER if risk_val == "high" else ActorRole.CASE_SPECIALIST
        )
        return "human_takeover", risk_val, assigned_tk, None, assigned_tk == staff_role

    # processing or transient state
    assigned_proc = (
        ActorRole(explicit_thread.assigned_role)
        if explicit_thread is not None and explicit_thread.assigned_role
        else (ActorRole.COMPLIANCE_REVIEWER if risk_val == "high" else ActorRole.CASE_SPECIALIST)
    )
    return "chatting", risk_val, assigned_proc, None, False


def _message_from_row(row: WorkThreadMessage) -> WorkThreadMessageView:
    fact_card: WorkspaceFactCard | None = None
    if isinstance(row.fact_card_json, dict):
        clean_fact = {k: v for k, v in row.fact_card_json.items() if k in ("title", "items")}
        if "title" in clean_fact:
            fact_card = WorkspaceFactCard.model_validate(clean_fact)
    action_confirm: WorkspaceActionConfirm | None = None
    if isinstance(row.action_confirm_json, dict):
        clean_confirm = {
            k: v
            for k, v in row.action_confirm_json.items()
            if k in ("id", "kind", "title", "description", "confirm_label", "resolved")
        }
        action_confirm = WorkspaceActionConfirm.model_validate(clean_confirm)
    return WorkThreadMessageView(
        id=row.id,
        sender=cast(ThreadMessageSender, row.sender_type),
        sender_name=row.sender_name,
        timestamp=_format_hhmm(row.created_at),
        text=row.content,
        fact_summary_card=fact_card,
        action_confirm=action_confirm,
        created_at=row.created_at,
    )


class WorkspaceService:
    """Role-scoped WorkThread aggregation, Copilot creation, and clean detail assembly."""

    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_threads(
        self,
        *,
        staff: AuthenticatedStaff,
        query: str | None = None,
    ) -> WorkThreadListResponse:
        """Return `pending` and `recent` WorkThread summaries scoped to `staff`."""
        q_norm = query.strip().lower() if query and query.strip() else None

        async with self._session_factory() as session:
            explicit_rows = (
                (
                    await session.execute(
                        select(WorkThread).order_by(WorkThread.updated_at.desc())
                    )
                )
                .scalars()
                .all()
            )
            explicit_by_entity: dict[tuple[str, str], WorkThread] = {}
            copilot_threads: list[WorkThread] = []
            for wt in explicit_rows:
                if wt.category == "Copilot":
                    if wt.owner_staff_id == staff.id:
                        copilot_threads.append(wt)
                elif wt.entity_type and wt.entity_id:
                    explicit_by_entity[(wt.entity_type, wt.entity_id)] = wt

            pending_items: list[WorkThreadSummary] = []
            recent_items: list[WorkThreadSummary] = []

            # 1. Copilot threads owned by current staff
            for wt in copilot_threads:
                risk_val = cast(ThreadRiskLevel, wt.risk_level)
                status_val = cast(ThreadStatus, wt.status)
                recent_items.append(
                    WorkThreadSummary(
                        id=wt.id,
                        category="Copilot",
                        entity_type=None,
                        entity_id=None,
                        assigned_role=staff.role,
                        title=wt.title,
                        subtitle=wt.subtitle,
                        status=status_val,
                        risk_level=risk_val,
                        risk_label=_resolve_risk_label(status_val, risk_val),
                        updated_at=wt.updated_at,
                        updated_at_label=_format_hhmm(wt.updated_at),
                    )
                )

            # 2. Tickets
            ticket_rows = (
                await session.execute(
                    select(Ticket, Worker, Site)
                    .join(Worker, Ticket.worker_id == Worker.id)
                    .outerjoin(Site, Ticket.site_id == Site.id)
                    .order_by(Ticket.updated_at.desc())
                )
            ).all()
            ticket_ids = [t.id for t, _, _ in ticket_rows]
            t_apprs, t_plans, t_audits, t_first_msgs = await self._load_entity_aux(
                session, entity_type="Ticket", entity_ids=ticket_ids
            )
            if ticket_ids:
                msg_rows = (
                    (
                        await session.execute(
                            select(TicketMessage)
                            .where(
                                TicketMessage.ticket_id.in_(ticket_ids),
                                TicketMessage.role == "worker",
                            )
                            .order_by(TicketMessage.created_at.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                for tm in msg_rows:
                    t_first_msgs.setdefault(tm.ticket_id, tm.content_redacted)

            for ticket, worker, site_raw in ticket_rows:
                site = cast(Site | None, site_raw)
                explicit = explicit_by_entity.get(("Ticket", ticket.id))
                latest_appr = t_apprs.get(ticket.id)
                audits = t_audits.get(ticket.id, [])
                thread_status, risk_val, assigned_role, _, include = _resolve_entity_lifecycle(
                    raw_status=ticket.status,
                    raw_risk=ticket.risk_level,
                    latest_appr=latest_appr,
                    audits=audits,
                    staff_role=staff.role,
                    explicit_thread=explicit,
                )
                if not include:
                    continue

                plan = t_plans.get(ticket.id)
                site_label = site.name if site is not None else "服务工单"
                title = (
                    explicit.title
                    if explicit is not None
                    else f"{worker.masked_name} · {site_label}"
                )
                subtitle_src = (
                    explicit.subtitle
                    if explicit is not None
                    else (
                        (plan.summary if plan is not None else None)
                        or t_first_msgs.get(ticket.id)
                        or "零工咨询"
                    )
                )
                summary_item = WorkThreadSummary(
                    id=explicit.id
                    if explicit is not None
                    else _make_entity_thread_id("Ticket", ticket.id),
                    category="Ticket",
                    entity_type="Ticket",
                    entity_id=ticket.id,
                    assigned_role=assigned_role,
                    title=title,
                    subtitle=_truncate(subtitle_src),
                    status=thread_status,
                    risk_level=risk_val,
                    risk_label=_resolve_risk_label(thread_status, risk_val),
                    updated_at=ticket.updated_at,
                    updated_at_label=_format_hhmm(ticket.updated_at),
                )
                if thread_status == "pending":
                    pending_items.append(summary_item)
                else:
                    recent_items.append(summary_item)

            # 3. ComplianceReviews
            cr_rows = (
                await session.execute(
                    select(ComplianceReview, Client, Site)
                    .join(Client, ComplianceReview.client_id == Client.id)
                    .outerjoin(Site, ComplianceReview.site_id == Site.id)
                    .order_by(ComplianceReview.updated_at.desc())
                )
            ).all()
            cr_ids = [str(cr.id) for cr, _, _ in cr_rows]
            cr_apprs, cr_plans, cr_audits, _ = await self._load_entity_aux(
                session, entity_type="ComplianceReview", entity_ids=cr_ids
            )

            for cr, client_obj, site_raw in cr_rows:
                site_obj = cast(Site | None, site_raw)
                cr_id = str(cr.id)
                explicit = explicit_by_entity.get(("ComplianceReview", cr_id))
                latest_appr = cr_apprs.get(cr_id)
                audits = cr_audits.get(cr_id, [])
                thread_status, risk_val, assigned_role, _, include = _resolve_entity_lifecycle(
                    raw_status=str(cr.status),
                    raw_risk=str(cr.risk_level),
                    latest_appr=latest_appr,
                    audits=audits,
                    staff_role=staff.role,
                    explicit_thread=explicit,
                )
                if not include:
                    continue

                plan = cr_plans.get(cr_id)
                type_label = _REVIEW_TYPE_LABELS.get(str(cr.review_type), "合规预审")
                site_suffix = f" · {site_obj.name}" if site_obj is not None else ""
                title = (
                    explicit.title
                    if explicit is not None
                    else f"{client_obj.name}{site_suffix} · {type_label}"
                )
                subtitle_src = (
                    explicit.subtitle
                    if explicit is not None
                    else (
                        (plan.summary if plan is not None else None)
                        or cr.target_text_redacted
                        or cr.settlement_batch_code
                        or type_label
                    )
                )
                summary_item = WorkThreadSummary(
                    id=explicit.id
                    if explicit is not None
                    else _make_entity_thread_id("ComplianceReview", cr_id),
                    category="ComplianceReview",
                    entity_type="ComplianceReview",
                    entity_id=cr_id,
                    assigned_role=assigned_role,
                    title=title,
                    subtitle=_truncate(subtitle_src),
                    status=thread_status,
                    risk_level=risk_val,
                    risk_label=_resolve_risk_label(thread_status, risk_val),
                    updated_at=cr.updated_at,
                    updated_at_label=_format_hhmm(cr.updated_at),
                )
                if thread_status == "pending":
                    pending_items.append(summary_item)
                else:
                    recent_items.append(summary_item)

        if q_norm is not None:
            pending_items = [
                item
                for item in pending_items
                if q_norm in item.title.lower() or q_norm in item.subtitle.lower()
            ]
            recent_items = [
                item
                for item in recent_items
                if q_norm in item.title.lower() or q_norm in item.subtitle.lower()
            ]

        pending_items.sort(
            key=lambda item: (
                _RISK_SORT_ORDER.get(item.risk_level, 9),
                -_to_utc(item.updated_at).timestamp(),
                item.id,
            )
        )
        recent_items.sort(
            key=lambda item: (
                -_to_utc(item.updated_at).timestamp(),
                item.id,
            )
        )
        return WorkThreadListResponse(pending=pending_items, recent=recent_items)

    async def create_copilot_thread(
        self,
        *,
        staff: AuthenticatedStaff,
        title: str | None = None,
    ) -> WorkThreadDetail:
        """Create an empty Copilot WorkThread owned by `staff.id`."""
        now = datetime.now(tz=UTC)
        clean_title = title.strip() if title and title.strip() else "新对话"
        thread = WorkThread(
            id=f"WT-{uuid.uuid4().hex[:12]}",
            category="Copilot",
            entity_type=None,
            entity_id=None,
            owner_staff_id=staff.id,
            assigned_role=staff.role.value,
            title=clean_title,
            subtitle="随时查证班次结算或检查文案合规",
            status="chatting",
            risk_level="neutral",
            created_at=now,
            updated_at=now,
        )
        async with self._session_factory() as session, session.begin():
            session.add(thread)

        return WorkThreadDetail(
            id=thread.id,
            category="Copilot",
            entity_type=None,
            entity_id=None,
            owner_staff_id=staff.id,
            assigned_role=staff.role,
            title=thread.title,
            subtitle=thread.subtitle,
            status="chatting",
            risk_level="neutral",
            risk_label=_resolve_risk_label("chatting", "neutral"),
            created_at=now,
            updated_at=now,
            updated_at_label=_format_hhmm(now),
            messages=[],
            evidence_summary="",
            evidence_items=[],
            draft=None,
            sent_summary=None,
            read_only_reason=None,
        )

    async def get_thread_detail(
        self,
        *,
        staff: AuthenticatedStaff,
        thread_id: str,
    ) -> WorkThreadDetail:
        """Return unified WorkThreadDetail while enforcing Copilot ownership & zero leak."""
        async with self._session_factory() as session:
            explicit = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()

            if explicit is not None:
                if explicit.category == "Copilot":
                    if explicit.owner_staff_id != staff.id:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="无权访问其他员工的工作会话",
                        )
                    msg_rows = (
                        (
                            await session.execute(
                                select(WorkThreadMessage)
                                .where(WorkThreadMessage.thread_id == explicit.id)
                                .order_by(
                                    WorkThreadMessage.created_at.asc(),
                                    WorkThreadMessage.id.asc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    ev_items: list[WorkspaceEvidenceItem] = []
                    for m in reversed(msg_rows):
                        if isinstance(m.evidence_json, list) and m.evidence_json:
                            ev_items = [
                                WorkspaceEvidenceItem.model_validate(item)
                                for item in m.evidence_json
                            ]
                            break
                    copilot_draft: CopilotDraftPayload | None = None
                    for m in reversed(msg_rows):
                        if m.sender_type == "ai":
                            if isinstance(m.fact_card_json, dict) and isinstance(
                                m.fact_card_json.get("_copilot_draft"), dict
                            ):
                                copilot_draft = CopilotDraftPayload.model_validate(
                                    m.fact_card_json["_copilot_draft"]
                                )
                            break
                    status_val = cast(ThreadStatus, explicit.status)
                    risk_val = cast(ThreadRiskLevel, explicit.risk_level)
                    return WorkThreadDetail(
                        id=explicit.id,
                        category="Copilot",
                        entity_type=None,
                        entity_id=None,
                        owner_staff_id=explicit.owner_staff_id,
                        assigned_role=staff.role,
                        title=explicit.title,
                        subtitle=explicit.subtitle,
                        status=status_val,
                        risk_level=risk_val,
                        risk_label=_resolve_risk_label(status_val, risk_val),
                        created_at=explicit.created_at,
                        updated_at=explicit.updated_at,
                        updated_at_label=_format_hhmm(explicit.updated_at),
                        messages=[_message_from_row(m) for m in msg_rows],
                        evidence_summary=(
                            f"已核对 {len(ev_items)} 条业务与合规依据" if ev_items else ""
                        ),
                        evidence_items=ev_items,
                        draft=None,
                        copilot_draft=copilot_draft,
                        sent_messages=[],
                        sent_summary=None,
                        read_only_reason=None,
                    )

                if explicit.entity_type == "Ticket" and explicit.entity_id:
                    return await self._build_ticket_detail(
                        session,
                        ticket_id=explicit.entity_id,
                        staff=staff,
                        explicit=explicit,
                    )
                if explicit.entity_type == "ComplianceReview" and explicit.entity_id:
                    return await self._build_compliance_detail(
                        session,
                        review_id=explicit.entity_id,
                        staff=staff,
                        explicit=explicit,
                    )

            parsed = _parse_entity_thread_id(thread_id)
            if parsed is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"WorkThread '{thread_id}' not found",
                )
            entity_type, entity_id = parsed
            linked_explicit = (
                await session.execute(
                    select(WorkThread).where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                )
            ).scalar_one_or_none()
            if entity_type == "Ticket":
                return await self._build_ticket_detail(
                    session,
                    ticket_id=entity_id,
                    staff=staff,
                    explicit=linked_explicit,
                )
            return await self._build_compliance_detail(
                session,
                review_id=entity_id,
                staff=staff,
                explicit=linked_explicit,
            )

    async def _load_entity_aux(
        self,
        session: AsyncSession,
        *,
        entity_type: Literal["Ticket", "ComplianceReview"],
        entity_ids: list[str],
    ) -> tuple[
        dict[str, ApprovalRequest],
        dict[str, DispositionPlan],
        dict[str, list[AuditEventRecord]],
        dict[str, str],
    ]:
        latest_apprs: dict[str, ApprovalRequest] = {}
        latest_plans: dict[str, DispositionPlan] = {}
        audits_map: dict[str, list[AuditEventRecord]] = {}
        first_msgs: dict[str, str] = {}
        if not entity_ids:
            return latest_apprs, latest_plans, audits_map, first_msgs

        apprs = (
            (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == entity_type,
                        ApprovalRequest.entity_id.in_(entity_ids),
                    )
                    .order_by(
                        ApprovalRequest.turn_no.desc(),
                        ApprovalRequest.created_at.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        for appr in apprs:
            latest_apprs.setdefault(appr.entity_id, appr)

        plans = (
            (
                await session.execute(
                    select(DispositionPlan)
                    .where(
                        DispositionPlan.entity_type == entity_type,
                        DispositionPlan.entity_id.in_(entity_ids),
                    )
                    .order_by(
                        DispositionPlan.turn_no.desc(),
                        DispositionPlan.created_at.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        for plan in plans:
            latest_plans.setdefault(plan.entity_id, plan)

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.entity_type == entity_type,
                        AuditEventRecord.entity_id.in_(entity_ids),
                    )
                    .order_by(AuditEventRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        for ev in audits:
            audits_map.setdefault(ev.entity_id, []).append(ev)

        return latest_apprs, latest_plans, audits_map, first_msgs

    async def _build_ticket_detail(
        self,
        session: AsyncSession,
        *,
        ticket_id: str,
        staff: AuthenticatedStaff,
        explicit: WorkThread | None,
    ) -> WorkThreadDetail:
        row = (
            await session.execute(
                select(Ticket, Worker, Site)
                .join(Worker, Ticket.worker_id == Worker.id)
                .outerjoin(Site, Ticket.site_id == Site.id)
                .where(Ticket.id == ticket_id)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"WorkThread for Ticket '{ticket_id}' not found",
            )
        ticket, worker, site_raw = row
        site = cast(Site | None, site_raw)

        ticket_msgs = (
            (
                await session.execute(
                    select(TicketMessage)
                    .where(TicketMessage.ticket_id == ticket.id)
                    .order_by(TicketMessage.created_at.asc(), TicketMessage.id.asc())
                )
            )
            .scalars()
            .all()
        )
        plans = (
            (
                await session.execute(
                    select(DispositionPlan)
                    .where(
                        DispositionPlan.entity_type == "Ticket",
                        DispositionPlan.entity_id == ticket.id,
                    )
                    .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_plan = plans[0] if plans else None

        apprs = (
            (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == "Ticket",
                        ApprovalRequest.entity_id == ticket.id,
                    )
                    .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_appr = apprs[0] if apprs else None

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.entity_type == "Ticket",
                        AuditEventRecord.entity_id == ticket.id,
                    )
                    .order_by(AuditEventRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        outbounds = (
            (
                await session.execute(
                    select(OutboundMessageRecord)
                    .where(
                        OutboundMessageRecord.entity_type == "Ticket",
                        OutboundMessageRecord.entity_id == ticket.id,
                    )
                    .order_by(
                        OutboundMessageRecord.created_at.asc(),
                        OutboundMessageRecord.turn_no.asc(),
                        OutboundMessageRecord.id.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )

        thread_status, risk_val, assigned_role, read_only_reason, _ = _resolve_entity_lifecycle(
            raw_status=ticket.status,
            raw_risk=ticket.risk_level,
            latest_appr=latest_appr,
            audits=audits,
            staff_role=staff.role,
            explicit_thread=explicit,
        )

        citations = (
            [EvidenceCitation.model_validate(c) for c in latest_plan.evidence_citations or []]
            if latest_plan is not None
            else []
        )
        evidence_summary, evidence_items = _humanize_evidence(citations)

        messages: list[WorkThreadMessageView] = []
        for tm in ticket_msgs:
            if tm.role == "worker":
                messages.append(
                    WorkThreadMessageView(
                        id=tm.id,
                        sender="incoming",
                        sender_name=f"{worker.masked_name}（零工）",
                        timestamp=_format_hhmm(tm.occurred_at),
                        text=tm.content_redacted,
                        created_at=tm.occurred_at,
                    )
                )

        if latest_plan is not None:
            ai_text = latest_plan.summary
            if thread_status == "pending":
                ai_text = f"{ai_text}\n\n已为你拟好对外答复，确认内容妥当后点击确认按钮即可发出。"
            fact_card = _build_fact_summary_card(citations=citations)
            messages.append(
                WorkThreadMessageView(
                    id=f"ai-{latest_plan.id}",
                    sender="ai",
                    sender_name="Wings 助手",
                    timestamp=_format_hhmm(latest_plan.created_at),
                    text=ai_text,
                    fact_summary_card=fact_card,
                    created_at=latest_plan.created_at,
                )
            )

        if explicit is not None:
            wt_msgs = (
                (
                    await session.execute(
                        select(WorkThreadMessage)
                        .where(WorkThreadMessage.thread_id == explicit.id)
                        .order_by(
                            WorkThreadMessage.created_at.asc(), WorkThreadMessage.id.asc()
                        )
                    )
                )
                .scalars()
                .all()
            )
            seen_ev_keys = {(ev.label, ev.title, ev.detail) for ev in evidence_items}
            extra_ev_count = 0
            for m in wt_msgs:
                messages.append(_message_from_row(m))
                if isinstance(m.evidence_json, list):
                    for raw_ev in m.evidence_json:
                        ev_item = WorkspaceEvidenceItem.model_validate(raw_ev)
                        ev_key = (ev_item.label, ev_item.title, ev_item.detail)
                        if ev_key not in seen_ev_keys:
                            seen_ev_keys.add(ev_key)
                            evidence_items.append(ev_item)
                            extra_ev_count += 1
            if extra_ev_count > 0 and not evidence_summary:
                evidence_summary = f"已核对 {len(evidence_items)} 条业务与合规依据"
            elif extra_ev_count > 0:
                evidence_summary = f"{evidence_summary}（含 {extra_ev_count} 条补充查证）"

        if thread_status == "auto_closed" and outbounds:
            sys_id = f"sys-{outbounds[-1].id}"
            if not any(m.id == sys_id for m in messages):
                messages.append(
                    WorkThreadMessageView(
                        id=sys_id,
                        sender="system",
                        sender_name="系统",
                        timestamp=_format_hhmm(outbounds[-1].created_at),
                        text="已由 AI 自动闭环并发送答复",
                        created_at=outbounds[-1].created_at,
                    )
                )
        elif thread_status == "resolved" and outbounds:
            sys_id = f"sys-{outbounds[-1].id}"
            if not any(m.id == sys_id for m in messages):
                messages.append(
                    WorkThreadMessageView(
                        id=sys_id,
                        sender="system",
                        sender_name="系统",
                        timestamp=_format_hhmm(outbounds[-1].created_at),
                        text="已确认发出对外答复并完成存证留痕",
                        created_at=outbounds[-1].created_at,
                    )
                )

        draft: WorkspaceDraftView | None = None
        if (
            thread_status == "pending"
            and latest_appr is not None
            and latest_appr.status == ApprovalStatus.PENDING.value
            and latest_appr.assigned_role == staff.role.value
            and latest_plan is not None
        ):
            edited_content: str | None = None
            edited_by_human = False
            if isinstance(latest_appr.edited_disposition, dict):
                raw_ed = latest_appr.edited_disposition.get("proposed_reply")
                if isinstance(raw_ed, str) and raw_ed.strip():
                    edited_content = raw_ed
                    edited_by_human = not bool(
                        latest_appr.edited_disposition.get("rewritten_by_command")
                    )
            draft = WorkspaceDraftView(
                kind="outbound_reply",
                recipient_label=f"拟发送给零工（{worker.masked_name}）",
                primary_action_label="确认发送给零工",
                content=edited_content or latest_plan.proposed_reply,
                approval_id=latest_appr.id,
                guardrail_note=_build_guardrail_note(list(latest_appr.guardrail_reasons or [])),
                edited_by_human=edited_by_human,
            )

        sent_messages = [out.content for out in outbounds] if draft is None and outbounds else []
        sent_summary = sent_messages[-1] if sent_messages else None
        site_label = site.name if site is not None else "服务工单"
        title = (
            explicit.title
            if explicit is not None
            else f"{worker.masked_name} · {site_label}"
        )
        subtitle_src = (
            explicit.subtitle
            if explicit is not None
            else (latest_plan.summary if latest_plan is not None else "零工咨询")
        )
        return WorkThreadDetail(
            id=explicit.id
            if explicit is not None
            else _make_entity_thread_id("Ticket", ticket.id),
            category="Ticket",
            entity_type="Ticket",
            entity_id=ticket.id,
            owner_staff_id=explicit.owner_staff_id if explicit is not None else None,
            assigned_role=assigned_role,
            title=title,
            subtitle=_truncate(subtitle_src),
            status=thread_status,
            risk_level=risk_val,
            risk_label=_resolve_risk_label(thread_status, risk_val),
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
            updated_at_label=_format_hhmm(ticket.updated_at),
            messages=messages,
            evidence_summary=evidence_summary,
            evidence_items=evidence_items,
            draft=draft,
            sent_messages=sent_messages,
            sent_summary=sent_summary,
            read_only_reason=read_only_reason,
        )

    async def _build_compliance_detail(
        self,
        session: AsyncSession,
        *,
        review_id: str,
        staff: AuthenticatedStaff,
        explicit: WorkThread | None,
    ) -> WorkThreadDetail:
        row = (
            await session.execute(
                select(ComplianceReview, Client, Site)
                .join(Client, ComplianceReview.client_id == Client.id)
                .outerjoin(Site, ComplianceReview.site_id == Site.id)
                .where(ComplianceReview.id == review_id)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"WorkThread for ComplianceReview '{review_id}' not found",
            )
        cr, client_obj, site_raw = row
        site_obj = cast(Site | None, site_raw)

        plans = (
            (
                await session.execute(
                    select(DispositionPlan)
                    .where(
                        DispositionPlan.entity_type == "ComplianceReview",
                        DispositionPlan.entity_id == review_id,
                    )
                    .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_plan = plans[0] if plans else None

        apprs = (
            (
                await session.execute(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.entity_type == "ComplianceReview",
                        ApprovalRequest.entity_id == review_id,
                    )
                    .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_appr = apprs[0] if apprs else None

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.entity_type == "ComplianceReview",
                        AuditEventRecord.entity_id == review_id,
                    )
                    .order_by(AuditEventRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        outbounds = (
            (
                await session.execute(
                    select(OutboundMessageRecord)
                    .where(
                        OutboundMessageRecord.entity_type == "ComplianceReview",
                        OutboundMessageRecord.entity_id == review_id,
                    )
                    .order_by(
                        OutboundMessageRecord.created_at.asc(),
                        OutboundMessageRecord.turn_no.asc(),
                        OutboundMessageRecord.id.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )

        thread_status, risk_val, assigned_role, read_only_reason, _ = _resolve_entity_lifecycle(
            raw_status=str(cr.status),
            raw_risk=str(cr.risk_level),
            latest_appr=latest_appr,
            audits=audits,
            staff_role=staff.role,
            explicit_thread=explicit,
        )

        citations = (
            [EvidenceCitation.model_validate(c) for c in latest_plan.evidence_citations or []]
            if latest_plan is not None
            else []
        )
        evidence_summary, evidence_items = _humanize_evidence(citations)

        review_type_val = str(cr.review_type)
        type_label = _REVIEW_TYPE_LABELS.get(review_type_val, "合规预审")
        incoming_text = (
            cr.target_text_redacted
            or (
                f"请求预审结算批次 {cr.settlement_batch_code}"
                if cr.settlement_batch_code
                else f"提交{type_label}请求"
            )
        )
        messages: list[WorkThreadMessageView] = [
            WorkThreadMessageView(
                id=f"cr-in-{review_id}",
                sender="incoming",
                sender_name=f"{client_obj.name}（用工企业）",
                timestamp=_format_hhmm(cr.created_at),
                text=incoming_text,
                created_at=cr.created_at,
            )
        ]

        batch_obj: SettlementBatch | None = None
        if review_type_val == "settlement_batch" and cr.settlement_batch_code:
            batch_obj = (
                await session.execute(
                    select(SettlementBatch).where(
                        SettlementBatch.batch_code == cr.settlement_batch_code
                    )
                )
            ).scalar_one_or_none()

        diffs_preview = (
            None
            if review_type_val == "settlement_batch"
            else _extract_diffs(cr_violations=list(cr.violations_json or []), plan=latest_plan)
        )

        if latest_plan is not None:
            ai_text = latest_plan.summary
            if thread_status == "pending":
                ai_text = f"{ai_text}\n\n已为你拟好对用工企业的合规建议，请把关确认后发出。"
            fact_card = _build_fact_summary_card(
                citations=citations,
                batch=batch_obj,
                diffs=diffs_preview,
            )
            messages.append(
                WorkThreadMessageView(
                    id=f"ai-{latest_plan.id}",
                    sender="ai",
                    sender_name="Wings 助手",
                    timestamp=_format_hhmm(latest_plan.created_at),
                    text=ai_text,
                    fact_summary_card=fact_card,
                    created_at=latest_plan.created_at,
                )
            )

        if explicit is not None:
            wt_msgs = (
                (
                    await session.execute(
                        select(WorkThreadMessage)
                        .where(WorkThreadMessage.thread_id == explicit.id)
                        .order_by(
                            WorkThreadMessage.created_at.asc(), WorkThreadMessage.id.asc()
                        )
                    )
                )
                .scalars()
                .all()
            )
            seen_ev_keys = {(ev.label, ev.title, ev.detail) for ev in evidence_items}
            extra_ev_count = 0
            for m in wt_msgs:
                messages.append(_message_from_row(m))
                if isinstance(m.evidence_json, list):
                    for raw_ev in m.evidence_json:
                        ev_item = WorkspaceEvidenceItem.model_validate(raw_ev)
                        ev_key = (ev_item.label, ev_item.title, ev_item.detail)
                        if ev_key not in seen_ev_keys:
                            seen_ev_keys.add(ev_key)
                            evidence_items.append(ev_item)
                            extra_ev_count += 1
            if extra_ev_count > 0 and not evidence_summary:
                evidence_summary = f"已核对 {len(evidence_items)} 条业务与合规依据"
            elif extra_ev_count > 0:
                evidence_summary = f"{evidence_summary}（含 {extra_ev_count} 条补充查证）"

        if thread_status in ("auto_closed", "resolved") and outbounds:
            sys_id = f"sys-{outbounds[-1].id}"
            if not any(m.id == sys_id for m in messages):
                messages.append(
                    WorkThreadMessageView(
                        id=sys_id,
                        sender="system",
                        sender_name="系统",
                        timestamp=_format_hhmm(outbounds[-1].created_at),
                        text=(
                            "已由 AI 自动闭环并留档"
                            if thread_status == "auto_closed"
                            else "已确认发出合规建议并完成存证留痕"
                        ),
                        created_at=outbounds[-1].created_at,
                    )
                )

        draft: WorkspaceDraftView | None = None
        if (
            thread_status == "pending"
            and latest_appr is not None
            and latest_appr.status == ApprovalStatus.PENDING.value
            and latest_appr.assigned_role == staff.role.value
            and latest_plan is not None
        ):
            is_batch = review_type_val == "settlement_batch"
            draft_kind: DraftKind = "settlement_block" if is_batch else "compliance_rewrite"
            action_label = "确认发出拦截通知" if is_batch else "确认发出合规建议"
            diffs = None if is_batch else _extract_diffs(
                cr_violations=list(cr.violations_json or []),
                plan=latest_plan,
            )
            batch_metrics = (
                _build_batch_metrics(batch=batch_obj, citations=citations) if is_batch else None
            )
            edited_content: str | None = None
            edited_by_human = False
            if isinstance(latest_appr.edited_disposition, dict):
                raw_ed = latest_appr.edited_disposition.get("proposed_reply")
                if isinstance(raw_ed, str) and raw_ed.strip():
                    edited_content = raw_ed
                    edited_by_human = not bool(
                        latest_appr.edited_disposition.get("rewritten_by_command")
                    )

            draft = WorkspaceDraftView(
                kind=draft_kind,
                recipient_label=f"拟发送给用工企业（{client_obj.name}）",
                primary_action_label=action_label,
                content=edited_content or latest_plan.proposed_reply,
                approval_id=latest_appr.id,
                guardrail_note=_build_guardrail_note(list(latest_appr.guardrail_reasons or [])),
                diffs=diffs,
                batch_metrics=batch_metrics,
                edited_by_human=edited_by_human,
            )

        sent_messages = [out.content for out in outbounds] if draft is None and outbounds else []
        sent_summary = sent_messages[-1] if sent_messages else None
        site_suffix = f" · {site_obj.name}" if site_obj is not None else ""
        title = (
            explicit.title
            if explicit is not None
            else f"{client_obj.name}{site_suffix} · {type_label}"
        )
        subtitle_src = (
            explicit.subtitle
            if explicit is not None
            else (
                (latest_plan.summary if latest_plan is not None else None)
                or cr.target_text_redacted
                or cr.settlement_batch_code
                or type_label
            )
        )
        return WorkThreadDetail(
            id=explicit.id
            if explicit is not None
            else _make_entity_thread_id("ComplianceReview", review_id),
            category="ComplianceReview",
            entity_type="ComplianceReview",
            entity_id=review_id,
            owner_staff_id=explicit.owner_staff_id if explicit is not None else None,
            assigned_role=assigned_role,
            title=title,
            subtitle=_truncate(subtitle_src),
            status=thread_status,
            risk_level=risk_val,
            risk_label=_resolve_risk_label(thread_status, risk_val),
            created_at=cr.created_at,
            updated_at=cr.updated_at,
            updated_at_label=_format_hhmm(cr.updated_at),
            messages=messages,
            evidence_summary=evidence_summary,
            evidence_items=evidence_items,
            draft=draft,
            sent_messages=sent_messages,
            sent_summary=sent_summary,
            read_only_reason=read_only_reason,
        )
