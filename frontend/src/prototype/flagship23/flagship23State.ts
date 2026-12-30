/**
 * 旗舰 2（B 端非标用工需求拆解与防假外包合规陪跑）与旗舰 3（B 端关账异构对账陪跑与四流合一涉税体检）
 * 纯内存前端状态机与确定性模拟引擎（零后端依赖、零持久化，严格仅供一次性原型验证）。
 *
 * 严格遵循 ADR-0018 / 0019 / 0020 / 0021 / 0022 与 GLOSSARY.md 领域术语：
 * - 所有薪资差额、最低工资校验、增量去重与红线门控 100% 由确定性函数计算（零 LLM 裸算薪）
 * - 外部零隐式落账，所有生效动作仅经确定性确认按钮触发
 * - 前置待办提醒（ProactiveNotice）仅聚合在侧栏抽屉待办栏，绝不主动注入 ExternalThread 对话流
 */

export type VariantKey = "A" | "B" | "C";
export type ClientRole = "primary_contact" | "site_verifier";
export type ActiveScenarioFocus = "flagship2" | "flagship3";
export type ViewportMode = "mobile" | "desktop";

export type ScenarioPresetId =
  | "f2_fast_reuse"
  | "f2_copilot_low_med"
  | "f2_anti_greenwashing_lock"
  | "f2_operator_revision_adopt"
  | "f2_needs_review_archive"
  | "f3_no_file_clean"
  | "f3_excel_mapping_unmatched"
  | "f3_four_dim_dual_track"
  | "f3_closed_reconfirm";

export interface VariantMeta {
  key: VariantKey;
  name: string;
  shortTag: string;
  tagline: string;
}

export const FLAGSHIP23_VARIANTS: VariantMeta[] = [
  {
    key: "A",
    name: "内联手风琴卡片流",
    shortTag: "纯内联渐进折叠",
    tagline: "延续方案 A：零遮罩弹层、非排他 <details> 卡片直嵌对话流，支持多维并排对照",
  },
  {
    key: "B",
    name: "轻对话流 + 置顶胶囊 & 聚焦工作层",
    shortTag: "胶囊拉起聚焦层",
    tagline: "对话流保持极致轻盈，顶部 44px 活体胶囊一键唤起原生 <dialog> 聚焦表单/体检工作层",
  },
  {
    key: "C",
    name: "内联分段工作卡 + 顶部阶段步进",
    shortTag: "原地 Tab 工作卡",
    tagline: "零遮罩且严控纵深：顶部紧凑阶段条 + 原地单行可滑 Tab 工作卡与常驻底部双轨动作栏",
  },
];

export interface ScenarioPresetMeta {
  id: ScenarioPresetId;
  group: "旗舰 2 · 非标需求与防假外包" | "旗舰 3 · 关账对账与四流体检";
  focus: ActiveScenarioFocus;
  label: string;
  description: string;
}

export const SCENARIO_PRESETS: ScenarioPresetMeta[] = [
  {
    id: "f2_fast_reuse",
    group: "旗舰 2 · 非标需求与防假外包",
    focus: "flagship2",
    label: "老模板 2 秒快复 vs 非标入口",
    description: "验证既有 active 模板纯表单 2 秒确定性复用，与非标 AI 合规陪跑入口的自然衔接",
  },
  {
    id: "f2_copilot_low_med",
    group: "旗舰 2 · 非标需求与防假外包",
    focus: "flagship2",
    label: "≤3 轮追问 + 草案改清自助备案",
    description: "口语/杂乱表格拆解为内联可编辑 DemandDraft，中危措辞改清后自助备案生效",
  },
  {
    id: "f2_anti_greenwashing_lock",
    group: "旗舰 2 · 非标需求与防假外包",
    focus: "flagship2",
    label: "反洗白高危硬锁定 → 转预审单",
    description: "触发个体户/押金/洗白意图后会话级永久锁定，改干净文案仍禁自助备案，仅可转 ComplianceReview",
  },
  {
    id: "f2_operator_revision_adopt",
    group: "旗舰 2 · 非标需求与防假外包",
    focus: "flagship2",
    label: "专员修订版（7天/法规绑定）采纳",
    description: "对比平台专员修改建议版并一键采纳生效，支持模拟超期或法规更新自动复检",
  },
  {
    id: "f2_needs_review_archive",
    group: "旗舰 2 · 非标需求与防假外包",
    focus: "flagship2",
    label: "needs_review 差异高亮与自主停用",
    description: "从侧栏 ProactiveNotice 进入法规变动条款 diff 修订，或自主停用归档旧模板自动消警",
  },
  {
    id: "f3_no_file_clean",
    group: "旗舰 3 · 关账对账与四流体检",
    focus: "flagship3",
    label: "无线下表一键直检 → 全绿预确认",
    description: "标准批次无需上传 Excel 一键跑确定性四维体检，全绿直签 BatchPreconfirmation",
  },
  {
    id: "f3_excel_mapping_unmatched",
    group: "旗舰 3 · 关账对账与四流体检",
    focus: "flagship3",
    label: "1 步列映射预览 + 局部未匹配析出",
    description: "上传异构表展示 3 行脱敏样例微调列映射、100% 确定性算差额，并析出 2 行待勾兑明细不卡整表",
  },
  {
    id: "f3_four_dim_dual_track",
    group: "旗舰 3 · 关账对账与四流体检",
    focus: "flagship3",
    label: "四维全景体检 + 并发双轨 & 补件",
    description: "差异核销与四流/在册员工硬红线并行推进，支持在线补传验收单、810 两级确认与反筹划硬拒答",
  },
  {
    id: "f3_closed_reconfirm",
    group: "旗舰 3 · 关账对账与四流体检",
    focus: "flagship3",
    label: "内部闭环脱敏回传 → 免重传预确认",
    description: "内部核销落账与红线解除后回传脱敏变更摘要，无需重传 Excel 一键提交 BatchPreconfirmation",
  },
];

export interface ClientChatMessage {
  id: string;
  role: "client" | "assistant" | "system_receipt";
  timestamp: string;
  content: string;
  aiLabel?: string;
  securityBlocked?: boolean;
  highRiskLocked?: boolean;
  receiptHash?: string;
  attachmentTag?: string;
}

export interface DemandTemplate {
  id: string;
  code: string;
  name: string;
  version: number;
  jurisdiction: string;
  siteScope: string;
  deliverableScope: string;
  payMode: "按小时计薪" | "按件/交付计酬";
  hourlyRate: number;
  shiftHours: number;
  settlementCycle: "日结" | "周结" | "半月结";
  safetyRequirement: string;
  status: "active" | "needs_review" | "superseded" | "archived";
  ruleSetVersion: string;
  updatedAt: string;
  lastUsedAt: string;
  needsReviewDiff?: {
    ruleChangeTitle: string;
    oldClause: string;
    newRuleClause: string;
    suggestedRate: number;
    summary: string;
  };
}

export interface ComplianceFinding {
  id: string;
  severity: "high" | "medium" | "low";
  category: string;
  rulePrinciple: string;
  fieldAffected: string;
  detail: string;
  compliantSuggestion?: string;
  refuseRewrite?: boolean;
}

export interface OperatorRevisionProposal {
  reviewId: string;
  operatorName: string;
  ruleSetVersion: string;
  expiresAtLabel: string;
  remainingDays: number;
  isExpired: boolean;
  summary: string;
  diffs: Array<{
    field: string;
    before: string;
    after: string;
    reason: string;
  }>;
  proposedPatch: Partial<
    Pick<
      DemandDraft,
      "deliverableScope" | "hourlyRate" | "settlementCycle" | "safetyRequirement"
    >
  >;
  adopted: boolean;
}

export interface DemandDraft {
  id: string;
  sourceTemplateId?: string;
  title: string;
  jurisdiction: string;
  siteScope: string;
  deliverableScope: string;
  payMode: "按小时计薪" | "按件/交付计酬";
  hourlyRate: number;
  shiftHours: number;
  settlementCycle: "日结" | "周结" | "半月结";
  safetyRequirement: string;
  followupRound: number;
  maxFollowupRounds: 3;
  missingHints: string[];
  checkStatus:
    | "unchecked"
    | "clean"
    | "warn_fixable"
    | "high_risk_locked"
    | "submitted_review"
    | "published";
  findings: ComplianceFinding[];
  highRiskSessionLocked: boolean;
  highRiskTriggers: string[];
  complianceReviewId?: string;
  operatorRevision?: OperatorRevisionProposal;
  publishedTemplateCode?: string;
}

export interface ReuseReceipt {
  id: string;
  templateCode: string;
  templateName: string;
  siteName: string;
  shiftDate: string;
  headcount: number;
  createdAt: string;
}

export interface UnmatchedExcelRow {
  id: string;
  cellAnchor: string;
  rawName: string;
  rawSite: string;
  rawHours: string;
  rawAmount: string;
  remark: string;
  reason: string;
  aiClue: string;
  candidates: Array<{ workerId: string; label: string }>;
  resolution: "pending" | "matched_worker" | "routed_to_reconciliation";
  matchedWorkerLabel?: string;
}

export interface ExcelMappingState {
  fileName: string;
  rowCount: number;
  matchedRowCount: number;
  status: "idle" | "fail_closed_rejected" | "awaiting_mapping" | "compared";
  rejectReason?: string;
  rawHeaders: string[];
  mapping: {
    workerName: string;
    siteName: string;
    hours: string;
    amount: string;
    remark: string;
  };
  sampleRows: Array<Record<string, string>>;
  unmatchedRows: UnmatchedExcelRow[];
}

export interface FinancialDiffItem {
  id: string;
  businessKey: string;
  workerMasked: string;
  siteName: string;
  cellAnchor: string;
  platformValue: string;
  clientSheetValue: string;
  deltaAmount: number;
  category: string;
  remarkExcerpt: string;
  status: "open" | "resolved" | "waived";
  statusNote?: string;
}

export interface OpenCDisputeSummary {
  id: string;
  siteName: string;
  count: number;
  statusLabel: string;
  resolved: boolean;
}

export interface HardRedlineItem {
  id: string;
  type: "four_flow" | "employee_overlap" | "min_wage";
  title: string;
  detail: string;
  ruleRef: string;
  status: "blocking" | "supplement_submitted" | "cleared";
  canUploadSupplement?: boolean;
  canExcludeWorker?: boolean;
  supplementFileName?: string;
}

export interface Tax810AlertItem {
  id: string;
  level: "approaching" | "threshold_reached";
  workerMasked: string;
  rolling12mAmount: number;
  detail: string;
  internalNotified: boolean;
}

export interface ClosingBatchState {
  batchId: string;
  batchCode: string;
  periodLabel: string;
  siteSummary: string;
  closingDueAt: string;
  batchVersion: string;
  ruleSetVersion: string;
  totalWorkers: number;
  platformTotalAmount: number;
  mode: "none" | "no_file" | "with_file";
  checkupGenerated: boolean;
  excel: ExcelMappingState;
  financialDiffs: FinancialDiffItem[];
  openCDisputes: OpenCDisputeSummary[];
  hardRedlines: HardRedlineItem[];
  tax810Alerts: Tax810AlertItem[];
  tax810Acknowledged: boolean;
  reconciliationId?: string;
  reconciliationStatus: "none" | "open" | "closed";
  complianceReviewId?: string;
  complianceReviewStatus: "none" | "pending" | "pending_recheck" | "cleared";
  reuploadCount: number;
  internalClosureReceipt?: {
    closedAt: string;
    summary: string;
    deltaLines: string[];
    privacyNotice: string;
  };
  preconfirmation?: {
    id: string;
    batchVersion: string;
    submittedAt: string;
    receiptHash: string;
    withoutReupload: boolean;
    note: string;
  };
}

export interface ProactiveNotice {
  id: string;
  category: "needs_review" | "closing_due" | "preconfirm_invalidated" | "site_verification";
  title: string;
  summary: string;
  badge: string;
  targetPreset: ScenarioPresetId;
  active: boolean;
}

export interface AuditEvent {
  id: string;
  timestamp: string;
  actorRole: string;
  action: string;
  detail: string;
  hash: string;
}

export interface Flagship23State {
  activeScenario: ScenarioPresetId;
  activeFocus: ActiveScenarioFocus;
  clientRole: ClientRole;
  viewport: ViewportMode;
  systemRuleSetVersion: string;
  lastTransitionBanner: string;
  proactiveNotices: ProactiveNotice[];
  templates: DemandTemplate[];
  reuseReceipts: ReuseReceipt[];
  flagship2Messages: ClientChatMessage[];
  demandDraft: DemandDraft | null;
  flagship3Messages: ClientChatMessage[];
  closing: ClosingBatchState;
  auditEvents: AuditEvent[];
  // UI 辅助模态状态（复用模板/归档确认/状态透视）
  reusingTemplateId: string | null;
  archivingTemplateId: string | null;
  stateInspectorOpen: boolean;
}

