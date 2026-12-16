"""Conversational "Chat as Action" orchestrator for Ticket & ComplianceReview threads (#31).

Supports 5 intents with strict ADR-0004 / ADR-0007 deterministic guardrails:
1. `rewrite_draft`: Rewrites pending draft text with PII scrubbing, AI-tag sanitization, and
   verified numeric preservation; NEVER sends OutboundMessage or alters ApprovalRequest status.
2. `read_only_followup`: Executes pure read-only ledger/rule lookups and returns a
   structured fact summary card (+ optional extra evidence) without touching any draft.
3. `escalate`: CaseSpecialist-only pending action preparing an `escalate` confirmation card.
4. `takeover`: Pending action preparing a `takeover` confirmation card.
5. `amend`: Post-send (`resolved`/`auto_closed`) action preparing an Append-Only `amend`
   confirmation card without calling `reopen_and_amend` until explicitly confirmed.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow.compliance_tools import (
    ALLOWED_COMPLIANCE_TOOL_NAMES,
    COMPLIANCE_TOOL_DEFINITIONS,
    ComplianceReadOnlyToolExecutor,
)
from wings.agent_workflow.internal_copilot import (
    CopilotEvidenceItem,
    CopilotFactCard,
    CopilotFactPair,
    humanize_copilot_evidence,
)
from wings.agent_workflow.prompts import PromptRegistry
from wings.agent_workflow.reply_stream import (
    TOOL_DONE_LABELS,
    TOOL_PROGRESS_LABELS,
    DeltaCallback,
    ProgressCallback,
    SafeReplyDeltaEmitter,
    StepEventCallback,
    emit_chunked_reply_deltas,
    emit_step_event,
)
from wings.agent_workflow.ticket_tools import (
    ALLOWED_TICKET_TOOL_NAMES,
    TICKET_TOOL_DEFINITIONS,
    SearchComplianceRulesInput,
    TicketReadOnlyToolExecutor,
)
from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.delivery_and_audit import (
    DeliveryAuditRepository,
    TelemetryExporter,
    TelemetrySpan,
    VersionAttribution,
)
from wings.domain_ledger import (
    ClientBoundContext,
    ClientLedgerTools,
    InternalSearchWorkersInput,
    InternalSettlementBatchSummaryInput,
    InternalWorkerRecentShiftsInput,
    Worker,
    WorkerBoundContext,
    WorkerLedgerTools,
    get_settlement_batch_summary,
    get_worker_recent_shifts_and_payouts,
    search_workers_read_only,
)
from wings.model_gateway import (
    BudgetCircuitOpenError,
    GatewayMessage,
    GatewayRequest,
    ModelGateway,
    ModelTier,
    ProviderCallError,
    StructuredOutputDegradationError,
    ToolDefinition,
)
from wings.model_gateway.structured import extract_json_object, validate_model_payload
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    EvidenceCitation,
    EvidenceSourceType,
    IdempotencyKey,
    PiiRedactor,
    RiskLevel,
)

ThreadCommandIntent = Literal[
    "rewrite_draft",
    "read_only_followup",
    "escalate",
    "takeover",
    "amend",
]

THREAD_COMMAND_PROMPT_KEY: str = "thread_command_v1"
MAX_COMMAND_STEPS: int = 3
MAX_COMMAND_TOOL_CALLS: int = 4

_FORGED_AI_LABEL_RE = re.compile(
    r"^\s*(?:【(?:由\s*AI\s*智能助手生成|由\s*AI\s*辅助生成并经人工审核|由人工专员回复)】\s*)+"
)
_MONETARY_AMOUNT_RE = re.compile(r"(?:¥\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*元)")
_HOUR_AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*小时")

_INTERNAL_CROSS_ENTITY_TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="search_workers_read_only",
        description="Cross-entity read-only search for Workers returning masked summaries.",
        parameters_schema=InternalSearchWorkersInput.model_json_schema(),
    ),
    ToolDefinition(
        name="get_worker_recent_shifts_and_payouts",
        description="Read-only lookup of a Worker's recent shifts, payouts, and anomaly flags.",
        parameters_schema=InternalWorkerRecentShiftsInput.model_json_schema(),
    ),
    ToolDefinition(
        name="get_settlement_batch_summary",
        description="Read-only lookup of SettlementBatches with Four-Flow & overlap checks.",
        parameters_schema=InternalSettlementBatchSummaryInput.model_json_schema(),
    ),
)

_CLIENT_RISK_TIER_LABELS: dict[str, str] = {
    "low": "低风险",
    "medium": "中风险",
    "standard": "中风险",
    "high": "高风险",
}


def _dedupe_tool_definitions(*groups: tuple[ToolDefinition, ...]) -> tuple[ToolDefinition, ...]:
    seen: set[str] = set()
    ordered: list[ToolDefinition] = []
    for group in groups:
        for tool in group:
            if tool.name not in seen:
                seen.add(tool.name)
                ordered.append(tool)
    return tuple(ordered)


THREAD_COMMAND_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = _dedupe_tool_definitions(
    TICKET_TOOL_DEFINITIONS,
    COMPLIANCE_TOOL_DEFINITIONS,
    _INTERNAL_CROSS_ENTITY_TOOLS,
)
ALLOWED_THREAD_COMMAND_TOOL_NAMES: frozenset[str] = frozenset(
    t.name for t in THREAD_COMMAND_TOOL_DEFINITIONS
)


class ThreadCommandGuardError(Exception):
    """Deterministic permission or lifecycle guardrail error raised before side effects."""

    def __init__(self, *, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _empty_evidence_items() -> list[CopilotEvidenceItem]:
    return []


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


class ThreadCommandAssistantDraft(BaseModel):
    """Structured LLM payload validated for Ticket / ComplianceReview thread commands."""

    model_config = ConfigDict(extra="forbid")

    reply_text: str = Field(min_length=1)
    intent: ThreadCommandIntent
    rewritten_draft: str | None = None
    fact_summary_card: CopilotFactCard | None = None
    confirm_title: str | None = None
    confirm_description: str | None = None
    confirm_label: str | None = None
    amended_reply: str | None = None
    amend_reason: str | None = None


class ThreadCommandResult(BaseModel):
    """Final PII-scrubbed, guardrail-verified outcome returned to WorkspaceActionService."""

    model_config = ConfigDict(extra="forbid")

    intent: ThreadCommandIntent
    reply_text: str
    redacted_user_message: str
    rewritten_draft: str | None = None
    pii_redacted: bool = False
    fact_summary_card: CopilotFactCard | None = None
    evidence_items: list[CopilotEvidenceItem] = Field(default_factory=_empty_evidence_items)
    action_confirm: ThreadCommandActionConfirm | None = None


@dataclass(frozen=True)
class _CommandToolOutcome:
    content_json: str
    evidence_items: list[AllowedEvidenceItem]


class _ThreadReadOnlyToolExecutor:
    """Executes ONLY pure read-only tools scoped to the current entity or internal lookups."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        entity_type: Literal["Ticket", "ComplianceReview"],
        worker_id: str | None,
        client_id: str | None,
    ) -> None:
        self._session = session
        self._ticket_exec = (
            TicketReadOnlyToolExecutor(session=session, worker_id=worker_id)
            if entity_type == "Ticket" and worker_id
            else None
        )
        self._compliance_exec = (
            ComplianceReadOnlyToolExecutor(session=session, client_id=client_id)
            if client_id
            else None
        )
        self._knowledge = ComplianceKnowledgeService(session)
        self._redactor = PiiRedactor()

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> _CommandToolOutcome:
        if tool_name not in ALLOWED_THREAD_COMMAND_TOOL_NAMES:
            return _CommandToolOutcome(
                content_json=json.dumps(
                    {"error": f"Tool '{tool_name}' is not permitted in thread commands"},
                    ensure_ascii=False,
                ),
                evidence_items=[],
            )

        if tool_name == "search_compliance_rules":
            try:
                parsed_rule = SearchComplianceRulesInput.model_validate(arguments)
            except ValidationError as exc:
                err_msg = self._redactor.redact_text(str(exc))
                return _CommandToolOutcome(
                    content_json=json.dumps(
                        {"error": "invalid_tool_arguments", "detail": err_msg},
                        ensure_ascii=False,
                    ),
                    evidence_items=[],
                )
            rule_result = await self._knowledge.search_compliance_rules(
                parsed_rule.query,
                category=parsed_rule.category,
                city_code=parsed_rule.city_code,
            )
            return _CommandToolOutcome(
                content_json=json.dumps(rule_result.model_dump(mode="json"), ensure_ascii=False),
                evidence_items=[
                    AllowedEvidenceItem(
                        source_type=EvidenceSourceType.COMPLIANCE_RULE,
                        record_id=entry.record_id,
                        verified_facts=dict(entry.verified_facts),
                    )
                    for entry in rule_result.evidence_index
                ],
            )

        if tool_name in ALLOWED_TICKET_TOOL_NAMES and self._ticket_exec is not None:
            out = await self._ticket_exec.execute(tool_name, arguments)
            return _CommandToolOutcome(
                content_json=out.content_json,
                evidence_items=list(out.evidence_items),
            )

        if tool_name in ALLOWED_COMPLIANCE_TOOL_NAMES and self._compliance_exec is not None:
            out_c = await self._compliance_exec.execute(tool_name, arguments)
            return _CommandToolOutcome(
                content_json=out_c.content_json,
                evidence_items=list(out_c.evidence_items),
            )

        try:
            if tool_name == "search_workers_read_only":
                parsed_w = InternalSearchWorkersInput.model_validate(arguments)
                env = await search_workers_read_only(self._session, parsed_w.query)
            elif tool_name == "get_worker_recent_shifts_and_payouts":
                parsed_sp = InternalWorkerRecentShiftsInput.model_validate(arguments)
                env = await get_worker_recent_shifts_and_payouts(
                    self._session, parsed_sp.worker_query, days=parsed_sp.days
                )
            elif tool_name == "get_settlement_batch_summary":
                parsed_sb = InternalSettlementBatchSummaryInput.model_validate(arguments)
                env = await get_settlement_batch_summary(self._session, parsed_sb.query)
            else:
                return _CommandToolOutcome(
                    content_json=json.dumps(
                        {"error": f"Tool '{tool_name}' unavailable for current thread context"},
                        ensure_ascii=False,
                    ),
                    evidence_items=[],
                )
            return _CommandToolOutcome(
                content_json=json.dumps(env.model_dump(mode="json"), ensure_ascii=False),
                evidence_items=[
                    AllowedEvidenceItem(
                        source_type=e.source_type,
                        record_id=e.record_id,
                        verified_facts=dict(e.verified_facts),
                    )
                    for e in env.evidence_index
                ],
            )
        except ValidationError as exc:
            err_msg = self._redactor.redact_text(str(exc))
            return _CommandToolOutcome(
                content_json=json.dumps(
                    {"error": "invalid_tool_arguments", "detail": err_msg},
                    ensure_ascii=False,
                ),
                evidence_items=[],
            )


