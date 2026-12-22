/**
 * 一次性 UI 原型数据模型与纯内存状态机（非生产代码）。
 * 计划：三套结构迥异的工作空间布局方案（A / B / C），通过 `?variant=` 切换，
 * 挂载于现有工作空间路由（仅 import.meta.env.DEV 生效），验证后归档至独立原型分支并从主干移除。
 */

import type { StaffAccountProfile } from "../api/auth";
import type { WorkThreadSummary } from "../api/workspace";

export type PrototypeVariantKey = "A" | "B" | "C";

export const PROTOTYPE_VARIANTS: ReadonlyArray<{
  key: PrototypeVariantKey;
  name: string;
  shortDesc: string;
}> = [
  { key: "A", name: "内联叙事流", shortDesc: "单栏纯净对话流 + 折叠胶囊 + 内联单行已决回执" },
  { key: "B", name: "吸顶丝带 + 底部审批坞", shortDesc: "顶部 4 列并行泳道矩阵 + 底部步进式审批停靠坞" },
  { key: "C", name: "对话主栏 + 右侧处置卷宗", shortDesc: "左侧精炼人话叙事 + 右侧可折叠三页签处置卷宗" },
];

export type PrototypePhase =
  | "planning_running"
  | "awaiting_step_1"
  | "resuming_after_1"
  | "awaiting_step_2"
  | "resuming_after_2"
  | "awaiting_step_3"
  | "completed"
  | "rejected_midway"
  | "stale_conflict";

export type SubVerifierStatus = "queued" | "running" | "done" | "timeout";

export type ProposalDecision =
  | "upcoming"
  | "pending"
  | "approved"
  | "edited_approved"
  | "rejected"
  | "stale_rejected";

export interface PlanStepItem {
  id: string;
  order: number;
  title: string;
  status: "done" | "running" | "waiting_hitl" | "upcoming" | "stopped";
  replannedNote?: string;
}

export interface SubVerifierItem {
  id: string;
  target: string;
  scopeLabel: string;
  status: SubVerifierStatus;
  durationSec: number;
  toolsSummary: string;
  citationCount: number;
  finding: string;
  errorNote?: string;
}

export interface PrototypeEvidenceItem {
  id: string;
  sourceType: "班次记录" | "结算明细" | "结算批次" | "合规规则";
  refId: string;
  title: string;
  detail: string;
  fromBranch: string;
}

export interface Step1Params {
  zhangHours: number;
  liHours: number;
  editReason: string;
}

export interface Step3Params {
  replyMessage: string;
  editReason: string;
}

export interface ProposalItem {
  step: 1 | 2 | 3;
  key: "backfill_shift" | "adjust_payout" | "send_outbound";
  title: string;
  shortTitle: string;
  riskLabel: string;
  riskLevel: "medium" | "high";
  requiredRole: string;
  continueReasoning: boolean;
  decision: ProposalDecision;
  ttlLabel: string;
  decidedAt?: string;
  decidedBy?: string;
  auditEventId?: string;
  decisionNote?: string;
  staleConflictReason?: string;
  editedByHuman: boolean;
  /** 可审计的原建议 vs 人工改定对比摘要。 */
  diffLines: Array<{ field: string; original: string; actual: string }>;
}

export interface PrototypeState {
  phase: PrototypePhase;
  simulatePartialTimeout: boolean;
  planningTick: number;
  step1Params: Step1Params;
  step1Saved: Step1Params | null;
  step3Params: Step3Params;
  step3Saved: Step3Params | null;
  rejectedAtStep: 1 | 2 | 3 | null;
  rejectedReason: string;
  staleAtStep: 1 | 2 | 3 | null;
  decisions: Record<1 | 2 | 3, {
    decision: ProposalDecision;
    decidedAt?: string;
    decidedBy?: string;
    auditEventId?: string;
    decisionNote?: string;
    editedByHuman: boolean;
  }>;
  elapsedSeconds: number;
}

export interface PrototypeActions {
  approveStep: (step: 1 | 2 | 3, opts?: {
    edited?: boolean;
    step1Params?: Step1Params;
    step3Params?: Step3Params;
    note?: string;
  }) => void;
  rejectStep: (step: 1 | 2 | 3, reason?: string) => void;
  triggerStaleConflict: (step: 1 | 2 | 3) => void;
  jumpToPhase: (phase: PrototypePhase) => void;
  replayLiveFlow: () => void;
  togglePartialTimeout: () => void;
  reset: () => void;
}

