"""共享平台工作会话（WorkThread）格式化、生命周期与证据投影辅助函数（ADR-0008）。"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit import AuditEventRecord
from wings.platform.hitl.models import ApprovalRequest, DispositionPlan
from wings.platform.workspace.actions import resolve_action_success_message
from wings.platform.workspace.models import WorkThread, WorkThreadMessage
from wings.platform.workspace.schemas import (
    ThreadMessageSender,
    ThreadRiskLevel,
    ThreadStatus,
    WorkspaceActionConfirm,
    WorkspaceDiffItem,
    WorkspaceEvidenceItem,
    WorkspaceFactCard,
    WorkspaceFactPair,
    WorkThreadMessageView,
)
from wings.platform.workspace.trace_codec import parse_persisted_trace
from wings.platform.workspace.view_state import make_entity_thread_id as make_entity_thread_id
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    ComplianceReviewStatus,
    DataScope,
    DomainValidationError,
    EvidenceCitation,
    EvidenceSourceType,
    PiiRedactor,
    TicketStatus,
    resolve_required_permission_for_role,
)

CST_OFFSET = timedelta(hours=8)
RISK_SORT_ORDER: dict[str, int] = {
    "high": 0,
    "medium": 1,
    "low": 2,
    "neutral": 3,
}

ATTENDANCE_LABELS: dict[str, str] = {
    "normal": "正常考勤",
    "overtime_unpaid": "存在待核延长工时",
    "missing_clock_out": "下班缺卡",
    "missing_clock_in": "上班缺卡",
    "late": "迟到",
}

PAYOUT_STATUS_LABELS: dict[str, str] = {
    "paid": "已发放",
    "failed": "打款失败",
    "pending_settlement": "待结算",
    "processing": "处理中",
}


@dataclass(frozen=True, slots=True)
class BatchMetricsSnapshot:
    """用于投影卡片的平台无关结算批次（SettlementBatch）摘要指标。"""

    worker_count: int
    total_amount_cny: Decimal
    contract_signed: bool
    fulfillment_records_complete: bool
    fund_flow_matched: bool


def to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_hhmm(dt: datetime) -> str:
    return (to_utc(dt) + CST_OFFSET).strftime("%H:%M")


def truncate_text(text: str | None, limit: int = 44) -> str:
    if not text:
        return ""
    cleaned = " ".join(text.strip().split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 1]}…"


def escape_ilike_pattern(query: str) -> str:
    """转义 SQL ILIKE 通配符（`\\`、`%`、`_`），确保按字面量匹配。"""
    return query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_SNIPPET_REDACTOR = PiiRedactor()


def build_match_snippet(
    text: str | None,
    query: str,
    *,
    radius: int = 24,
    max_len: int = 72,
    known_names: Sequence[str] = (),
) -> str | None:
    """从命中文本中截取关键词上下文片段并做 PII 脱敏。"""
    if not text:
        return None
    q_clean = " ".join(query.strip().split())
    if not q_clean:
        return None
    normalized = " ".join(text.strip().split())
    idx = normalized.lower().find(q_clean.lower())
    if idx < 0:
        return None

    start = max(0, idx - radius)
    end = min(len(normalized), idx + len(q_clean) + radius)
    if end - start > max_len:
        half_budget = max(0, (max_len - len(q_clean)) // 2)
        start = max(0, idx - half_budget)
        end = min(len(normalized), start + max_len)

    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(normalized) else ""
    raw_snippet = f"{prefix}{normalized[start:end]}{suffix}"
    return _SNIPPET_REDACTOR.redact_text(raw_snippet, known_names=known_names)


def encode_thread_cursor(updated_at: datetime, thread_id: str) -> str:
    """将 `(updated_at, id)` 编码为 Base64url JSON 游标。"""
    payload = json.dumps(
        {"updated_at": to_utc(updated_at).isoformat(), "id": thread_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_thread_cursor(cursor: str) -> tuple[datetime, str]:
    """解析 Base64url JSON 游标，格式非法时抛出 DomainValidationError。"""
    if not cursor or not cursor.strip():
        raise DomainValidationError("无效的分页游标参数")
    try:
        raw_bytes = base64.urlsafe_b64decode(cursor.encode("ascii"))
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise DomainValidationError("无效的分页游标参数") from exc

    if not isinstance(parsed, dict):
        raise DomainValidationError("无效的分页游标参数")
    raw_dict = cast(dict[str, Any], parsed)
    raw_ts = raw_dict.get("updated_at")
    raw_id = raw_dict.get("id")
    if not isinstance(raw_ts, str) or not isinstance(raw_id, str) or not raw_id.strip():
        raise DomainValidationError("无效的分页游标参数")
    try:
        parsed_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
    except ValueError as exc:
        raise DomainValidationError("无效的分页游标参数") from exc
    return to_utc(parsed_dt), raw_id


def parse_entity_thread_id(
    thread_id: str,
) -> tuple[Literal["Ticket", "ComplianceReview"], str] | None:
    if thread_id.startswith("tkt-") and len(thread_id) > 4:
        return "Ticket", thread_id[4:]
    if thread_id.startswith("cr-") and len(thread_id) > 3:
        return "ComplianceReview", thread_id[3:]
    return None


def resolve_risk_label(status_val: ThreadStatus, risk_level: ThreadRiskLevel) -> str:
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


def humanize_evidence(
    citations: Sequence[EvidenceCitation],
) -> tuple[str, list[WorkspaceEvidenceItem]]:
    """将证据引证（EvidenceCitation）转换为不含原始 JSON/元数据的业务可读条目。"""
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
            att_label = ATTENDANCE_LABELS.get(att_raw, "已核验")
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
            p_status = PAYOUT_STATUS_LABELS.get(p_status_raw, "已登记")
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


def build_guardrail_note(guardrail_reasons: Sequence[str]) -> str:
    if guardrail_reasons:
        return "已触发确定性合规护栏复核 · 仅在你确认后正式对外发出"
    return "已通过隐私脱敏与事实引证核验 · 仅在你确认后正式对外发出"


def extract_diffs(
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


def build_batch_metrics(
    *,
    batch: BatchMetricsSnapshot | None,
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


def build_fact_summary_card(
    *,
    citations: Sequence[EvidenceCitation],
    batch: BatchMetricsSnapshot | None = None,
    diffs: Sequence[WorkspaceDiffItem] | None = None,
) -> WorkspaceFactCard | None:
    """构建不包含技术元数据的简洁业务可读核实摘要卡片。"""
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
                    ATTENDANCE_LABELS.get(att_raw, "已核验"),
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

    batch_metrics = build_batch_metrics(batch=batch, citations=citations)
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


def resolve_entity_lifecycle(
    *,
    raw_status: str,
    raw_risk: str,
    latest_appr: ApprovalRequest | None,
    audits: Sequence[AuditEventRecord],
    staff_role: ActorRole | None,
    explicit_thread: WorkThread | None,
    staff_permissions: frozenset[str] | None = None,
    staff_data_scope: DataScope | None = None,
    client_id: str | None = None,
    site_id: str | None = None,
    is_uncovered: bool = False,
    has_scoped_staff_for_permission: bool = False,
) -> tuple[ThreadStatus, ThreadRiskLevel, ActorRole | None, str | None, bool]:
    """返回 `(thread_status, risk_level, assigned_role, read_only_reason, include_in_list)`。

    同时支持基于标准 `PermissionCode` + 三级 `DataScope` 的双重判定与未覆盖范围全局兜底。
    """
    risk_val = cast(
        ThreadRiskLevel,
        raw_risk if raw_risk in ("low", "medium", "high") else "medium",
    )
    role_value = staff_role.value if staff_role is not None else None
    was_escalated_by_me = bool(
        role_value
        and any(
            ev.event_type == "approval_escalated" and ev.actor_role == role_value
            for ev in audits
        )
    )
    scope_covered = (
        True
        if staff_data_scope is None
        else staff_data_scope.covers(client_id, site_id)
    )

    if (
        raw_status == "pending_approval"
        and latest_appr is not None
        and latest_appr.status == ApprovalStatus.PENDING.value
    ):
        assigned = (
            ActorRole(latest_appr.assigned_role)
            if latest_appr.assigned_role in {r.value for r in ActorRole}
            else None
        )
        risk_val = cast(ThreadRiskLevel, latest_appr.risk_level)
        required_perm = (
            latest_appr.required_permission
            or resolve_required_permission_for_role(latest_appr.assigned_role).value
        )
        has_perm = (
            (required_perm in staff_permissions)
            if staff_permissions is not None
            else (assigned is not None and assigned == staff_role)
        )
        if not scope_covered:
            return (
                "pending",
                risk_val,
                assigned,
                "该事项不在你的数据域范围内，无权访问。",
                False,
            )
        if has_perm:
            # 内置岗位分流：默认或已覆盖单据下风控审核员聚焦高危/已升级单（不被常规专员单刷屏）；
            # 当系统已启用非全局专员分工且当前企业/站点无人覆盖（is_uncovered）时，
            # 兜底推送给所有具备对应权限的全局视野账号；
            # 自定义角色（staff_role 为 None）按权限码直接纳入待办。
            uncovered_global_fallback = (
                is_uncovered
                and has_scoped_staff_for_permission
                and staff_data_scope is not None
                and staff_data_scope.is_all
            )
            same_builtin_queue = (
                uncovered_global_fallback
                or staff_role is None
                or assigned is None
                or assigned == staff_role
            )
            return "pending", risk_val, assigned, None, same_builtin_queue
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
                if explicit_thread is not None
                and explicit_thread.assigned_role in {r.value for r in ActorRole}
                else (
                    ActorRole.COMPLIANCE_REVIEWER
                    if risk_val == "high"
                    else ActorRole.CASE_SPECIALIST
                )
            )
            if not scope_covered:
                return "auto_closed", risk_val, assigned_auto, None, False
            if staff_permissions is not None:
                auto_perm = resolve_required_permission_for_role(assigned_auto).value
                relevant = auto_perm in staff_permissions
            else:
                relevant = assigned_auto == staff_role
            return "auto_closed", risk_val, assigned_auto, None, relevant

        assigned_done = (
            ActorRole(latest_appr.assigned_role)
            if latest_appr.assigned_role in {r.value for r in ActorRole}
            else None
        )
        if not scope_covered:
            return "resolved", risk_val, assigned_done, None, False
        required_perm = (
            latest_appr.required_permission
            or resolve_required_permission_for_role(latest_appr.assigned_role).value
        )
        has_perm = (
            (required_perm in staff_permissions)
            if staff_permissions is not None
            else (assigned_done == staff_role)
        )
        relevant = (
            has_perm
            or (role_value is not None and latest_appr.decided_by_role == role_value)
            or was_escalated_by_me
        )
        escalated_ro = (
            "该事项已升级转交风控审核员处理，当前仅可只读跟进。"
            if was_escalated_by_me and assigned_done != staff_role
            else None
        )
        return "resolved", risk_val, assigned_done, escalated_ro, relevant

    if raw_status == TicketStatus.HUMAN_TAKEOVER.value:
        if not scope_covered:
            return "human_takeover", risk_val, None, None, False
        if latest_appr is not None:
            assigned_tk = (
                ActorRole(latest_appr.assigned_role)
                if latest_appr.assigned_role in {r.value for r in ActorRole}
                else None
            )
            required_perm = (
                latest_appr.required_permission
                or resolve_required_permission_for_role(latest_appr.assigned_role).value
            )
            has_perm = (
                (required_perm in staff_permissions)
                if staff_permissions is not None
                else (assigned_tk == staff_role)
            )
            relevant = (
                has_perm
                or (role_value is not None and latest_appr.decided_by_role == role_value)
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
        if staff_permissions is not None:
            tk_perm = resolve_required_permission_for_role(assigned_tk).value
            return "human_takeover", risk_val, assigned_tk, None, tk_perm in staff_permissions
        return "human_takeover", risk_val, assigned_tk, None, assigned_tk == staff_role

    assigned_proc = (
        ActorRole(explicit_thread.assigned_role)
        if explicit_thread is not None
        and explicit_thread.assigned_role in {r.value for r in ActorRole}
        else (ActorRole.COMPLIANCE_REVIEWER if risk_val == "high" else ActorRole.CASE_SPECIALIST)
    )
    return "chatting", risk_val, assigned_proc, None, False


def message_from_row(row: WorkThreadMessage) -> WorkThreadMessageView:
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
            if k
            in (
                "id",
                "kind",
                "title",
                "description",
                "confirm_label",
                "resolved",
                "success_message",
            )
        }
        clean_confirm.setdefault(
            "success_message",
            resolve_action_success_message(str(clean_confirm.get("kind", ""))),
        )
        action_confirm = WorkspaceActionConfirm.model_validate(clean_confirm)
    return WorkThreadMessageView(
        id=row.id,
        sender=cast(ThreadMessageSender, row.sender_type),
        sender_name=row.sender_name,
        timestamp=format_hhmm(row.created_at),
        text=row.content,
        fact_summary_card=fact_card,
        action_confirm=action_confirm,
        trace=parse_persisted_trace(row.trace_json),
        created_at=row.created_at,
    )


async def load_entity_aux(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_ids: Sequence[str],
) -> tuple[
    dict[str, ApprovalRequest],
    dict[str, DispositionPlan],
    dict[str, list[AuditEventRecord]],
]:
    latest_apprs: dict[str, ApprovalRequest] = {}
    latest_plans: dict[str, DispositionPlan] = {}
    audits_map: dict[str, list[AuditEventRecord]] = {}
    if not entity_ids:
        return latest_apprs, latest_plans, audits_map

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

    return latest_apprs, latest_plans, audits_map
