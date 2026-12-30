"""基于 AgentLoopRunner 的内部员工账号 Copilot 编排逻辑（ADR-0007 / ADR-0009）。"""

from __future__ import annotations

import contextlib
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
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
    Site,
    Worker,
    build_worker_data_scope_clause,
    get_high_risk_pending_overview,
    get_settlement_batch_summary,
    get_worker_recent_shifts_and_payouts,
    register_domain_ledger_tools,
)
from wings.intake_and_guard import prescreen_compliance_review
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
    CopilotDiffItem,
    CopilotDraftPayload,
    CopilotEvidenceItem,
    CopilotFactCard,
    CopilotFactPair,
    CopilotTurnResult,
)
from wings.shared import (
    ActorRole,
    AllowedEvidenceItem,
    ComplianceReviewType,
    DataScope,
    EvidenceSourceType,
    IdempotencyKey,
    PiiRedactor,
    RiskLevel,
)

COPILOT_PROMPT_KEY: str = "internal_copilot_v1"
COPILOT_TOOL_TAGS: frozenset[str] = frozenset({"copilot"})
COPILOT_FREE_TOOL_TAGS: frozenset[str] = frozenset({"copilot_free"})
MAX_COPILOT_STEPS: int = 4
MAX_COPILOT_TOOL_CALLS: int = 5

_FALLBACK_SYSTEM_PROMPT = (
    "你是 Wings 灵活用工智能工作空间的内部员工对话副驾驶。"
    "可使用提供的工具查证台账及预审文案，严禁泄露真实 PII 或工程调试字段，"
    "输出单个合法 JSON 对象。"
)

_ATTENDANCE_LABELS: dict[str, str] = {
    "normal": "正常考勤",
    "overtime_unpaid": "存在待核延长工时",
    "missing_clock_out": "下班缺卡",
    "missing_clock": "下班缺卡",
    "missing_clock_in": "上班缺卡",
    "late": "迟到",
    "pending_verification": "待核验",
}

_PAYOUT_STATUS_LABELS: dict[str, str] = {
    "paid": "已发放",
    "failed": "打款失败",
    "pending_retry": "待重发",
    "pending_settlement": "待结算",
    "processing": "处理中",
}

_RISK_LABEL_ZH: dict[RiskLevel, str] = {
    RiskLevel.HIGH: "高风险 · 建议拦截改写",
    RiskLevel.MEDIUM: "中风险 · 建议补充完善",
    RiskLevel.LOW: "合规通过",
}


def _empty_diffs() -> list[CopilotDiffItem]:
    return []


class CopilotAssistantDraft(BaseModel):
    """面向内部 Copilot 回复校验的结构化 LLM 载荷。"""

    model_config = ConfigDict(extra="forbid")

    reply_text: str = Field(min_length=1)
    mode: Literal["factual_lookup", "ad_hoc_compliance"]
    subtitle: str = Field(min_length=1, max_length=100)
    fact_summary_card: CopilotFactCard | None = None
    risk_level: RiskLevel = RiskLevel.LOW
    diffs: list[CopilotDiffItem] = Field(default_factory=_empty_diffs)
    rewritten_text: str = ""


def _build_default_copilot_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_compliance_knowledge_tools(registry)
    register_domain_ledger_tools(registry)
    return registry


def _trim_thread_title(text: str, limit: int = 36) -> str:
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return "新对话"
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 1]}…"


def _detect_mode_hint(
    message: str, *, has_prescreen_rules: bool
) -> Literal["factual_lookup", "ad_hoc_compliance"]:
    factual_markers = (
        "考勤",
        "班次",
        "打卡",
        "工时",
        "扣款",
        "工资条",
        "结算明细",
        "打款",
        "批次",
        "四流",
        "高危",
        "待办",
        "待确认",
        "拍板",
        "拦截事项",
        "WK-",
        "BATCH-",
    )
    compliance_markers = (
        "招聘",
        "启事",
        "文案",
        "话术",
        "帮我审",
        "审一下",
        "体检",
        "预审",
        "合规改写",
        "岗位要求",
        "招工",
    )
    if any(m in message for m in compliance_markers):
        return "ad_hoc_compliance"
    if has_prescreen_rules and not any(m in message for m in factual_markers):
        return "ad_hoc_compliance"
    return "factual_lookup"