/** 默认登录的真实岗位员工档案（风控审核员）。 */
export const MOCK_STAFF: StaffAccountProfile = {
  id: "staff-lin-zhixia",
  email: "lin.zhixia@wings-hr.cn",
  phone: "13800138021",
  display_name: "林知夏",
  role: "ComplianceReviewer",
};

const NOW_ISO = "2026-12-22T16:45:00+08:00";

export const PROTO_ACTIVE_THREAD_ID = "proto-thread-01";

/** 贴靠真实侧栏密度的工作会话列表数据。 */
export const MOCK_PENDING_THREADS: WorkThreadSummary[] = [
  {
    id: PROTO_ACTIVE_THREAD_ID,
    category: "Ticket",
    entity_type: "Ticket",
    entity_id: "TK-20261119-084",
    title: "青浦冷链仓 3 名零工夜班津贴与漏打卡补差处置",
    subtitle: "涉及 4 路并行核查 · 待人工审批第 1 步",
    risk_level: "high",
    risk_label: "高风险 · 多步审裁",
    status: "pending",
    is_archived: false,
    is_pinned: true,
    is_running: false,
    title_locked: true,
    updated_at: NOW_ISO,
    updated_at_label: "刚刚",
  },
  {
    id: "proto-thread-02",
    category: "ComplianceReview",
    entity_type: "ComplianceReview",
    entity_id: "CR-20261119-012",
    title: "华南分拨中心促销期招聘话术前置合规预审",
    subtitle: "检出疑似年龄限制表述 · 待复核",
    risk_level: "medium",
    risk_label: "中风险 · 待确认",
    status: "pending",
    is_archived: false,
    is_pinned: false,
    is_running: false,
    title_locked: false,
    updated_at: "2026-12-22T15:18:00+08:00",
    updated_at_label: "1 小时前",
  },
];

export const MOCK_RECENT_THREADS: WorkThreadSummary[] = [
  {
    id: "proto-thread-03",
    category: "Copilot",
    entity_type: null,
    entity_id: null,
    title: "核查苏州工业园站点本周结算批次异常扣款",
    subtitle: "已完成 2 步核查 · 证据引证 3 条",
    risk_level: "neutral",
    risk_label: "只读查证",
    status: "resolved",
    is_archived: false,
    is_pinned: false,
    is_running: false,
    title_locked: false,
    updated_at: "2026-12-22T11:30:00+08:00",
    updated_at_label: "今天 11:30",
  },
  {
    id: "proto-thread-04",
    category: "Ticket",
    entity_type: "Ticket",
    entity_id: "TK-20261118-041",
    title: "徐汇餐饮门店零工反馈 11-16 午班工时差异",
    subtitle: "已发出正式对外答复并留痕",
    risk_level: "low",
    risk_label: "低风险 · 已闭环",
    status: "auto_closed",
    is_archived: false,
    is_pinned: false,
    is_running: false,
    title_locked: false,
    updated_at: "2026-12-21T19:05:00+08:00",
    updated_at_label: "昨天 19:05",
  },
  {
    id: "proto-thread-05",
    category: "ComplianceReview",
    entity_type: "ComplianceReview",
    entity_id: "CR-20261117-029",
    title: "杭州滨江仓周结结算批次四流合一复核",
    subtitle: "已放行 · 无违规红线命中",
    risk_level: "low",
    risk_label: "已放行",
    status: "resolved",
    is_archived: false,
    is_pinned: false,
    is_running: false,
    title_locked: false,
    updated_at: "2026-12-19T16:40:00+08:00",
    updated_at_label: "12月19日",
  },
];

export const DEFAULT_STEP1_PARAMS: Step1Params = {
  zhangHours: 10.0,
  liHours: 10.5,
  editReason: "",
};

/** 计算李娜的补发差额（基础 8h 已结，超出部分按夜班津贴与加班费率计算；10.5h 对应 +¥182.00，9.5h 对应 +¥162.00）。 */
export function calcLiAdjustment(liHours: number): number {
  const safeHours = Number.isFinite(liHours) ? Math.max(8, Math.min(12, liHours)) : 10.5;
  const baseDiff = 162; // 9.5h -> ¥162.00
  const delta = (safeHours - 9.5) * 20;
  return Math.round((baseDiff + delta) * 100) / 100;
}

