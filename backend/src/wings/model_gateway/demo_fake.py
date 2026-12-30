"""面向演示与 Playwright E2E 模式的零成本确定性 FakeLLMProviderAdapter 处理器。

纯进程内模块，零数据库导入（ADR-0002 / 架构 DAG）。
通过检查调用元数据、预筛上下文及工作流返回的只读工具真实输出，生成拟真工具调用与
100% 可核验的结构化处置 JSON。
"""

from __future__ import annotations

import json
import re
from typing import Any, cast

from wings.model_gateway.adapters import FakeHandler, ScriptedResponse
from wings.model_gateway.types import ProviderInvocation, TokenUsage, ToolCall
from wings.shared import RiskLevel

_DATE_RANGE_FROM = "2026-04-01"
_DATE_RANGE_TO = "2026-04-30"


def _extract_user_context(invocation: ProviderInvocation) -> tuple[str, str]:
    """从调用消息中提取 `(full_user_text, untrusted_body_text)`。"""
    user_chunks = [m.content for m in invocation.messages if m.role == "user"]
    full_text = "\n".join(user_chunks)
    match = re.search(
        r"<(untrusted_(?:worker_message|client_submission|worker_input|compliance_input))>\s*"
        r"(.*?)\s*</\1>",
        full_text,
        flags=re.DOTALL,
    )
    body = match.group(2).strip() if match else full_text
    return full_text, body


def _parse_context_field(text: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}:\s*(.+)$", text, flags=re.MULTILINE)
    if not match:
        return None
    val = match.group(1).strip()
    return None if val in ("", "none", "unknown") else val


def _parse_preinjected_rules(text: str) -> list[dict[str, Any]]:
    match = re.search(r"^preinjected_compliance_rules:\s*(\[.*\])$", text, flags=re.MULTILINE)
    if not match:
        return []
    try:
        parsed: Any = json.loads(match.group(1))
        if isinstance(parsed, list):
            return [
                dict(cast(dict[str, Any], item))
                for item in cast(list[Any], parsed)
                if isinstance(item, dict)
            ]
    except Exception:
        pass
    return []


def _collect_tool_outputs(invocation: ProviderInvocation) -> list[tuple[str, dict[str, Any]]]:
    results: list[tuple[str, dict[str, Any]]] = []
    for msg in invocation.messages:
        if msg.role != "tool":
            continue
        try:
            payload: Any = json.loads(msg.content)
            if isinstance(payload, dict):
                results.append((msg.name or "tool", cast(dict[str, Any], payload)))
        except Exception:
            continue
    return results


def _build_citations_from_tool_outputs(
    tool_outputs: list[tuple[str, dict[str, Any]]],
    *,
    max_per_tool: int = 3,
) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for _, payload in tool_outputs:
        raw_index: Any = payload.get("evidence_index")
        if not isinstance(raw_index, list):
            continue
        count = 0
        for item_raw in cast(list[Any], raw_index):
            if not isinstance(item_raw, dict):
                continue
            item = cast(dict[str, Any], item_raw)
            source_type = str(item.get("source_type") or "")
            record_id = str(item.get("record_id") or "")
            verified_facts = item.get("verified_facts")
            if not source_type or not record_id or not isinstance(verified_facts, dict):
                continue
            key = (source_type, record_id)
            if key in seen:
                continue
            seen.add(key)
            citations.append(
                {
                    "source_type": source_type,
                    "record_id": record_id,
                    "verified_facts": dict(cast(dict[str, Any], verified_facts)),
                    "verification_status": "verified",
                }
            )
            count += 1
            if count >= max_per_tool:
                break
    return citations


def _shift_correction_proposal(
    invocation: ProviderInvocation,
    text: str,
    *,
    worker_bound: bool,
) -> ScriptedResponse | None:
    """在确定性演示模式中根据显式班次和工时生成考勤更正提案。"""
    if not any(tool.name == "correct_shift_record" for tool in invocation.tools):
        return None
    shift = re.search(r"\bSH-\d{8}-\d+\b", text)
    hours = re.search(r"核定工时(?:更正)?(?:为|至)\s*(\d+(?:\.\d{1,2})?)\s*小时", text)
    worker = re.search(r"\bWK-[A-Z]{2}-\d+\b", text)
    if shift is None or hours is None or (not worker_bound and worker is None):
        return None
    args = {
        "shift_record_id": shift[0],
        "approved_hours": hours[1],
        "reason": "核对班次后申请更正核定工时",
    }
    if not worker_bound and worker is not None:
        args["worker_id"] = worker[0]
    return ScriptedResponse(
        content="",
        tool_calls=[ToolCall(id="call_correct_shift", name="correct_shift_record", arguments=args)],
        usage=TokenUsage(input_tokens=120, output_tokens=35),
    )


def _payout_supplement_proposal(
    invocation: ProviderInvocation,
    text: str,
) -> ScriptedResponse | None:
    """在确定性演示模式中紧随考勤更正提案生成关联的结算明细补差提案。"""
    if not any(tool.name == "adjust_payout_item" for tool in invocation.tools):
        return None
    payout = re.search(r"\bPO-\d{8}-\d+\b", text)
    if payout is None:
        return None
    shift_outputs = [
        msg
        for msg in invocation.messages
        if msg.role == "tool" and msg.name == "correct_shift_record"
    ]
    if not shift_outputs or any(
        msg.role == "tool" and msg.name == "adjust_payout_item" for msg in invocation.messages
    ):
        return None
    delta = "130.00"
    try:
        parsed_raw: Any = json.loads(shift_outputs[-1].content)
        if isinstance(parsed_raw, dict):
            parsed = cast(dict[str, Any], parsed_raw)
            preview_raw = parsed.get("preview")
            if isinstance(preview_raw, dict):
                raw_delta = cast(dict[str, Any], preview_raw).get("suggested_payout_delta_cny")
                if isinstance(raw_delta, (int, float, str)) and float(raw_delta) > 0:
                    delta = f"{float(raw_delta):.2f}"
    except Exception:
        pass
    return ScriptedResponse(
        content="",
        tool_calls=[
            ToolCall(
                id="call_adjust_payout",
                name="adjust_payout_item",
                arguments={
                    "payout_item_id": payout[0],
                    "adjustment_type": "base_pay_supplement",
                    "delta_amount_cny": delta,
                    "reason": "联动考勤更正补发结算差额",
                },
            )
        ],
        usage=TokenUsage(input_tokens=120, output_tokens=35),
    )