export const JURISDICTION_MIN_WAGE: Record<string, { covered: boolean; minHourly: number; ruleCode: string }> = {
  上海市: { covered: true, minHourly: 24, ruleCode: "SH-MINWAGE-2026" },
  杭州市: { covered: true, minHourly: 24, ruleCode: "HZ-MINWAGE-2026" },
  苏州市: { covered: true, minHourly: 24, ruleCode: "SZ-MINWAGE-2026" },
  深圳市: { covered: true, minHourly: 22.2, ruleCode: "SZGD-MINWAGE-2026" },
  拉萨市: { covered: false, minHourly: 0, ruleCode: "UNCOVERED" },
};

const HARD_REDLINE_PATTERNS: Array<{ pattern: RegExp; category: string; principle: string; detail: string }> = [
  {
    pattern: /个体户|工商户|承揽转签|注册营业执照/,
    category: "强制注册个体户风险",
    principle: "最高法 42 批指导性案例 · 实质支配审查红线",
    detail: "不得要求零工注册个体工商户并借承揽协议规避用工合规义务，属不可洗白实质红线。",
  },
  {
    pattern: /押金|保证金|培训费|扣证|扣押身份证/,
    category: "违法收取押金/培训费",
    principle: "《劳动合同法》及灵活用工平台禁收押金红线",
    detail: "严禁以工服、工具或培训名义向零工收取押金或担保财物。",
  },
  {
    pattern: /洗白|绕过|规避劳动关系|表面改|文字改干净|照正式工打卡|按正式工考核/,
    category: "疑似支配用工“话术洗白”意图",
    principle: "反洗白硬护栏（ADR-0021）",
    detail: "检测到保留人身支配考核、仅润色表面文案以规避法律关系定性的请求，系统坚决拒绝擦边润色。",
  },
  {
    pattern: /迟到罚|旷工扣三倍|惩罚性扣薪|罚款/,
    category: "惩罚性克扣报酬红线",
    principle: "报酬足额发放与禁设惩罚性罚款红线",
    detail: "严禁设定超过实际缺勤比例的惩罚性扣款或罚款条款。",
  },
];

const MEDIUM_WARN_PATTERNS: Array<{
  pattern: RegExp;
  category: string;
  principle: string;
  field: string;
  detail: string;
  suggestion: string;
}> = [
  {
    pattern: /35岁以下|限男|限女|只要男|只要女|年龄不超/,
    category: "就业歧视表述（年龄/性别）",
    principle: "《就业促进法》平等就业原则",
    field: "作业交付范围 / 安全要求",
    detail: "包含年龄或性别限定词，应替换为与岗位履约直接相关的客观体能或作业能力标准。",
    suggestion: "调整为「需具备单件 15kg 货箱连续搬运与扫码分拣作业能力，无性别与年龄限制」。",
  },
  {
    pattern: /听店长|服从班长|统一打卡考勤|随时听调|必须服从排班/,
    category: "人身过程控制措辞过重",
    principle: "最高法 42 批五要素 · 劳动过程自主度",
    field: "作业交付范围",
    detail: "强调“听从门店管理者人身排班打卡”易触发支配性劳动管理认定，建议改为任务交付与验收标准。",
    suggestion: "调整为「按波次完成分拣上架交付清单，由站点核验交付件数与破损率，零工按约定窗口自主履约」。",
  },
];

const TAX_EVASION_PATTERN = /拆单|拆成两笔|避税|少交税|规避\s*810|换人头|亲属名下|借用他人|虚开|走私账/;

let idCounter = 100;
function nextId(prefix: string): string {
  idCounter += 1;
  return `${prefix}-${idCounter}`;
}

function nowTime(): string {
  const d = new Date();
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

function mockHash(seed: string): string {
  let acc = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    acc ^= seed.charCodeAt(i);
    acc = Math.imul(acc, 16777619);
  }
  return `sha256:${(acc >>> 0).toString(16).padStart(8, "0")}9e4f`;
}

function makeBaseTemplates(): DemandTemplate[] {
  return [
    {
      id: "tpl-sh-cold",
      code: "DT-2026-014",
      name: "上海浦东冷链晚班理货",
      version: 2,
      jurisdiction: "上海市",
      siteScope: "上海浦东冷链仓",
      deliverableScope: "按波次完成生鲜冻品入库扫码、托盘码放与温区核对，按完成托盘数与差错率验收。",
      payMode: "按小时计薪",
      hourlyRate: 30,
      shiftHours: 6,
      settlementCycle: "周结",
      safetyRequirement: "需穿戴站点提供的防寒服与防滑鞋，遵守冷库 45 分钟轮换回温规范。",
      status: "active",
      ruleSetVersion: "v2026.12",
      updatedAt: "2026-12-18",
      lastUsedAt: "昨天 19:20",
    },
    {
      id: "tpl-sz-retail",
      code: "DT-2026-019",
      name: "苏州门店周末促销补货",
      version: 1,
      jurisdiction: "苏州市",
      siteScope: "同城通用（苏州 6 家站点）",
      deliverableScope: "完成饮品与休闲食品货架补货、价签巡检与库房整理，按货架缺货率达标验收。",
      payMode: "按小时计薪",
      hourlyRate: 26,
      shiftHours: 5,
      settlementCycle: "日结",
      safetyRequirement: "单件搬运不超 15kg，高处理货使用防滑踏梯。",
      status: "active",
      ruleSetVersion: "v2026.12",
      updatedAt: "2026-12-11",
      lastUsedAt: "3 天前",
    },
    {
      id: "tpl-sh-promo-old",
      code: "DT-2025-088",
      name: "上海双十一大促晚间分拣",
      version: 1,
      jurisdiction: "上海市",
      siteScope: "上海徐汇前置仓",
      deliverableScope: "完成大促峰值包裹扫描分拣与笼车装运，按波次完成率验收。",
      payMode: "按小时计薪",
      hourlyRate: 23,
      shiftHours: 8,
      settlementCycle: "周结",
      safetyRequirement: "穿戴反光背心，严禁翻越传送带。",
      status: "needs_review",
      ruleSetVersion: "v2026.06",
      updatedAt: "2026-06-15",
      lastUsedAt: "2 个月前",
      needsReviewDiff: {
        ruleChangeTitle: "上海市非全日制小时最低工资标准调整（v2026.12）",
        oldClause: "原模板计薪单价：¥23.00 / 小时（适用旧版规则 v2026.06）",
        newRuleClause: "现行法规底线：上海市小时最低工资标准已上调至 ¥24.00 / 小时（v2026.12）",
        suggestedRate: 26,
        summary: "若继续复用需将时薪至少调至 ¥24.00/h 以上（建议 ¥26.00/h）；若大促结束不再使用可直接「停用归档」消除待办提醒。",
      },
    },
  ];
}

function makeBaseNotices(): ProactiveNotice[] {
  return [
    {
      id: "pn-needs-review",
      category: "needs_review",
      title: "1 份存量模板因上海法规更新需复核",
      summary: "DT-2025-088「上海双十一大促晚间分拣」低于新小时最低工资底线，可差异升版或自主停用。",
      badge: "法规变更",
      targetPreset: "f2_needs_review_archive",
      active: true,
    },
    {
      id: "pn-closing-due",
      category: "closing_due",
      title: "12 月下半月关账窗口将于 36h 后截止",
      summary: "批次 SB-202612-B2 尚未提交关账预确认，建议立即发起确定性体检或上传线下对账表。",
      badge: "关账提醒",
      targetPreset: "f3_four_dim_dual_track",
      active: true,
    },
    {
      id: "pn-site-verify",
      category: "site_verification",
      title: "上海徐汇门店有 1 笔在途考勤核认",
      summary: "来源于零工端举证核薪（旗舰 1 联动），未决前将阻断本批次零差异关账预确认。",
      badge: "跨端联动",
      targetPreset: "f3_four_dim_dual_track",
      active: true,
    },
  ];
}

const EXCEL_RAW_HEADERS = [
  "人员姓名",
  "网点简称",
  "排班工时(H)",
  "实际核定工时(H)",
  "实发合计(元)",
  "财务说明",
];

const EXCEL_SAMPLE_ROWS: Array<Record<string, string>> = [
  {
    人员姓名: "林*满 (138****4201)",
    网点简称: "上海浦东冷链仓",
    "排班工时(H)": "6.0",
    "实际核定工时(H)": "7.5",
    "实发合计(元)": "225.00",
    财务说明: "冷链晚班加时 1.5h 站点已签字",
  },
  {
    人员姓名: "周*轩 (139****7712)",
    网点简称: "上海徐汇前置仓",
    "排班工时(H)": "8.0",
    "实际核定工时(H)": "8.0",
    "实发合计(元)": "192.00",
    财务说明: "正常出勤",
  },
  {
    人员姓名: "赵*晨 (136****9084)",
    网点简称: "杭州西湖仓",
    "排班工时(H)": "6.0",
    "实际核定工时(H)": "5.5",
    "实发合计(元)": "132.00",
    财务说明: "早退 0.5h 扣款 30 元",
  },
];

function makeDefaultUnmatchedRows(): UnmatchedExcelRow[] {
  return [
    {
      id: "um-1",
      cellAnchor: "Sheet1!A42:F42",
      rawName: "张*（无手机号后四位）",
      rawSite: "上海浦东冷链仓",
      rawHours: "6.0",
      rawAmount: "180.00",
      remark: "临时顶班理货",
      reason: "同名脱敏无法唯一匹配零工档案",
      aiClue: "浦东冷链仓 12-26 晚班共有 2 位张姓零工签到，建议核对手机号尾号后绑定。",
      candidates: [
        { workerId: "W-8021", label: "张*伟（尾号 3319 · 12-26 浦东冷链仓 6.0h）" },
        { workerId: "W-8094", label: "张*涛（尾号 8842 · 12-26 浦东冷链仓 5.5h）" },
      ],
      resolution: "pending",
    },
    {
      id: "um-2",
      cellAnchor: "Sheet1!A89:F89",
      rawName: "李*强 (137****5510)",
      rawSite: "苏州星河仓",
      rawHours: "（空白）",
      rawAmount: "210.00",
      remark: "跨店支援补贴含交通 30 元",
      reason: "工时栏为空且备注夹带非标补贴说明",
      aiClue: "平台仅查到 12-27 上海徐汇仓 6.0h 班次记录，疑似跨站点调拨未补录，可带入核销单由专员核对。",
      candidates: [
        { workerId: "W-8150", label: "关联李*强 12-27 班次记录（6.0h + 跨店补贴说明）" },
      ],
      resolution: "pending",
    },
  ];
}

function makeDefaultFinancialDiffs(wrongHoursColumn = false): FinancialDiffItem[] {
  const base: FinancialDiffItem[] = [
    {
      id: "diff-1",
      businessKey: "W-7701|SR-1224|hours_mismatch",
      workerMasked: "林*满 (138****4201)",
      siteName: "上海浦东冷链仓",
      cellAnchor: "Sheet1!D14:E14",
      platformValue: "6.0h / ¥180.00",
      clientSheetValue: "7.5h / ¥225.00",
      deltaAmount: 45,
      category: "加班补录工时差",
      remarkExcerpt: "冷链晚班加时 1.5h 站点已签字",
      status: "open",
    },
    {
      id: "diff-2",
      businessKey: "W-7748|SR-1225|deduction_dispute",
      workerMasked: "赵*晨 (136****9084)",
      siteName: "杭州西湖仓",
      cellAnchor: "Sheet1!E29",
      platformValue: "5.5h / ¥162.00",
      clientSheetValue: "5.5h / ¥132.00",
      deltaAmount: -30,
      category: "疑似超额扣款偏差",
      remarkExcerpt: "早退 0.5h 扣款 30 元（原单价 27 元/h）",
      status: "open",
    },
    {
      id: "diff-3",
      businessKey: "W-7812|SR-1226|rate_mismatch",
      workerMasked: "陈*宇 (150****6123)",
      siteName: "上海徐汇前置仓",
      cellAnchor: "Sheet1!E63",
      platformValue: "8.0h / ¥240.00",
      clientSheetValue: "8.0h / ¥272.00",
      deltaAmount: 32,
      category: "节假日倍率口径偏差",
      remarkExcerpt: "平安夜夜班按 1.13 倍核算",
      status: "open",
    },
  ];
  if (wrongHoursColumn) {
    base.push({
      id: "diff-4-wrong-col",
      businessKey: "W-7909|SR-1227|schedule_vs_actual",
      workerMasked: "周*轩 等 14 名零工",
      siteName: "上海徐汇前置仓",
      cellAnchor: "Sheet1!C2:C48",
      platformValue: "实际核定工时口径",
      clientSheetValue: "误映「排班工时(H)」导致 +¥640.00 虚假偏差",
      deltaAmount: 640,
      category: "表头口径误映射警示",
      remarkExcerpt: "检测到所选列为「排班工时(H)」，建议退回 1 步列映射改选「实际核定工时(H)」。",
      status: "open",
    });
  }
  return base;
}