def classify_thread_command_intent(
    user_message: str,
    *,
    has_pending_approval: bool,
    is_closed: bool,
) -> ThreadCommandIntent:
    """Deterministically classify conversational intent from the user message."""
    text = user_message.strip()
    question_tokens = ("?", "？", "为什么", "为何", "是否", "有没有", "吗", "多少", "几次")
    is_question = any(q in text for q in question_tokens)

    escalate_markers = (
        "转交风控",
        "升级风控",
        "转风控",
        "升级转交",
        "转给风控",
        "转交审核",
        "升级审核",
        "上报风控",
        "涉及仲裁",
        "申请仲裁",
        "仲裁",
        "12333",
        "工伤",
    )
    takeover_markers = (
        "人工接管",
        "驳回接管",
        "转为人工",
        "我自己联系",
        "我来联系",
        "自己电话",
        "电话联系",
        "线下联系",
        "我来跟进",
        "人工处理",
    )
    amend_markers = (
        "更正",
        "算错了",
        "补发更正",
        "追加更正",
        "纠偏",
        "重开",
        "发错了",
        "写错了",
        "修改已发",
        "补充说明",
    )
    followup_markers = (
        "上个月",
        "类似情况",
        "历史",
        "再核对",
        "核对下",
        "查一下",
        "查下",
        "核查",
        "看看",
        "扣款记录",
        "班次记录",
        "考勤记录",
        "发薪记录",
        "合规档案",
        "四流",
        "明细",
        "规则",
        "法条",
    )
    rewrite_markers = (
        "语气",
        "柔和",
        "委婉",
        "客气",
        "礼貌",
        "正式",
        "严谨",
        "安抚",
        "致歉",
        "道歉",
        "改稿",
        "改写",
        "重写",
        "改一下",
        "调整一下",
        "修改草稿",
        "加上",
        "补充提醒",
        "精简",
        "换成",
        "改成",
        "删掉",
        "去掉",
    )

    if any(m in text for m in escalate_markers) and not is_question:
        return "escalate"
    if any(m in text for m in takeover_markers) and not is_question:
        return "takeover"
    if any(m in text for m in amend_markers) and (is_closed or "更正" in text or "算错了" in text):
        return "amend"
    if any(m in text for m in followup_markers) and not any(m in text for m in rewrite_markers):
        return "read_only_followup"
    if is_question and not any(m in text for m in rewrite_markers):
        return "read_only_followup"
    if any(m in text for m in rewrite_markers):
        return "rewrite_draft"
    if is_closed and not is_question:
        return "amend"
    if has_pending_approval:
        return "rewrite_draft"
    return "read_only_followup"


