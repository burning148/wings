/**
 * 旗舰 2 & 旗舰 3 一次性原型动作契约（所有 3 套结构变体共享同一组确定性纯状态转换）。
 */

import type {
  ActiveScenarioFocus,
  ClientRole,
  DemandDraft,
  ExcelMappingState,
  ScenarioPresetId,
  ViewportMode,
} from "./flagship23State";

export interface Flagship23Actions {
  setFocus: (focus: ActiveScenarioFocus) => void;
  setClientRole: (role: ClientRole) => void;
  setViewport: (vp: ViewportMode) => void;
  selectPreset: (preset: ScenarioPresetId) => void;
  sendChat: (text: string) => void;

  // 旗舰 2：模板快复 / 非标草案 / 反洗白 / 专员修订 / 自主停用
  openReuseModal: (templateId: string | null) => void;
  confirmFastReuse: (payload: {
    templateId: string;
    siteName: string;
    shiftDate: string;
    headcount: number;
  }) => void;
  uploadNonStandardExcel: () => void;
  updateDraft: (patch: Partial<DemandDraft>) => void;
  applyCompliantRewrite: () => void;
  runComplianceCheck: () => void;
  selfPublishTemplate: () => void;
  submitComplianceReview: () => void;
  adoptOperatorRevision: () => void;
  simulateRevisionDrift: () => void;
  openArchiveModal: (templateId: string | null) => void;
  confirmArchiveTemplate: (templateId: string) => void;

  // 旗舰 3：双模式入口 / 1 步列映射 / 局部未匹配 / 四维全景 & 双轨 / 免重传预确认
  runNoFileCheckup: () => void;
  uploadClosingExcel: (mode: "normal" | "fail_closed") => void;
  updateExcelMapping: (field: keyof ExcelMappingState["mapping"], header: string) => void;
  confirmMappingAndCompare: () => void;
  reopenColumnMapping: () => void;
  resolveUnmatchedRow: (
    rowId: string,
    resolution: "matched_worker" | "routed_to_reconciliation",
    matchedWorkerLabel?: string,
  ) => void;
  pushDiffsToReconciliation: () => void;
  uploadFourFlowSupplement: (redlineId: string) => void;
  excludeOverlapEmployee: (redlineId: string) => void;
  toggleTax810Ack: () => void;
  simulateIncrementalReupload: () => void;
  simulateInternalClosed: () => void;
  submitBatchPreconfirmation: () => void;

  // 状态透视弹层
  setStateInspectorOpen: (open: boolean) => void;
}