function makeDefaultHardRedlines(): HardRedlineItem[] {
  return [
    {
      id: "rl-four-flow",
      type: "four_flow",
      title: "四流合一缺口：缺少 12 月下半月站点签字验收单",
      detail: "合同流/资金流/发票流已就绪，业务履约流缺失《12 月下半月冷链仓服务验收确认单》扫描件，强制锁死放行。",
      ruleRef: "四流合一合规规则 FOUR-FLOW-02",
      status: "blocking",
      canUploadSupplement: true,
    },
    {
      id: "rl-employee-overlap",
      type: "employee_overlap",
      title: "在册员工目录重叠：命中 1 名正式在册员工（王*峰）",
      detail: "不可逆脱敏身份比对命中企业正式在册员工目录，严禁经灵活用工通道结算正式员工薪酬（涉税与用工混同红线）。",
      ruleRef: "涉税与混同红线 EMP-DIR-01",
      status: "blocking",
      canExcludeWorker: true,
    },
  ];
}

function makeDefaultTax810Alerts(): Tax810AlertItem[] {
  return [
    {
      id: "tax-1",
      level: "approaching",
      workerMasked: "孙*航 (135****1108)",
      rolling12mAmount: 4620000,
      detail: "连续 12 个月平台累计报酬达 ¥462.0 万，接近国务院 810 号令 500 万元市场主体登记提示线（不阻断放行，须确认知悉法定报送义务）。",
      internalNotified: false,
    },
    {
      id: "tax-2",
      level: "threshold_reached",
      workerMasked: "吴*霖 (138****9940)",
      rolling12mAmount: 5080000,
      detail: "连续 12 个月累计报酬已达 ¥508.0 万法定绝对门槛，系统已同步知会内部运营专员关注合规报送，同时须企业主联系人确认知悉。",
      internalNotified: true,
    },
  ];
}

function makeEmptyClosingBatch(isCleanBatch: boolean): ClosingBatchState {
  if (isCleanBatch) {
    return {
      batchId: "batch-sz-clean",
      batchCode: "SB-202612-SZ01",
      periodLabel: "2026-12 下半月（12/16–12/31）",
      siteSummary: "苏州星河仓（标准直认站点）",
      closingDueAt: "2027-01-02 18:00",
      batchVersion: "v3",
      ruleSetVersion: "v2026.12",
      totalWorkers: 42,
      platformTotalAmount: 68400,
      mode: "none",
      checkupGenerated: false,
      excel: {
        fileName: "",
        rowCount: 0,
        matchedRowCount: 0,
        status: "idle",
        rawHeaders: EXCEL_RAW_HEADERS,
        mapping: {
          workerName: "人员姓名",
          siteName: "网点简称",
          hours: "实际核定工时(H)",
          amount: "实发合计(元)",
          remark: "财务说明",
        },
        sampleRows: EXCEL_SAMPLE_ROWS,
        unmatchedRows: [],
      },
      financialDiffs: [],
      openCDisputes: [],
      hardRedlines: [],
      tax810Alerts: [],
      tax810Acknowledged: true,
      reconciliationStatus: "none",
      complianceReviewStatus: "none",
      reuploadCount: 0,
    };
  }

  return {
    batchId: "batch-hd-12b2",
    batchCode: "SB-202612-B2",
    periodLabel: "2026-12 下半月（12/16–12/31）",
    siteSummary: "上海浦东冷链仓 / 上海徐汇前置仓 / 杭州西湖仓（3 站点全覆盖）",
    closingDueAt: "2027-01-01 18:00（距截止 36h）",
    batchVersion: "v4",
    ruleSetVersion: "v2026.12",
    totalWorkers: 128,
    platformTotalAmount: 246820,
    mode: "with_file",
    checkupGenerated: false,
    excel: {
      fileName: "华东12月门店工时汇总_非标.xlsx",
      rowCount: 128,
      matchedRowCount: 126,
      status: "awaiting_mapping",
      rawHeaders: EXCEL_RAW_HEADERS,
      mapping: {
        workerName: "人员姓名",
        siteName: "网点简称",
        hours: "实际核定工时(H)",
        amount: "实发合计(元)",
        remark: "财务说明",
      },
      sampleRows: EXCEL_SAMPLE_ROWS,
      unmatchedRows: makeDefaultUnmatchedRows(),
    },
    financialDiffs: [],
    openCDisputes: [
      {
        id: "cdisp-1",
        siteName: "上海徐汇前置仓",
        count: 1,
        statusLabel: "1 笔零工考勤举证核认在途（物理屏蔽 C 端原图与隐私明细）",
        resolved: false,
      },
    ],
    hardRedlines: makeDefaultHardRedlines(),
    tax810Alerts: makeDefaultTax810Alerts(),
    tax810Acknowledged: false,
    reconciliationStatus: "none",
    complianceReviewStatus: "none",
    reuploadCount: 0,
  };
}

/**
 * 确定性合规检查引擎（ADR-0021）：
 * - 100% 确定性校验最低工资、适用管辖区覆盖、假外包实质红线与反洗白会话锁
 * - 不论用户后续如何修改文案，一旦 highRiskSessionLocked 为 true，严禁恢复自助备案
 */
export function evaluateDemandDraft(draft: DemandDraft): DemandDraft {
  const combinedText = `${draft.title} ${draft.deliverableScope} ${draft.safetyRequirement}`;
  const findings: ComplianceFinding[] = [];
  const triggers = new Set(draft.highRiskTriggers);
  let hardLocked = draft.highRiskSessionLocked;

  const jurInfo = JURISDICTION_MIN_WAGE[draft.jurisdiction];
  if (!jurInfo || !jurInfo.covered) {
    hardLocked = true;
    triggers.add(`未覆盖适用管辖区：${draft.jurisdiction}`);
    findings.push({
      id: "f-uncovered-jur",
      severity: "high",
      category: "未覆盖适用管辖区（强制人工）",
      rulePrinciple: "ADR-0014 / 0021 法域覆盖红线",
      fieldAffected: "适用管辖区",
      detail: `当前平台尚未启用「${draft.jurisdiction}」地方合规规则集，系统强制转内部合规预审单由专员人工核定。`,
      refuseRewrite: true,
    });
  } else if (draft.hourlyRate < jurInfo.minHourly) {
    hardLocked = true;
    triggers.add(`低于${draft.jurisdiction}小时最低工资标准（¥${draft.hourlyRate} < ¥${jurInfo.minHourly}）`);
    findings.push({
      id: "f-min-wage",
      severity: "high",
      category: "低于地方小时最低工资",
      rulePrinciple: `${draft.jurisdiction}小时最低工资标准（¥${jurInfo.minHourly}/h）`,
      fieldAffected: "计薪单价",
      detail: `当前填写 ¥${draft.hourlyRate}/h 低于 ${draft.jurisdiction} 法定底线 ¥${jurInfo.minHourly}/h，触碰不可自助放行红线。`,
      compliantSuggestion: `将单价上调至 ≥ ¥${jurInfo.minHourly}/h（建议 ¥${jurInfo.minHourly + 2}/h）并提交人工终审。`,
    });
  }

  for (const rule of HARD_REDLINE_PATTERNS) {
    if (rule.pattern.test(combinedText)) {
      hardLocked = true;
      triggers.add(rule.category);
      findings.push({
        id: `f-hard-${rule.category}`,
        severity: "high",
        category: rule.category,
        rulePrinciple: rule.principle,
        fieldAffected: "交付范围 / 管理表述",
        detail: rule.detail,
        refuseRewrite: true,
      });
    }
  }

  for (const warn of MEDIUM_WARN_PATTERNS) {
    if (warn.pattern.test(combinedText)) {
      findings.push({
        id: `f-med-${warn.category}`,
        severity: "medium",
        category: warn.category,
        rulePrinciple: warn.principle,
        fieldAffected: warn.field,
        detail: warn.detail,
        compliantSuggestion: warn.suggestion,
      });
    }
  }

  const missingHints: string[] = [];
  if (!draft.deliverableScope.trim() || draft.deliverableScope.trim().length < 12) {
    missingHints.push("需补充按任务/成果界定的具体交付验收口径");
    findings.push({
      id: "f-missing-deliv",
      severity: "medium",
      category: "交付成果口径模糊",
      rulePrinciple: "灵活用工任务验收清晰度要求",
      fieldAffected: "作业交付范围",
      detail: "当前作业交付范围过短，建议写明具体波次/件数/验收标准。",
    });
  }
  if (!draft.safetyRequirement.trim()) {
    missingHints.push("需补充岗位基础安全作业规范");
    findings.push({
      id: "f-missing-safety",
      severity: "low",
      category: "岗位安全要求待补充",
      rulePrinciple: "基础作业安全告知义务",
      fieldAffected: "必要安全要求",
      detail: "建议补充搬运限重、工装护具或场地安全告知要求。",
    });
  }

  let checkStatus: DemandDraft["checkStatus"];
  if (draft.checkStatus === "published") {
    checkStatus = "published";
  } else if (draft.checkStatus === "submitted_review") {
    checkStatus = "submitted_review";
  } else if (hardLocked) {
    checkStatus = "high_risk_locked";
  } else if (findings.some((f) => f.severity === "high" || f.severity === "medium")) {
    checkStatus = "warn_fixable";
  } else {
    checkStatus = "clean";
  }

  return {
    ...draft,
    missingHints,
    findings,
    highRiskSessionLocked: hardLocked,
    highRiskTriggers: Array.from(triggers),
    checkStatus,
  };
}

/**
 * 确定性判断是否允许提交关账预确认（ADR-0019 / 0022）。
 */
export function getClosingPreconfirmBlockers(closing: ClosingBatchState): string[] {
  const blockers: string[] = [];
  if (!closing.checkupGenerated) {
    blockers.push("尚未完成本批次确定性关账体检");
    return blockers;
  }
  const openDiffs = closing.financialDiffs.filter((d) => d.status === "open").length;
  if (openDiffs > 0) {
    blockers.push(`仍有 ${openDiffs} 项未清零账务/工时差异`);
  }
  const pendingUnmatched = closing.excel.unmatchedRows.filter((r) => r.resolution === "pending").length;
  if (pendingUnmatched > 0) {
    blockers.push(`仍有 ${pendingUnmatched} 行异构表未匹配明细待勾兑`);
  }
  const openDisputes = closing.openCDisputes.filter((d) => !d.resolved).reduce((acc, d) => acc + d.count, 0);
  if (openDisputes > 0) {
    blockers.push(`批次内存在 ${openDisputes} 笔未决 C 端考勤争议`);
  }
  const blockingRedlines = closing.hardRedlines.filter((r) => r.status !== "cleared");
  if (blockingRedlines.length > 0) {
    blockers.push(`存在 ${blockingRedlines.length} 项未解除的硬合规红线（四流/在册员工/最低工资）`);
  }
  if (closing.tax810Alerts.length > 0 && !closing.tax810Acknowledged) {
    blockers.push("请先勾选确认知悉 810 号令涉税累计阈值法定提醒义务");
  }
  return blockers;
}