def enforce_intent_guardrails(
    *,
    intent: ThreadCommandIntent,
    staff_role: ActorRole,
    thread_status: str,
    risk_level: RiskLevel,
    is_read_only: bool,
    read_only_reason: str | None = None,
    has_pending_approval: bool,
    is_closed: bool,
) -> None:
    """Enforce read-only, lifecycle, and role-gate invariants before mutation or confirmation."""
    if is_read_only and intent != "read_only_followup":
        raise ThreadCommandGuardError(
            status_code=403,
            detail=read_only_reason or "当前工作会话为只读状态，不可发起操作指令。",
        )

    if intent == "escalate":
        if staff_role != ActorRole.CASE_SPECIALIST:
            raise ThreadCommandGuardError(
                status_code=403,
                detail="风控审核员无需再次升级转交风控。",
            )
        if not has_pending_approval or thread_status != "pending":
            raise ThreadCommandGuardError(
                status_code=409,
                detail="当前事项没有待确认的人工审批单，无法发起升级转交。",
            )

    elif intent == "takeover":
        if not has_pending_approval or thread_status != "pending":
            raise ThreadCommandGuardError(
                status_code=409,
                detail="当前事项没有待确认的人工审批单，无法发起人工接管。",
            )

    elif intent == "rewrite_draft":
        if not has_pending_approval or thread_status != "pending":
            raise ThreadCommandGuardError(
                status_code=409,
                detail="当前事项没有待确认草稿，无法改稿；如已闭环发出，请发起追加更正说明。",
            )

    elif intent == "amend":
        if not is_closed:
            if thread_status == "pending":
                raise ThreadCommandGuardError(
                    status_code=409,
                    detail="当前草稿尚未对外发出，可直接对话改稿，无需追加更正说明。",
                )
            raise ThreadCommandGuardError(
                status_code=409,
                detail="仅已闭环或已自动发出的记录支持追加更正说明（Append-Only）。",
            )
        if risk_level == RiskLevel.HIGH and staff_role != ActorRole.COMPLIANCE_REVIEWER:
            raise ThreadCommandGuardError(
                status_code=403,
                detail="高风险已闭环事项仅风控审核员可追加更正说明。",
            )


def _extract_monetary_numbers(text: str) -> set[str]:
    found: set[str] = set()
    for m in _MONETARY_AMOUNT_RE.finditer(text):
        raw = m.group(1) or m.group(2)
        if raw:
            found.add(f"{float(raw):.2f}")
    return found


def _extract_hour_numbers(text: str) -> set[str]:
    return {f"{float(m.group(1)):.2f}" for m in _HOUR_AMOUNT_RE.finditer(text)}


def _deterministic_rewrite_draft(
    *,
    current_draft: str,
    instruction: str,
    entity_type: Literal["Ticket", "ComplianceReview"],
    known_names: Sequence[str],
) -> tuple[str, bool]:
    """Deterministically rewrite a pending draft preserving verified facts and scrubbing PII."""
    redactor = PiiRedactor()
    clean_instr = redactor.redact_text(instruction.strip(), known_names=known_names)
    clean_base = _FORGED_AI_LABEL_RE.sub("", current_draft.strip()).strip()

    wants_soft = any(k in clean_instr for k in ("柔和", "委婉", "客气", "礼貌", "安抚"))
    wants_apology = any(k in clean_instr for k in ("致歉", "抱歉", "道歉"))
    wants_formal = any(k in clean_instr for k in ("正式", "严谨"))

    # Strip previous standard greeting so we can restyle cleanly without duplication
    body = re.sub(r"^您好[，,！!\s]*", "", clean_base)
    body = re.sub(r"^非常感谢您的耐心反馈[，,\s]*", "", body)
    body = re.sub(r"^给您带来不便深表歉意[，,\s]*", "", body)

    prefix_parts: list[str] = ["您好"]
    if wants_soft and entity_type == "Ticket":
        prefix_parts.append("非常感谢您的耐心反馈")
    if wants_apology:
        prefix_parts.append("给您带来不便深表歉意")
    opener = "，".join(prefix_parts) + "，"

    # Extract timing / supplemental notes from instruction
    extra_clauses: list[str] = []
    timing_match = re.search(
        r"(?:明晚|今晚|今天|明日|明天|\d{1,2}\s*点前|\d+\s*小时内|\d+\s*个?工作日内)"
        r"[^，。,；;]*(?:补发|发放|核发|处理|退还|联系|同步)?",
        clean_instr,
    )
    if timing_match:
        clause = timing_match.group(0).strip(" ，。,；;")
        if clause and clause not in body:
            extra_clauses.append(f"预计将在{clause}为您优先安排落实")

    if any(k in clean_instr for k in ("不收取任何押金", "不押扣", "押金", "证件")) and (
        "押金" not in body and "证件" not in body
    ):
        extra_clauses.append("严格遵循不收取任何押金及不扣留身份证件的合规规范")

    if wants_formal and "请按合规规范" not in body and entity_type == "ComplianceReview":
        extra_clauses.append("请按上述合规要求逐项核改后再行发布或提交复审")

    # Preserve or soften closing
    closing = (
        "如有任何疑问欢迎随时告知，我们将全程为您跟进。"
        if wants_soft
        else ""
    )

    segments = [opener + body]
    if extra_clauses:
        segments.append("；".join(extra_clauses) + "。")
    if closing and closing not in body:
        segments.append(closing)

    combined = "".join(segments).strip()
    redacted = redactor.redact_text(combined, known_names=known_names)
    return redacted, (redacted != combined or clean_instr != instruction.strip())