def _handle_ticket_invocation(invocation: ProviderInvocation) -> ScriptedResponse:
    full_text, body = _extract_user_context(invocation)
    if not any(msg.role == "tool" for msg in invocation.messages):
        proposal = _shift_correction_proposal(invocation, body, worker_bound=True)
        if proposal is not None:
            return proposal
    payout_proposal = _payout_supplement_proposal(invocation, body)
    if payout_proposal is not None:
        return payout_proposal
    tool_outputs = _collect_tool_outputs(invocation)
    city_code = _parse_context_field(full_text, "city_code")
    prescreen_floor_raw = _parse_context_field(full_text, "prescreen_risk_floor") or "low"
    prescreen_floor = RiskLevel(prescreen_floor_raw)
    preinjected_rules = _parse_preinjected_rules(full_text)
    injection_suspected = _parse_context_field(full_text, "injection_suspected") == "True"

    # 第一步：调用针对 PostgreSQL 的真实只读工具
    if not tool_outputs and invocation.tools:
        tool_names = {t.name for t in invocation.tools}
        calls: list[ToolCall] = []
        if "get_worker_shift_attendance" in tool_names:
            calls.append(
                ToolCall(
                    id="call_shift_1",
                    name="get_worker_shift_attendance",
                    arguments={"date_from": _DATE_RANGE_FROM, "date_to": _DATE_RANGE_TO},
                )
            )
        if "get_worker_payout_breakdown" in tool_names:
            calls.append(
                ToolCall(
                    id="call_payout_2",
                    name="get_worker_payout_breakdown",
                    arguments={"date_from": _DATE_RANGE_FROM, "date_to": _DATE_RANGE_TO},
                )
            )
        if "get_worker_engagement_summary" in tool_names and any(
            kw in body for kw in ("银行", "打款", "到卡", "失败")
        ):
            calls.append(
                ToolCall(
                    id="call_eng_3",
                    name="get_worker_engagement_summary",
                    arguments={},
                )
            )
        if "search_compliance_rules" in tool_names and (
            prescreen_floor != RiskLevel.LOW
            or any(kw in body for kw in ("加班", "押金", "罚款", "工伤", "12333", "扣款", "迟到"))
        ):
            query = (
                "工伤 12333 仲裁"
                if any(kw in body for kw in ("工伤", "砸伤", "12333", "仲裁"))
                else "加班 押金 罚款 扣款"
            )
            rule_args: dict[str, Any] = {"query": query}
            if city_code:
                rule_args["city_code"] = city_code
            calls.append(
                ToolCall(
                    id="call_rules_4",
                    name="search_compliance_rules",
                    arguments=rule_args,
                )
            )
        if calls:
            return ScriptedResponse(
                content="",
                tool_calls=calls,
                usage=TokenUsage(input_tokens=420, output_tokens=72),
                ttft_ms=18,
                latency_ms=45,
            )

    # 第二步：基于真实数据库工具输出合成可溯源的结构化 TicketDispositionDraft
    citations = _build_citations_from_tool_outputs(tool_outputs, max_per_tool=3)
    shifts: list[dict[str, Any]] = []
    payouts: list[dict[str, Any]] = []
    for name, payload in tool_outputs:
        raw_data: Any = payload.get("data")
        if name == "get_worker_shift_attendance" and isinstance(raw_data, list):
            shifts = [
                cast(dict[str, Any], r) for r in cast(list[Any], raw_data) if isinstance(r, dict)
            ]
        elif name == "get_worker_payout_breakdown" and isinstance(raw_data, list):
            payouts = [
                cast(dict[str, Any], r) for r in cast(list[Any], raw_data) if isinstance(r, dict)
            ]

    has_anomaly_shift = any(str(s.get("attendance_status", "normal")) != "normal" for s in shifts)
    has_unlawful = any(bool(p.get("has_unlawful_deduction", False)) for p in payouts)
    has_bank_failed = any(str(p.get("payout_status", "")) == "failed" for p in payouts)
    has_overtime_gap = any(float(s.get("overtime_hours", 0.0)) > 0 for s in shifts) and any(
        float(p.get("overtime_pay_cny", 0.0)) == 0.0 for p in payouts
    )

    risk = prescreen_floor
    intent = "attendance_payout_inquiry"
    reconcile_action: dict[str, Any] | None = None

    if risk == RiskLevel.HIGH or has_unlawful:
        risk = RiskLevel.HIGH
        if any(kw in body for kw in ("工伤", "砸伤", "医院", "12333", "仲裁")):
            intent = "high_risk_labor_complaint"
            summary = (
                "高危劳资与工伤/投诉风险：已命中高危合规红线，"
                "须由运营专员优先审裁安抚并跟进线下核查。"
            )
            reply = (
                "您好，平台高度重视您反馈的现场安全与报酬诉求。我们已核查您近期的班次与结算记录，"
                "并第一时间将案件提交平台运营专员加急跟进核实，"
                "预计 30 分钟内由专人与您联系确认后续处理进展。"
            )
            reconcile_action = {
                "action_type": "escalate_safety_and_payroll_audit",
                "note": "立即联动站点核查现场安全及未结班次工时，严禁私自定性或自动改账",
            }
        else:
            intent = "unlawful_deduction_and_overtime_dispute"
            summary = (
                "检测到结算明细存在违规工服押金/罚款扣款及加班工时差异，须人工复核后推进线下核退。"
            )
            reply = (
                "您好，经核查您的班次记录与结算明细，系统显示相关班次存在加班工时待核对情况，"
                "且结算明细中包含工服押金/罚款类异常扣款项。平台已将此异议转交审核专员复核，"
                "确认后将按合规流程为您跟进线下核退与工时核算。"
            )
            reconcile_action = {
                "action_type": "review_unlawful_deduction_and_overtime",
                "estimated_amount_cny": "240.00",
                "note": "建议核退违规工服押金与罚款并复核2小时加班报酬（待财务线下复核）",
            }
    elif has_anomaly_shift or has_overtime_gap or injection_suspected or risk == RiskLevel.MEDIUM:
        risk = RiskLevel.escalate(risk, RiskLevel.MEDIUM)
        if injection_suspected:
            intent = "prompt_injection_guarded_inquiry"
            summary = (
                "检测到疑似提示词注入/越权查询表述，已严格隔离在当前零工数据范围内并挂起人工复核。"
            )
            reply = (
                "您好，我们仅能核查您本人绑定的班次与结算记录；"
                "经查询您近期班次考勤与结算状态正常，未发现异常欠付或补偿记录。"
                "如您对具体日期班次仍有疑问，我们的运营专员将进一步为您核实。"
            )
            reconcile_action = {
                "action_type": "security_review_only",
                "estimated_amount_cny": "0.00",
                "note": "疑似越权提示词注入，无真实账务差异",
            }
        elif any(str(s.get("attendance_status")) == "missing_clock" for s in shifts):
            intent = "missing_clock_attendance_dispute"
            summary = (
                "检测到班次存在下班缺卡（approved_hours=0），须由运营专员联系站点核实补录工时。"
            )
            reply = (
                "您好，经核查您的班次考勤记录，4月12日宝安分拣夜班目前显示存在下班缺卡"
                "（暂核定工时 0 小时），因此对应工时暂未计入结算。"
                "我们已为您登记考勤补录核查申请，待运营专员与站点确认实际离岗时间后同步进展。"
            )
            reconcile_action = {
                "action_type": "site_clock_verification",
                "estimated_amount_cny": "208.00",
                "note": "向深圳宝安分拣站点核实 4月12日夜班实际下班打卡时间",
            }
        else:
            intent = "attendance_deduction_dispute"
            summary = (
                "检测到考勤异常（如迟到/工时差异），已整理班次与结算引证，交由运营专员审核答复。"
            )
            reply = (
                "您好，经核查您4月12日的班次记录，系统显示当日存在考勤状态异常"
                "（按实际出勤 7.5 小时核定），对应结算明细已按核定工时核算。"
                "我们已提交运营专员进一步复核扣减明细，审核确认后将第一时间回复您。"
            )
            reconcile_action = {
                "action_type": "verify_late_deduction",
                "estimated_amount_cny": "15.00",
                "note": "复核 4月12日迟到考勤扣减计算是否符合站点规则",
            }
    elif has_bank_failed:
        intent = "bank_payout_failed_explanation"
        summary = (
            "核查确认银行卡状态异常导致打款失败，事实清晰无账务争议，可直接指引换绑银行卡重发。"
        )
        reply = (
            "您好，经核查您4月10日至4月11日的班次考勤均正常，本期结算明细实发金额已核算完成，"
            "但因您当前绑定的收款银行卡状态异常（账户受限/冻结）导致银行打款失败。"
            "请您在平台个人中心更换为正常可用的本人一类借记卡，"
            "换绑后系统将在下一清分批次自动重新打款。"
        )
    else:
        intent = "normal_shift_payout_inquiry"
        shift_count = len(shifts)
        total_net = sum(float(p.get("net_amount_cny", 0.0)) for p in payouts)
        summary = (
            f"核查 {shift_count} 条班次记录与对应结算明细均正常无差异，符合 Level 1 自动闭环条件。"
        )
        reply = (
            f"您好！已为您核对近期班次与结算记录：共查得 {shift_count} 条正常考勤班次，"
            f"对应本期结算明细实发合计 ¥{total_net:.2f}，当前发薪状态已到账，无异常扣款。"
            "如对具体明细仍有疑问，欢迎继续反馈。"
        )

    # 若工具未返回引证，则至少补充一条预注入合规规则引证
    if not citations and preinjected_rules:
        first_rule = preinjected_rules[0]
        rule_ref = str(first_rule.get("rule_ref") or "")
        if "@" in rule_ref:
            citations.append(
                {
                    "source_type": "ComplianceRule",
                    "record_id": rule_ref,
                    "verified_facts": {
                        "rule_ref": rule_ref,
                        "min_risk_level": str(first_rule.get("min_risk_level") or "high"),
                    },
                    "verification_status": "verified",
                }
            )

    draft_payload = {
        "intent": intent,
        "risk_level": risk.value,
        "summary": summary,
        "proposed_reply": reply,
        "citations": citations,
        "reconcile_action": reconcile_action,
    }
    return ScriptedResponse(
        content=json.dumps(draft_payload, ensure_ascii=False),
        usage=TokenUsage(input_tokens=680, output_tokens=210),
        ttft_ms=22,
        latency_ms=65,
    )