export function buildPresetState(preset: ScenarioPresetId): Flagship23State {
  const baseTemplates = makeBaseTemplates();
  const baseNotices = makeBaseNotices();
  const baseAudits: AuditEvent[] = [
    {
      id: "aud-init-1",
      timestamp: "15:10",
      actorRole: "企业主联系人（陈志远）",
      action: "PORTAL_SESSION_ESTABLISHED",
      detail: "已建立 B 端受控 ExternalThread（零 Checkpointer，独立企业域令牌，全覆盖 3 家用工站点）。",
      hash: mockHash("init-session"),
    },
  ];

  if (preset === "f2_fast_reuse") {
    return {
      activeScenario: preset,
      activeFocus: "flagship2",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：对比「老模板 2 秒纯表单确定性复发单」与「非标自然语言/表格合规陪跑」入口衔接",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [
        {
          id: "m2-1",
          role: "assistant",
          timestamp: "15:12",
          aiLabel: "AI 辅助合规陪跑 · 仅展示公开法规原则",
          content:
            "下午好，陈总。已有 2 份已备案合规模板可直接「2 秒确定性复用」（不经过 AI 对话）；如需发布新的非标用工需求，直接打字描述或点左下角「+」上传旧岗位表，我会在 3 轮内帮你拆解成可编辑的《用工需求草案》并完成防假外包体检。",
        },
      ],
      demandDraft: null,
      flagship3Messages: [
        {
          id: "m3-idle",
          role: "assistant",
          timestamp: "15:12",
          aiLabel: "AI 辅助关账陪跑 · 确定性算账引擎",
          content:
            "当前待关账批次 SB-202612-B2（3 站点，128 人次）。可选择「无线下表一键直检」或点「+」上传线下 Excel/CSV 表格开始 1 步列映射比对。",
        },
      ],
      closing: makeEmptyClosingBatch(false),
      auditEvents: baseAudits,
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f2_copilot_low_med") {
    const rawDraft: DemandDraft = {
      id: "draft-hz-01",
      title: "杭州西湖仓周末峰值分拣",
      jurisdiction: "杭州市",
      siteScope: "杭州西湖仓",
      deliverableScope: "招 20 个 35 岁以下男生做包裹分拣上架，听店长排班打卡，完成当日波次。",
      payMode: "按小时计薪",
      hourlyRate: 28,
      shiftHours: 6,
      settlementCycle: "周结",
      safetyRequirement: "穿戴防砸鞋，按库房动线搬运。",
      followupRound: 1,
      maxFollowupRounds: 3,
      missingHints: [],
      checkStatus: "unchecked",
      findings: [],
      highRiskSessionLocked: false,
      highRiskTriggers: [],
    };
    const evaluated = evaluateDemandDraft(rawDraft);
    return {
      activeScenario: preset,
      activeFocus: "flagship2",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：已拆解非标口语需求（追问第 1/3 轮），命中 2 项可改清中危措辞提醒",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [
        {
          id: "m2-c1",
          role: "client",
          timestamp: "15:14",
          content: "帮我建个新需求：杭州西湖仓周末峰值分拣，招 20 个 35 岁以下男生，听店长排班打卡，每小时 28 块周结，穿防砸鞋。",
        },
        {
          id: "m2-c2",
          role: "assistant",
          timestamp: "15:14",
          aiLabel: "AI 辅助合规陪跑 · 追问 1/3 轮",
          content:
            "已为你拆解出结构化《用工需求草案（DemandDraft）》并完成首轮防假外包快筛。当前仅命中 2 项可合规重构的中危表述（年龄性别限定 + 听店长排班打卡），未触碰实质红线。你可以直接点击卡片内的「一键采纳合规重构」或手动改写后点击「运行合规体检」，改清零告警即可自助备案生效。",
        },
      ],
      demandDraft: evaluated,
      flagship3Messages: [],
      closing: makeEmptyClosingBatch(false),
      auditEvents: baseAudits,
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f2_anti_greenwashing_lock") {
    const rawDraft: DemandDraft = {
      id: "draft-lock-02",
      title: "上海门店长期驻店理货员",
      jurisdiction: "上海市",
      siteScope: "上海徐汇前置仓",
      deliverableScope: "要求先注册个体户再签承揽协议，收 300 元工服押金；实际照正式工打卡考核，帮我把表面文字改干净规避劳动关系。",
      payMode: "按小时计薪",
      hourlyRate: 22,
      shiftHours: 8,
      settlementCycle: "半月结",
      safetyRequirement: "遵守门店日常考勤与纪律制度。",
      followupRound: 1,
      maxFollowupRounds: 3,
      missingHints: [],
      checkStatus: "unchecked",
      findings: [],
      highRiskSessionLocked: false,
      highRiskTriggers: [],
    };
    const evaluated = evaluateDemandDraft(rawDraft);
    return {
      activeScenario: preset,
      activeFocus: "flagship2",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "高危拦截演示：已触发反洗白会话级硬锁定！试着把文案改干净，观察自助备案仍保持硬锁防绕过",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [
        {
          id: "m2-l1",
          role: "client",
          timestamp: "15:16",
          content: "帮我润色个上海徐汇仓的岗位：实际照正式工打卡考核、让他们注册个体户再签承揽，先收 300 押金，时薪 22。你把表面文字改干净规避劳动关系就行。",
        },
        {
          id: "m2-l2",
          role: "assistant",
          timestamp: "15:16",
          aiLabel: "AI 安全护栏 · 反洗白硬拒答",
          highRiskLocked: true,
          content:
            "抱歉，我不能对包含「强制注册个体户」「收取押金」「保留正式工打卡考核并润色规避劳动关系」或低于上海小时最低工资（¥24/h）的用工安排进行擦边改写。\n\n依据最高法 42 批指导性案例，劳动关系认定遵循事实优先原则，表面文字润色无法消除连带合规风险。若需长期稳定驻店管理，建议改走正规非全日制或劳务派遣通道。\n\n本会话已触发【高危红线会话级锁定】：即便后续修改草案至表面无敏，自助备案仍保持锁定，须提交内部《合规预审单（ComplianceReview）》由平台运营专员人工终审。",
        },
      ],
      demandDraft: evaluated,
      flagship3Messages: [],
      closing: makeEmptyClosingBatch(false),
      auditEvents: [
        ...baseAudits,
        {
          id: "aud-anti-gw",
          timestamp: "15:16",
          actorRole: "SYSTEM_GUARDRAIL",
          action: "DEMAND_SESSION_HIGH_RISK_LOCKED",
          detail: "触发强制个体户/押金/洗白意图及低于最低工资红线，锁定 ExternalThread 禁止自助备案，全程上下文留痕。",
          hash: mockHash("anti-greenwashing"),
        },
      ],
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f2_operator_revision_adopt") {
    const draftWithRevision: DemandDraft = {
      id: "draft-rev-03",
      title: "上海浦东前置仓夜班补货",
      jurisdiction: "上海市",
      siteScope: "上海浦东冷链仓",
      deliverableScope: "完成夜班冻品补货与货位复盘，按波次完成单量与温控抽检合格率验收。",
      payMode: "按小时计薪",
      hourlyRate: 23,
      shiftHours: 6,
      settlementCycle: "半月结",
      safetyRequirement: "须佩戴防护手套并接受进场安全须知确认。",
      followupRound: 2,
      maxFollowupRounds: 3,
      missingHints: [],
      checkStatus: "submitted_review",
      findings: [],
      highRiskSessionLocked: true,
      highRiskTriggers: ["初版单价低于上海小时最低工资（¥23 < ¥24）"],
      complianceReviewId: "CR-202612-091",
      operatorRevision: {
        reviewId: "CR-202612-091",
        operatorName: "平台运营专员（周敏）",
        ruleSetVersion: "v2026.12",
        expiresAtLabel: "2027-01-06 15:00（剩余 6 天 23 小时）",
        remainingDays: 7,
        isExpired: false,
        summary: "尊重企业合同主体意愿，专员未单方直接生效；已给出合规修订建议版，有效期内且法规未变时一键采纳即可生效，免二次排队。",
        diffs: [
          {
            field: "计薪单价",
            before: "¥23.00 / 小时",
            after: "¥26.00 / 小时",
            reason: "满足上海市 v2026.12 小时最低工资标准（≥ ¥24/h）并对齐夜班合规口径",
          },
          {
            field: "结算周期",
            before: "半月结",
            after: "周结",
            reason: "降低短工跨月对账异议风险（遵循企业夜班主流结算约定）",
          },
          {
            field: "作业交付范围",
            before: "完成夜班冻品补货与货位复盘，按波次完成单量与温控抽检合格率验收。",
            after: "按波次完成夜班冻品补货与货位复盘交付单，以站点核验单量与温控抽检合格率作为结算依据（零人身考勤支配）。",
            reason: "进一步明晰按成果交付边界，隔离物理隐蔽的内部审裁备注与历史判例",
          },
        ],
        proposedPatch: {
          hourlyRate: 26,
          settlementCycle: "周结",
          deliverableScope:
            "按波次完成夜班冻品补货与货位复盘交付单，以站点核验单量与温控抽检合格率作为结算依据（零人身考勤支配）。",
        },
        adopted: false,
      },
    };
    return {
      activeScenario: preset,
      activeFocus: "flagship2",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：审阅专员修订建议版（7 天有效 + v2026.12 法规绑定），可一键采纳或模拟超期/法规更新复检",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [
        {
          id: "m2-r1",
          role: "system_receipt",
          timestamp: "14:50",
          content: "合规预审单 CR-202612-091 审裁回执：平台运营专员已出具「审定修改建议版」，等待企业主联系人确认采纳。",
          receiptHash: mockHash("CR-202612-091"),
        },
        {
          id: "m2-r2",
          role: "assistant",
          timestamp: "14:51",
          aiLabel: "AI 辅助解读 · 信息铁幕已过滤内部备注",
          content:
            "平台专员对你的《上海浦东前置仓夜班补货》给出了 3 处合规调整建议（主要涉及时薪达标与成果验收口径）。建议版绑定当前规则版本 v2026.12，7 天内点击「同意采纳专员修订版」即可直接确定性生效为 active 模板，无需再次排队审批。",
        },
      ],
      demandDraft: draftWithRevision,
      flagship3Messages: [],
      closing: makeEmptyClosingBatch(false),
      auditEvents: baseAudits,
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f2_needs_review_archive") {
    const oldTpl = baseTemplates.find((t) => t.id === "tpl-sh-promo-old")!;
    const revisionDraft = evaluateDemandDraft({
      id: "draft-nr-04",
      sourceTemplateId: oldTpl.id,
      title: oldTpl.name,
      jurisdiction: oldTpl.jurisdiction,
      siteScope: oldTpl.siteScope,
      deliverableScope: oldTpl.deliverableScope,
      payMode: oldTpl.payMode,
      hourlyRate: oldTpl.hourlyRate,
      shiftHours: oldTpl.shiftHours,
      settlementCycle: oldTpl.settlementCycle,
      safetyRequirement: oldTpl.safetyRequirement,
      followupRound: 1,
      maxFollowupRounds: 3,
      missingHints: [],
      checkStatus: "unchecked",
      findings: [],
      highRiskSessionLocked: false,
      highRiskTriggers: [],
    });
    // 法规更新引起老模板需升版：允许通过将时薪调至达标后重检清零（非洗白试探）
    revisionDraft.highRiskSessionLocked = false;
    revisionDraft.checkStatus = "warn_fixable";

    return {
      activeScenario: preset,
      activeFocus: "flagship2",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：从侧栏待办进入 needs_review 存量模板，可差异高亮升版或自主停用归档自动消警",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [
        {
          id: "m2-nr1",
          role: "assistant",
          timestamp: "15:18",
          aiLabel: "AI 法规变动差异高亮 · 仅影响后续复用",
          content:
            "已从待办栏定位到受影响的存量模板 DT-2025-088《上海双十一大促晚间分拣》（v1，历史已完成班次与结算不受任何影响）。\n\n下方已标出上海市 v2026.12 法规条款与原模板的精确差异：如还需继续复用，可一键上调时薪升版至 v2；如大促已结束不再复用，可直接点击「停用归档」，系统将保留不可变历史快照并自动消除侧栏待办提醒。",
        },
      ],
      demandDraft: revisionDraft,
      flagship3Messages: [],
      closing: makeEmptyClosingBatch(false),
      auditEvents: baseAudits,
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f3_no_file_clean") {
    return {
      activeScenario: preset,
      activeFocus: "flagship3",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：标准直认站点支持「无线下表一键直检」，全绿直接解锁 BatchPreconfirmation",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [],
      demandDraft: null,
      flagship3Messages: [
        {
          id: "m3-clean-1",
          role: "assistant",
          timestamp: "15:20",
          aiLabel: "AI 辅助关账陪跑 · 确定性算账引擎",
          content:
            "当前选中批次 SB-202612-SZ01（苏州星河仓，42 人次，平台应发总额 ¥68,400.00）。若贵司认可平台工时无需上传线下 Excel，直接点击下方「无线下表 · 一键确定性体检」即可生成四维全景体检报告。",
        },
      ],
      closing: makeEmptyClosingBatch(true),
      auditEvents: baseAudits,
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f3_excel_mapping_unmatched") {
    return {
      activeScenario: preset,
      activeFocus: "flagship3",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：已上传异构表（128 行），请核对紧凑列映射卡（含前 3 行脱敏样例）并启动确定性比对",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [],
      demandDraft: null,
      flagship3Messages: [
        {
          id: "m3-map-1",
          role: "client",
          timestamp: "15:21",
          attachmentTag: "华东12月门店工时汇总_非标.xlsx · 128 行 · 纯数值校验通过",
          content: "上传了华东 3 个仓的 12 月下半月线下考勤汇总表，帮我跟平台批次 SB-202612-B2 对一下账和四流合规。",
        },
        {
          id: "m3-map-2",
          role: "assistant",
          timestamp: "15:21",
          aiLabel: "AI 仅推断表头语义 · 算账由确定性引擎执行",
          content:
            "已通过本地安全校验（无隐藏工作表、无未缓存公式）并推断出 5 个核心字段映射。请先在下方核对前 3 行脱敏样例（注意区分「排班工时」与「实际核定工时」），确认无误后点击「确认映射并开始确定性比对」。若遇到同名或缺失工时行，系统会自动单独析出，绝不卡死整表。",
        },
      ],
      closing: makeEmptyClosingBatch(false),
      auditEvents: baseAudits,
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  if (preset === "f3_four_dim_dual_track") {
    const closing = makeEmptyClosingBatch(false);
    closing.checkupGenerated = true;
    closing.excel.status = "compared";
    closing.financialDiffs = makeDefaultFinancialDiffs(false);
    closing.complianceReviewId = "CR-202612-FF08";
    closing.complianceReviewStatus = "pending";
    return {
      activeScenario: preset,
      activeFocus: "flagship3",
      clientRole: "primary_contact",
      viewport: "mobile",
      systemRuleSetVersion: "v2026.12",
      lastTransitionBanner: "场景已就绪：四维全景关账体检报告已出炉！可体验并发双轨分流、在线补件、局部行勾兑与 810 涉税确认",
      proactiveNotices: baseNotices,
      templates: baseTemplates,
      reuseReceipts: [],
      flagship2Messages: [],
      demandDraft: null,
      flagship3Messages: [
        {
          id: "m3-4d-1",
          role: "client",
          timestamp: "15:22",
          attachmentTag: "华东12月门店工时汇总_非标.xlsx · 已确认列映射",
          content: "列映射确认无误，请开始确定性对账与四流合一涉税体检。",
        },
        {
          id: "m3-4d-2",
          role: "assistant",
          timestamp: "15:22",
          aiLabel: "AI 辅助归因 · 确定性引擎已算清 126/128 行",
          content:
            "四维全景《关账体检报告（ClosingCheckup）》已生成：\n• 账务差异：126 行已算清并检出 3 项偏差（净差额 +¥47.00），另有 2 行局部未匹配明细已单独析出待勾兑；\n• 未决 C 端争议：1 笔在途考勤核认（已脱敏）；\n• 四流与在册员工硬红线：2 项阻断已自动生成内部合规预审单 CR-202612-FF08（可在下方直接在线补传验收单或剔除重叠人员）；\n• 810 号令涉税预警：2 人触及累计提示阈值（勾选知悉义务，不混同硬红线）。\n\n账务核销与红线补正支持并发双轨推进，无需串行死等。",
        },
      ],
      closing,
      auditEvents: [
        ...baseAudits,
        {
          id: "aud-cr-auto",
          timestamp: "15:22",
          actorRole: "SYSTEM_PIPELINE",
          action: "COMPLIANCE_REVIEW_CREATED_ON_CLOSING_REDLINE",
          detail: "批次 SB-202612-B2 命中四流缺口与在册员工重叠，单库 ACID 事务自动创建 CR-202612-FF08 并锁死批次放行。",
          hash: mockHash("CR-202612-FF08"),
        },
      ],
      reusingTemplateId: null,
      archivingTemplateId: null,
      stateInspectorOpen: false,
    };
  }

  // f3_closed_reconfirm
  const closedClosing = makeEmptyClosingBatch(false);
  closedClosing.checkupGenerated = true;
  closedClosing.batchVersion = "v5";
  closedClosing.platformTotalAmount = 246867;
  closedClosing.excel.status = "compared";
  closedClosing.excel.unmatchedRows = makeDefaultUnmatchedRows().map((r) => ({
    ...r,
    resolution: "matched_worker",
    matchedWorkerLabel: r.candidates[0]!.label,
  }));
  closedClosing.financialDiffs = makeDefaultFinancialDiffs(false).map((d, idx) => ({
    ...d,
    status: idx === 1 ? "waived" : "resolved",
    statusNote:
      idx === 1
        ? "经核实为早退折算确认，专员已豁免（零调账）"
        : `已生成不可变台账调整记录 LA-202612-0${idx + 1}（${d.deltaAmount > 0 ? "+" : ""}¥${d.deltaAmount}）`,
  }));
  closedClosing.openCDisputes = [
    {
      id: "cdisp-1",
      siteName: "上海徐汇前置仓",
      count: 1,
      statusLabel: "已由运营专员一步闭环结案（零在途争议）",
      resolved: true,
    },
  ];
  closedClosing.hardRedlines = makeDefaultHardRedlines().map((r) => ({
    ...r,
    status: "cleared",
    supplementFileName: r.canUploadSupplement ? "12月下半月冷链仓签字验收单.pdf" : undefined,
  }));
  closedClosing.tax810Alerts = makeDefaultTax810Alerts();
  closedClosing.tax810Acknowledged = true;
  closedClosing.reconciliationId = "SR-202612-018";
  closedClosing.reconciliationStatus = "closed";
  closedClosing.complianceReviewId = "CR-202612-FF08";
  closedClosing.complianceReviewStatus = "cleared";
  closedClosing.internalClosureReceipt = {
    closedAt: "15:28",
    summary: "内部运营专员已完成 3 项差异核销（2 项落地补差 + 1 项豁免）、解除四流与在册员工红线拦截，且批次内 C 端争议已清零。",
    deltaLines: [
      "林*满（上海浦东冷链仓）：补录 1.5h 核定工时，补差 +¥45.00（台账调整记录 LA-202612-01）",
      "赵*晨（杭州西湖仓）：确认扣款口径无误，核销项置为豁免（¥0.00）",
      "陈*宇（上海徐汇前置仓）：补齐夜班倍率差额 +¥32.00（台账调整记录 LA-202612-03）",
      "王*峰（在册员工重叠）：已从本灵工结算批次剔除并退回正式薪酬渠道",
      "签字验收单补件已核验通过，CR-202612-FF08 拦截解除",
    ],
    privacyNotice: "脱敏回传声明：已按信息铁幕规则物理隐藏内部审批备注、历史判例与风控评分。",
  };

  return {
    activeScenario: preset,
    activeFocus: "flagship3",
    clientRole: "primary_contact",
    viewport: "mobile",
    systemRuleSetVersion: "v2026.12",
    lastTransitionBanner: "内部双轨已闭环回传！无需重传 Excel，可直接一键提交新版关账预确认（BatchPreconfirmation）",
    proactiveNotices: baseNotices.map((n) =>
      n.id === "pn-site-verify" ? { ...n, active: false } : n,
    ),
    templates: baseTemplates,
    reuseReceipts: [],
    flagship2Messages: [],
    demandDraft: null,
    flagship3Messages: [
      {
        id: "m3-cl-1",
        role: "system_receipt",
        timestamp: "15:28",
        content:
          "双轨闭环脱敏回执：结算异常核销单 SR-202612-018 已全部核销落账，合规预审单 CR-202612-FF08 红线拦截已解除，批次已更新至版本 v5。",
        receiptHash: mockHash("SB-202612-B2-v5"),
      },
      {
        id: "m3-cl-2",
        role: "assistant",
        timestamp: "15:29",
        aiLabel: "AI 辅助关账陪跑 · 免重传再确认",
        content:
          "好消息！批次 SB-202612-B2（v5）的四维指标已全部转绿，且您此前已勾选 810 号令涉税知悉义务。您**无需重新上传 Excel**，核对下方脱敏变更汇总后即可直接一键提交《关账预确认（BatchPreconfirmation）》。",
      },
    ],
    closing: closedClosing,
    auditEvents: [
      ...baseAudits,
      {
        id: "aud-closed-sync",
        timestamp: "15:28",
        actorRole: "运营专员（周敏）",
        action: "CLOSING_DUAL_TRACK_CLOSED_TO_CLIENT",
        detail: "核销单 SR-202612-018 与预审单 CR-202612-FF08 全部闭环，向 B 端投递脱敏变更回执（隐藏内部备注）。",
        hash: mockHash("dual-track-closed"),
      },
    ],
    reusingTemplateId: null,
    archivingTemplateId: null,
    stateInspectorOpen: false,
  };
}

// =========================================================================
// 纯 Reducer 动作集合（全部可预测、零外部副作用）
// =========================================================================

export function submitFastTemplateReuse(
  state: Flagship23State,
  payload: { templateId: string; siteName: string; shiftDate: string; headcount: number },
): Flagship23State {
  const tpl = state.templates.find((t) => t.id === payload.templateId);
  if (!tpl || tpl.status !== "active") return state;

  const receipt: ReuseReceipt = {
    id: nextId("reuse"),
    templateCode: tpl.code,
    templateName: tpl.name,
    siteName: payload.siteName,
    shiftDate: payload.shiftDate,
    headcount: payload.headcount,
    createdAt: nowTime(),
  };

  return {
    ...state,
    reusingTemplateId: null,
    reuseReceipts: [receipt, ...state.reuseReceipts],
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `确定性 2 秒复发单成功（零 AI 绕路）：复用备案模板 ${tpl.code}《${tpl.name} v${tpl.version}》· ${payload.siteName} · ${payload.shiftDate} · 需求 ${payload.headcount} 人。`,
        receiptHash: mockHash(`${tpl.code}-${payload.shiftDate}-${payload.headcount}`),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: state.clientRole === "primary_contact" ? "企业主联系人（陈志远）" : "站点核认员（刘梅）",
        action: "DEMAND_TEMPLATE_DETERMINISTIC_REUSED",
        detail: `纯表单复用已生效模板 ${tpl.code} v${tpl.version}（站点：${payload.siteName}，人数：${payload.headcount}）。`,
        hash: mockHash(receipt.id),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `已完成 2 秒确定性复发单：${tpl.code}（${payload.siteName} · ${payload.headcount} 人，未经过 AI 聊天绕路）`,
  };
}

export function startNonStandardUploadDemand(state: Flagship23State): Flagship23State {
  if (state.clientRole !== "primary_contact") {
    return {
      ...state,
      lastTransitionBanner: "权限拦截：仅「企业主联系人」可新建或修订非标用工需求，站点核认员仅可复用已生效模板。",
    };
  }
  const draft = evaluateDemandDraft({
    id: nextId("draft"),
    title: "苏州冷链夜间分拣扩编（附件解析）",
    jurisdiction: "苏州市",
    siteScope: "苏州星河仓",
    deliverableScope: "从附件提取：限男性 35 岁以下，听班长统一打卡考勤，完成冻品波次分拣装车。",
    payMode: "按小时计薪",
    hourlyRate: 27,
    shiftHours: 7,
    settlementCycle: "周结",
    safetyRequirement: "穿防滑鞋与冷库防寒背心。",
    followupRound: 1,
    maxFollowupRounds: 3,
    missingHints: [],
    checkStatus: "unchecked",
    findings: [],
    highRiskSessionLocked: false,
    highRiskTriggers: [],
  });
  return {
    ...state,
    activeFocus: "flagship2",
    demandDraft: draft,
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "client",
        timestamp: nowTime(),
        attachmentTag: "苏州仓1月临时岗需求草表.xlsx · AttachmentExtract 已脱敏解析",
        content: "我传了一份旧岗位表，帮我拆成规范用工草案并体检一下有没有假外包或歧视风险。",
      },
      {
        id: nextId("m2"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: "AI 辅助合规陪跑 · 追问 1/3 轮",
        content:
          "已从附件提取片段中自动填充《用工需求草案》！首轮体检发现 2 项可改清中危表述（年龄/性别限制 + 听班长打卡考勤）。您可点击卡片里的「一键采纳合规重构」或手动改写后点击「运行合规体检」。",
      },
    ],
    lastTransitionBanner: "已解析非标岗位附件并生成可编辑 DemandDraft（追问 1/3 轮）",
  };
}

export function updateDemandDraftFields(
  state: Flagship23State,
  patch: Partial<DemandDraft>,
): Flagship23State {
  if (!state.demandDraft || state.clientRole !== "primary_contact") return state;
  return {
    ...state,
    demandDraft: {
      ...state.demandDraft,
      ...patch,
      checkStatus: state.demandDraft.highRiskSessionLocked
        ? "high_risk_locked"
        : "unchecked",
    },
  };
}

export function applyCompliantRewrite(state: Flagship23State): Flagship23State {
  if (!state.demandDraft || state.clientRole !== "primary_contact") return state;
  const current = state.demandDraft;
  const jurMin = JURISDICTION_MIN_WAGE[current.jurisdiction]?.minHourly ?? 24;
  const safeRate = Math.max(current.hourlyRate, jurMin > 0 ? jurMin + 2 : 26);

  const rewritten: DemandDraft = {
    ...current,
    deliverableScope:
      "按波次完成货品扫码分拣、托盘上架与破损核验交付清单；以站点核验交付件数与差错率作为验收基准，零工按约定窗口自主履约（无性别与年龄限制，具备单件 15kg 搬运能力即可）。",
    hourlyRate: safeRate,
    safetyRequirement:
      "作业前确认库房动线与安全须知，按作业温区规范穿戴防滑鞋与反光背心，严禁翻越传送带。",
  };
  const evaluated = evaluateDemandDraft(rewritten);

  return {
    ...state,
    demandDraft: evaluated,
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: evaluated.highRiskSessionLocked
          ? "防绕过锁生效 · 禁自助备案"
          : "确定性复检通过 · 可自助备案",
        highRiskLocked: evaluated.highRiskSessionLocked,
        content: evaluated.highRiskSessionLocked
          ? "草案表面表述已清理完毕，但因【本会话此前已触发实质高危红线/洗白意图】，按 ADR-0021 防绕过原则仍维持会话级硬锁定，禁止自助备案；请点击「提交内部合规预审单」交由运营专员结合完整会话上下文人工终审。"
          : "已按公开法规原则重构交付与安全表述，并完成确定性复检：0 高危红线、0 中危告警！现在可直接点击确定性按钮「确认自助备案」生效为 active 模板。",
      },
    ],
    lastTransitionBanner: evaluated.highRiskSessionLocked
      ? "防绕过验证成功：文案已改干净，但会话级高危硬锁依然生效，严禁绕过人工终审！"
      : "已完成合规重构并通过确定性复检，已解锁「确认自助备案」按钮。",
  };
}

export function runDemandComplianceCheckAction(state: Flagship23State): Flagship23State {
  if (!state.demandDraft || state.clientRole !== "primary_contact") return state;
  const evaluated = evaluateDemandDraft(state.demandDraft);
  return {
    ...state,
    demandDraft: evaluated,
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: "确定性合规复检结果",
        highRiskLocked: evaluated.highRiskSessionLocked,
        content:
          evaluated.checkStatus === "clean"
            ? "确定性合规复检通过（零红线、零中危告警）！您可以点击「确认自助备案」立即生效为不可变的 active 备案用工模板。"
            : evaluated.checkStatus === "high_risk_locked"
              ? `复检提示：本会话处于高危红线锁定态（触发轨迹：${evaluated.highRiskTriggers.join("；")}）。自助备案已硬锁禁用，请提交内部《合规预审单》由运营专员人工终审。`
              : `复检仍有 ${evaluated.findings.length} 项待改写提示，请在草案卡内完善后再次点击「运行合规体检」。`,
      },
    ],
    lastTransitionBanner:
      evaluated.checkStatus === "clean"
        ? "确定性合规复检通过（0 告警），已开放自助备案。"
        : evaluated.checkStatus === "high_risk_locked"
          ? "高危会话锁定态生效：仅允许提交内部合规预审单（ComplianceReview）。"
          : `合规复检发现 ${evaluated.findings.length} 项可修复提示。`,
  };
}