def _verify_and_scrub_rewritten_draft(
    *,
    candidate: str | None,
    current_draft: str,
    instruction: str,
    entity_type: Literal["Ticket", "ComplianceReview"],
    existing_citations: Sequence[EvidenceCitation],
    known_names: Sequence[str],
) -> tuple[str, bool]:
    """Apply deterministic guardrails: PII redaction, AI-tag strip, numeric verification."""
    redactor = PiiRedactor()
    if not candidate or not candidate.strip():
        return _deterministic_rewrite_draft(
            current_draft=current_draft,
            instruction=instruction,
            entity_type=entity_type,
            known_names=known_names,
        )

    stripped = _FORGED_AI_LABEL_RE.sub("", candidate.strip()).strip()
    scrubbed = redactor.redact_text(stripped, known_names=known_names)
    pii_redacted = scrubbed != stripped

    # Ensure LLM did not hallucinate new unverified monetary amounts
    citations_text = json.dumps(
        [c.verified_facts for c in existing_citations], ensure_ascii=False
    )
    allowed_money = (
        _extract_monetary_numbers(current_draft)
        | _extract_monetary_numbers(citations_text)
        | _extract_monetary_numbers(instruction)
    )
    candidate_money = _extract_monetary_numbers(scrubbed)
    if candidate_money - allowed_money:
        return _deterministic_rewrite_draft(
            current_draft=current_draft,
            instruction=instruction,
            entity_type=entity_type,
            known_names=known_names,
        )

    # Ensure verified hours in current_draft were not altered/dropped
    expected_hours = _extract_hour_numbers(current_draft)
    candidate_hours = _extract_hour_numbers(scrubbed)
    if expected_hours and not expected_hours.issubset(candidate_hours):
        return _deterministic_rewrite_draft(
            current_draft=current_draft,
            instruction=instruction,
            entity_type=entity_type,
            known_names=known_names,
        )

    return scrubbed, pii_redacted


def _prepare_amended_reply(
    *,
    candidate: str | None,
    instruction: str,
    known_names: Sequence[str],
) -> str:
    redactor = PiiRedactor()
    raw = (candidate or "").strip()
    if not raw:
        cleaned_instr = redactor.redact_text(instruction.strip(), known_names=known_names)
        prefixes = (
            "刚才算错了，",
            "刚才算错了",
            "补发更正说明：",
            "补发更正说明:",
            "补发更正说明",
            "追加更正说明：",
            "追加更正说明:",
            "追加更正说明",
            "更正：",
            "更正:",
            "更正",
        )
        for prefix in prefixes:
            if cleaned_instr.startswith(prefix):
                cleaned_instr = cleaned_instr[len(prefix) :].strip(" ：:,，")
        body = (
            cleaned_instr
            or "经最新台账复核，现对上一条答复中的核算说明予以更正，请以本次最新核定结果为准。"
        )
        raw = f"【更正说明】非常抱歉，经复核此前沟通信息有误，现更正如下：{body}"
    stripped = _FORGED_AI_LABEL_RE.sub("", raw).strip()
    return redactor.redact_text(stripped, known_names=known_names)


async def _deterministic_followup_lookup(
    *,
    session: AsyncSession,
    entity_type: Literal["Ticket", "ComplianceReview"],
    worker_id: str | None,
    client_id: str | None,
    settlement_batch_code: str | None,
) -> tuple[str, CopilotFactCard, list[AllowedEvidenceItem]]:
    """Pure read-only lookup for follow-up questions on Ticket / ComplianceReview."""
    evidence: list[AllowedEvidenceItem] = []

    if entity_type == "Ticket" and worker_id:
        tools = WorkerLedgerTools(
            session,
            WorkerBoundContext(worker_id=worker_id, as_of=datetime.now(tz=UTC)),
        )
        shift_env = await tools.get_worker_shift_attendance(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
        )
        payout_env = await tools.get_worker_payout_breakdown(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
        )
        for env in (shift_env, payout_env):
            evidence.extend(
                AllowedEvidenceItem(
                    source_type=e.source_type,
                    record_id=e.record_id,
                    verified_facts=dict(e.verified_facts),
                )
                for e in env.evidence_index
            )

        shift_data: Any = shift_env.data
        payout_data: Any = payout_env.data
        shifts = cast(list[dict[str, Any]], shift_data if isinstance(shift_data, list) else [])
        payouts = cast(list[dict[str, Any]], payout_data if isinstance(payout_data, list) else [])
        anomaly_shifts = [
            s for s in shifts if str(s.get("attendance_status", "normal")) != "normal"
        ]
        total_ded = sum(float(p.get("deduction_amount_cny", 0.0)) for p in payouts)
        total_net = sum(float(p.get("net_amount_cny", 0.0)) for p in payouts)
        unlawful_cnt = sum(1 for p in payouts if bool(p.get("has_unlawful_deduction", False)))

        reply = (
            f"已为你只读复核该零工历史窗口记录：共查得 {len(shifts)} 条班次（其中考勤异常 "
            f"{len(anomaly_shifts)} 条）与 {len(payouts)} 条结算明细（累计实发 ¥{total_net:.2f}，"
            f"累计扣款 ¥{total_ded:.2f}，违规扣款项 {unlawful_cnt} 笔）。"
            "以上查证未修改当前待审草稿。"
        )
        card = CopilotFactCard(
            title="历史班次与扣款补充查证",
            items=[
                CopilotFactPair(
                    label="历史班次", value=f"{len(shifts)} 条（异常 {len(anomaly_shifts)} 条）"
                ),
                CopilotFactPair(label="结算明细", value=f"{len(payouts)} 笔"),
                CopilotFactPair(label="累计实发", value=f"¥{total_net:.2f}"),
                CopilotFactPair(
                    label="扣款核查",
                    value=f"¥{total_ded:.2f}（违规 {unlawful_cnt} 笔）",
                    emphasis=unlawful_cnt > 0 or total_ded > 0,
                ),
            ],
        )
        return reply, card, evidence

    if client_id:
        c_tools = ClientLedgerTools(
            session,
            ClientBoundContext(client_id=client_id, as_of=datetime.now(tz=UTC)),
        )
        prof_env = await c_tools.get_client_compliance_profile()
        evidence.extend(
            AllowedEvidenceItem(
                source_type=e.source_type,
                record_id=e.record_id,
                verified_facts=dict(e.verified_facts),
            )
            for e in prof_env.evidence_index
        )
        prof_data: Any = prof_env.data
        prof = cast(dict[str, Any], prof_data if isinstance(prof_data, dict) else {})
        hist_v = int(prof.get("historical_violation_count", 0))
        risk_tier = str(prof.get("risk_tier") or "standard")
        risk_tier_zh = _CLIENT_RISK_TIER_LABELS.get(risk_tier.lower(), "中风险")
        if settlement_batch_code:
            b_env = await c_tools.get_settlement_batch_audit(batch_id=settlement_batch_code)
            evidence.extend(
                AllowedEvidenceItem(
                    source_type=e.source_type,
                    record_id=e.record_id,
                    verified_facts=dict(e.verified_facts),
                )
                for e in b_env.evidence_index
            )
        reply = (
            f"已只读查阅用工企业合规档案：风险等级{risk_tier_zh}，"
            f"历史合规违规记录 {hist_v} 次。本次查证未对当前草稿做任何改动。"
        )
        card = CopilotFactCard(
            title="用工企业合规档案补充核查",
            items=[
                CopilotFactPair(
                    label="企业风险分层", value=risk_tier_zh, emphasis=risk_tier != "low"
                ),
                CopilotFactPair(label="历史违规次数", value=f"{hist_v} 次", emphasis=hist_v > 0),
            ],
        )
        return reply, card, evidence

    return (
        "已执行只读补充核查，暂未发现新增关联记录；现有待审草稿保持不变。",
        CopilotFactCard(
            title="补充查证结果",
            items=[CopilotFactPair(label="查证状态", value="无新增异常")],
        ),
        [],
    )