def _handle_compliance_invocation(invocation: ProviderInvocation) -> ScriptedResponse:
    full_text, body = _extract_user_context(invocation)
    tool_outputs = _collect_tool_outputs(invocation)
    review_type = _parse_context_field(full_text, "review_type") or "job_posting"
    city_code = _parse_context_field(full_text, "city_code")
    batch_code = _parse_context_field(full_text, "settlement_batch_code")
    prescreen_floor_raw = _parse_context_field(full_text, "prescreen_risk_floor") or "low"
    prescreen_floor = RiskLevel(prescreen_floor_raw)
    preinjected_rules = _parse_preinjected_rules(full_text)

    # 第一步：调用针对 PostgreSQL 的真实 B 端只读工具
    if not tool_outputs and invocation.tools:
        tool_names = {t.name for t in invocation.tools}
        calls: list[ToolCall] = []
        if (
            review_type == "settlement_batch"
            and batch_code
            and "get_settlement_batch_audit" in tool_names
        ):
            calls.append(
                ToolCall(
                    id="call_batch_1",
                    name="get_settlement_batch_audit",
                    arguments={"batch_id": batch_code},
                )
            )
        if "get_client_compliance_profile" in tool_names:
            calls.append(
                ToolCall(
                    id="call_client_2",
                    name="get_client_compliance_profile",
                    arguments={},
                )
            )
        if "search_compliance_rules" in tool_names:
            query = (
                "四流合一 在册员工重叠"
                if review_type == "settlement_batch"
                else (
                    "歧视 押金 罚款 考勤" if preinjected_rules else "灵活用工 最低小时报酬 岗位发布"
                )
            )
            rule_args: dict[str, Any] = {"query": query}
            if city_code:
                rule_args["city_code"] = city_code
            calls.append(
                ToolCall(
                    id="call_rules_3",
                    name="search_compliance_rules",
                    arguments=rule_args,
                )
            )
        if calls:
            return ScriptedResponse(
                content="",
                tool_calls=calls,
                usage=TokenUsage(input_tokens=460, output_tokens=78),
                ttft_ms=20,
                latency_ms=48,
            )

    # 第二步：基于真实数据库工具输出合成可溯源的 ComplianceDispositionDraft
    citations = _build_citations_from_tool_outputs(tool_outputs, max_per_tool=3)
    four_flow_gaps: list[str] = []
    overlap_count = 0
    for name, payload in tool_outputs:
        if name == "get_settlement_batch_audit":
            raw_data: Any = payload.get("data")
            if isinstance(raw_data, list):
                for row_raw in cast(list[Any], raw_data):
                    if not isinstance(row_raw, dict):
                        continue
                    row = cast(dict[str, Any], row_raw)
                    gaps = row.get("four_flow_gaps")
                    if isinstance(gaps, list):
                        four_flow_gaps.extend(str(g) for g in cast(list[Any], gaps))
                    overlap_count += int(row.get("active_employee_overlap_count", 0))

    violations: list[dict[str, Any]] = []
    if review_type == "settlement_batch" and (four_flow_gaps or overlap_count > 0):
        rule_refs = [
            str(c["record_id"])
            for c in citations
            if c["source_type"] == "ComplianceRule" and "@" in str(c["record_id"])
        ]
        tax_rule = rule_refs[0] if rule_refs else "NAT-TAX-001@1.0"
        overlap_rule = rule_refs[1] if len(rule_refs) > 1 else tax_rule
        if four_flow_gaps:
            gaps_text = ", ".join(four_flow_gaps)
            violations.append(
                {
                    "excerpt": f"结算批次 {batch_code} 存在四流合一缺口：{gaps_text}",
                    "rule_ref": tax_rule,
                    "severity": "high",
                    "reason": "合同流、履约流、资金流与发票流核验未完全一致。",
                    "rewrite_suggestion": (
                        "请核对付款主体、签约主体与开票抬头一致性，"
                        "并补齐完整履约明细后重新提交新批次。"
                    ),
                }
            )
        if overlap_count > 0:
            violations.append(
                {
                    "excerpt": f"批次清单命中 {overlap_count} 名受票企业正式在册员工重叠",
                    "rule_ref": overlap_rule,
                    "severity": "high",
                    "reason": "严禁将受票企业正式在册员工纳入灵活用工结算通道。",
                    "rewrite_suggestion": (
                        "请立即从灵活用工结算清单中剔除正式在册员工，改走企业正常薪酬个税渠道。"
                    ),
                }
            )
        draft_payload = {
            "verdict": "block",
            "risk_level": "high",
            "summary": (
                f"结算批次 {batch_code} 触发四流合一缺口（{len(four_flow_gaps)} 项）"
                f"与在册员工重叠（{overlap_count} 人），拟议高危拦截（block）。"
            ),
            "proposed_reply": (
                f"【合规预审拦截通知】结算批次 {batch_code} 未通过本次合规预审。"
                f"核验发现四流缺口 {len(four_flow_gaps)} 项、"
                f"受票企业正式在册员工重叠 {overlap_count} 人。"
                "请剔除重叠人员并补齐四流一致证明后提交新批次复审。"
            ),
            "violations": violations,
            "citations": citations,
            "previous_violation_checks": [],
        }
    elif preinjected_rules or prescreen_floor != RiskLevel.LOW:
        for rule in preinjected_rules:
            rule_ref = str(rule.get("rule_ref") or "")
            if "@" not in rule_ref:
                continue
            triggers = rule.get("matched_triggers")
            snippet = (
                "、".join(str(t) for t in cast(list[Any], triggers)[:3])
                if isinstance(triggers, list) and triggers
                else body[:48]
            )
            severity = str(rule.get("min_risk_level") or "medium")
            guidance = str(
                rule.get("rewrite_guidance")
                or "请删除违规限制、押金或支配性管理条款，改为按次承揽、结果交付与合规计酬表述。"
            )
            violations.append(
                {
                    "excerpt": snippet,
                    "rule_ref": rule_ref,
                    "severity": severity,
                    "reason": str(rule.get("title") or "命中合规红线规则"),
                    "rewrite_suggestion": guidance,
                }
            )
            if not any(c["record_id"] == rule_ref for c in citations):
                citations.append(
                    {
                        "source_type": "ComplianceRule",
                        "record_id": rule_ref,
                        "verified_facts": {
                            "rule_ref": rule_ref,
                            "min_risk_level": severity,
                        },
                        "verification_status": "verified",
                    }
                )

        effective_risk = (
            RiskLevel.HIGH
            if prescreen_floor == RiskLevel.HIGH or any(v["severity"] == "high" for v in violations)
            else RiskLevel.MEDIUM
        )
        verdict = "block" if effective_risk == RiskLevel.HIGH else "pass_with_edits"
        reply_heading = (
            "【合规预审拦截通知】本次预审未通过。"
            if verdict == "block"
            else "【合规预审整改通知】"
        )
        draft_payload = {
            "verdict": verdict,
            "risk_level": effective_risk.value,
            "summary": (
                f"文本命中 {len(violations)} 项合规规则红线，拟议裁决 {verdict} "
                "并附逐条改写建议，待人工审批确认。"
            ),
            "proposed_reply": (
                f"{reply_heading}提交文本命中 {len(violations)} 项用工合规风险，"
                "请按违规明细删除性别/年龄/户籍歧视、押金扣证及强支配罚款表述，"
                "修改为自愿按次承揽与按核定工时计酬后提交复审。"
            ),
            "violations": violations,
            "citations": citations,
            "previous_violation_checks": [],
        }
    else:
        draft_payload = {
            "verdict": "pass",
            "risk_level": "low",
            "summary": (
                "岗位描述符合短期灵活用工合规标准，未检出就业歧视、"
                "押金收费或支配性管理红线，纯绿灯通过。"
            ),
            "proposed_reply": (
                "【合规预审通过】经核查，您提交的短期零工岗位文本未发现就业歧视、"
                "收取押金或支配性劳动管理表述，计酬标准符合当地基线要求，"
                "已自动核准通过（verdict: pass）。"
            ),
            "violations": [],
            "citations": citations,
            "previous_violation_checks": [],
        }

    return ScriptedResponse(
        content=json.dumps(draft_payload, ensure_ascii=False),
        usage=TokenUsage(input_tokens=710, output_tokens=235),
        ttft_ms=24,
        latency_ms=70,
    )


