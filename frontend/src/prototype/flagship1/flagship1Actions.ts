/**
 * 旗舰 1 三套 UI 原型共享的动作契约类型定义。
 * 仅传递纯意图回调，确保三套变体可以彻底自由地组织各自结构布局。
 */

import type { PortalKey } from "./flagship1State";

export interface Flagship1Actions {
  setPortal: (portal: PortalKey) => void;
  setWorkerView: (view: "ledger" | "thread" | "tickets") => void;
  setArtifactOpen: (open: boolean) => void;
  setSurfaceTab: (tab: "chat" | "table") => void;
  setWorkerInlineTableOpen: (open: boolean) => void;
  sendChat: (portal: PortalKey, text: string) => void;
  setSelectedTicket: (ticketId: string) => void;
  setSelectedVerification: (svId: string) => void;
  openAnchoredShift: (shiftId: string) => void;
  openPayoutFailed: (bankCardStatus: "verified" | "unverified") => void;
  toggleBankCardStatus: () => void;
  simulateMultiUpload: (attachmentId: "ATT-W-01" | "ATT-W-BLUR") => void;
  updateDraft: (draftId: string, patch: { claimedHours?: number; reason?: string }) => void;
  submitDraft: (draftId: string) => void;
  triggerPipl: () => void;
  triggerHighRisk: () => void;
  triggerPromptInjection: () => void;
  appendEvidenceDuringReview: (ticketId: string) => void;
  submitSiteVerdict: (
    svId: string,
    payload: {
      verdict: "confirmed" | "partially_confirmed" | "disputed";
      verdictHours?: number;
      verdictNote?: string;
      attachClientEvidence?: boolean;
    },
  ) => void;
  simulateTimeout24h: (svId: string) => void;
  recheckStale: (approvalId: string) => void;
  editApproval: (
    approvalId: string,
    patch: { approvedHours?: number; draftReply?: string; decisionNote?: string },
  ) => void;
  approveAtomic: (approvalId: string) => void;
  rejectZeroWrite: (approvalId: string) => void;
  manualDispatchSite: (ticketId: string) => void;
  viewOriginalAttachment: (attachmentId: string) => void;
  closeOriginalAttachment: () => void;
}