def humanize_copilot_evidence(
    items: Sequence[AllowedEvidenceItem],
) -> tuple[str, list[CopilotEvidenceItem]]:
    if not items:
        return "", []

    deduped: list[AllowedEvidenceItem] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        key = (item.source_type.value, item.record_id)
        if key not in seen:
            seen.add(key)
            deduped.append(item)

    ev_items: list[CopilotEvidenceItem] = []
    counts: dict[EvidenceSourceType, int] = {}

    for idx, cit in enumerate(deduped, start=1):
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
            ev_items.append(
                CopilotEvidenceItem(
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
            ev_items.append(
                CopilotEvidenceItem(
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
            ev_items.append(
                CopilotEvidenceItem(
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
            ev_items.append(
                CopilotEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="在册员工核验",
                    title=f"在册员工匹配 · {masked_name}（{dept}）",
                    detail=f"企业内部编号 {ref_code} 当前为在职状态，不可按灵活用工渠道重复发薪。",
                )
            )
        elif cit.source_type == EvidenceSourceType.LEDGER_ADJUSTMENT:
            adj_type = str(facts.get("adjustment_type") or "adjustment")
            adj_amt = facts.get("delta_amount_cny", 0)
            adj_hrs = facts.get("delta_hours")
            target_type = str(facts.get("target_entity_type") or "台账记录")
            target_id = str(facts.get("target_entity_id") or "")
            reason_txt = str(facts.get("reason") or "已登记调整原因")
            delta_parts = [f"金额 ¥{float(adj_amt):+.2f}"]
            if adj_hrs is not None:
                delta_parts.insert(0, f"工时 {float(adj_hrs):+.2f}h")
            ev_items.append(
                CopilotEvidenceItem(
                    id=f"ev-{idx}-{cit.record_id}",
                    label="台账调整记录",
                    title=f"{adj_type} · {' / '.join(delta_parts)}",
                    detail=f"关联 {target_type} {target_id}；原因：{reason_txt}。",
                )
            )
        else:
            title = str(facts.get("citation_title") or facts.get("title") or "用工合规准则")
            category = str(facts.get("category") or "合规风控")
            jurisdiction = str(facts.get("jurisdiction") or "全国通用")
            ev_items.append(
                CopilotEvidenceItem(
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
        (EvidenceSourceType.LEDGER_ADJUSTMENT, "条台账调整记录"),
        (EvidenceSourceType.COMPLIANCE_RULE, "条合规规则"),
    )
    for src_type, suffix in label_order:
        cnt = counts.get(src_type, 0)
        if cnt > 0:
            summary_parts.append(f"{cnt} {suffix}")

    if not summary_parts:
        return f"已核对 {len(ev_items)} 条业务与合规依据", ev_items
    if len(summary_parts) == 1:
        return f"已核对 {summary_parts[0]}", ev_items
    summary = "已核对 " + "、".join(summary_parts[:-1]) + f"与 {summary_parts[-1]}"
    return summary, ev_items


def _extract_adhoc_target_text(user_message: str) -> str:
    """在检查粘贴的招聘文案或话术文本时剥离对话引导语。"""
    for sep in ("：", ":"):
        if sep in user_message:
            head, tail = user_message.split(sep, 1)
            if len(head) <= 24 and tail.strip():
                return tail.strip()
    return user_message.strip()


async def _collect_adhoc_compliance_findings(
    session: AsyncSession,
    redacted_message: str,
) -> tuple[RiskLevel, list[dict[str, Any]], list[AllowedEvidenceItem], str]:
    """针对即席粘贴的招聘或话术文本执行前置快筛与条款级规则检索。"""
    knowledge = ComplianceKnowledgeService(session)
    target_text = _extract_adhoc_target_text(redacted_message)
    prescreen = await prescreen_compliance_review(
        raw_content=target_text,
        review_type=ComplianceReviewType.JOB_POSTING,
        known_names=[],
        city_code=None,
        knowledge_service=knowledge,
    )

    risk_floor = prescreen.risk_floor
    evidence: list[AllowedEvidenceItem] = list(prescreen.preinjected_evidence)
    seen_refs = {item.record_id for item in evidence}
    rules_meta: list[dict[str, Any]] = [
        {
            "rule_ref": r.rule_ref,
            "min_risk_level": r.min_risk_level.value,
            "title": r.title,
            "rewrite_guidance": r.rewrite_guidance,
            "matched_triggers": list(r.matched_triggers),
        }
        for r in prescreen.matched_rules
    ]

    clause_probes: list[tuple[re.Pattern[str], str, str]] = [
        (
            re.compile(r"(?:限|仅限|只要).{0,10}(?:男|女|男性|女性|男生|女生)"),
            "性别歧视 限男性",
            "存在性别限定表述",
        ),
        (
            re.compile(r"(?:\d{2}\s*岁(?:以下|以上)|限\d{2}岁)"),
            "年龄歧视 35岁",
            "存在不合理年龄门槛限定",
        ),
        (
            re.compile(r"(?:押|扣|压).{0,6}(?:工资|押金|保证金|证件|身份证)"),
            "押金 扣工资 押工资",
            "存在入职押扣工资或押金风险",
        ),
        (
            re.compile(r"(?:罚款|扣光|不发工资|做不满)"),
            "惩罚性罚款 克扣报酬",
            "存在惩罚性扣款或克扣报酬风险",
        ),
        (
            re.compile(r"(?:必须刷脸|强制人脸|不刷脸)"),
            "人脸识别考勤 刷脸",
            "存在强制唯一刷脸考勤风险",
        ),
    ]

    for pattern, search_q, fallback_snippet in clause_probes:
        match = pattern.search(target_text)
        if match is None:
            continue
        snippet = match.group(0).strip() or fallback_snippet
        search_res = await knowledge.search_compliance_rules(search_q, top_k=2)
        for hit, ev_entry in zip(search_res.data, search_res.evidence_index, strict=False):
            if hit.rule_ref not in seen_refs:
                seen_refs.add(hit.rule_ref)
                evidence.append(
                    AllowedEvidenceItem(
                        source_type=EvidenceSourceType.COMPLIANCE_RULE,
                        record_id=ev_entry.record_id,
                        verified_facts=dict(ev_entry.verified_facts),
                    )
                )
                rules_meta.append(
                    {
                        "rule_ref": hit.rule_ref,
                        "min_risk_level": hit.min_risk_level.value,
                        "title": hit.title,
                        "rewrite_guidance": hit.rewrite_guidance,
                        "matched_triggers": [snippet],
                    }
                )
                risk_floor = RiskLevel.escalate(risk_floor, hit.min_risk_level)
                break

    return risk_floor, rules_meta, evidence, prescreen.rule_set_version


def _build_adhoc_diffs_and_rewrite(
    target_text: str,
    rules_meta: Sequence[Mapping[str, Any]],
) -> tuple[list[CopilotDiffItem], str]:
    diffs: list[CopilotDiffItem] = []
    seen_orig: set[str] = set()

    clause_rewrites: list[tuple[re.Pattern[str], str, str]] = [
        (
            re.compile(r"(?:限|仅限|只要)?(?:\d{2}岁以下)?(?:男性|女性|男|女|男生|女生)"),
            "年满18周岁，身体健康且能胜任现场作业要求（不限性别与不合理年龄门槛）",
            "禁止性别与不合理年龄就业歧视（《就业促进法》）",
        ),
        (
            re.compile(r"限?\d{2}岁(?:以下|以上)"),
            "年满18周岁，具备完全民事行为能力",
            "移除非岗位必需的年龄歧视门槛",
        ),
        (
            re.compile(r"(?:入职)?[押压扣](?:\d+[天日]工资|工资|押金[^，。,；;]*)"),
            "按实际核定出勤工时据实结算，不收取任何押金，不押扣工资或身份证件",
            "严禁押扣工资、收取入职押金或履约保证金（《劳动合同法》第9条）",
        ),
        (
            re.compile(r"(?:迟到|违纪|旷工)[^，。,；;]*(?:罚款|扣\d+天|扣光)[^，。,；;]*"),
            "按实际核定出勤工时据实结算，服务规范与履约规则提前公开说明",
            "禁止以惩罚性罚款名义克扣零工已提供劳务的报酬",
        ),
    ]

    for pattern, replacement, default_reason in clause_rewrites:
        for match in pattern.finditer(target_text):
            orig = match.group(0).strip()
            if orig and orig not in seen_orig:
                seen_orig.add(orig)
                diffs.append(
                    CopilotDiffItem(
                        original=orig,
                        rewritten=replacement,
                        reason=default_reason,
                    )
                )

    if not diffs and rules_meta:
        for rule in rules_meta:
            raw_triggers: Any = rule.get("matched_triggers")
            triggers: list[Any] = (
                cast(list[Any], raw_triggers) if isinstance(raw_triggers, list) else []
            )
            orig = "、".join(str(t) for t in triggers[:2]) if triggers else target_text[:36]
            if orig and orig not in seen_orig:
                seen_orig.add(orig)
                diffs.append(
                    CopilotDiffItem(
                        original=orig,
                        rewritten=str(
                            rule.get("rewrite_guidance") or "改为客观岗位要求与据实结算表述"
                        ),
                        reason=str(rule.get("title") or "命中合规红线"),
                    )
                )

    pay_match = re.search(
        r"(?:日薪|时薪|服务费|报酬)[^，。,；;]*\d+(?:\.\d+)?元(?:/(?:小时|天|班次))?", target_text
    )
    pay_clause = f"，{pay_match.group(0)}" if pay_match else ""
    if diffs:
        rewritten_text = (
            f"【合规改写建议稿】招募短期灵活用工人员：要求年满18周岁、身体健康且能胜任岗位现场作业即可，"
            f"面向所有符合条件人员公平开放{pay_clause}；按实际核定完工工时据实周期结算，全程不收取任何报名费、"
            "工服押金或押扣工资及身份证件。"
        )
    else:
        rewritten_text = target_text

    return diffs, rewritten_text


async def _deterministic_copilot_fallback(
    *,
    session: AsyncSession,
    staff_role: ActorRole | None,
    staff_permissions: frozenset[str] | None = None,
    data_scope: DataScope | None = None,
    actor_staff_id: str | None = None,
    actor_role_label: str | None = None,
    security_audit: SecurityAuditService | None = None,
    redacted_message: str,
    mode_hint: Literal["factual_lookup", "ad_hoc_compliance"],
    adhoc_findings: tuple[RiskLevel, list[dict[str, Any]], list[AllowedEvidenceItem], str],
    lookup_query: str | None = None,
) -> tuple[CopilotAssistantDraft, list[AllowedEvidenceItem]]:
    """使用同一套只读 PostgreSQL 工具的零失败确定性兜底实现。"""
    effective_lookup = lookup_query or redacted_message
    if mode_hint == "ad_hoc_compliance":
        risk_floor, rules_meta, evidence, _ = adhoc_findings
        target_text = _extract_adhoc_target_text(redacted_message)
        diffs, rewritten_text = _build_adhoc_diffs_and_rewrite(target_text, rules_meta)
        if diffs:
            reply_text = (
                f"已对粘贴文案完成即席合规体检，共检出 {len(diffs)} 处合规风险点（风险评级："
                f"{'高风险' if risk_floor == RiskLevel.HIGH else '中风险'}）。"
                "主要涉及就业歧视或违规押扣报酬条款，已为你生成逐条改写对照及可直接复制的合规版本"
                "（本对话仅做即席预审，未在系统内创建正式预审单或对外发送）。"
            )
            fact_card = CopilotFactCard(
                title="即席合规体检结果",
                items=[
                    CopilotFactPair(
                        label="合规评级",
                        value="存在高危红线" if risk_floor == RiskLevel.HIGH else "建议修改后发布",
                        emphasis=True,
                    ),
                    CopilotFactPair(label="命中问题项", value=f"{len(diffs)} 处", emphasis=True),
                    CopilotFactPair(label="规则依据", value=f"{len(rules_meta)} 条合规规则"),
                    CopilotFactPair(label="写副作用", value="无（仅即席预览）"),
                ],
            )
        else:
            reply_text = (
                "已对粘贴文案完成即席合规体检，暂未检出就业歧视、押金收费或支配性劳动管理红线，"
                "整体表述符合灵活用工规范（仅做即席预审，未在系统内创建正式记录）。"
            )
            fact_card = CopilotFactCard(
                title="即席合规体检结果",
                items=[
                    CopilotFactPair(label="合规评级", value="绿灯通过"),
                    CopilotFactPair(label="命中问题项", value="0 处"),
                ],
            )
        return (
            CopilotAssistantDraft(
                mode="ad_hoc_compliance",
                subtitle="即席合规预审",
                reply_text=reply_text,
                fact_summary_card=fact_card,
                risk_level=risk_floor if diffs else RiskLevel.LOW,
                diffs=diffs,
                rewritten_text=rewritten_text,
            ),
            evidence,
        )

    if any(kw in redacted_message for kw in ("高危", "待办", "待确认", "拦截", "拍板")):
        env = await get_high_risk_pending_overview(
            session,
            staff_role=actor_role_label or (staff_role.value if staff_role else ""),
            staff_permissions=staff_permissions,
            data_scope=data_scope,
        )
        data = cast(dict[str, Any], env.data or {})
        total_cnt = int(data.get("total_pending_count", 0))
        high_cnt = int(data.get("high_risk_pending_count", 0))
        role_cnt = int(data.get("role_pending_count", 0))
        items = cast(list[dict[str, Any]], data.get("items") or [])
        med_low_cnt = int(data.get("medium_risk_pending_count", 0)) + int(
            data.get("low_risk_pending_count", 0)
        )
        top_lines = [
            (
                f"• [{it.get('risk_level', '').upper()}] "
                f"{it.get('subject_label', '')}：{it.get('summary', '')}"
            )
            for it in items[:3]
        ]
        detail_txt = "\n".join(top_lines) if top_lines else "当前暂无挂起待拍板的高危或待审事项。"
        reply_text = (
            f"当前系统共有 {total_cnt} 条待审批事项，其中高危事项 {high_cnt} 条、"
            f"归属你当前岗位视野 {role_cnt} 条。\n{detail_txt}"
        )
        ev_list = [
            AllowedEvidenceItem(
                source_type=e.source_type,
                record_id=e.record_id,
                verified_facts=dict(e.verified_facts),
            )
            for e in env.evidence_index
        ]
        return (
            CopilotAssistantDraft(
                mode="factual_lookup",
                subtitle="高危待办态势概览",
                reply_text=reply_text,
                fact_summary_card=CopilotFactCard(
                    title="当前待确认事项态势",
                    items=[
                        CopilotFactPair(label="全平台待审", value=f"{total_cnt} 条"),
                        CopilotFactPair(
                            label="高危待拍板", value=f"{high_cnt} 条", emphasis=high_cnt > 0
                        ),
                        CopilotFactPair(
                            label="当前岗位待办", value=f"{role_cnt} 条", emphasis=role_cnt > 0
                        ),
                        CopilotFactPair(
                            label="中/低危待办",
                            value=f"{med_low_cnt} 条",
                        ),
                    ],
                ),
                risk_level=RiskLevel.HIGH if high_cnt > 0 else RiskLevel.LOW,
            ),
            ev_list,
        )

    if any(kw in redacted_message for kw in ("批次", "四流", "BATCH-", "SB-")):
        env = await get_settlement_batch_summary(
            session,
            effective_lookup,
            data_scope=data_scope,
        )
        rows = cast(list[dict[str, Any]], env.data or [])
        if security_audit is not None:
            await security_audit.record_bulk_data_query(
                session,
                actor_staff_id=actor_staff_id,
                actor_role=(actor_role_label or (staff_role.value if staff_role else None)),
                tool_name="get_settlement_batch_summary",
                query_criteria={"query": effective_lookup},
                data_scope_summary=(
                    data_scope.to_summary_dict() if data_scope is not None else {"is_all": True}
                ),
                result_count=len(rows),
            )
        ev_list = [
            AllowedEvidenceItem(
                source_type=e.source_type,
                record_id=e.record_id,
                verified_facts=dict(e.verified_facts),
            )
            for e in env.evidence_index
        ]
        if not rows:
            return (
                CopilotAssistantDraft(
                    mode="factual_lookup",
                    subtitle="结算批次只读查证",
                    reply_text="未检索到匹配的结算批次记录，请确认批次编号或用工企业名称后重试。",
                    fact_summary_card=None,
                    risk_level=RiskLevel.LOW,
                ),
                [],
            )
        b = rows[0]
        four_ok = bool(b.get("four_flow_passed", False))
        overlap = int(b.get("active_employee_overlap_count", 0))
        reply_text = (
            f"已检索结算批次 {b.get('batch_code')}（{b.get('client_name')}）："
            f"批次总额 ¥{b.get('total_amount_cny')}（{b.get('worker_count')} 人），"
            f"四流合一{'通过' if four_ok else '存在缺口'}，"
            f"在册员工重叠 {overlap} 人。"
        )
        return (
            CopilotAssistantDraft(
                mode="factual_lookup",
                subtitle="结算批次只读查证",
                reply_text=reply_text,
                fact_summary_card=CopilotFactCard(
                    title=f"结算批次 · {b.get('batch_code')}",
                    items=[
                        CopilotFactPair(label="批次总额", value=f"¥{b.get('total_amount_cny')}"),
                        CopilotFactPair(label="覆盖人数", value=f"{b.get('worker_count')} 人"),
                        CopilotFactPair(
                            label="四流合一",
                            value="通过" if four_ok else "存在缺口",
                            emphasis=not four_ok,
                        ),
                        CopilotFactPair(
                            label="在册员工重叠",
                            value=f"{overlap} 人",
                            emphasis=overlap > 0,
                        ),
                    ],
                ),
                risk_level=RiskLevel.HIGH if (not four_ok or overlap > 0) else RiskLevel.LOW,
            ),
            ev_list,
        )

    env = await get_worker_recent_shifts_and_payouts(
        session,
        effective_lookup,
        days=7,
        data_scope=data_scope,
    )
    ev_list = [
        AllowedEvidenceItem(
            source_type=e.source_type,
            record_id=e.record_id,
            verified_facts=dict(e.verified_facts),
        )
        for e in env.evidence_index
    ]
    raw_data: Any = env.data
    if env.empty_reason == "no_records_in_range" or not isinstance(raw_data, dict):
        return (
            CopilotAssistantDraft(
                mode="factual_lookup",
                subtitle="跨主体只读查证",
                reply_text=(
                    "未检索到与当前查询条件匹配的零工班次或结算记录。你可以提供更准确的零工姓名、"
                    "编号（如 WK-SH-003）或用工站点名称再次查询。"
                ),
                fact_summary_card=None,
                risk_level=RiskLevel.LOW,
            ),
            ev_list,
        )

    payload = cast(dict[str, Any], raw_data)
    w_info = cast(dict[str, Any], payload.get("worker") or {})
    shifts = cast(list[dict[str, Any]], payload.get("shifts") or [])
    payouts = cast(list[dict[str, Any]], payload.get("payouts") or [])
    flags = cast(list[str], payload.get("anomaly_flags") or [])

    total_approved = sum(float(s.get("approved_hours", 0.0)) for s in shifts)
    total_ot = sum(float(s.get("overtime_hours", 0.0)) for s in shifts)
    total_net = sum(float(p.get("net_amount_cny", 0.0)) for p in payouts)
    total_ded = sum(float(p.get("deduction_amount_cny", 0.0)) for p in payouts)

    flag_labels = {
        "overtime_unpaid": "加班工时未计入加班费",
        "missing_clock_out": "存在下班缺卡",
        "unlawful_deduction": "存在不合规扣款项",
        "payout_failed": "打款失败（银行卡异常）",
        "attendance_anomaly": "考勤异常待核",
    }
    readable_flags = [flag_labels[f] for f in flags if f in flag_labels]
    flag_text = "、".join(readable_flags) if readable_flags else "未发现异常"

    reply_text = (
        f"已只读检索 {w_info.get('masked_name')}（{w_info.get('worker_code')}，"
        f"{w_info.get('primary_site_name') or '用工站点'}）近 7 天窗口记录："
        f"共 {len(shifts)} 条班次（核定 {total_approved:.1f} 小时，加班 {total_ot:.1f} 小时），"
        f"{len(payouts)} 条结算明细（实发合计 ¥{total_net:.2f}，扣款 ¥{total_ded:.2f}）。"
        f"异常提示：{flag_text}。"
    )
    return (
        CopilotAssistantDraft(
            mode="factual_lookup",
            subtitle="跨主体只读查证",
            reply_text=reply_text,
            fact_summary_card=CopilotFactCard(
                title=(
                    f"零工考勤与结算 · {w_info.get('masked_name')}（{w_info.get('worker_code')}）"
                ),
                items=[
                    CopilotFactPair(
                        label="近期班次", value=f"{len(shifts)} 条 · {total_approved:.1f}h"
                    ),
                    CopilotFactPair(
                        label="加班工时",
                        value=f"{total_ot:.1f} 小时",
                        emphasis="overtime_unpaid" in flags,
                    ),
                    CopilotFactPair(
                        label="实发 / 扣款",
                        value=f"¥{total_net:.2f} / 扣 ¥{total_ded:.2f}",
                        emphasis="unlawful_deduction" in flags or "payout_failed" in flags,
                    ),
                    CopilotFactPair(
                        label="异常诊断",
                        value=flag_text,
                        emphasis=bool(readable_flags),
                    ),
                ],
            ),
            risk_level=RiskLevel.HIGH
            if ("unlawful_deduction" in flags or "payout_failed" in flags)
            else (RiskLevel.MEDIUM if readable_flags else RiskLevel.LOW),
        ),
        ev_list,
    )


async def run_internal_copilot_turn(
    *,
    deps: WorkflowDependencies,
    staff_role: ActorRole | None,
    user_message: str,
    history: Sequence[Mapping[str, str]] = (),
    thread_id: str | None = None,
    staff_account_id: str | None = None,
    staff_permissions: frozenset[str] | None = None,
    data_scope: DataScope | None = None,
    actor_role_label: str | None = None,
    on_progress: ProgressCallback | None = None,
    on_delta: DeltaCallback | None = None,
    on_step: StepEventCallback | None = None,
) -> CopilotTurnResult:
    """执行内部 Copilot 对话，注入数据域、台账预检和审计。"""
    turn_started_mono = time.monotonic()
    turn_started_ns = time.time_ns()
    otel_trace_id = uuid.uuid4().hex
    resolved_thread_id = thread_id or f"copilot-{uuid.uuid4().hex[:12]}"
    trace_turn_no = max(sum(1 for h in history if h.get("sender_type") == "user") + 1, 1)
    redactor = PiiRedactor()
    security_audit = SecurityAuditService(audit_repo=deps.audit_repo, redactor=redactor)
    effective_role_label = actor_role_label or (staff_role.value if staff_role else "")
    tool_registry = deps.tool_registry or _build_default_copilot_registry()
    policy_gate = deps.policy_gate or ToolPolicyGate(tool_registry)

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

    await emit_step_event(
        step_id="understand",
        label="正在理解你的问题并准备核查…",
        status="running",
        kind="thinking",
        on_step=on_step,
        on_progress=on_progress,
    )

    async with deps.session_factory() as read_session:
        all_worker_rows = (
            await read_session.execute(select(Worker.worker_code, Worker.real_name))
        ).all()
        mentioned_real_names = [
            name for _, name in all_worker_rows if name and name in user_message
        ]
        # 仅将授权 DataScope 内可见零工写入提示上下文，杜绝跨企业 worker_code 侧信道泄漏
        visible_stmt = select(Worker.worker_code, Worker.real_name).outerjoin(
            Site, Worker.primary_site_id == Site.id
        )
        worker_scope = build_worker_data_scope_clause(data_scope)
        if data_scope is not None and data_scope.is_empty:
            visible_rows: list[tuple[str, str]] = []
        elif worker_scope is not None:
            visible_rows = list(
                (await read_session.execute(visible_stmt.where(worker_scope))).all()
            )
        else:
            visible_rows = list((await read_session.execute(visible_stmt)).all())

        mentioned_workers = [
            (code, name) for code, name in visible_rows if name and name in user_message
        ]
        redacted_user = redactor.redact_text(user_message, known_names=mentioned_real_names)
        suggested_title = _trim_thread_title(redacted_user)
        llm_query_raw = user_message
        for code, name in sorted(mentioned_workers, key=lambda item: len(item[1]), reverse=True):
            llm_query_raw = llm_query_raw.replace(name, f"{redactor.mask_name(name)} {code}")
        llm_user_query = redactor.redact_text(llm_query_raw, known_names=mentioned_real_names)
        lookup_query = (
            " ".join([*(code for code, _ in mentioned_workers), redacted_user])
            if mentioned_workers
            else redacted_user
        )

        adhoc_findings = await _collect_adhoc_compliance_findings(read_session, redacted_user)
        risk_floor, rules_meta, preinjected_evidence, rule_set_version = adhoc_findings

    mode_hint = _detect_mode_hint(redacted_user, has_prescreen_rules=bool(rules_meta))

    system_prompt = _FALLBACK_SYSTEM_PROMPT
    prompt_version = f"fallback-{COPILOT_PROMPT_KEY}"
    with contextlib.suppress(Exception):
        prompt_tpl = deps.prompt_registry.get(COPILOT_PROMPT_KEY)
        system_prompt = prompt_tpl.system_prompt
        prompt_version = prompt_tpl.prompt_version

    system_prompt += "员工明确要求更正台账时，先核对台账记录，再用受控工具生成拟议动作供人工审批。"
    context_lines = [
        f"staff_role: {effective_role_label}",
        f"mode_hint: {mode_hint}",
        f"prescreen_risk_floor: {risk_floor.value}",
    ]
    if mentioned_workers:
        context_lines.append(
            "matched_worker_hints: "
            + ", ".join(f"{redactor.mask_name(n)}({c})" for c, n in mentioned_workers)
        )
    if rules_meta:
        context_lines.append(
            "preinjected_compliance_rules: " + json.dumps(rules_meta, ensure_ascii=False)
        )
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
                content=redactor.redact_text(text, known_names=mentioned_real_names),
            )
        )
    messages.append(GatewayMessage(role="user", content=f"{context_block}\n\n{llm_user_query}"))

    allowed_evidence: list[AllowedEvidenceItem] = list(preinjected_evidence)
    active_tier = (
        ModelTier.REASONING
        if risk_floor == RiskLevel.HIGH or mode_hint == "ad_hoc_compliance"
        else ModelTier.STANDARD
    )

    await emit_step_event(
        step_id="understand",
        label="已明确查证目标",
        status="done",
        kind="thinking",
        on_step=on_step,
        on_progress=None,
    )
    await emit_step_event(
        step_id="plan",
        label=(
            "正在执行合规预审与改写…"
            if mode_hint == "ad_hoc_compliance"
            else "正在分析查证路径…"
        ),
        status="running",
        kind="thinking",
        on_step=on_step,
        on_progress=on_progress,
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
            work_item_type="Copilot",
            work_item_id=resolved_thread_id,
            thread_id=resolved_thread_id,
            turn_no=trace_turn_no,
            known_names=tuple(mentioned_real_names),
            prescreen_risk_level=risk_floor,
            on_bulk_query=_on_bulk_query,
        ),
        config=AgentLoopConfig(
            max_steps=MAX_COPILOT_STEPS,
            max_tool_calls=MAX_COPILOT_TOOL_CALLS,
            tool_tags=COPILOT_FREE_TOOL_TAGS | {"ledger_write"},
            response_schema=CopilotAssistantDraft,
            stream_reply_field="reply_text",
            skip_structured_on_sentinel=True,
            metadata_base={
                "entity_type": "Copilot",
                "entity_id": resolved_thread_id,
                "staff_role": effective_role_label,
                "mode_hint": mode_hint,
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

    await emit_step_event(
        step_id="plan",
        label=(
            "已完成合规预审分析"
            if mode_hint == "ad_hoc_compliance"
            else "已确定查证路径"
        ),
        status="done",
        kind="thinking",
        on_step=on_step,
        on_progress=None,
    )

    allowed_evidence.extend(loop_outcome.evidence_items)
    draft = (
        loop_outcome.parsed_output
        if isinstance(loop_outcome.parsed_output, CopilotAssistantDraft)
        else None
    )

    if loop_outcome.pending_proposal is not None:
        draft = CopilotAssistantDraft(
            mode="factual_lookup",
            subtitle="台账拟议动作待审批",
            reply_text="已生成拟议动作，核对参数后可以批准执行。",
        )
    if draft is None:
        async with deps.session_factory() as read_session, read_session.begin():
            draft, fallback_ev = await _deterministic_copilot_fallback(
                session=read_session,
                staff_role=staff_role,
                staff_permissions=staff_permissions,
                data_scope=data_scope,
                actor_staff_id=staff_account_id,
                actor_role_label=effective_role_label,
                security_audit=security_audit,
                redacted_message=redacted_user,
                mode_hint=mode_hint,
                adhoc_findings=adhoc_findings,
                lookup_query=lookup_query,
            )
            allowed_evidence.extend(fallback_ev)

    clean_reply = redactor.redact_text(draft.reply_text, known_names=mentioned_real_names)
    clean_subtitle = redactor.redact_text(draft.subtitle, known_names=mentioned_real_names)

    clean_fact_card: CopilotFactCard | None = None
    if draft.fact_summary_card is not None:
        raw_card = draft.fact_summary_card.model_dump(mode="json")
        scrubbed_card = cast(
            dict[str, Any],
            redactor.redact_payload(raw_card, known_names=mentioned_real_names),
        )
        clean_fact_card = CopilotFactCard.model_validate(scrubbed_card)

    ev_summary, ev_items = humanize_copilot_evidence(allowed_evidence)

    copilot_draft: CopilotDraftPayload | None = None
    effective_risk = RiskLevel.escalate(draft.risk_level, risk_floor)
    if draft.mode == "ad_hoc_compliance":
        verdict: Literal["pass", "pass_with_edits", "block"] = (
            "block"
            if effective_risk == RiskLevel.HIGH
            else (
                "pass_with_edits"
                if (draft.diffs or effective_risk == RiskLevel.MEDIUM)
                else "pass"
            )
        )
        clean_diffs = [
            CopilotDiffItem(
                original=redactor.redact_text(d.original, known_names=mentioned_real_names),
                rewritten=redactor.redact_text(d.rewritten, known_names=mentioned_real_names),
                reason=redactor.redact_text(d.reason, known_names=mentioned_real_names),
            )
            for d in draft.diffs
        ]
        clean_rewritten = redactor.redact_text(
            draft.rewritten_text or _extract_adhoc_target_text(redacted_user),
            known_names=mentioned_real_names,
        )
        copilot_draft = CopilotDraftPayload(
            title="即席合规改写建议",
            verdict=verdict,
            verdict_label=_RISK_LABEL_ZH.get(effective_risk, "合规改写建议"),
            risk_level=effective_risk,
            diffs=clean_diffs,
            rewritten_text=clean_rewritten,
            guardrail_note="仅即席合规体检 · 未写入正式预审单或对外发送",
        )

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
        "Copilot",
        resolved_thread_id,
        trace_turn_no,
        f"copilot_turn_{uuid.uuid4().hex[:12]}",
    )
    async with deps.session_factory() as trace_session, trace_session.begin():
        await deps.audit_repo.append_agent_run_trace_with_status(
            trace_session,
            thread_id=resolved_thread_id,
            session_id=resolved_thread_id[:64],
            entity_type="Copilot",
            entity_id=resolved_thread_id[:64],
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
            known_names=mentioned_real_names,
        )

    root_span_id = uuid.uuid4().hex[:16]
    otel_spans: list[TelemetrySpan] = [
        TelemetrySpan.create_redacted(
            trace_id=otel_trace_id,
            span_id=root_span_id,
            parent_span_id=None,
            name="wings.copilot.turn",
            start_time_ns=turn_started_ns,
            end_time_ns=time.time_ns(),
            status="error" if failure_reason else "ok",
            attributes={
                "wings.entity_type": "Copilot",
                "wings.entity_id": resolved_thread_id,
                "wings.thread_id": resolved_thread_id,
                "wings.turn_no": trace_turn_no,
                "wings.mode": draft.mode,
                "wings.risk_level": effective_risk.value,
                "wings.git_sha": attribution.git_sha,
                "wings.prompt_version": attribution.prompt_version,
                "wings.rule_set_version": attribution.rule_set_version,
                "wings.model_provider": attribution.model_provider,
                "wings.model_id": attribution.model_id,
                "wings.estimated_cost_cny": str(turn_cost),
            },
            known_names=mentioned_real_names,
        )
    ]
    for span in step_spans:
        step_attrs: dict[str, Any] = {
            "wings.entity_id": resolved_thread_id,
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
                name=f"wings.copilot.{span.get('name', 'step')}",
                start_time_ns=int(span.get("start_time_ns", turn_started_ns)),
                end_time_ns=int(span.get("end_time_ns", time.time_ns())),
                status="error" if span.get("status") == "error" else "ok",
                attributes=step_attrs,
                known_names=mentioned_real_names,
            )
        )
    await deps.telemetry_exporter.export_spans(otel_spans)

    if on_delta is not None and not loop_outcome.emitted_live_delta:
        await emit_chunked_reply_deltas(clean_reply, on_delta)

    return CopilotTurnResult(
        mode=draft.mode,
        subtitle=clean_subtitle,
        reply_text=clean_reply,
        fact_summary_card=clean_fact_card,
        evidence_summary=ev_summary,
        evidence_items=ev_items,
        copilot_draft=copilot_draft,
        redacted_user_message=redacted_user,
        suggested_title=suggested_title,
        pending_proposal=loop_outcome.pending_proposal,
    )