export const ZHANG_ADJUSTMENT = 186.0;

export function buildDefaultStep3Message(liHours: number, partialTimeout: boolean): string {
  const liAmount = calcLiAdjustment(liHours).toFixed(2);
  const total = (ZHANG_ADJUSTMENT + calcLiAdjustment(liHours)).toFixed(2);
  const wangNote = partialTimeout
    ? "\n另：零工王强的签退核验因用工站点门禁台账暂时超时，本次暂未纳入自动补差，已转入风控审核员人工复核通道，将于今日 18:00 前单独通知。"
    : "\n另：零工王强经核对当班无缺卡异常，原结算金额无误，无需补差。";
  return `【Wings AI 辅助核验并经风控审核员确认】\n您好，已核实 2026-11-18 青浦冷链仓夜班班次记录与结算明细：\n1. 张伟：核定工时 10.0h，已提交补差 ¥186.00；\n2. 李娜：核定工时 ${liHours.toFixed(1)}h，已提交补差 ¥${liAmount}。\n两笔合计补差 ¥${total}，预计于 T+1 工作日内并入当期结算批次发放。${wangNote}`;
}

export function createInitialState(
  initialPhase: PrototypePhase = "awaiting_step_1",
  simulatePartialTimeout = true,
): PrototypeState {
  const base: PrototypeState = {
    phase: initialPhase,
    simulatePartialTimeout,
    planningTick: initialPhase === "planning_running" ? 1 : 4,
    step1Params: { ...DEFAULT_STEP1_PARAMS },
    step1Saved: null,
    step3Params: {
      replyMessage: buildDefaultStep3Message(DEFAULT_STEP1_PARAMS.liHours, simulatePartialTimeout),
      editReason: "",
    },
    step3Saved: null,
    rejectedAtStep: null,
    rejectedReason: "",
    staleAtStep: null,
    decisions: {
      1: { decision: "pending", editedByHuman: false },
      2: { decision: "upcoming", editedByHuman: false },
      3: { decision: "upcoming", editedByHuman: false },
    },
    elapsedSeconds: initialPhase === "planning_running" ? 2.4 : 4.8,
  };
  return applyPhasePreset(base, initialPhase);
}

