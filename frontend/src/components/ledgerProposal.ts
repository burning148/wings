import type { ActionProposalPayload } from "../api/workspace";

export const fieldLabels: Record<string, string> = {
  actual_clock_in_at: "上班打卡时间",
  actual_clock_out_at: "下班打卡时间",
  approved_hours: "核定工时",
  overtime_hours: "加班工时",
  attendance_status: "考勤状态",
  reason: "更正原因",
  worker_id: "零工标识",
  shift_record_id: "班次记录",
  payout_item_id: "结算明细",
  adjustment_type: "调账类型",
  delta_amount_cny: "调账差额（元）",
  deduction_category: "扣款分类",
  batch_id: "结算批次",
  client_id: "用工企业",
  decision: "批次决策",
  risk_tier: "风险档位",
  contract_status: "合同状态",
  compliance_notes: "追加合规备注",
  original_audit_event_id: "原审计事件 ID",
  original_adjustment_id: "原台账调整记录 ID",
};

export const riskTierLabels: Record<string, string> = {
  low: "低风险",
  medium: "中风险",
  high: "高风险",
};

export const payoutStatusLabels: Record<string, string> = {
  paid: "已发放",
  failed: "打款失败",
  pending_retry: "待重发",
  pending_settlement: "待结算",
  processing: "处理中",
};

export const adjustmentTypeLabels: Record<string, string> = {
  base_pay_supplement: "基础薪资补差",
  overtime_supplement: "加班费补差",
  bonus_supplement: "激励/补贴补差",
  deduction: "合规扣款",
  deduction_refund: "退回多扣/违规扣款",
  other_adjustment: "其他调账",
};

export const attendanceLabels: Record<string, string> = {
  normal: "正常", late: "迟到", early_leave: "早退", missing_clock: "缺卡",
  absent: "缺勤", pending_verification: "待核验",
};

export const batchDecisionLabels: Record<string, string> = {
  approved: "放行",
  blocked: "拦截",
};

export const flagLabels: Record<string, string> = {
  hours_increase_over_4: "工时增幅超过 4 小时",
  total_hours_over_16: "更正后总工时超过 16 小时",
  backdated_over_7_days: "班次日期距今超过 7 天",
  amount_over_500: "单笔调账绝对金额超过 ¥500",
  paid_or_settled_adjustment: "已发薪或已结清记录追加调账",
  negative_deduction_adjustment: "负向调账/新增扣款",
  settlement_batch_decision: "结算批次放行或拦截决策",
  client_risk_tier_change: "调整用工企业风险档位",
  client_contract_status_change: "调整用工企业合同状态",
  ledger_reversal: "历史台账变更冲正",
};

export type ProposalEdits = Record<string, unknown>;
export type ActionEdits = Record<string, ProposalEdits>;

function scaled(value: unknown): number {
  return Math.round(Number(value ?? 0) * 100);
}

export function proposalFlags(
  proposal: ActionProposalPayload,
  edits: ProposalEdits,
): string[] {
  const flags = proposal.high_impact_flags ?? [];
  const fact = proposal.precondition_snapshot?.facts;
  if (proposal.tool_name === "correct_shift_record" && fact) {
    const args = { ...proposal.arguments, ...edits };
    const total =
      scaled(args.approved_hours ?? fact.approved_hours) +
      scaled(args.overtime_hours ?? fact.overtime_hours);
    const before = scaled(fact.approved_hours) + scaled(fact.overtime_hours);
    return [
      ...flags.filter((flag) => !["hours_increase_over_4", "total_hours_over_16"].includes(flag)),
      ...(total - before > 400 ? ["hours_increase_over_4"] : []),
      ...(total > 1600 ? ["total_hours_over_16"] : []),
    ];
  }
  if (proposal.tool_name === "adjust_payout_item") {
    const args = { ...proposal.arguments, ...edits };
    const deltaCents = scaled(args.delta_amount_cny);
    const isAppendOnly =
      fact?.write_mode === "append_only" ||
      fact?.payout_status === "paid" ||
      fact?.batch_status === "settled";
    return [
      ...flags.filter(
        (flag) =>
          ![
            "amount_over_500",
            "paid_or_settled_adjustment",
            "negative_deduction_adjustment",
          ].includes(flag),
      ),
      ...(Math.abs(deltaCents) > 50000 ? ["amount_over_500"] : []),
      ...(isAppendOnly ? ["paid_or_settled_adjustment"] : []),
      ...(deltaCents < 0 ? ["negative_deduction_adjustment"] : []),
    ];
  }
  if (proposal.tool_name === "update_client_compliance_profile" && fact) {
    const args = { ...proposal.arguments, ...edits };
    const riskChanged = args.risk_tier != null && args.risk_tier !== fact.risk_tier;
    const contractChanged =
      args.contract_status != null && args.contract_status !== fact.contract_status;
    return [
      ...flags.filter(
        (flag) => !["client_risk_tier_change", "client_contract_status_change"].includes(flag),
      ),
      ...(riskChanged ? ["client_risk_tier_change"] : []),
      ...(contractChanged ? ["client_contract_status_change"] : []),
    ];
  }
  return flags;
}

export function payoutPreview(proposal: ActionProposalPayload, edits: ProposalEdits): string | null {
  const fact = proposal.precondition_snapshot?.facts;
  const original = proposal.preview?.suggested_payout_delta_cny;
  if (proposal.tool_name !== "correct_shift_record" || !fact || Object.keys(edits).length === 0) {
    return original == null ? null : String(original);
  }
  const args = { ...proposal.arguments, ...edits };
  const regular = scaled(args.approved_hours ?? fact.approved_hours) - scaled(fact.approved_hours);
  const overtime = scaled(args.overtime_hours ?? fact.overtime_hours) - scaled(fact.overtime_hours);
  const amount = scaled(fact.hourly_rate_cny) *
    (regular * scaled(fact.rate_multiplier) + overtime * scaled(fact.overtime_multiplier));
  return Number.isFinite(amount)
    ? (Math.sign(amount) * Math.round(Math.abs(amount) / 10000) / 100).toFixed(2)
    : null;
}

export function displayValue(value: unknown): string {
  return value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
}