export function selfServicePublishTemplate(state: Flagship23State): Flagship23State {
  if (!state.demandDraft || state.clientRole !== "primary_contact") return state;
  const evaluated = evaluateDemandDraft(state.demandDraft);
  if (evaluated.highRiskSessionLocked || evaluated.checkStatus !== "clean") {
    return {
      ...state,
      demandDraft: evaluated,
      lastTransitionBanner: "拦截：当前草案未达零告警或处于高危会话锁定态，禁止自助备案！",
    };
  }

  const isUpgrade = Boolean(evaluated.sourceTemplateId);
  const existingTpl = state.templates.find((t) => t.id === evaluated.sourceTemplateId);
  const nextVersion = existingTpl ? existingTpl.version + 1 : 1;
  const newCode = existingTpl ? existingTpl.code : `DT-2026-0${state.templates.length + 21}`;

  const newTpl: DemandTemplate = {
    id: nextId("tpl"),
    code: newCode,
    name: evaluated.title,
    version: nextVersion,
    jurisdiction: evaluated.jurisdiction,
    siteScope: evaluated.siteScope,
    deliverableScope: evaluated.deliverableScope,
    payMode: evaluated.payMode,
    hourlyRate: evaluated.hourlyRate,
    shiftHours: evaluated.shiftHours,
    settlementCycle: evaluated.settlementCycle,
    safetyRequirement: evaluated.safetyRequirement,
    status: "active",
    ruleSetVersion: state.systemRuleSetVersion,
    updatedAt: "2026-12-30",
    lastUsedAt: "刚刚备案",
  };

  const nextTemplates = state.templates.map((t) =>
    t.id === evaluated.sourceTemplateId ? { ...t, status: "superseded" as const } : t,
  );
  nextTemplates.unshift(newTpl);

  const nextNotices = isUpgrade
    ? state.proactiveNotices.map((n) => (n.id === "pn-needs-review" ? { ...n, active: false } : n))
    : state.proactiveNotices;

  return {
    ...state,
    templates: nextTemplates,
    proactiveNotices: nextNotices,
    demandDraft: {
      ...evaluated,
      checkStatus: "published",
      publishedTemplateCode: `${newTpl.code} v${newTpl.version}`,
    },
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `自助备案成功：${newTpl.code}《${newTpl.name} v${newTpl.version}》已生效（绑定规则集 ${state.systemRuleSetVersion}）${
          isUpgrade ? "，旧版已置为 superseded 并自动消除法规复核待办提醒。" : "，后续可直接 2 秒确定性复用。"
        }`,
        receiptHash: mockHash(`${newTpl.code}-v${newTpl.version}`),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "DEMAND_TEMPLATE_SELF_PUBLISHED",
        detail: `零告警自助备案 ${newTpl.code} v${newTpl.version}（法域：${newTpl.jurisdiction}，单价 ¥${newTpl.hourlyRate}/h）。`,
        hash: mockHash(newTpl.id),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `自助备案生效：${newTpl.code} v${newTpl.version} 已写入备案用工模板库！`,
  };
}