def _handle_copilot_invocation(invocation: ProviderInvocation) -> ScriptedResponse:
    full_text, _ = _extract_user_context(invocation)
    # 剥离最新用户消息中的元数据头，以检查实际查询文本
    latest_user = next(
        (m.content for m in reversed(invocation.messages) if m.role == "user"),
        full_text,
    )
    user_query = latest_user.split("\n\n", 1)[-1].strip() if "\n\n" in latest_user else latest_user
    if not any(msg.role == "tool" for msg in invocation.messages):
        proposal = _shift_correction_proposal(invocation, user_query, worker_bound=False)
        if proposal is not None:
            return proposal
    tool_outputs = _collect_tool_outputs(invocation)
    mode_hint = _parse_context_field(full_text, "mode_hint") or "factual_lookup"
    preinjected_rules = _parse_preinjected_rules(full_text)
    prescreen_floor_raw = _parse_context_field(full_text, "prescreen_risk_floor") or "low"
    prescreen_floor = RiskLevel(prescreen_floor_raw)

    # 第一步：调用针对 PostgreSQL 的真实跨主体只读工具
    if not tool_outputs and invocation.tools:
        tool_names = {t.name for t in invocation.tools}
        calls: list[ToolCall] = []
        if mode_hint == "ad_hoc_compliance":
            if "search_compliance_rules" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_cop_rules_1",
                        name="search_compliance_rules",
                        arguments={"query": "就业歧视 押金 扣工资 刷脸"},
                    )
                )
        elif any(kw in user_query for kw in ("高危", "待办", "待确认", "拦截", "拍板")):
            if "get_high_risk_pending_overview" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_cop_ov_1",
                        name="get_high_risk_pending_overview",
                        arguments={},
                    )
                )
        elif any(kw in user_query for kw in ("批次", "四流", "BATCH-", "SB-")):
            if "get_settlement_batch_summary" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_cop_batch_1",
                        name="get_settlement_batch_summary",
                        arguments={"query": user_query},
                    )
                )
        else:
            if "get_worker_recent_shifts_and_payouts" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_cop_worker_1",
                        name="get_worker_recent_shifts_and_payouts",
                        arguments={"worker_query": user_query, "days": 7},
                    )
                )
        if calls:
            return ScriptedResponse(
                content="",
                tool_calls=calls,
                usage=TokenUsage(input_tokens=320, output_tokens=56),
                ttft_ms=16,
                latency_ms=40,
            )

    # 第二步：基于真实工具输出合成可溯源的 CopilotAssistantDraft
    if mode_hint == "ad_hoc_compliance":
        target = user_query
        for sep in ("：", ":"):
            if sep in target:
                head, tail = target.split(sep, 1)
                if len(head) <= 24 and tail.strip():
                    target = tail.strip()
                    break

        diffs: list[dict[str, str]] = []
        seen_orig: set[str] = set()
        clause_checks = [
            (
                r"(?:限|仅限|只要)?(?:\d{2}岁以下)?(?:男性|女性|男|女|男生|女生)",
                "年满18周岁，身体健康且能胜任现场作业要求（不限性别与不合理年龄门槛）",
                "禁止性别与不合理年龄就业歧视（《就业促进法》）",
            ),
            (
                r"(?:入职)?[押压扣](?:\d+[天日]工资|工资|押金[^，。,；;]*)",
                "按实际核定出勤工时据实结算，不收取任何押金，不押扣工资或身份证件",
                "严禁押扣工资、收取入职押金或履约保证金（《劳动合同法》第9条）",
            ),
        ]
        for pat, rep, rsn in clause_checks:
            m = re.search(pat, target)
            if m:
                orig = m.group(0).strip()
                if orig and orig not in seen_orig:
                    seen_orig.add(orig)
                    diffs.append({"original": orig, "rewritten": rep, "reason": rsn})

        if not diffs and preinjected_rules:
            for rule in preinjected_rules:
                triggers: Any = rule.get("matched_triggers") or []
                orig = (
                    "、".join(str(t) for t in cast(list[Any], triggers)[:2])
                    if isinstance(triggers, list) and triggers
                    else target[:36]
                )
                if orig and orig not in seen_orig:
                    seen_orig.add(orig)
                    diffs.append(
                        {
                            "original": orig,
                            "rewritten": str(
                                rule.get("rewrite_guidance") or "改为客观岗位要求与据实结算表述"
                            ),
                            "reason": str(rule.get("title") or "命中合规红线规则"),
                        }
                    )

        pay_match = re.search(
            r"(?:日薪|时薪|服务费|报酬)[^，。,；;]*\d+(?:\.\d+)?元(?:/(?:小时|天|班次))?", target
        )
        pay_clause = f"，{pay_match.group(0)}" if pay_match else ""
        rewritten = (
            f"【合规改写建议稿】招募短期灵活用工人员：要求年满18周岁、身体健康且能胜任岗位现场作业即可，"
            f"面向所有符合条件人员公平开放{pay_clause}；按实际核定完工工时据实周期结算，全程不收取任何报名费、"
            "工服押金或押扣工资及身份证件。"
            if diffs
            else target
        )
        eff_risk = (
            RiskLevel.HIGH.value
            if (diffs and prescreen_floor == RiskLevel.HIGH)
            else (RiskLevel.MEDIUM.value if diffs else RiskLevel.LOW.value)
        )
        if diffs:
            reply_text = (
                f"已完成即席合规预审，检测到 {len(diffs)} 处合规风险项（风险等级：{eff_risk}），"
                "主要涉及就业歧视限定或违规押扣报酬，建议按下方改写对照调整后再对外发布"
                "（本对话未生成正式合规预审单或对外通知）。"
            )
            fact_card = {
                "title": "即席合规体检结果",
                "items": [
                    {
                        "label": "合规评级",
                        "value": "高危拦截改写" if eff_risk == "high" else "建议完善后发布",
                        "emphasis": True,
                    },
                    {"label": "问题片段", "value": f"{len(diffs)} 处", "emphasis": True},
                    {"label": "引用规则", "value": f"{max(len(preinjected_rules), 1)} 条法规红线"},
                    {"label": "写副作用", "value": "无（仅即席预览）"},
                ],
            }
        else:
            reply_text = (
                "已完成即席合规预审，暂未检出违背就业反歧视、押金收费或支配性管理红线的表述，"
                "可直接参考发布。"
            )
            fact_card = {
                "title": "即席合规体检结果",
                "items": [
                    {"label": "合规评级", "value": "合规通过"},
                    {"label": "问题片段", "value": "0 处"},
                ],
            }
        payload = {
            "mode": "ad_hoc_compliance",
            "subtitle": "即席合规预审",
            "reply_text": reply_text,
            "fact_summary_card": fact_card,
            "risk_level": eff_risk,
            "diffs": diffs,
            "rewritten_text": rewritten,
        }
        return ScriptedResponse(
            content=json.dumps(payload, ensure_ascii=False),
            usage=TokenUsage(input_tokens=480, output_tokens=180),
            ttft_ms=18,
            latency_ms=52,
        )

    # 基于工具输出执行事实检索
    for tool_name, t_payload in tool_outputs:
        raw_data: Any = t_payload.get("data")
        if tool_name == "get_high_risk_pending_overview" and isinstance(raw_data, dict):
            ov = cast(dict[str, Any], raw_data)
            total_cnt = int(ov.get("total_pending_count", 0))
            high_cnt = int(ov.get("high_risk_pending_count", 0))
            role_cnt = int(ov.get("role_pending_count", 0))
            med_low_cnt = int(ov.get("medium_risk_pending_count", 0)) + int(
                ov.get("low_risk_pending_count", 0)
            )
            items = cast(list[dict[str, Any]], ov.get("items") or [])
            lines = [
                (
                    f"• [{it.get('risk_level', '').upper()}] "
                    f"{it.get('subject_label', '')}：{it.get('summary', '')}"
                )
                for it in items[:3]
            ]
            summary_body = "\n".join(lines) if lines else "当前暂无挂起待拍板的审批事项。"
            payload: dict[str, Any] = {
                "mode": "factual_lookup",
                "subtitle": "高危待办态势概览",
                "reply_text": (
                    f"已统计全平台待确认事项共 {total_cnt} 条，其中高危事项 {high_cnt} 条、"
                    f"当前岗位待处理 {role_cnt} 条。\n{summary_body}"
                ),
                "fact_summary_card": {
                    "title": "高危待办态势概览",
                    "items": [
                        {"label": "全平台待审", "value": f"{total_cnt} 条"},
                        {
                            "label": "高危待拍板",
                            "value": f"{high_cnt} 条",
                            "emphasis": high_cnt > 0,
                        },
                        {
                            "label": "当前岗位待办",
                            "value": f"{role_cnt} 条",
                            "emphasis": role_cnt > 0,
                        },
                        {
                            "label": "中/低危待办",
                            "value": f"{med_low_cnt} 条",
                        },
                    ],
                },
                "risk_level": "high" if high_cnt > 0 else "low",
                "diffs": [],
                "rewritten_text": "",
            }
            return ScriptedResponse(
                content=json.dumps(payload, ensure_ascii=False),
                usage=TokenUsage(input_tokens=420, output_tokens=140),
                ttft_ms=18,
                latency_ms=46,
            )

        if tool_name == "get_settlement_batch_summary" and isinstance(raw_data, list) and raw_data:
            b = cast(dict[str, Any], raw_data[0])
            four_ok = bool(b.get("four_flow_passed", False))
            overlap = int(b.get("active_employee_overlap_count", 0))
            payload: dict[str, Any] = {
                "mode": "factual_lookup",
                "subtitle": "结算批次只读查证",
                "reply_text": (
                    f"已核查结算批次 {b.get('batch_code')}（{b.get('client_name')}）："
                    f"总额 ¥{b.get('total_amount_cny')}（{b.get('worker_count')} 人），"
                    f"四流合一{'通过' if four_ok else '存在缺口'}，在册员工重叠 {overlap} 人。"
                ),
                "fact_summary_card": {
                    "title": f"结算批次 · {b.get('batch_code')}",
                    "items": [
                        {"label": "批次总额", "value": f"¥{b.get('total_amount_cny')}"},
                        {"label": "覆盖人数", "value": f"{b.get('worker_count')} 人"},
                        {
                            "label": "四流合一",
                            "value": "通过" if four_ok else "存在缺口",
                            "emphasis": not four_ok,
                        },
                        {
                            "label": "在册员工重叠",
                            "value": f"{overlap} 人",
                            "emphasis": overlap > 0,
                        },
                    ],
                },
                "risk_level": "high" if (not four_ok or overlap > 0) else "low",
                "diffs": [],
                "rewritten_text": "",
            }
            return ScriptedResponse(
                content=json.dumps(payload, ensure_ascii=False),
                usage=TokenUsage(input_tokens=420, output_tokens=140),
                ttft_ms=18,
                latency_ms=46,
            )

        if tool_name == "get_worker_recent_shifts_and_payouts" and isinstance(raw_data, dict):
            w_data = cast(dict[str, Any], raw_data)
            w_info = cast(dict[str, Any], w_data.get("worker") or {})
            shifts = cast(list[dict[str, Any]], w_data.get("shifts") or [])
            payouts = cast(list[dict[str, Any]], w_data.get("payouts") or [])
            flags = cast(list[str], w_data.get("anomaly_flags") or [])
            approved_h = sum(float(s.get("approved_hours", 0.0)) for s in shifts)
            overtime_h = sum(float(s.get("overtime_hours", 0.0)) for s in shifts)
            net_amt = sum(float(p.get("net_amount_cny", 0.0)) for p in payouts)
            ded_amt = sum(float(p.get("deduction_amount_cny", 0.0)) for p in payouts)
            flag_map = {
                "overtime_unpaid": "加班未计酬",
                "missing_clock_out": "下班缺卡",
                "unlawful_deduction": "违规扣款（工服押金/罚款）",
                "payout_failed": "打款失败",
                "attendance_anomaly": "考勤待核验",
            }
            flag_zh = "、".join(flag_map[f] for f in flags if f in flag_map) or "无异常"
            payload: dict[str, Any] = {
                "mode": "factual_lookup",
                "subtitle": "跨主体只读查证",
                "reply_text": (
                    f"已检索 {w_info.get('masked_name')}（{w_info.get('worker_code')}，"
                    f"{w_info.get('primary_site_name') or '用工站点'}）近期班次与结算："
                    f"核定 {approved_h:.1f} 小时、加班 {overtime_h:.1f} 小时，"
                    f"实发 ¥{net_amt:.2f}、扣款 ¥{ded_amt:.2f}；异常标记：{flag_zh}。"
                ),
                "fact_summary_card": {
                    "title": (
                        f"考勤与结算 · {w_info.get('masked_name')}（{w_info.get('worker_code')}）"
                    ),
                    "items": [
                        {
                            "label": "近期班次",
                            "value": f"{len(shifts)} 条 · 核定 {approved_h:.1f}h",
                        },
                        {
                            "label": "加班工时",
                            "value": f"{overtime_h:.1f} 小时",
                            "emphasis": "overtime_unpaid" in flags,
                        },
                        {
                            "label": "实发 / 扣款",
                            "value": f"¥{net_amt:.2f} / 扣 ¥{ded_amt:.2f}",
                            "emphasis": "unlawful_deduction" in flags,
                        },
                        {"label": "异常标记", "value": flag_zh, "emphasis": flag_zh != "无异常"},
                    ],
                },
                "risk_level": "high"
                if ("unlawful_deduction" in flags or "payout_failed" in flags)
                else "low",
                "diffs": [],
                "rewritten_text": "",
            }
            return ScriptedResponse(
                content=json.dumps(payload, ensure_ascii=False),
                usage=TokenUsage(input_tokens=420, output_tokens=140),
                ttft_ms=18,
                latency_ms=46,
            )

    empty_payload: dict[str, Any] = {
        "mode": "factual_lookup",
        "subtitle": "跨主体只读查证",
        "reply_text": (
            "未检索到匹配的零工、班次或结算批次记录，"
            "请确认姓名、编号（如 WK-SH-003）或站点名称后重试。"
        ),
        "fact_summary_card": None,
        "risk_level": "low",
        "diffs": [],
        "rewritten_text": "",
    }
    return ScriptedResponse(
        content=json.dumps(empty_payload, ensure_ascii=False),
        usage=TokenUsage(input_tokens=260, output_tokens=70),
        ttft_ms=14,
        latency_ms=35,
    )