def _build_confirm_card(
    *,
    intent: Literal["escalate", "takeover", "amend"],
    entity_type: Literal["Ticket", "ComplianceReview"],
    redacted_user: str,
    amended_reply: str | None = None,
    confirm_title: str | None = None,
    confirm_description: str | None = None,
    confirm_label: str | None = None,
) -> ThreadCommandActionConfirm:
    cid = f"act-{uuid.uuid4().hex[:12]}"
    entity_zh = "服务工单" if entity_type == "Ticket" else "合规预审单"

    if intent == "escalate":
        return ThreadCommandActionConfirm(
            id=cid,
            kind="escalate",
            title=confirm_title or "升级转交风控审核员",
            description=confirm_description
            or f"确认后将当前{entity_zh}转交风控审核员复核，你当前侧将切换为只读跟进状态。",
            confirm_label=confirm_label or "确认升级转交风控",
            resolved=False,
            meta={"decision_note": redacted_user[:500]},
        )

    if intent == "takeover":
        return ThreadCommandActionConfirm(
            id=cid,
            kind="takeover",
            title=confirm_title or "转为人工接管处理",
            description=confirm_description
            or "确认后将终止 AI 拟议草稿并标记为人工接管状态，不会自动对外发送消息。",
            confirm_label=confirm_label or "确认人工接管",
            resolved=False,
            meta={"decision_note": redacted_user[:500]},
        )

    final_amend = amended_reply or _prepare_amended_reply(
        candidate=None, instruction=redacted_user, known_names=()
    )
    return ThreadCommandActionConfirm(
        id=cid,
        kind="amend",
        title=confirm_title or "追加发出更正说明（Append-Only）",
        description=confirm_description or f"拟追加发送：{final_amend}",
        confirm_label=confirm_label or "确认追加更正说明",
        resolved=False,
        meta={
            "amended_reply": final_amend,
            "reason": redacted_user[:500],
        },
    )


def _try_parse_command_draft(
    content: str, structured_payload: dict[str, Any] | None
) -> ThreadCommandAssistantDraft | None:
    if content.strip() == "deterministic-fake-response":
        return None
    try:
        raw_obj = (
            structured_payload if structured_payload is not None else extract_json_object(content)
        )
        return validate_model_payload(ThreadCommandAssistantDraft, raw_obj)
    except ValueError:
        return None


