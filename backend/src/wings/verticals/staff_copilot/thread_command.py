"""基于 AgentLoopRunner 的处置事项工作会话对话即操作编排器（ADR-0009）。"""

from __future__ import annotations

import contextlib
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.delivery_and_audit import (
    SecurityAuditService,
    TelemetrySpan,
    VersionAttribution,
)
from wings.domain_ledger import (
    ClientBoundContext,
    ClientLedgerTools,
    Worker,
    WorkerBoundContext,
    WorkerLedgerTools,
    register_domain_ledger_tools,
)
from wings.model_gateway import GatewayMessage, ModelTier
from wings.platform.agent_runtime import (
    AgentLoopConfig,
    AgentLoopRunner,
    CallbackStreamSink,
    CallerTrustScope,
    DeltaCallback,
    ProgressCallback,
    StepEventCallback,
    ToolExecutionContext,
    ToolPolicyGate,
    ToolRegistry,
    WorkflowDependencies,
    emit_chunked_reply_deltas,
    emit_step_event,
    register_compliance_knowledge_tools,
)
from wings.platform.workspace import (
    CopilotFactCard,
    CopilotFactPair,
    ThreadCommandActionConfirm,
    ThreadCommandIntent,
    ThreadCommandResult,
)
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    AuthorizationError,
    DataScope,
    EvidenceCitation,
    IdempotencyConflictError,
    IdempotencyKey,
    PermissionCode,
    PiiRedactor,
    RiskLevel,
)
from wings.verticals.staff_copilot.workflow import (
    COPILOT_TOOL_TAGS,
    humanize_copilot_evidence,
)

THREAD_COMMAND_PROMPT_KEY: str = "thread_command_v1"
MAX_COMMAND_STEPS: int = 3
MAX_COMMAND_TOOL_CALLS: int = 4

_FORGED_AI_LABEL_RE = re.compile(
    r"^\s*(?:【(?:由\s*AI\s*智能助手生成|由\s*AI\s*辅助生成并经人工审核|由人工专员回复)】\s*)+"
)
_MONETARY_AMOUNT_RE = re.compile(r"(?:¥\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*元)")
_HOUR_AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*小时")

_CLIENT_RISK_TIER_LABELS: dict[str, str] = {
    "low": "低风险",
    "medium": "中风险",
    "standard": "中风险",
    "high": "高风险",
}


class ThreadCommandAssistantDraft(BaseModel):
    """面向服务工单与合规预审单工作会话指令校验的结构化 LLM 载荷。"""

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


def _build_default_command_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_compliance_knowledge_tools(registry)
    register_domain_ledger_tools(registry)
    return registry