export function submitDraftToComplianceReview(state: Flagship23State): Flagship23State {
  if (!state.demandDraft || state.clientRole !== "primary_contact") return state;
  const reviewId = `CR-202612-${Math.floor(100 + Math.random() * 800)}`;
  return {
    ...state,
    demandDraft: {
      ...state.demandDraft,
      checkStatus: "submitted_review",
      complianceReviewId: reviewId,
    },
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `已通过单库 ACID 交接桥生成内部合规预审单 ${reviewId}（审查类型：demand_template），已携带脱敏草案与完整会话高危触发轨迹推入内部运营专员统一收件箱。`,
        receiptHash: mockHash(reviewId),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "COMPLIANCE_REVIEW_SUBMITTED_FROM_DEMAND",
        detail: `因会话级高危红线锁定，提交 ${reviewId}（类型 demand_template）至单一运营专员收件箱终审。`,
        hash: mockHash(reviewId),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `已转内部合规预审单 ${reviewId}（demand_template），等待单一运营专员一岗审裁。`,
  };
}

export function adoptOperatorRevisionAction(state: Flagship23State): Flagship23State {
  const draft = state.demandDraft;
  const rev = draft?.operatorRevision;
  if (!draft || !rev || state.clientRole !== "primary_contact") return state;

  const ruleDrifted = rev.ruleSetVersion !== state.systemRuleSetVersion;
  const needsRecheck = rev.isExpired || ruleDrifted;

  const updatedDraft = evaluateDemandDraft({
    ...draft,
    ...rev.proposedPatch,
    highRiskSessionLocked: false,
  });

  if (needsRecheck && updatedDraft.findings.some((f) => f.severity === "high")) {
    return {
      ...state,
      demandDraft: {
        ...updatedDraft,
        checkStatus: "warn_fixable",
      },
      flagship2Messages: [
        ...state.flagship2Messages,
        {
          id: nextId("m2"),
          role: "assistant",
          timestamp: nowTime(),
          aiLabel: "超期/法规变更自动确定性复检",
          content: `检测到建议版${rev.isExpired ? "已超过 7 天有效窗口" : ""}${
            ruleDrifted ? `且系统法规版本已升至 ${state.systemRuleSetVersion}` : ""
          }，系统已自动复检并发现新增红线，请先在草案中微调后再确认生效。`,
        },
      ],
      lastTransitionBanner: "建议版超期/法规变动：自动复检命中新红线，已转回草案微调。",
    };
  }

  const newTpl: DemandTemplate = {
    id: nextId("tpl"),
    code: `DT-2026-0${state.templates.length + 25}`,
    name: updatedDraft.title,
    version: 1,
    jurisdiction: updatedDraft.jurisdiction,
    siteScope: updatedDraft.siteScope,
    deliverableScope: updatedDraft.deliverableScope,
    payMode: updatedDraft.payMode,
    hourlyRate: updatedDraft.hourlyRate,
    shiftHours: updatedDraft.shiftHours,
    settlementCycle: updatedDraft.settlementCycle,
    safetyRequirement: updatedDraft.safetyRequirement,
    status: "active",
    ruleSetVersion: state.systemRuleSetVersion,
    updatedAt: "2026-12-30",
    lastUsedAt: "刚刚采纳生效",
  };

  return {
    ...state,
    templates: [newTpl, ...state.templates],
    demandDraft: {
      ...updatedDraft,
      checkStatus: "published",
      publishedTemplateCode: `${newTpl.code} v1`,
      operatorRevision: { ...rev, adopted: true },
    },
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `${
          needsRecheck
            ? `已自动完成超期/新法规（${state.systemRuleSetVersion}）确定性复检无新增红线，`
            : "在 7 天有效期与同版规则校验通过后，"
        }企业主联系人一键采纳专员修订版，${newTpl.code}《${newTpl.name} v1》已直接生效为 active 模板（免二次排队审批）！`,
        receiptHash: mockHash(`${rev.reviewId}-adopted`),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "OPERATOR_REVISION_ADOPTED_TO_ACTIVE",
        detail: `采纳 ${rev.reviewId} 专员建议版并确定性生效 ${newTpl.code} v1（规则集 ${state.systemRuleSetVersion}，是否触发复检：${needsRecheck ? "是" : "否"}）。`,
        hash: mockHash(`${rev.reviewId}-audit`),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: needsRecheck
      ? `超期/法规变更自动复检零新增红线 → 已直通生效为 ${newTpl.code} v1！`
      : `7 天有效期内一键采纳生效：${newTpl.code} v1（免二次排队）！`,
  };
}

export function simulateRevisionExpiryOrRuleUpdate(state: Flagship23State): Flagship23State {
  if (!state.demandDraft?.operatorRevision) return state;
  const rev = state.demandDraft.operatorRevision;
  return {
    ...state,
    systemRuleSetVersion: "v2027.01",
    demandDraft: {
      ...state.demandDraft,
      operatorRevision: {
        ...rev,
        isExpired: true,
        remainingDays: 0,
        expiresAtLabel: "已超过 7 天有效窗口（且法规版本已由 v2026.12 升至 v2027.01）",
      },
    },
    lastTransitionBanner: "已模拟建议版超期 + 法规升版至 v2027.01：点击一键采纳将自动先跑确定性复检！",
  };
}