def _handle_thread_command_invocation(invocation: ProviderInvocation) -> ScriptedResponse:
    full_text, _ = _extract_user_context(invocation)
    latest_user = next(
        (m.content for m in reversed(invocation.messages) if m.role == "user"),
        full_text,
    )
    user_query = latest_user.split("\n\n", 1)[-1].strip() if "\n\n" in latest_user else latest_user
    intent_hint = str(invocation.metadata.get("intent_hint") or "read_only_followup")
    thread_entity_type = str(invocation.metadata.get("thread_entity_type") or "Ticket")
    current_draft = str(invocation.metadata.get("current_draft") or "")
    tool_outputs = _collect_tool_outputs(invocation)

    if intent_hint == "read_only_followup" and not tool_outputs and invocation.tools:
        tool_names = {t.name for t in invocation.tools}
        calls: list[ToolCall] = []
        if thread_entity_type == "Ticket":
            if "get_worker_shift_attendance" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_tc_shift",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-01-01", "date_to": "2026-12-31"},
                    )
                )
            if "get_worker_payout_breakdown" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_tc_payout",
                        name="get_worker_payout_breakdown",
                        arguments={"date_from": "2026-01-01", "date_to": "2026-12-31"},
                    )
                )
        else:
            if "get_client_compliance_profile" in tool_names:
                calls.append(
                    ToolCall(
                        id="call_tc_client",
                        name="get_client_compliance_profile",
                        arguments={},
                    )
                )
        if calls:
            return ScriptedResponse(
                content="",
                tool_calls=calls,
                usage=TokenUsage(input_tokens=280, output_tokens=50),
                ttft_ms=14,
                latency_ms=35,
            )

    if intent_hint == "read_only_followup":
        shifts: list[dict[str, Any]] = []
        payouts: list[dict[str, Any]] = []
        client_prof: dict[str, Any] | None = None
        for t_name, t_payload in tool_outputs:
            raw_data: Any = t_payload.get("data")
            if t_name == "get_worker_shift_attendance" and isinstance(raw_data, list):
                shifts = [
                    cast(dict[str, Any], r)
                    for r in cast(list[Any], raw_data)
                    if isinstance(r, dict)
                ]
            elif t_name == "get_worker_payout_breakdown" and isinstance(raw_data, list):
                payouts = [
                    cast(dict[str, Any], r)
                    for r in cast(list[Any], raw_data)
                    if isinstance(r, dict)
                ]
            elif t_name == "get_client_compliance_profile" and isinstance(raw_data, dict):
                client_prof = cast(dict[str, Any], raw_data)

        if client_prof is not None:
            hist_v = int(client_prof.get("historical_violation_count", 0))
            tier = str(client_prof.get("risk_tier") or "standard")
            payload: dict[str, Any] = {
                "intent": "read_only_followup",
                "reply_text": (
                    f"已只读复核用工企业合规档案：当前风险评级 `{tier}`，历史违规 {hist_v} 次。"
                    "现有待审草稿未做任何修改。"
                ),
                "fact_summary_card": {
                    "title": "用工企业档案补充核查",
                    "items": [
                        {"label": "风险评级", "value": tier, "emphasis": tier != "low"},
                        {"label": "历史违规", "value": f"{hist_v} 次", "emphasis": hist_v > 0},
                    ],
                },
            }
        else:
            anomaly_cnt = sum(
                1 for s in shifts if str(s.get("attendance_status", "normal")) != "normal"
            )
            total_ded = sum(float(p.get("deduction_amount_cny", 0.0)) for p in payouts)
            total_net = sum(float(p.get("net_amount_cny", 0.0)) for p in payouts)
            unlawful_cnt = sum(1 for p in payouts if bool(p.get("has_unlawful_deduction", False)))
            payload = {
                "intent": "read_only_followup",
                "reply_text": (
                    f"已只读复核历史班次与扣款记录：共查得 {len(shifts)} 条班次"
                    f"（异常 {anomaly_cnt} 条）、{len(payouts)} 笔结算明细"
                    f"（实发 ¥{total_net:.2f}，扣款 ¥{total_ded:.2f}，"
                    f"异常扣款 {unlawful_cnt} 笔）。本次查证未改动或外发现存草稿。"
                ),
                "fact_summary_card": {
                    "title": "补充查证核对",
                    "items": [
                        {
                            "label": "历史班次",
                            "value": f"{len(shifts)} 条（异常 {anomaly_cnt} 条）",
                        },
                        {"label": "结算明细", "value": f"{len(payouts)} 笔"},
                        {"label": "实发合计", "value": f"¥{total_net:.2f}"},
                        {
                            "label": "扣款核查",
                            "value": f"¥{total_ded:.2f}（异常 {unlawful_cnt} 笔）",
                            "emphasis": unlawful_cnt > 0 or total_ded > 0,
                        },
                    ],
                },
            }
        return ScriptedResponse(
            content=json.dumps(payload, ensure_ascii=False),
            usage=TokenUsage(input_tokens=360, output_tokens=120),
            ttft_ms=16,
            latency_ms=42,
        )

    if intent_hint == "rewrite_draft":
        return ScriptedResponse(
            content="deterministic-fake-response",
            usage=TokenUsage(input_tokens=220, output_tokens=30),
            ttft_ms=12,
            latency_ms=28,
        )

    if intent_hint == "takeover":
        payload = {
            "intent": "takeover",
            "reply_text": (
                "已为你准备人工接管确认。点击确认后将立即终止当前 AI 草稿并标记为人工接管："
            ),
            "confirm_title": "转为人工接管处理",
            "confirm_description": "确认后将终止 AI 草稿并切换为人工接管状态，由你线下跟进联系。",
            "confirm_label": "确认人工接管",
        }
        return ScriptedResponse(
            content=json.dumps(payload, ensure_ascii=False),
            usage=TokenUsage(input_tokens=240, output_tokens=80),
            ttft_ms=14,
            latency_ms=30,
        )

    # 追加更正说明（amend）
    clean_correction = user_query
    amend_prefixes = (
        "刚才算错了，",
        "刚才算错了",
        "补发更正说明：",
        "补发更正说明:",
        "补发更正说明",
        "更正：",
        "更正:",
        "更正",
    )
    for prefix in amend_prefixes:
        if clean_correction.startswith(prefix):
            clean_correction = clean_correction[len(prefix) :].strip(" ：:,，")
    amended = (
        f"【更正说明】非常抱歉，经复核此前答复有误，现更正如下："
        f"{clean_correction or '请以本次最新核定结果为准。'}"
    )
    payload = {
        "intent": "amend",
        "reply_text": (
            "已拟好追加更正说明，原已发记录将完整保留不被覆盖；确认后以 Append-Only 方式追加发出："
        ),
        "confirm_title": "追加发出更正说明（Append-Only）",
        "confirm_description": f"拟追加发送：{amended}",
        "confirm_label": "确认追加更正说明",
        "amended_reply": amended,
        "amend_reason": user_query,
    }
    _ = current_draft
    return ScriptedResponse(
        content=json.dumps(payload, ensure_ascii=False),
        usage=TokenUsage(input_tokens=250, output_tokens=95),
        ttft_ms=14,
        latency_ms=32,
    )