def classify_thread_command_intent(
    user_message: str,
    *,
    has_pending_approval: bool,
    is_closed: bool,
) -> ThreadCommandIntent:
    """根据用户消息确定性分类对话指令意图。"""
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
    staff_role: ActorRole | None,
    thread_status: str,
    risk_level: RiskLevel,
    is_read_only: bool,
    read_only_reason: str | None = None,
    has_pending_approval: bool,
    is_closed: bool,
    staff_permissions: frozenset[str] | None = None,
) -> None:
    """在执行变更或生成确认卡片前强制校验只读态、生命周期与角色权限不变量。"""
    if is_read_only and intent != "read_only_followup":
        raise AuthorizationError(read_only_reason or "当前工作会话为只读状态，不可发起操作指令。")

    has_high_risk_perm = (
        PermissionCode.APPROVAL_RISK_HIGH.value in staff_permissions
        if staff_permissions is not None
        else staff_role == ActorRole.COMPLIANCE_REVIEWER
    )
    has_amend_perm = (
        PermissionCode.WORK_ITEM_REOPEN_AMEND.value in staff_permissions
        if staff_permissions is not None
        else staff_role == ActorRole.COMPLIANCE_REVIEWER
    )

    if intent == "escalate":
        if has_high_risk_perm:
            raise AuthorizationError("风控审核员无需再次升级转交风控。")
        if not has_pending_approval or thread_status != "pending":
            raise IdempotencyConflictError("当前事项没有待确认的人工审批单，无法发起升级转交。")

    elif intent == "takeover":
        if not has_pending_approval or thread_status != "pending":
            raise IdempotencyConflictError("当前事项没有待确认的人工审批单，无法发起人工接管。")

    elif intent == "rewrite_draft":
        if not has_pending_approval or thread_status != "pending":
            raise IdempotencyConflictError(
                "当前事项没有待确认草稿，无法改稿；如已闭环发出，请发起追加更正说明。"
            )

    elif intent == "amend":
        if not is_closed:
            if thread_status == "pending":
                raise IdempotencyConflictError(
                    "当前草稿尚未对外发出，可直接对话改稿，无需追加更正说明。"
                )
            raise IdempotencyConflictError(
                "仅已闭环或已自动发出的记录支持追加更正说明（Append-Only）。"
            )
        if risk_level == RiskLevel.HIGH and not has_amend_perm:
            raise AuthorizationError("高风险已闭环事项仅风控审核员可追加更正说明。")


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
    """确定性改写待审草稿，保留已核验事实数值并执行 PII 脱敏。"""
    redactor = PiiRedactor()
    clean_instr = redactor.redact_text(instruction.strip(), known_names=known_names)
    clean_base = _FORGED_AI_LABEL_RE.sub("", current_draft.strip()).strip()

    wants_soft = any(k in clean_instr for k in ("柔和", "委婉", "客气", "礼貌", "安抚"))
    wants_apology = any(k in clean_instr for k in ("致歉", "抱歉", "道歉"))
    wants_formal = any(k in clean_instr for k in ("正式", "严谨"))

    body = re.sub(r"^您好[，,！!\s]*", "", clean_base)
    body = re.sub(r"^非常感谢您的耐心反馈[，,\s]*", "", body)
    body = re.sub(r"^给您带来不便深表歉意[，,\s]*", "", body)

    prefix_parts: list[str] = ["您好"]
    if wants_soft and entity_type == "Ticket":
        prefix_parts.append("非常感谢您的耐心反馈")
    if wants_apology:
        prefix_parts.append("给您带来不便深表歉意")
    opener = "，".join(prefix_parts) + "，"

    extra_clauses: list[str] = []
    timing_match = re.search(
        r"(?P<time>(?:明晚|今晚|今天|明日|明天)(?:之前|以前|前|内)?|"
        r"\d{1,2}\s*点前|\d+\s*小时内|\d+\s*个?工作日内)\s*"
        r"(?P<action>完成处理|完成核查|同步处理进展|补发|发放|核发|处理|退还|联系|同步)?",
        clean_instr,
    )
    if timing_match:
        timing = timing_match.group("time")
        action = timing_match.group("action") or "同步处理进展"
        clause = f"{timing}{action}"
        if clause not in body:
            extra_clauses.append(f"我们预计{clause}")

    if any(k in clean_instr for k in ("不收取任何押金", "不押扣", "押金", "证件")) and (
        "押金" not in body and "证件" not in body
    ):
        extra_clauses.append("严格遵循不收取任何押金及不扣留身份证件的合规规范")

    if wants_formal and "请按合规规范" not in body and entity_type == "ComplianceReview":
        extra_clauses.append("请按上述合规要求逐项核改后再行发布或提交复审")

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
    """应用确定性护栏：PII 脱敏、剥离伪造 AI 标签与事实数值核验。"""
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
    data_scope: DataScope | None = None,
) -> tuple[str, CopilotFactCard, list[AllowedEvidenceItem]]:
    """针对服务工单与合规预审单追问的纯只读查证逻辑（注入 DataScope SQL 过滤）。"""
    evidence: list[AllowedEvidenceItem] = []

    if entity_type == "Ticket" and worker_id:
        tools = WorkerLedgerTools(
            session,
            WorkerBoundContext(
                worker_id=worker_id,
                as_of=datetime.now(tz=UTC),
                data_scope=data_scope,
            ),
        )
        today = datetime.now(tz=UTC).date()
        window_start = date(today.year - 1, 1, 1)
        window_end = date(today.year, 12, 31)
        shift_env = await tools.get_worker_shift_attendance(
            date_from=window_start,
            date_to=window_end,
        )
        payout_env = await tools.get_worker_payout_breakdown(
            date_from=window_start,
            date_to=window_end,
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
        shifts: list[dict[str, Any]] = [
            dict(cast(Mapping[str, Any], item))
            for item in (cast(list[Any], shift_data) if isinstance(shift_data, list) else [])
            if isinstance(item, Mapping)
        ]
        payouts: list[dict[str, Any]] = [
            dict(cast(Mapping[str, Any], item))
            for item in (cast(list[Any], payout_data) if isinstance(payout_data, list) else [])
            if isinstance(item, Mapping)
        ]
        anomaly_shifts: list[dict[str, Any]] = [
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
            ClientBoundContext(
                client_id=client_id,
                as_of=datetime.now(tz=UTC),
                data_scope=data_scope,
            ),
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
        prof: dict[str, Any] = (
            dict(cast(Mapping[str, Any], prof_data)) if isinstance(prof_data, Mapping) else {}
        )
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


async def run_thread_command(
    *,
    deps: WorkflowDependencies,
    staff_role: ActorRole | None,
    entity_type: str,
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
    staff_account_id: str | None = None,
    staff_permissions: frozenset[str] | None = None,
    data_scope: DataScope | None = None,
    actor_role_label: str | None = None,
    on_progress: ProgressCallback | None = None,
    on_delta: DeltaCallback | None = None,
    on_step: StepEventCallback | None = None,
) -> ThreadCommandResult:
    """编排执行服务工单或合规预审单工作会话上的一条对话式指令。"""
    turn_started_mono = time.monotonic()
    turn_started_ns = time.time_ns()
    otel_trace_id = uuid.uuid4().hex
    resolved_entity_type: Literal["Ticket", "ComplianceReview"] = (
        "Ticket" if entity_type == "Ticket" else "ComplianceReview"
    )
    resolved_thread_id = thread_id or f"{resolved_entity_type.lower()}:{entity_id}"
    trace_turn_no = max(sum(1 for h in history if h.get("sender_type") == "user") + 1, 1)
    effective_is_read_only = is_read_only or bool(read_only_reason)
    effective_role_label = actor_role_label or (staff_role.value if staff_role else "")

    tool_registry = deps.tool_registry or _build_default_command_registry()
    policy_gate = deps.policy_gate or ToolPolicyGate(tool_registry)
    redactor = PiiRedactor()
    security_audit = SecurityAuditService(audit_repo=deps.audit_repo, redactor=redactor)

    async def _on_bulk_query(
        tool_name: str,
        criteria: Mapping[str, Any],
        scope_summary: Mapping[str, Any],
        result_count: int,
    ) -> None:
        async with deps.session_factory() as audit_session, audit_session.begin():
            await security_audit.record_bulk_data_query(
                audit_session,
                actor_staff_id=staff_account_id,
                actor_role=effective_role_label[:32] or None,
                tool_name=tool_name,
                query_criteria=criteria,
                data_scope_summary=scope_summary,
                result_count=result_count,
            )

    async with deps.session_factory() as read_session:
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
    enforce_intent_guardrails(
        intent=intent_hint,
        staff_role=staff_role,
        staff_permissions=staff_permissions,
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
    with contextlib.suppress(Exception):
        prompt_tpl = deps.prompt_registry.get(THREAD_COMMAND_PROMPT_KEY)
        system_prompt = prompt_tpl.system_prompt
        prompt_version = prompt_tpl.prompt_version

    context_lines = [
        f"staff_role: {effective_role_label}",
        f"entity_type: {resolved_entity_type}",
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

    active_tier = (
        ModelTier.REASONING
        if risk_level == RiskLevel.HIGH or intent_hint in ("rewrite_draft", "amend")
        else ModelTier.STANDARD
    )

    await emit_step_event(
        step_id="understand",
        label="已解析指令意图",
        status="done",
        kind="thinking",
        on_step=on_step,
        on_progress=None,
    )

    runner = AgentLoopRunner(
        model_gateway=deps.model_gateway,
        registry=tool_registry,
        policy_gate=policy_gate,
        redactor=redactor,
    )
    loop_outcome = await runner.run(
        messages=messages,
        session_provider=deps.session_factory,
        tool_ctx=ToolExecutionContext(
            trust_scope=CallerTrustScope.INTERNAL_STAFF,
            actor_role=staff_role,
            staff_account_id=staff_account_id,
            staff_permissions=staff_permissions,
            data_scope=data_scope,
            actor_role_label=effective_role_label or None,
            worker_id=worker_id,
            client_id=client_id,
            work_item_type=resolved_entity_type,
            work_item_id=entity_id,
            thread_id=resolved_thread_id,
            turn_no=trace_turn_no,
            known_names=tuple(scrub_names),
            prescreen_risk_level=risk_level,
            on_bulk_query=_on_bulk_query,
        ),
        config=AgentLoopConfig(
            max_steps=MAX_COMMAND_STEPS,
            max_tool_calls=MAX_COMMAND_TOOL_CALLS,
            tool_tags=COPILOT_TOOL_TAGS,
            include_write_tools=False,
            response_schema=ThreadCommandAssistantDraft,
            stream_reply_field="reply_text",
            skip_structured_on_sentinel=True,
            metadata_base={
                "entity_type": "ThreadCommand",
                "thread_entity_type": resolved_entity_type,
                "entity_id": entity_id,
                "staff_role": effective_role_label,
                "intent_hint": intent_hint,
                "thread_status": thread_status,
                "current_draft": current_draft or "",
            },
        ),
        tier_selector=lambda _s, _t, _m: active_tier,
        stream_sink=CallbackStreamSink(
            on_step=on_step,
            on_progress=on_progress,
            on_delta=on_delta,
            emit_tool_steps=True,
        ),
    )

    allowed_evidence = list(loop_outcome.evidence_items)
    parsed_draft = (
        loop_outcome.parsed_output
        if isinstance(loop_outcome.parsed_output, ThreadCommandAssistantDraft)
        else None
    )
    effective_intent = parsed_draft.intent if parsed_draft is not None else intent_hint

    total_ms = max(int((time.monotonic() - turn_started_mono) * 1000), 1)
    attribution = VersionAttribution(
        git_sha=deps.git_sha,
        prompt_version=prompt_version,
        rule_set_version=rule_set_version,
        model_provider=loop_outcome.metrics.last_provider,
        model_id=loop_outcome.metrics.last_model_id,
    )
    step_spans = loop_outcome.metrics.step_spans
    turn_cost = loop_outcome.metrics.estimated_cost_cny
    failure_reason = loop_outcome.failure_reason
    trace_key = IdempotencyKey(
        "ThreadCommand",
        entity_id,
        trace_turn_no,
        f"cmd_{uuid.uuid4().hex[:12]}",
    )
    async with deps.session_factory() as trace_session, trace_session.begin():
        await deps.audit_repo.append_agent_run_trace_with_status(
            trace_session,
            thread_id=resolved_thread_id,
            session_id=entity_id[:64],
            entity_type="ThreadCommand",
            entity_id=entity_id[:64],
            turn_no=trace_turn_no,
            status="completed",
            failure_reason=failure_reason,
            step_spans=step_spans,
            ttft_ms=loop_outcome.metrics.ttft_ms,
            total_ms=total_ms,
            input_tokens=loop_outcome.metrics.input_tokens,
            output_tokens=loop_outcome.metrics.output_tokens,
            cached_input_tokens=loop_outcome.metrics.cached_input_tokens,
            estimated_cost_cny=turn_cost,
            attribution=attribution,
            idempotency_key=trace_key,
            known_names=scrub_names,
        )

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
                "wings.target_entity_type": resolved_entity_type,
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
    await deps.telemetry_exporter.export_spans(otel_spans)

    enforce_intent_guardrails(
        intent=effective_intent,
        staff_role=staff_role,
        staff_permissions=staff_permissions,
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
            entity_type=resolved_entity_type,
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
            async with deps.session_factory() as read_session:
                fb_reply, fb_card, fb_ev = await _deterministic_followup_lookup(
                    session=read_session,
                    entity_type=resolved_entity_type,
                    worker_id=worker_id,
                    client_id=client_id,
                    settlement_batch_code=settlement_batch_code,
                    data_scope=data_scope,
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
            entity_type=resolved_entity_type,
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
            entity_type=resolved_entity_type,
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
            entity_type=resolved_entity_type,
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

    if on_delta is not None and not loop_outcome.emitted_live_delta:
        await emit_chunked_reply_deltas(result.reply_text, on_delta)
    return result