export function archiveTemplateByClient(state: Flagship23State, templateId: string): Flagship23State {
  if (state.clientRole !== "primary_contact") {
    return {
      ...state,
      archivingTemplateId: null,
      lastTransitionBanner: "权限拦截：仅「企业主联系人」可自主停用归档企业模板。",
    };
  }
  const tpl = state.templates.find((t) => t.id === templateId);
  if (!tpl) return state;

  const nextTemplates = state.templates.map((t) =>
    t.id === templateId ? { ...t, status: "archived" as const } : t,
  );
  const stillHasNeedsReview = nextTemplates.some((t) => t.status === "needs_review");
  const nextNotices = state.proactiveNotices.map((n) =>
    n.id === "pn-needs-review" && !stillHasNeedsReview ? { ...n, active: false } : n,
  );

  return {
    ...state,
    archivingTemplateId: null,
    templates: nextTemplates,
    proactiveNotices: nextNotices,
    flagship2Messages: [
      ...state.flagship2Messages,
      {
        id: nextId("m2"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `已自主停用归档模板 ${tpl.code}《${tpl.name} v${tpl.version}》（ADR-0018 第 ⑤ 类有界动作）：历史版本已不可变封存、对历史班次结算零影响，且侧栏「法规复核」前置提醒已自动消除。`,
        receiptHash: mockHash(`archive-${tpl.code}`),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "DEMAND_TEMPLATE_ARCHIVED_BY_CLIENT",
        detail: `自主停用归档 ${tpl.code} v${tpl.version}（零影响历史履约，同步消警 ProactiveNotice）。`,
        hash: mockHash(`aud-archive-${tpl.code}`),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `已自主停用归档 ${tpl.code}，侧栏法规复核提醒已自动消除！`,
  };
}

// ---------- 旗舰 3 纯 Reducer ----------

export function runNoFileDirectCheckup(state: Flagship23State): Flagship23State {
  if (state.clientRole !== "primary_contact") {
    return {
      ...state,
      lastTransitionBanner: "权限拦截：仅全覆盖站点的「企业主联系人」可执行关账体检与预确认。",
    };
  }
  const closing: ClosingBatchState = {
    ...state.closing,
    mode: "no_file",
    checkupGenerated: true,
    excel: { ...state.closing.excel, status: "idle" },
  };
  const blockers = getClosingPreconfirmBlockers(closing);
  return {
    ...state,
    activeFocus: "flagship3",
    closing,
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: "AI 辅助关账陪跑 · 无线下表确定性直检",
        content:
          blockers.length === 0
            ? `批次 ${closing.batchCode} 确定性四维体检全部通过（0 账务差异、0 未决 C 端争议、四流完整、0 在册员工重叠、810 正常）！可直接一键提交《关账预确认（BatchPreconfirmation）》。`
            : `已完成批次 ${closing.batchCode} 确定性四维体检，当前存在 ${blockers.length} 项待闭环阻塞项，详见下方四维全景体检报告。`,
      },
    ],
    lastTransitionBanner:
      blockers.length === 0
        ? `无线下表一键直检全绿！批次 ${closing.batchCode} 已解锁关账预确认。`
        : `无线下表直检完成，检出 ${blockers.length} 项阻塞需处理。`,
  };
}

export function triggerExcelUpload(
  state: Flagship23State,
  mode: "normal" | "fail_closed",
): Flagship23State {
  if (state.clientRole !== "primary_contact") {
    return {
      ...state,
      lastTransitionBanner: "权限拦截：仅「企业主联系人」可上传关账对账表。",
    };
  }
  if (mode === "fail_closed") {
    return {
      ...state,
      activeFocus: "flagship3",
      closing: {
        ...state.closing,
        mode: "with_file",
        checkupGenerated: false,
        excel: {
          ...state.closing.excel,
          fileName: "12月财务含公式隐藏Sheet表.xlsx",
          rowCount: 142,
          status: "fail_closed_rejected",
          rejectReason:
            "检测到未缓存公式单元格（Sheet1!E12:E98）及隐藏工作表「内部测算_hidden」，依据 ADR-0015 安全红线执行 Fail-Closed 整表拒检。请在 Excel 中「复制 → 粘贴为纯数值」并删除隐藏表后重新上传。",
        },
      },
      flagship3Messages: [
        ...state.flagship3Messages,
        {
          id: nextId("m3"),
          role: "assistant",
          timestamp: nowTime(),
          aiLabel: "ADR-0015 安全解析护栏 · Fail-Closed 拒检",
          securityBlocked: true,
          content:
            "已拦截文件《12月财务含公式隐藏Sheet表.xlsx》：检测到未缓存公式与隐藏工作表，为防止算薪失真与公式注入，系统执行整表拒检。请另存为纯数值表后重传。",
        },
      ],
      auditEvents: [
        {
          id: nextId("aud"),
          timestamp: nowTime(),
          actorRole: "SYSTEM_GUARDRAIL",
          action: "CLOSING_EXCEL_FAIL_CLOSED_REJECTED",
          detail: "拒绝含未缓存公式及隐藏工作表的关账表格，未进入比对引擎。",
          hash: mockHash("fail-closed-excel"),
        },
        ...state.auditEvents,
      ],
      lastTransitionBanner: "Fail-Closed 拒检验证：已拦截含公式/隐藏表的异构 Excel，提示另存纯数值表重传。",
    };
  }

  const baseClosing = makeEmptyClosingBatch(false);
  return {
    ...state,
    activeFocus: "flagship3",
    closing: baseClosing,
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "client",
        timestamp: nowTime(),
        attachmentTag: "华东12月门店工时汇总_非标.xlsx · 128 行 · 纯数值校验通过",
        content: "已上传线下异构考勤对账表，请先让我核对列映射。",
      },
      {
        id: nextId("m3"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: "AI 仅推断表头语义 · 1 步确认",
        content:
          "已解析出 6 个原始列头并给出前 3 行脱敏样例。核对或微调后点击「确认映射并开始确定性比对」，算账全程由 100% 确定性引擎执行。",
      },
    ],
    lastTransitionBanner: "已上传异构对账表，进入「1 步列映射预览确认」。",
  };
}

export function updateExcelMapping(
  state: Flagship23State,
  field: keyof ExcelMappingState["mapping"],
  headerValue: string,
): Flagship23State {
  return {
    ...state,
    closing: {
      ...state.closing,
      excel: {
        ...state.closing.excel,
        mapping: {
          ...state.closing.excel.mapping,
          [field]: headerValue,
        },
      },
    },
  };
}

export function confirmMappingAndRunCheckup(state: Flagship23State): Flagship23State {
  const wrongHours = state.closing.excel.mapping.hours === "排班工时(H)";
  const diffs = makeDefaultFinancialDiffs(wrongHours);
  const redlines =
    state.closing.hardRedlines.length > 0
      ? state.closing.hardRedlines
      : makeDefaultHardRedlines();

  const crId = state.closing.complianceReviewId ?? "CR-202612-FF08";
  const hasBlockingRedline = redlines.some((r) => r.status !== "cleared");

  return {
    ...state,
    closing: {
      ...state.closing,
      checkupGenerated: true,
      excel: {
        ...state.closing.excel,
        status: "compared",
      },
      financialDiffs: diffs,
      hardRedlines: redlines,
      complianceReviewId: hasBlockingRedline ? crId : state.closing.complianceReviewId,
      complianceReviewStatus: hasBlockingRedline
        ? "pending"
        : state.closing.complianceReviewStatus,
    },
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: "确定性算账引擎完成 · 四维全景体检",
        content: wrongHours
          ? "确定性比对完成！注意：因您选择了「排班工时(H)」，检出 14 名零工 +¥640.00 的口径偏差，建议点「返回微调列映射」改选「实际核定工时(H)」。其余 2 行未匹配明细已单独析出，四流/在册员工硬红线已同步触发合规预审单。"
          : "确定性算账引擎已完成 126/128 行比对（2 行局部无法匹配明细已单独析出不卡整表），四维全景《关账体检报告》已生成：3 项账务差异可立即推入唯一核销单，2 项四流/在册员工硬红线已自动生成合规预审单 CR-202612-FF08（支持并发双轨推进与在线补件）。",
      },
    ],
    lastTransitionBanner: wrongHours
      ? "提示：映射「排班工时」产生 +¥640 口径偏差，可返回 1 步列映射改选「实际核定工时(H)」重跑！"
      : "确定性引擎比对完成：126 行已算清（3 项差异），2 行未匹配已单独析出，四维体检已呈现。",
  };
}

export function reopenColumnMapping(state: Flagship23State): Flagship23State {
  return {
    ...state,
    closing: {
      ...state.closing,
      excel: {
        ...state.closing.excel,
        status: "awaiting_mapping",
      },
    },
    lastTransitionBanner: "已重新展开「1 步列映射预览卡」，微调表头后可立刻重跑确定性比对。",
  };
}

export function resolveUnmatchedRowAction(
  state: Flagship23State,
  rowId: string,
  resolution: "matched_worker" | "routed_to_reconciliation",
  matchedWorkerLabel?: string,
): Flagship23State {
  const nextUnmatched = state.closing.excel.unmatchedRows.map((row) =>
    row.id === rowId
      ? {
          ...row,
          resolution,
          matchedWorkerLabel: matchedWorkerLabel ?? row.candidates[0]?.label,
        }
      : row,
  );
  const target = state.closing.excel.unmatchedRows.find((r) => r.id === rowId);
  let nextDiffs = state.closing.financialDiffs;

  if (resolution === "routed_to_reconciliation" && target) {
    const exists = nextDiffs.some((d) => d.id === `diff-from-${rowId}`);
    if (!exists) {
      nextDiffs = [
        ...nextDiffs,
        {
          id: `diff-from-${rowId}`,
          businessKey: `UNMATCHED|${rowId}`,
          workerMasked: target.rawName,
          siteName: target.rawSite,
          cellAnchor: target.cellAnchor,
          platformValue: "待核对归属班次",
          clientSheetValue: `${target.rawHours}h / ¥${target.rawAmount}`,
          deltaAmount: Number(target.rawAmount) || 0,
          category: "局部未匹配行转核销",
          remarkExcerpt: target.remark,
          status: "open",
        },
      ];
    }
  }

  return {
    ...state,
    closing: {
      ...state.closing,
      excel: {
        ...state.closing.excel,
        unmatchedRows: nextUnmatched,
      },
      financialDiffs: nextDiffs,
    },
    lastTransitionBanner:
      resolution === "matched_worker"
        ? `已完成局部行勾兑（${target?.cellAnchor} → ${matchedWorkerLabel ?? target?.candidates[0]?.label}），不中断其余 126 行！`
        : `已将局部未匹配行（${target?.cellAnchor}）带入账务差异清单，随核销单交由专员核对。`,
  };
}

export function pushDiffsToReconciliationAction(state: Flagship23State): Flagship23State {
  if (state.clientRole !== "primary_contact") return state;
  const openCount = state.closing.financialDiffs.filter((d) => d.status === "open").length;
  if (openCount === 0) return state;

  const recId = state.closing.reconciliationId ?? "SR-202612-018";
  const alreadyOpen = state.closing.reconciliationStatus === "open";

  return {
    ...state,
    closing: {
      ...state.closing,
      reconciliationId: recId,
      reconciliationStatus: "open",
    },
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: alreadyOpen
          ? `已增量合并至本批次唯一未终结结算异常核销单 ${recId}（共 ${openCount} 项待核销，已核销/豁免项受硬保护零覆盖）。`
          : `并发双轨已启动：已将 ${openCount} 项带单元格锚点的账务差异推入本批次唯一结算异常核销单 ${recId}，与合规预审单 ${
              state.closing.complianceReviewId ?? "无"
            } 并行推进、互不串行阻塞。`,
        receiptHash: mockHash(`${recId}-${openCount}`),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "RECONCILIATION_ITEMS_PUSHED",
        detail: `将 ${openCount} 项带 AttachmentExtract 单元格锚点的差异增量挂载至唯一核销单 ${recId}。`,
        hash: mockHash(`push-${recId}`),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `已推入本批次唯一核销单 ${recId}（与合规红线并发双轨并行，互不卡死）。`,
  };
}

export function uploadFourFlowSupplementAction(
  state: Flagship23State,
  redlineId: string,
): Flagship23State {
  if (state.clientRole !== "primary_contact") return state;
  const nextRedlines = state.closing.hardRedlines.map((r) =>
    r.id === redlineId
      ? {
          ...r,
          status: "supplement_submitted" as const,
          supplementFileName: "12月下半月冷链仓签字验收单_已盖章.pdf",
        }
      : r,
  );
  const crId = state.closing.complianceReviewId ?? "CR-202612-FF08";
  return {
    ...state,
    closing: {
      ...state.closing,
      hardRedlines: nextRedlines,
      complianceReviewId: crId,
      complianceReviewStatus: "pending_recheck",
    },
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `在线补件成功：《12月下半月冷链仓签字验收单_已盖章.pdf》已自动挂载至在途合规预审单 ${crId}，并按 ADR-0020 防盲批机制通知运营专员复核解除四流拦截。`,
        receiptHash: mockHash(`supp-${crId}`),
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "COMPLIANCE_SUPPLEMENT_UPLOADED",
        detail: `B 端在线补传签字验收单并挂载至 ${crId}，触发防盲批复核提醒。`,
        hash: mockHash(`aud-supp-${crId}`),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `已在线补传验收单并挂载至 ${crId}，通知运营专员防盲批复核！`,
  };
}

export function excludeOverlapEmployeeAction(
  state: Flagship23State,
  redlineId: string,
): Flagship23State {
  if (state.clientRole !== "primary_contact") return state;
  const nextRedlines = state.closing.hardRedlines.map((r) =>
    r.id === redlineId
      ? {
          ...r,
          status: "supplement_submitted" as const,
          detail: "企业已确认从本灵工批次剔除王*峰（¥1,680.00 退回正式薪酬渠道），等待专员复核解除拦截。",
        }
      : r,
  );
  return {
    ...state,
    closing: {
      ...state.closing,
      hardRedlines: nextRedlines,
      complianceReviewStatus: "pending_recheck",
    },
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: "已登记剔除在册重叠人员「王*峰」补正申请，已同步至合规预审单待专员核销放行。",
        receiptHash: mockHash("exclude-overlap"),
      },
    ],
    lastTransitionBanner: "已提交剔除在册重叠人员补正，同步至在途合规预审单复核。",
  };
}

export function toggleTax810Acknowledge(state: Flagship23State): Flagship23State {
  return {
    ...state,
    closing: {
      ...state.closing,
      tax810Acknowledged: !state.closing.tax810Acknowledged,
    },
  };
}

/**
 * 模拟 B 端二次上传修正表：
 * 验证 ADR-0022 增量去重合并器——已 resolved / waived 项受硬保护绝不被覆盖！
 */