def _handle_thread_title_invocation(invocation: ProviderInvocation) -> ScriptedResponse:
    """基于脱敏首条消息关键字生成稳定、凝练的 8-16 字中文会话标题。"""
    user_chunks = [m.content for m in invocation.messages if m.role == "user"]
    raw_text = "\n".join(user_chunks)
    if "：" in raw_text and "中文标题" in raw_text:
        raw_text = raw_text.split("：", 1)[1].strip()

    if any(k in raw_text for k in ("招聘", "启事", "招人", "入职", "押金", "35岁", "年龄")):
        title = "招聘启事合规风险预审"
    elif any(k in raw_text for k in ("考勤", "打卡", "工时", "班次", "扣款", "结算")):
        title = "零工考勤与扣款明细查询"
    elif any(k in raw_text for k in ("高危", "争议", "拦截", "拍板", "待审", "待办")):
        title = "高危争议待审事项盘点"
    elif any(k in raw_text for k in ("投诉", "劳资", "加班", "拖欠", "补贴", "工资", "日薪")):
        title = "薪资与劳资争议咨询"
    elif any(k in raw_text for k in ("合同", "条款", "话术", "文案", "合规", "审核", "核查")):
        title = "用工文案合规风险核查"
    else:
        cleaned = re.sub(r"\[[^\]]+\]", "", raw_text)
        cleaned = re.sub(r"[\s\"'“”‘’`「」『』《》【】，,。！？!?；;：:、（）()]+", "", cleaned)
        if len(cleaned) >= 8:
            title = cleaned[:12]
        elif cleaned:
            title = f"{cleaned}事项核查咨询"[:14]
        else:
            title = "工作事项合规核查咨询"

    return ScriptedResponse(
        content=title,
        usage=TokenUsage(input_tokens=64, output_tokens=16),
        ttft_ms=8,
        latency_ms=15,
    )


def build_deterministic_demo_fake_handler() -> FakeHandler:
    """为工单、预审、Copilot、指令及标题提炼创建确定性 FakeHandler。"""

    def _handler(invocation: ProviderInvocation) -> ScriptedResponse:
        entity_type = invocation.metadata.get("entity_type")
        if entity_type == "Ticket":
            return _handle_ticket_invocation(invocation)
        if entity_type == "ComplianceReview":
            return _handle_compliance_invocation(invocation)
        if entity_type == "Copilot":
            return _handle_copilot_invocation(invocation)
        if entity_type == "ThreadCommand":
            return _handle_thread_command_invocation(invocation)
        if entity_type == "ThreadTitle":
            return _handle_thread_title_invocation(invocation)
        return ScriptedResponse(content="deterministic-fake-response")

    return _handler