/** 按指定阶段快速生成自洽的展示态（供场景沙盒一键跳转）。 */
export function applyPhasePreset(prev: PrototypeState, phase: PrototypePhase): PrototypeState {
  const next: PrototypeState = {
    ...prev,
    phase,
    rejectedAtStep: null,
    rejectedReason: "",
    staleAtStep: null,
  };

  if (phase === "planning_running") {
    next.planningTick = 1;
    next.step1Saved = null;
    next.step3Saved = null;
    next.elapsedSeconds = 2.1;
    next.decisions = {
      1: { decision: "upcoming", editedByHuman: false },
      2: { decision: "upcoming", editedByHuman: false },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  next.planningTick = 4;

  if (phase === "awaiting_step_1") {
    next.step1Saved = null;
    next.step3Saved = null;
    next.elapsedSeconds = 4.8;
    next.decisions = {
      1: { decision: "pending", editedByHuman: false },
      2: { decision: "upcoming", editedByHuman: false },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  const saved1 = prev.step1Saved ?? {
    zhangHours: 10.0,
    liHours: 9.5,
    editReason: "结合冷链仓交接记录，扣除 1 小时非计薪跨夜休整",
  };
  const edited1 = Math.abs(saved1.liHours - DEFAULT_STEP1_PARAMS.liHours) > 0.01;
  next.step1Saved = saved1;
  next.step1Params = { ...saved1 };

  if (phase === "resuming_after_1") {
    next.elapsedSeconds = 6.2;
    next.decisions = {
      1: {
        decision: edited1 ? "edited_approved" : "approved",
        decidedAt: "16:46:12",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-401",
        decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
        editedByHuman: edited1,
      },
      2: { decision: "upcoming", editedByHuman: false },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  if (phase === "awaiting_step_2") {
    next.step3Saved = null;
    next.elapsedSeconds = 7.4;
    next.decisions = {
      1: {
        decision: edited1 ? "edited_approved" : "approved",
        decidedAt: "16:46:12",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-401",
        decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
        editedByHuman: edited1,
      },
      2: { decision: "pending", editedByHuman: false },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  if (phase === "rejected_midway") {
    next.rejectedAtStep = 2;
    next.rejectedReason = "用工企业暂未确认当晚临时补贴预算，先保留已补录工时，暂停发起结算调账";
    next.elapsedSeconds = 7.4;
    next.decisions = {
      1: {
        decision: edited1 ? "edited_approved" : "approved",
        decidedAt: "16:46:12",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-401",
        decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
        editedByHuman: edited1,
      },
      2: {
        decision: "rejected",
        decidedAt: "16:47:03",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-402",
        decisionNote: next.rejectedReason,
        editedByHuman: false,
      },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  if (phase === "stale_conflict") {
    next.staleAtStep = 2;
    next.elapsedSeconds = 7.4;
    next.decisions = {
      1: {
        decision: edited1 ? "edited_approved" : "approved",
        decidedAt: "16:46:12",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-401",
        decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
        editedByHuman: edited1,
      },
      2: {
        decision: "stale_rejected",
        decidedAt: "16:47:20",
        decidedBy: "系统事务复核",
        auditEventId: "AE-20261119-403",
        decisionNote: "提交落库前同事务复核失败：结算批次 SB-202611-W3 版本已由 v4 变更为 v5（财务已锁账），已确定性拒执并保留第 1 步事实。",
        editedByHuman: false,
      },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  if (phase === "resuming_after_2") {
    next.elapsedSeconds = 9.1;
    next.decisions = {
      1: {
        decision: edited1 ? "edited_approved" : "approved",
        decidedAt: "16:46:12",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-401",
        decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
        editedByHuman: edited1,
      },
      2: {
        decision: "approved",
        decidedAt: "16:46:55",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-402",
        decisionNote: "按人工锚定工时重算差额无误，准予调账",
        editedByHuman: false,
      },
      3: { decision: "upcoming", editedByHuman: false },
    };
    return next;
  }

  const defaultMsg = buildDefaultStep3Message(saved1.liHours, prev.simulatePartialTimeout);
  next.step3Params = {
    replyMessage: defaultMsg,
    editReason: prev.step3Params.editReason,
  };

  if (phase === "awaiting_step_3") {
    next.elapsedSeconds = 10.6;
    next.decisions = {
      1: {
        decision: edited1 ? "edited_approved" : "approved",
        decidedAt: "16:46:12",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-401",
        decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
        editedByHuman: edited1,
      },
      2: {
        decision: "approved",
        decidedAt: "16:46:55",
        decidedBy: "林知夏（风控审核员）",
        auditEventId: "AE-20261119-402",
        decisionNote: "按人工锚定工时重算差额无误，准予调账",
        editedByHuman: false,
      },
      3: { decision: "pending", editedByHuman: false },
    };
    return next;
  }

  // completed
  const saved3 = prev.step3Saved ?? { replyMessage: defaultMsg, editReason: "" };
  next.step3Saved = saved3;
  next.elapsedSeconds = 11.4;
  next.decisions = {
    1: {
      decision: edited1 ? "edited_approved" : "approved",
      decidedAt: "16:46:12",
      decidedBy: "林知夏（风控审核员）",
      auditEventId: "AE-20261119-401",
      decisionNote: edited1 ? saved1.editReason : "按核定轨迹确认补录",
      editedByHuman: edited1,
    },
    2: {
      decision: "approved",
      decidedAt: "16:46:55",
      decidedBy: "林知夏（风控审核员）",
      auditEventId: "AE-20261119-402",
      decisionNote: "按人工锚定工时重算差额无误，准予调账",
      editedByHuman: false,
    },
    3: {
      decision: saved3.editReason ? "edited_approved" : "approved",
      decidedAt: "16:47:41",
      decidedBy: "林知夏（风控审核员）",
      auditEventId: "AE-20261119-404",
      decisionNote: saved3.editReason || "已附 AI 标识并正式发送存证",
      editedByHuman: Boolean(saved3.editReason),
    },
  };
  return next;
}

/** 根据当前状态派生 4 路 1 层纯只读并行子核查明细。 */
export function deriveSubVerifiers(state: PrototypeState): SubVerifierItem[] {
  const tick = state.planningTick;
  const isRunning = state.phase === "planning_running";
  const partial = state.simulatePartialTimeout;

  const statusFor = (threshold: number, canTimeout = false): SubVerifierStatus => {
    if (!isRunning) {
      return canTimeout && partial ? "timeout" : "done";
    }
    if (tick >= threshold) {
      return canTimeout && partial ? "timeout" : "done";
    }
    return "running";
  };

  return [
    {
      id: "sub-zhang",
      target: "零工 · 张伟",
      scopeLabel: "仅绑定 worker_id=W-1042（只读）",
      status: statusFor(1),
      durationSec: 1.4,
      toolsSummary: "班次记录查询 · 结算明细查询",
      citationCount: 2,
      finding: "11-18 夜班入仓 21:54，缺失离仓签退，出库扫描最后记录 08:02，建议核定 10.0h。",
    },
    {
      id: "sub-li",
      target: "零工 · 李娜",
      scopeLabel: "仅绑定 worker_id=W-1089（只读）",
      status: statusFor(2),
      durationSec: 1.8,
      toolsSummary: "班次记录查询 · 结算明细查询",
      citationCount: 2,
      finding: "11-18 夜班入仓 21:50，冷库温控日志尾迹至 08:25，原始建议核定 10.5h（含跨夜休整待确认）。",
    },
    {
      id: "sub-wang",
      target: "零工 · 王强",
      scopeLabel: "仅绑定 worker_id=W-1103（只读）",
      status: statusFor(4, true),
      durationSec: partial ? 8.0 : 1.6,
      toolsSummary: partial ? "班次记录查询（门禁拉取超时）" : "班次记录查询 · 结算明细查询",
      citationCount: partial ? 0 : 1,
      finding: partial
        ? "未取得有效签退佐证，已隔离异常且未影响其余 3 路成功分支。"
        : "已核对 11-18 当班打卡完整（8.0h），实发金额无误，无需补差。",
      errorNote: partial
        ? "用工站点门禁接口 8.0s 超时 · 未核查范围：王强 11-18 签退轨迹（已触发 Fail-Closed，禁止自动闭环）"
        : undefined,
    },
    {
      id: "sub-rule",
      target: "上海夜班合规规则",
      scopeLabel: "仅绑定 city=shanghai（只读）",
      status: statusFor(3),
      durationSec: 0.9,
      toolsSummary: "合规规则检索 · 结算批次核验",
      citationCount: 2,
      finding: "命中沪劳规-2026-09：跨夜连续作业满 8h 后每满 1h 按 1.5 倍计发加班费，夜班津贴 ¥28/班。",
    },
  ];
}

/** 根据当前状态派生显式计划步骤（支持动态 Replan 标记）。 */
export function derivePlanSteps(state: PrototypeState): PlanStepItem[] {
  const isPlanning = state.phase === "planning_running";
  const hasStep1Done = ["resuming_after_1", "awaiting_step_2", "resuming_after_2", "awaiting_step_3", "completed", "rejected_midway", "stale_conflict"].includes(state.phase);
  const hasStep2Done = ["resuming_after_2", "awaiting_step_3", "completed"].includes(state.phase);
  const isRejectedOrStale = state.phase === "rejected_midway" || state.phase === "stale_conflict";
  const liHours = state.step1Saved?.liHours ?? state.step1Params.liHours;
  const edited1 = state.decisions[1].editedByHuman;

  return [
    {
      id: "plan-1",
      order: 1,
      title: "并行核查 3 名零工班次记录与上海夜班合规规则（1 层只读）",
      status: isPlanning ? "running" : "done",
      replannedNote: !isPlanning && state.simulatePartialTimeout
        ? "动态调整：王强分支超时，收敛为仅对张伟、李娜发起受控写处置，王强转入人工复核。"
        : undefined,
    },
    {
      id: "plan-2",
      order: 2,
      title: "发起第 1 步人工审批：补录张伟与李娜 11-18 核定工时",
      status: isPlanning
        ? "upcoming"
        : state.phase === "awaiting_step_1"
          ? "waiting_hitl"
          : "done",
    },
    {
      id: "plan-3",
      order: 3,
      title: "按实际落库工时重算并提交结算明细差额调账",
      status: state.phase === "resuming_after_1"
        ? "running"
        : state.phase === "awaiting_step_2"
          ? "waiting_hitl"
          : hasStep2Done
            ? "done"
            : isRejectedOrStale
              ? "stopped"
              : "upcoming",
      replannedNote: hasStep1Done && edited1
        ? `动态调整：已强锚定人工改定工时（李娜 ${liHours.toFixed(1)}h），按实重新核算差额。`
        : undefined,
    },
    {
      id: "plan-4",
      order: 4,
      title: "生成带 AI 标识的对外答复并归档审计事件",
      status: state.phase === "resuming_after_2"
        ? "running"
        : state.phase === "awaiting_step_3"
          ? "waiting_hitl"
          : state.phase === "completed"
            ? "done"
            : isRejectedOrStale
              ? "stopped"
              : "upcoming",
    },
  ];
}

/** 按 (sourceType, refId) 确定性去重后的证据引证集合。 */
export function deriveEvidences(state: PrototypeState): PrototypeEvidenceItem[] {
  const base: PrototypeEvidenceItem[] = [
    {
      id: "ev-1",
      sourceType: "班次记录",
      refId: "SR-20261118-Z1",
      title: "张伟 · 青浦冷链仓夜班入仓与扫描记录",
      detail: "入仓 21:54，无正式签退；WMS 出库扫描最后时间 08:02，净作业约 10.0h。",
      fromBranch: "零工 · 张伟",
    },
    {
      id: "ev-2",
      sourceType: "结算明细",
      refId: "PI-202611-Z1",
      title: "张伟 · 11 月第 3 周结算明细",
      detail: "系统暂按 8.0h 预结 ¥192.00，缺 2.0h 加班费与夜班补贴，预估差额 +¥186.00。",
      fromBranch: "零工 · 张伟",
    },
    {
      id: "ev-3",
      sourceType: "班次记录",
      refId: "SR-20261118-L1",
      title: "李娜 · 青浦冷链仓温控与入仓日志",
      detail: "入仓 21:50，温控巡检尾迹 08:25；跨夜 02:30–03:30 存在休整记录需人工复核。",
      fromBranch: "零工 · 李娜",
    },
    {
      id: "ev-4",
      sourceType: "结算明细",
      refId: "PI-202611-L1",
      title: "李娜 · 11 月第 3 周结算明细",
      detail: "系统暂按 8.0h 预结 ¥192.00，待核定工时回填后联动核算最终差额。",
      fromBranch: "零工 · 李娜",
    },
    {
      id: "ev-5",
      sourceType: "结算批次",
      refId: "SB-202611-W3",
      title: "青浦冷链仓 11 月第 3 周结算批次（v4）",
      detail: "当前处于「待复核」态，允许追加差额调账；若财务先行锁账则自动触发陈旧状态冲突拒执。",
      fromBranch: "上海夜班合规规则",
    },
    {
      id: "ev-6",
      sourceType: "合规规则",
      refId: "CR-SH-2026-09",
      title: "上海灵活用工跨夜作业与补贴核定指引",
      detail: "跨夜连续作业超 8h 部分须按 1.5 倍核定，夜班津贴 ¥28/班，高风险争议须经风控审核员审裁。",
      fromBranch: "上海夜班合规规则",
    },
  ];
  if (!state.simulatePartialTimeout) {
    base.push({
      id: "ev-7",
      sourceType: "班次记录",
      refId: "SR-20261118-W1",
      title: "王强 · 青浦冷链仓完整打卡记录",
      detail: "入仓 22:01，离仓 06:04，核定 8.0h 已全额计薪。",
      fromBranch: "零工 · 王强",
    });
  }
  return base;
}

/** 派生 3 步串行拟议动作审批链。 */
export function deriveProposals(state: PrototypeState): ProposalItem[] {
  const saved1 = state.step1Saved ?? state.step1Params;
  const liHoursActual = saved1.liHours;
  const liAdjActual = calcLiAdjustment(liHoursActual);
  const liAdjOriginal = calcLiAdjustment(DEFAULT_STEP1_PARAMS.liHours);
  const edited1 = state.decisions[1].editedByHuman;

  const saved3 = state.step3Saved ?? state.step3Params;
  const defaultMsg = buildDefaultStep3Message(liHoursActual, state.simulatePartialTimeout);
  const edited3 = state.decisions[3].editedByHuman;

  return [
    {
      step: 1,
      key: "backfill_shift",
      title: "补录 11-18 夜班核定工时",
      shortTitle: "补录班次工时",
      riskLabel: "中风险 · 受控写",
      riskLevel: "medium",
      requiredRole: "风控审核员",
      continueReasoning: true,
      decision: state.decisions[1].decision,
      ttlLabel: "挂起有效 71 小时 42 分",
      decidedAt: state.decisions[1].decidedAt,
      decidedBy: state.decisions[1].decidedBy,
      auditEventId: state.decisions[1].auditEventId,
      decisionNote: state.decisions[1].decisionNote,
      editedByHuman: edited1,
      diffLines: [
        { field: "张伟核定工时", original: "10.0h", actual: `${saved1.zhangHours.toFixed(1)}h` },
        { field: "李娜核定工时", original: "10.5h", actual: `${liHoursActual.toFixed(1)}h` },
      ],
    },
    {
      step: 2,
      key: "adjust_payout",
      title: "提交结算明细差额调账",
      shortTitle: "结算差额调账",
      riskLabel: "高风险 · 资金变更",
      riskLevel: "high",
      requiredRole: "风控审核员",
      continueReasoning: true,
      decision: state.decisions[2].decision,
      ttlLabel: "挂起有效 71 小时 38 分",
      decidedAt: state.decisions[2].decidedAt,
      decidedBy: state.decisions[2].decidedBy,
      auditEventId: state.decisions[2].auditEventId,
      decisionNote: state.decisions[2].decisionNote,
      staleConflictReason: state.phase === "stale_conflict"
        ? "结算批次 SB-202611-W3 版本已由 v4 变更为 v5（财务已完成锁账），同事务前置校验未通过，系统已确定性拒执。前序第 1 步补录工时事实原样保留。"
        : undefined,
      editedByHuman: false,
      diffLines: [
        { field: "张伟补发差额", original: `+¥${ZHANG_ADJUSTMENT.toFixed(2)}`, actual: `+¥${ZHANG_ADJUSTMENT.toFixed(2)}` },
        {
          field: "李娜补发差额",
          original: `+¥${liAdjOriginal.toFixed(2)}`,
          actual: `+¥${liAdjActual.toFixed(2)}${edited1 ? "（按人工改定工时联动重算）" : ""}`,
        },
        {
          field: "合计调账金额",
          original: `+¥${(ZHANG_ADJUSTMENT + liAdjOriginal).toFixed(2)}`,
          actual: `+¥${(ZHANG_ADJUSTMENT + liAdjActual).toFixed(2)}`,
        },
      ],
    },
    {
      step: 3,
      key: "send_outbound",
      title: "发送正式对外答复（附 AI 标识）",
      shortTitle: "发送对外答复",
      riskLabel: "高风险 · 对外发声",
      riskLevel: "high",
      requiredRole: "风控审核员",
      continueReasoning: false,
      decision: state.decisions[3].decision,
      ttlLabel: "挂起有效 71 小时 35 分",
      decidedAt: state.decisions[3].decidedAt,
      decidedBy: state.decisions[3].decidedBy,
      auditEventId: state.decisions[3].auditEventId,
      decisionNote: state.decisions[3].decisionNote,
      editedByHuman: edited3,
      diffLines: [
        {
          field: "答复对象",
          original: "张伟、李娜（2 人）",
          actual: "张伟、李娜（2 人）",
        },
        {
          field: "正文摘要",
          original: defaultMsg.slice(0, 32) + "…",
          actual: saved3.replyMessage.slice(0, 32) + "…",
        },
      ],
    },
  ];
}

export function getPhaseBadgeText(state: PrototypeState): string {
  switch (state.phase) {
    case "planning_running":
      return "正在并行核查";
    case "awaiting_step_1":
      return "待审批 1/3 · 补录工时";
    case "resuming_after_1":
      return "已批准第 1 步 · 续跑重算中";
    case "awaiting_step_2":
      return "待审批 2/3 · 结算调账";
    case "resuming_after_2":
      return "已批准第 2 步 · 生成答复中";
    case "awaiting_step_3":
      return "待审批 3/3 · 对外答复";
    case "completed":
      return "已全部闭环（3/3）";
    case "rejected_midway":
      return "第 2 步已驳回 · 前序保留";
    case "stale_conflict":
      return "第 2 步冲突拒执 · 前序保留";
  }
}

export function getDecisionLabel(decision: ProposalDecision): string {
  switch (decision) {
    case "upcoming":
      return "待触发";
    case "pending":
      return "待你拍板";
    case "approved":
      return "已批准执行";
    case "edited_approved":
      return "已改参批准";
    case "rejected":
      return "已驳回终结";
    case "stale_rejected":
      return "状态冲突拒执";
  }
}