async def run_thread_command(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    model_gateway: ModelGateway,
    prompt_registry: PromptRegistry | None,
    staff_role: ActorRole,
    entity_type: Literal["Ticket", "ComplianceReview"],
    entity_id: str,
    thread_status: str,
    risk_level: RiskLevel,
    is_read_only: bool = False,
    read_only_reason: str | None = None,
    has_pending_approval: bool,
    is_closed: bool,
    current_draft: str | None,
    existing_citations: Sequence[EvidenceCitation],
    known_names: Sequence[str],
    user_message: str,
    history: Sequence[Mapping[str, str]] = (),
    worker_id: str | None = None,
    client_id: str | None = None,
    city_code: str | None = None,
    settlement_batch_code: str | None = None,
    sent_summary: str | None = None,
    thread_id: str | None = None,
    telemetry_exporter: TelemetryExporter | None = None,
    git_sha: str = "dev-local",
    audit_repo: DeliveryAuditRepository | None = None,
    on_progress: ProgressCallback | None = None,
    on_delta: DeltaCallback | None = None,
    on_step: StepEventCallback | None = None,
) -> ThreadCommandResult:
    """Orchestrate a conversational command on a Ticket / ComplianceReview WorkThread."""
    turn_started_mono = time.monotonic()
    turn_started_ns = time.time_ns()
    otel_trace_id = uuid.uuid4().hex
    resolved_thread_id = thread_id or f"{entity_type.lower()}:{entity_id}"
    trace_turn_no = max(sum(1 for h in history if h.get("sender_type") == "user") + 1, 1)
    effective_is_read_only = is_read_only or bool(read_only_reason)

    redactor = PiiRedactor()
    async with session_factory() as read_session:
        all_worker_names = list(
            (await read_session.execute(select(Worker.real_name))).scalars().all()
        )
        rule_set_version = await ComplianceKnowledgeService(
            read_session
        ).get_active_rule_set_version()
    scrub_names = list(
        dict.fromkeys([*known_names, *(n for n in all_worker_names if n and n in user_message)])
    )
    redacted_user = redactor.redact_text(user_message.strip(), known_names=scrub_names)

    intent_hint = classify_thread_command_intent(
        redacted_user,
        has_pending_approval=has_pending_approval,
        is_closed=is_closed,
    )
    # Deterministic pre-LLM guardrail (rejects illegal mutating commands on read-only/wrong state)
    enforce_intent_guardrails(
        intent=intent_hint,
        staff_role=staff_role,
        thread_status=thread_status,
        risk_level=risk_level,
        is_read_only=effective_is_read_only,
        read_only_reason=read_only_reason,
        has_pending_approval=has_pending_approval,
        is_closed=is_closed,
    )
    initial_progress = (
        "正在按指令重写草稿并复检合规边界…"
        if intent_hint == "rewrite_draft"
        else (
            "正在核查背景事实并整理结论…"
            if intent_hint == "read_only_followup"
            else "正在理解指令并准备确认卡片…"
        )
    )
    await emit_step_event(
        step_id="understand",
        label=initial_progress,
        status="running",
        kind="thinking",
        on_step=on_step,
        on_progress=on_progress,
    )

    system_prompt = (
        "你是 Wings 灵活用工智能工作空间的工作会话指令助手。"
        "仅输出单个合法 JSON 对象，严禁泄露真实 PII 或工程调试字段。"
    )
    prompt_version = f"fallback-{THREAD_COMMAND_PROMPT_KEY}"
    if prompt_registry is not None:
        with contextlib.suppress(Exception):
            prompt_tpl = prompt_registry.get(THREAD_COMMAND_PROMPT_KEY)
            system_prompt = prompt_tpl.system_prompt
            prompt_version = prompt_tpl.prompt_version

    context_lines = [
        f"staff_role: {staff_role.value}",
        f"entity_type: {entity_type}",
        f"entity_id: {entity_id}",
        f"thread_status: {thread_status}",
        f"risk_level: {risk_level.value}",
        f"intent_hint: {intent_hint}",
        f"city_code: {city_code or 'unknown'}",
        f"settlement_batch_code: {settlement_batch_code or 'none'}",
    ]
    if current_draft:
        context_lines.append(f"current_pending_draft: {current_draft}")
    if sent_summary:
        context_lines.append(f"latest_sent_summary: {sent_summary}")
    context_block = "\n".join(context_lines)

    messages: list[GatewayMessage] = [GatewayMessage(role="system", content=system_prompt)]
    for hist in list(history)[-6:]:
        sender = hist.get("sender_type") or "user"
        text = str(hist.get("content") or "").strip()
        if not text:
            continue
        role_mapped: Literal["user", "assistant"] = "assistant" if sender == "ai" else "user"
        messages.append(
            GatewayMessage(
                role=role_mapped,
                content=redactor.redact_text(text, known_names=scrub_names),
            )
        )
    messages.append(GatewayMessage(role="user", content=f"{context_block}\n\n{redacted_user}"))

    allowed_evidence: list[AllowedEvidenceItem] = []
    parsed_draft: ThreadCommandAssistantDraft | None = None
    tool_calls_used = 0
    active_tier = (
        ModelTier.REASONING
        if risk_level == RiskLevel.HIGH or intent_hint in ("rewrite_draft", "amend")
        else ModelTier.STANDARD
    )
    turn_cost = Decimal("0")
    total_input_tokens = 0
    total_output_tokens = 0
    total_cached_tokens = 0
    first_ttft_ms = 0
    last_provider = "none"
    last_model_id = "deterministic"
    step_spans: list[dict[str, Any]] = []
    failure_reason: str | None = None
    emitted_live_delta = False
    reasoning_emitted = False

    async def _on_reasoning_delta(_chunk: str) -> None:
        nonlocal reasoning_emitted
        if reasoning_emitted:
            return
        reasoning_emitted = True
        await emit_step_event(
            step_id="reasoning",
            label="正在综合事实与合规边界进行推理…",
            status="running",
            kind="thinking",
            on_step=on_step,
            on_progress=on_progress,
        )

    try:
        for step_idx in range(1, MAX_COMMAND_STEPS + 1):
            if step_idx == 1:
                await emit_step_event(
                    step_id="understand",
                    label="已解析指令意图",
                    status="done",
                    kind="thinking",
                    on_step=on_step,
                    on_progress=None,
                )
            else:
                await emit_step_event(
                    step_id="synthesize",
                    label="正在整理回复并复检合规规则…",
                    status="running",
                    kind="writing",
                    on_step=on_step,
                    on_progress=on_progress,
                )
            step_emitter = (
                SafeReplyDeltaEmitter(
                    redactor=redactor,
                    known_names=scrub_names,
                    on_delta=on_delta,
                )
                if on_delta is not None and not emitted_live_delta
                else None
            )
            llm_start_ns = time.time_ns()
            gw_resp = await model_gateway.invoke(
                GatewayRequest(
                    tier=active_tier,
                    messages=messages,
                    tools=list(THREAD_COMMAND_TOOL_DEFINITIONS),
                    turn_spent_cny=turn_cost,
                    on_text_delta=(
                        step_emitter.handle_raw_chunk if step_emitter is not None else None
                    ),
                    on_reasoning_delta=(
                        _on_reasoning_delta
                        if (on_step is not None or on_progress is not None)
                        else None
                    ),
                    metadata={
                        "entity_type": "ThreadCommand",
                        "thread_entity_type": entity_type,
                        "entity_id": entity_id,
                        "staff_role": staff_role.value,
                        "intent_hint": intent_hint,
                        "thread_status": thread_status,
                        "current_draft": current_draft or "",
                        "step": step_idx,
                    },
                )
            )
            if step_emitter is not None:
                await step_emitter.flush()
                if step_emitter.emitted_any:
                    emitted_live_delta = True
            if reasoning_emitted:
                await emit_step_event(
                    step_id="reasoning",
                    label="已完成事实与合规推理",
                    status="done",
                    kind="thinking",
                    on_step=on_step,
                    on_progress=None,
                )
            llm_end_ns = time.time_ns()
            if first_ttft_ms == 0 and gw_resp.ttft_ms > 0:
                first_ttft_ms = gw_resp.ttft_ms
            turn_cost += gw_resp.estimated_cost_cny
            total_input_tokens += gw_resp.usage.input_tokens
            total_output_tokens += gw_resp.usage.output_tokens
            total_cached_tokens += gw_resp.usage.cached_input_tokens
            last_provider = gw_resp.provider.value
            last_model_id = gw_resp.model_id
            step_spans.append(
                {
                    "name": f"thread_cmd_llm_step_{step_idx}",
                    "status": "ok",
                    "start_time_ns": llm_start_ns,
                    "end_time_ns": llm_end_ns,
                    "provider": gw_resp.provider.value,
                    "model_id": gw_resp.model_id,
                    "tool_call_count": len(gw_resp.tool_calls),
                    "input_tokens": gw_resp.usage.input_tokens,
                    "output_tokens": gw_resp.usage.output_tokens,
                    "estimated_cost_cny": str(gw_resp.estimated_cost_cny),
                }
            )
            if gw_resp.tool_calls:
                if tool_calls_used + len(gw_resp.tool_calls) > MAX_COMMAND_TOOL_CALLS:
                    break
                messages.append(
                    GatewayMessage(
                        role="assistant",
                        content=redactor.redact_text(gw_resp.content, known_names=scrub_names),
                        tool_calls=list(gw_resp.tool_calls),
                        reasoning_content=(
                            redactor.redact_text(gw_resp.reasoning_content, known_names=scrub_names)
                            if gw_resp.reasoning_content is not None
                            else None
                        ),
                        provider_metadata=dict(gw_resp.provider_metadata),
                    )
                )
                async with session_factory() as read_session:
                    executor = _ThreadReadOnlyToolExecutor(
                        session=read_session,
                        entity_type=entity_type,
                        worker_id=worker_id,
                        client_id=client_id,
                    )
                    for call in gw_resp.tool_calls:
                        tool_calls_used += 1
                        await emit_step_event(
                            step_id=f"tool:{call.id}",
                            label=TOOL_PROGRESS_LABELS.get(call.name, "正在核查相关业务记录…"),
                            status="running",
                            kind="tool",
                            on_step=on_step,
                            on_progress=on_progress,
                        )
                        t_start_ns = time.time_ns()
                        outcome = await executor.execute(call.name, dict(call.arguments))
                        t_end_ns = time.time_ns()
                        allowed_evidence.extend(outcome.evidence_items)
                        await emit_step_event(
                            step_id=f"tool:{call.id}",
                            label=TOOL_DONE_LABELS.get(call.name, "已完成相关业务记录核查"),
                            status="done",
                            kind="tool",
                            on_step=on_step,
                            on_progress=on_progress,
                            detail=(
                                f"命中 {len(outcome.evidence_items)} 条业务依据"
                                if outcome.evidence_items
                                else None
                            ),
                        )
                        step_spans.append(
                            {
                                "name": f"tool:{call.name}",
                                "status": "ok",
                                "start_time_ns": t_start_ns,
                                "end_time_ns": t_end_ns,
                                "evidence_count": len(outcome.evidence_items),
                            }
                        )
                        messages.append(
                            GatewayMessage(
                                role="tool",
                                name=call.name,
                                tool_call_id=call.id,
                                content=outcome.content_json,
                            )
                        )
                continue

            parsed = _try_parse_command_draft(gw_resp.content, gw_resp.structured_payload)
            if parsed is not None:
                parsed_draft = parsed
                break
            if gw_resp.content.strip() == "deterministic-fake-response":
                break

            messages.append(
                GatewayMessage(
                    role="assistant",
                    content=redactor.redact_text(gw_resp.content, known_names=scrub_names),
                )
            )
            struct_emitter = (
                SafeReplyDeltaEmitter(
                    redactor=redactor,
                    known_names=scrub_names,
                    on_delta=on_delta,
                )
                if on_delta is not None and not emitted_live_delta
                else None
            )
            struct_start_ns = time.time_ns()
            struct_resp = await model_gateway.invoke_structured(
                GatewayRequest(
                    tier=active_tier,
                    messages=messages,
                    turn_spent_cny=turn_cost,
                    on_text_delta=(
                        struct_emitter.handle_raw_chunk if struct_emitter is not None else None
                    ),
                    on_reasoning_delta=(
                        _on_reasoning_delta
                        if (on_step is not None or on_progress is not None)
                        else None
                    ),
                    metadata={
                        "entity_type": "ThreadCommand",
                        "thread_entity_type": entity_type,
                        "entity_id": entity_id,
                        "staff_role": staff_role.value,
                        "intent_hint": intent_hint,
                        "stage": "structured_thread_command",
                    },
                ),
                ThreadCommandAssistantDraft,
            )
            if struct_emitter is not None:
                await struct_emitter.flush()
                if struct_emitter.emitted_any:
                    emitted_live_delta = True
            struct_end_ns = time.time_ns()
            parsed_draft = struct_resp.parsed
            turn_cost += struct_resp.total_estimated_cost_cny
            for s_resp in struct_resp.stage_responses:
                if first_ttft_ms == 0 and s_resp.ttft_ms > 0:
                    first_ttft_ms = s_resp.ttft_ms
                total_input_tokens += s_resp.usage.input_tokens
                total_output_tokens += s_resp.usage.output_tokens
                total_cached_tokens += s_resp.usage.cached_input_tokens
                last_provider = s_resp.provider.value
                last_model_id = s_resp.model_id
            step_spans.append(
                {
                    "name": "thread_cmd_structured_extract",
                    "status": "ok",
                    "start_time_ns": struct_start_ns,
                    "end_time_ns": struct_end_ns,
                    "degradation_stage": struct_resp.degradation_stage,
                    "estimated_cost_cny": str(struct_resp.total_estimated_cost_cny),
                }
            )
            break
    except BudgetCircuitOpenError as exc:
        failure_reason = exc.reason
        step_spans.append(
            {
                "name": "budget_circuit_breaker",
                "status": "error",
                "start_time_ns": time.time_ns(),
                "end_time_ns": time.time_ns(),
                "reason": exc.reason,
                "scope": exc.scope,
            }
        )
        parsed_draft = None
    except (ProviderCallError, StructuredOutputDegradationError) as exc:
        failure_reason = exc.code
        step_spans.append(
            {
                "name": "thread_cmd_llm_error",
                "status": "error",
                "start_time_ns": time.time_ns(),
                "end_time_ns": time.time_ns(),
                "reason": exc.code,
            }
        )
        parsed_draft = None

    effective_intent = parsed_draft.intent if parsed_draft is not None else intent_hint

    # Persist Append-Only AgentRunTraceRecord + OTel TelemetrySpans BEFORE post-LLM guardrail
    # so spend & audit attribution are never dropped even if a post-LLM guardrail rejects.
    total_ms = max(int((time.monotonic() - turn_started_mono) * 1000), 1)
    attribution = VersionAttribution(
        git_sha=git_sha,
        prompt_version=prompt_version,
        rule_set_version=rule_set_version,
        model_provider=last_provider,
        model_id=last_model_id,
    )
    resolved_audit_repo = audit_repo or DeliveryAuditRepository()
    trace_key = IdempotencyKey(
        "ThreadCommand",
        entity_id,
        trace_turn_no,
        f"cmd_{uuid.uuid4().hex[:12]}",
    )
    async with session_factory() as trace_session, trace_session.begin():
        await resolved_audit_repo.append_agent_run_trace_with_status(
            trace_session,
            thread_id=resolved_thread_id,
            session_id=entity_id[:64],
            entity_type="ThreadCommand",
            entity_id=entity_id[:64],
            turn_no=trace_turn_no,
            status="completed",
            failure_reason=failure_reason,
            step_spans=step_spans,
            ttft_ms=first_ttft_ms,
            total_ms=total_ms,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            cached_input_tokens=total_cached_tokens,
            estimated_cost_cny=turn_cost,
            attribution=attribution,
            idempotency_key=trace_key,
            known_names=scrub_names,
        )

    if telemetry_exporter is not None:
        root_span_id = uuid.uuid4().hex[:16]
        otel_spans: list[TelemetrySpan] = [
            TelemetrySpan.create_redacted(
                trace_id=otel_trace_id,
                span_id=root_span_id,
                parent_span_id=None,
                name="wings.thread_command.turn",
                start_time_ns=turn_started_ns,
                end_time_ns=time.time_ns(),
                status="error" if failure_reason else "ok",
                attributes={
                    "wings.entity_type": "ThreadCommand",
                    "wings.target_entity_type": entity_type,
                    "wings.entity_id": entity_id,
                    "wings.thread_id": resolved_thread_id,
                    "wings.turn_no": trace_turn_no,
                    "wings.intent": effective_intent,
                    "wings.risk_level": risk_level.value,
                    "wings.git_sha": attribution.git_sha,
                    "wings.prompt_version": attribution.prompt_version,
                    "wings.rule_set_version": attribution.rule_set_version,
                    "wings.model_provider": attribution.model_provider,
                    "wings.model_id": attribution.model_id,
                    "wings.estimated_cost_cny": str(turn_cost),
                },
                known_names=scrub_names,
            )
        ]
        for span in step_spans:
            step_attrs: dict[str, Any] = {
                "wings.entity_id": entity_id,
                "wings.git_sha": attribution.git_sha,
                "wings.prompt_version": attribution.prompt_version,
                "wings.rule_set_version": attribution.rule_set_version,
                "wings.model_provider": attribution.model_provider,
                "wings.model_id": attribution.model_id,
            }
            for k, v in span.items():
                if k not in ("name", "status", "start_time_ns", "end_time_ns"):
                    step_attrs[f"wings.step.{k}"] = (
                        json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                    )
            otel_spans.append(
                TelemetrySpan.create_redacted(
                    trace_id=otel_trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    parent_span_id=root_span_id,
                    name=f"wings.thread_command.{span.get('name', 'step')}",
                    start_time_ns=int(span.get("start_time_ns", turn_started_ns)),
                    end_time_ns=int(span.get("end_time_ns", time.time_ns())),
                    status="error" if span.get("status") == "error" else "ok",
                    attributes=step_attrs,
                    known_names=scrub_names,
                )
            )
        await telemetry_exporter.export_spans(otel_spans)

    enforce_intent_guardrails(
        intent=effective_intent,
        staff_role=staff_role,
        thread_status=thread_status,
        risk_level=risk_level,
        is_read_only=effective_is_read_only,
        read_only_reason=read_only_reason,
        has_pending_approval=has_pending_approval,
        is_closed=is_closed,
    )

    result: ThreadCommandResult
    if effective_intent == "rewrite_draft":
        assert current_draft is not None
        rewritten_text, pii_redacted = _verify_and_scrub_rewritten_draft(
            candidate=parsed_draft.rewritten_draft if parsed_draft is not None else None,
            current_draft=current_draft,
            instruction=redacted_user,
            entity_type=entity_type,
            existing_citations=existing_citations,
            known_names=scrub_names,
        )
        raw_reply = (
            parsed_draft.reply_text
            if parsed_draft is not None and parsed_draft.reply_text.strip()
            else (
                "已按你的指令调整待发送草稿，并完成隐私脱敏、事实数值核验与合规护栏复检。"
                "请确认下方更新后的草稿内容，点击确认按钮后才会正式对外发出。"
            )
        )
        if "脱敏" not in raw_reply and "护栏" not in raw_reply:
            raw_reply = f"{raw_reply}\n\n（已完成隐私脱敏与合规护栏复检，暂未对外发出。）"
        clean_reply = redactor.redact_text(raw_reply, known_names=scrub_names)
        result = ThreadCommandResult(
            intent="rewrite_draft",
            reply_text=clean_reply,
            redacted_user_message=redacted_user,
            rewritten_draft=rewritten_text,
            pii_redacted=pii_redacted,
        )
    elif effective_intent == "read_only_followup":
        fact_card = parsed_draft.fact_summary_card if parsed_draft is not None else None
        raw_reply = parsed_draft.reply_text if parsed_draft is not None else ""
        if fact_card is None or not raw_reply.strip():
            async with session_factory() as read_session:
                fb_reply, fb_card, fb_ev = await _deterministic_followup_lookup(
                    session=read_session,
                    entity_type=entity_type,
                    worker_id=worker_id,
                    client_id=client_id,
                    settlement_batch_code=settlement_batch_code,
                )
                allowed_evidence.extend(fb_ev)
                if not raw_reply.strip():
                    raw_reply = fb_reply
                if fact_card is None:
                    fact_card = fb_card
        clean_reply = redactor.redact_text(raw_reply, known_names=scrub_names)
        scrubbed_card = CopilotFactCard.model_validate(
            redactor.redact_payload(fact_card.model_dump(mode="json"), known_names=scrub_names)
        )
        _, ev_items = humanize_copilot_evidence(allowed_evidence)
        result = ThreadCommandResult(
            intent="read_only_followup",
            reply_text=clean_reply,
            redacted_user_message=redacted_user,
            fact_summary_card=scrubbed_card,
            evidence_items=ev_items,
        )
    elif effective_intent == "escalate":
        raw_reply = (
            parsed_draft.reply_text
            if parsed_draft is not None and parsed_draft.reply_text.strip()
            else "已收到升级转交指令。确认后将转交风控审核员接手处理，你的视图将切换为只读跟进："
        )
        confirm_card = _build_confirm_card(
            intent="escalate",
            entity_type=entity_type,
            redacted_user=redacted_user,
            confirm_title=parsed_draft.confirm_title if parsed_draft else None,
            confirm_description=parsed_draft.confirm_description if parsed_draft else None,
            confirm_label="确认升级转交风控",
        )
        result = ThreadCommandResult(
            intent="escalate",
            reply_text=redactor.redact_text(raw_reply, known_names=scrub_names),
            redacted_user_message=redacted_user,
            action_confirm=confirm_card,
        )
    elif effective_intent == "takeover":
        raw_reply = (
            parsed_draft.reply_text
            if parsed_draft is not None and parsed_draft.reply_text.strip()
            else "已为你准备人工接管确认。确认后将终止 AI 草稿并切换为人工接管状态："
        )
        confirm_card = _build_confirm_card(
            intent="takeover",
            entity_type=entity_type,
            redacted_user=redacted_user,
            confirm_title=parsed_draft.confirm_title if parsed_draft else None,
            confirm_description=parsed_draft.confirm_description if parsed_draft else None,
            confirm_label="确认人工接管",
        )
        result = ThreadCommandResult(
            intent="takeover",
            reply_text=redactor.redact_text(raw_reply, known_names=scrub_names),
            redacted_user_message=redacted_user,
            action_confirm=confirm_card,
        )
    else:
        prepared_amend = _prepare_amended_reply(
            candidate=parsed_draft.amended_reply if parsed_draft is not None else None,
            instruction=redacted_user,
            known_names=scrub_names,
        )
        raw_reply = (
            parsed_draft.reply_text
            if parsed_draft is not None and parsed_draft.reply_text.strip()
            else "已拟好追加更正说明。确认后将保留原已发记录并追加发出更正说明（Append-Only）："
        )
        confirm_card = _build_confirm_card(
            intent="amend",
            entity_type=entity_type,
            redacted_user=redacted_user,
            amended_reply=prepared_amend,
            confirm_title=parsed_draft.confirm_title if parsed_draft else None,
            confirm_description=f"拟追加发送：{prepared_amend}",
            confirm_label="确认追加更正说明",
        )
        result = ThreadCommandResult(
            intent="amend",
            reply_text=redactor.redact_text(raw_reply, known_names=scrub_names),
            redacted_user_message=redacted_user,
            action_confirm=confirm_card,
        )

    if on_delta is not None and not emitted_live_delta:
        await emit_chunked_reply_deltas(result.reply_text, on_delta)
    return result