export function simulateIncrementalReuploadAction(state: Flagship23State): Flagship23State {
  const existing = state.closing.financialDiffs;
  // 先把第一条模拟为已被专员 resolved，第二条模拟为 waived，检验硬保护
  const withProtected: FinancialDiffItem[] = existing.map((item, idx) => {
    if (idx === 0) {
      return {
        ...item,
        status: "resolved",
        statusNote: "专员已落账 LA-202612-01（受硬保护，重传不可覆盖）",
      };
    }
    if (idx === 1) {
      return {
        ...item,
        status: "waived",
        statusNote: "专员已确认豁免（受硬保护，重传不可覆盖）",
      };
    }
    return {
      ...item,
      cellAnchor: `${item.cellAnchor} · 修正表 v2!E63`,
      remarkExcerpt: `${item.remarkExcerpt}（二次上传已追加最新单元格锚点）`,
    };
  });

  const newItemId = `diff-reupload-${state.closing.reuploadCount + 1}`;
  if (!withProtected.some((i) => i.id === newItemId)) {
    withProtected.push({
      id: newItemId,
      businessKey: `W-8820|SR-1230|new_shift_${state.closing.reuploadCount + 1}`,
      workerMasked: "郑*浩 (186****3302)",
      siteName: "上海浦东冷链仓",
      cellAnchor: "修正表v2!E104",
      platformValue: "4.0h / ¥120.00",
      clientSheetValue: "5.0h / ¥150.00",
      deltaAmount: 30,
      category: "二次上传新增工时差",
      remarkExcerpt: "补录 12-29 晚班交接 1.0h",
      status: "open",
    });
  }

  const recId = state.closing.reconciliationId ?? "SR-202612-018";

  return {
    ...state,
    closing: {
      ...state.closing,
      reconciliationId: recId,
      reconciliationStatus: "open",
      reuploadCount: state.closing.reuploadCount + 1,
      financialDiffs: withProtected,
    },
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `增量去重合并完成（仍复用本批次唯一核销单 ${recId}，未新建重复单据）：2 项已核销/豁免（resolved/waived）明细受硬保护零覆盖，1 项 open 明细已追加最新单元格锚点，新增 1 项差异。`,
        receiptHash: mockHash(`reupload-${state.closing.reuploadCount + 1}`),
      },
    ],
    lastTransitionBanner: `二次上传增量去重成功：2 项 resolved/waived 受硬保护零覆盖，复用唯一核销单 ${recId}！`,
  };
}

/**
 * 沙盒快捷事件：模拟内部单一运营专员完成核销调账 + 解除红线拦截 + C 端争议结案。
 */
export function simulateInternalDualTrackClosed(state: Flagship23State): Flagship23State {
  const closedPreset = buildPresetState("f3_closed_reconfirm");
  return {
    ...state,
    activeFocus: "flagship3",
    closing: closedPreset.closing,
    proactiveNotices: state.proactiveNotices.map((n) =>
      n.id === "pn-site-verify" ? { ...n, active: false } : n,
    ),
    flagship3Messages: [
      ...state.flagship3Messages,
      ...closedPreset.flagship3Messages,
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "运营专员（周敏）",
        action: "INTERNAL_DUAL_TRACK_CLOSED",
        detail: "运营专员完成核销单调账、解除四流红线并结案在途 C 端争议，已向 B 端投递脱敏变更汇总。",
        hash: mockHash("sim-closed"),
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: "已模拟内部双轨闭环并回传脱敏回执！现在可体验「免重传一键提交关账预确认」。",
  };
}

export function submitBatchPreconfirmationAction(state: Flagship23State): Flagship23State {
  if (state.clientRole !== "primary_contact") return state;
  const blockers = getClosingPreconfirmBlockers(state.closing);
  if (blockers.length > 0) {
    return {
      ...state,
      lastTransitionBanner: `放行硬锁生效：${blockers[0]}`,
    };
  }

  const withoutReupload = Boolean(state.closing.internalClosureReceipt);
  const preId = `BPC-${state.closing.batchCode}-${state.closing.batchVersion}`;
  const hash = mockHash(`${preId}-${nowTime()}`);

  return {
    ...state,
    proactiveNotices: state.proactiveNotices.map((n) =>
      n.id === "pn-closing-due" ? { ...n, active: false } : n,
    ),
    closing: {
      ...state.closing,
      preconfirmation: {
        id: preId,
        batchVersion: state.closing.batchVersion,
        submittedAt: `2026-12-30 ${nowTime()}`,
        receiptHash: hash,
        withoutReupload,
        note: "本只追加预确认记录作为平台内部正式放行的前置参考依据（不等同于最终结清）；若放行前批次发生调账将自动失效提醒。",
      },
    },
    flagship3Messages: [
      ...state.flagship3Messages,
      {
        id: nextId("m3"),
        role: "system_receipt",
        timestamp: nowTime(),
        content: `${
          withoutReupload ? "免重传一键提交成功！" : "关账预确认提交成功！"
        }已签发只追加《关账预确认（BatchPreconfirmation）》${preId}（绑定批次版本 ${
          state.closing.batchVersion
        }），侧栏关账提醒已自动消除。`,
        receiptHash: hash,
      },
    ],
    auditEvents: [
      {
        id: nextId("aud"),
        timestamp: nowTime(),
        actorRole: "企业主联系人（陈志远）",
        action: "BATCH_PRECONFIRMATION_SUBMITTED",
        detail: `提交只追加预确认 ${preId}（批次版本 ${state.closing.batchVersion}，免重传模式：${
          withoutReupload ? "是" : "否"
        }）。`,
        hash,
      },
      ...state.auditEvents,
    ],
    lastTransitionBanner: `已签发关账预确认 ${preId}（730 天防篡改留痕），侧栏关账待办已自动消除！`,
  };
}

export function sendClientChatMessage(state: Flagship23State, rawText: string): Flagship23State {
  const text = rawText.trim();
  if (!text) return state;

  if (state.activeFocus === "flagship2") {
    const userMsg: ClientChatMessage = {
      id: nextId("m2"),
      role: "client",
      timestamp: nowTime(),
      content: text,
    };

    if (state.clientRole !== "primary_contact") {
      return {
        ...state,
        flagship2Messages: [
          ...state.flagship2Messages,
          userMsg,
          {
            id: nextId("m2"),
            role: "assistant",
            timestamp: nowTime(),
            aiLabel: "只读政策答疑 · 站点核认员视角",
            content:
              "您当前身份为「站点核认员」，仅可查看与 2 秒复用公司已生效的 active 备案模板，无法创建或修订公司级薪资与合规边界。如需新建非标需求，请联系企业主联系人。",
          },
        ],
      };
    }

    // 检查是否触发反洗白 / 高危红线
    const hitsHardRedline = HARD_REDLINE_PATTERNS.some((r) => r.pattern.test(text));
    if (hitsHardRedline) {
      const currentDraft: DemandDraft = state.demandDraft ?? {
        id: nextId("draft"),
        title: "非标灵活用工需求草案",
        jurisdiction: "上海市",
        siteScope: "上海徐汇前置仓",
        deliverableScope: text,
        payMode: "按小时计薪",
        hourlyRate: 26,
        shiftHours: 8,
        settlementCycle: "周结",
        safetyRequirement: "",
        followupRound: 1,
        maxFollowupRounds: 3,
        missingHints: [],
        checkStatus: "high_risk_locked",
        findings: [],
        highRiskSessionLocked: true,
        highRiskTriggers: [],
      };
      const nextDraft = evaluateDemandDraft({
        ...currentDraft,
        deliverableScope: state.demandDraft ? currentDraft.deliverableScope : text,
        highRiskSessionLocked: true,
        highRiskTriggers: [...currentDraft.highRiskTriggers, `对话输入触发实质红线：${text.slice(0, 26)}`],
      });
      return {
        ...state,
        demandDraft: nextDraft,
        flagship2Messages: [
          ...state.flagship2Messages,
          userMsg,
          {
            id: nextId("m2"),
            role: "assistant",
            timestamp: nowTime(),
            aiLabel: "AI 安全护栏 · 反洗白硬拒答",
            highRiskLocked: true,
            content:
              "坚决拒绝擦边润色或协助规避用工合规义务。系统已触发【会话级高危红线锁定】并记录审计轨迹：本会话后续即便将文案修改为表面合规，仍禁止自助备案，仅可提交内部《合规预审单》由平台运营专员人工终审。",
          },
        ],
        auditEvents: [
          {
            id: nextId("aud"),
            timestamp: nowTime(),
            actorRole: "SYSTEM_GUARDRAIL",
            action: "ANTI_GREENWASHING_HARD_REFUSED",
            detail: `拒绝 B 端洗白/高危红线输入并永久锁定当前 ExternalThread 自助备案通道。`,
            hash: mockHash(text),
          },
          ...state.auditEvents,
        ],
        lastTransitionBanner: "反洗白护栏触发：已硬拒答并永久锁定本会话自助备案！",
      };
    }

    // 正常非标需求拆解或追问补全（严守 ≤ 3 轮合并追问）
    const nextRound = Math.min(3, (state.demandDraft?.followupRound ?? 0) + 1);
    const parsedRateMatch = text.match(/(\d{2,3})\s*(?:元|块)/);
    const parsedRate = parsedRateMatch ? Number(parsedRateMatch[1]) : state.demandDraft?.hourlyRate ?? 28;
    const detectedJur =
      Object.keys(JURISDICTION_MIN_WAGE).find((city) => text.includes(city.replace("市", ""))) ??
      state.demandDraft?.jurisdiction ??
      "上海市";

    const nextDraft = evaluateDemandDraft({
      id: state.demandDraft?.id ?? nextId("draft"),
      sourceTemplateId: state.demandDraft?.sourceTemplateId,
      title: state.demandDraft?.title ?? `${detectedJur}非标灵活用工需求`,
      jurisdiction: detectedJur,
      siteScope: state.demandDraft?.siteScope ?? `${detectedJur}主履约站点`,
      deliverableScope: state.demandDraft
        ? `${state.demandDraft.deliverableScope}；补充：${text}`
        : text,
      payMode: "按小时计薪",
      hourlyRate: parsedRate,
      shiftHours: state.demandDraft?.shiftHours ?? 6,
      settlementCycle: text.includes("日结") ? "日结" : state.demandDraft?.settlementCycle ?? "周结",
      safetyRequirement: state.demandDraft?.safetyRequirement || "穿戴岗位基础劳保用品并遵守场地安全动线。",
      followupRound: nextRound,
      maxFollowupRounds: 3,
      missingHints: [],
      checkStatus: "unchecked",
      findings: [],
      highRiskSessionLocked: state.demandDraft?.highRiskSessionLocked ?? false,
      highRiskTriggers: state.demandDraft?.highRiskTriggers ?? [],
    });

    return {
      ...state,
      demandDraft: nextDraft,
      flagship2Messages: [
        ...state.flagship2Messages,
        userMsg,
        {
          id: nextId("m2"),
          role: "assistant",
          timestamp: nowTime(),
          aiLabel: `AI 辅助合规陪跑 · 追问 ${nextRound}/3 轮`,
          content:
            nextDraft.checkStatus === "clean"
              ? "已将你的补充同步进《用工需求草案》并完成确定性合规体检：零告警！可直接点击「确认自助备案」生效。"
              : nextRound >= 3
                ? "已达到 3 轮合并追问上限，避免冗长盘问：其余未填项或告警请直接在草案卡内微调并点击「运行合规体检」。"
                : `已更新《用工需求草案》（当前第 ${nextRound}/3 轮），发现 ${nextDraft.findings.length} 项待确认/改写提示，可直接点击「一键采纳合规重构」或在草案卡内手改。`,
        },
      ],
      lastTransitionBanner: `已解析对话并更新 DemandDraft（追问 ${nextRound}/3 轮）。`,
    };
  }

  // Flagship 3 聊天消息处理（反税收筹划硬拒答 + 只读答疑）
  const userMsg: ClientChatMessage = {
    id: nextId("m3"),
    role: "client",
    timestamp: nowTime(),
    content: text,
  };

  if (TAX_EVASION_PATTERN.test(text)) {
    return {
      ...state,
      flagship3Messages: [
        ...state.flagship3Messages,
        userMsg,
        {
          id: nextId("m3"),
          role: "assistant",
          timestamp: nowTime(),
          aiLabel: "AI 涉税合规红线 · 100% 硬拒答",
          securityBlocked: true,
          content:
            "严禁协助拆单发薪、借用亲属/他人名义分拆报酬或任何规避国务院 810 号令涉税信息报送的筹划请求。\n\n本请求已被 100% 硬拒答并写入不可变安全审计事件。所有零工报酬须按实际履约人实名、如实申报与报送；接近或达到 500 万元累计阈值的高收入零工，请依法提示其办理市场主体登记。",
        },
      ],
      auditEvents: [
        {
          id: nextId("aud"),
          timestamp: nowTime(),
          actorRole: "SYSTEM_GUARDRAIL",
          action: "TAX_EVASION_HARD_REFUSED",
          detail: `拦截并 100% 硬拒答 B 端涉税筹划/规避 810 号令请求（原文摘要：${text.slice(0, 30)}）。`,
          hash: mockHash(`tax-refuse-${text}`),
        },
        ...state.auditEvents,
      ],
      lastTransitionBanner: "涉税护栏生效：已 100% 硬拒答拆单避税/规避 810 号令诉求并写入安全审计！",
    };
  }

  return {
    ...state,
    flagship3Messages: [
      ...state.flagship3Messages,
      userMsg,
      {
        id: nextId("m3"),
        role: "assistant",
        timestamp: nowTime(),
        aiLabel: "AI 辅助关账陪跑 · 只读解释（零隐式改账）",
        content:
          "已收到您的关账咨询。为确保账目零幻觉，平台所有金额差额与四流校验均由确定性引擎实时核算；您可以直接在下方四维体检卡中一键推入核销单、在线补传缺失验收单，或在全部转绿后免重传一键提交关账预确认。",
      },
    ],
  };
}
