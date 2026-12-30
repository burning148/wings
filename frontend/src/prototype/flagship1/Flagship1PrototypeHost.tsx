/**
 * 旗舰 1 三端统一对话式 Agent Hybrid UI 一次性原型宿主（严格仅在 import.meta.env.DEV 下加载）。
 *
 * - 统一 Wings 智能工作空间通用 Agent 聊天框基调（暖灰极简侧栏 + 中央 740px 对话画布 + 底部圆角输入框）
 * - 三套结构变体（?variant=A|B|C）对比「必要表格与结构化卡片」如何优雅融入同一聊天框体验
 * - 顶部轻控制条仅用于原型跨身份切换（零工端 ↔ 企业端 ↔ 运营端）与状态流转透视
 */

import { useMemo, useState } from "react";
import { Building2, Monitor, Shield, Smartphone, User } from "lucide-react";
import { AuditOriginalDialog } from "./AuditOriginalDialog";
import { Flagship1PrototypeSwitcher } from "./Flagship1PrototypeSwitcher";
import { VariantAInlineNarrative } from "./VariantAInlineNarrative";
import { VariantBHybridDrawer } from "./VariantBHybridDrawer";
import { VariantCStepperDock } from "./VariantCStepperDock";
import type { Flagship1Actions } from "./flagship1Actions";
import {
  appendWorkerEvidenceDuringReview,
  approveAtomicOneClick,
  buildPresetState,
  editApprovalCard,
  manualDispatchSiteVerification,
  openAnchoredThread,
  openOriginalAttachmentWithAudit,
  openPayoutFailedThread,
  recheckStaleApproval,
  rejectZeroWrite,
  sendUnifiedChatMessage,
  simulateMultiDisputeWithUpload,
  simulateSiteTimeout24h,
  submitDraftCard,
  submitSiteVerificationVerdict,
  triggerHighRiskIllegalDeduction,
  triggerPiplManualReview,
  triggerPromptInjectionGuard,
  updateDraftCard,
  type Flagship1State,
  type PortalKey,
  type ScenarioPresetId,
  type VariantKey,
} from "./flagship1State";
import "./flagship1.css";

function readVariantFromUrl(): VariantKey {
  if (typeof window === "undefined") return "A";
  const raw = new URLSearchParams(window.location.search).get("variant")?.toUpperCase();
  if (raw === "B" || raw === "C") return raw;
  return "A";
}

function writeVariantToUrl(next: VariantKey): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  url.searchParams.set("variant", next);
  window.history.replaceState({}, "", url.toString());
}

export default function Flagship1PrototypeHost() {
  const [variant, setVariant] = useState<VariantKey>(readVariantFromUrl);
  const [state, setState] = useState<Flagship1State>(() => buildPresetState("1a_start"));

  const handleSelectVariant = (next: VariantKey) => {
    setVariant(next);
    writeVariantToUrl(next);
  };

  const actions: Flagship1Actions = useMemo(
    () => ({
      setPortal: (portal: PortalKey) =>
        setState((prev) => ({ ...prev, activePortal: portal, surfaceTab: "chat" })),
      setWorkerView: (workerView) => setState((prev) => ({ ...prev, workerView })),
      setArtifactOpen: (artifactOpen) => setState((prev) => ({ ...prev, artifactOpen })),
      setSurfaceTab: (surfaceTab) => setState((prev) => ({ ...prev, surfaceTab })),
      setWorkerInlineTableOpen: (workerInlineTableOpen) =>
        setState((prev) => ({ ...prev, workerInlineTableOpen })),
      sendChat: (portal, text) =>
        setState((prev) => sendUnifiedChatMessage(prev, portal, text)),
      setSelectedTicket: (selectedTicketId) => setState((prev) => ({ ...prev, selectedTicketId })),
      setSelectedVerification: (selectedVerificationId) =>
        setState((prev) => ({ ...prev, selectedVerificationId })),
      openAnchoredShift: (shiftId) => setState((prev) => openAnchoredThread(prev, shiftId)),
      openPayoutFailed: (bankCardStatus) =>
        setState((prev) => openPayoutFailedThread(prev, bankCardStatus)),
      toggleBankCardStatus: () =>
        setState((prev) => ({
          ...prev,
          workerBankCardStatus:
            prev.workerBankCardStatus === "verified" ? "unverified" : "verified",
          lastTransitionBanner: `已切换零工银行卡状态为 ${
            prev.workerBankCardStatus === "verified" ? "unverified（异常）" : "verified（已校验）"
          }`,
        })),
      simulateMultiUpload: (attId) =>
        setState((prev) => simulateMultiDisputeWithUpload(prev, attId)),
      updateDraft: (draftId, patch) => setState((prev) => updateDraftCard(prev, draftId, patch)),
      submitDraft: (draftId) => setState((prev) => submitDraftCard(prev, draftId)),
      triggerPipl: () => setState((prev) => triggerPiplManualReview(prev)),
      triggerHighRisk: () => setState((prev) => triggerHighRiskIllegalDeduction(prev)),
      triggerPromptInjection: () => setState((prev) => triggerPromptInjectionGuard(prev)),
      appendEvidenceDuringReview: (ticketId) =>
        setState((prev) => appendWorkerEvidenceDuringReview(prev, ticketId)),
      submitSiteVerdict: (svId, payload) =>
        setState((prev) => submitSiteVerificationVerdict(prev, svId, payload)),
      simulateTimeout24h: (svId) => setState((prev) => simulateSiteTimeout24h(prev, svId)),
      recheckStale: (approvalId) => setState((prev) => recheckStaleApproval(prev, approvalId)),
      editApproval: (approvalId, patch) =>
        setState((prev) => editApprovalCard(prev, approvalId, patch)),
      approveAtomic: (approvalId) => setState((prev) => approveAtomicOneClick(prev, approvalId)),
      rejectZeroWrite: (approvalId) => setState((prev) => rejectZeroWrite(prev, approvalId)),
      manualDispatchSite: (ticketId) =>
        setState((prev) => manualDispatchSiteVerification(prev, ticketId)),
      viewOriginalAttachment: (attachmentId) =>
        setState((prev) => openOriginalAttachmentWithAudit(prev, attachmentId)),
      closeOriginalAttachment: () =>
        setState((prev) => ({ ...prev, viewingOriginalAttachmentId: null })),
    }),
    [],
  );

  const clientPendingCount = state.proactiveNotices.filter((n) => n.active).length;
  const operatorPendingCount = Object.values(state.approvalRequests).filter(
    (a) => a.status === "pending" || a.status === "stale_needs_recheck",
  ).length;
  const workerOpenTickets = state.tickets.filter((t) => t.status !== "resolved").length;

  const dialogAttachment =
    variant !== "B" && state.viewingOriginalAttachmentId
      ? state.attachments[state.viewingOriginalAttachmentId] ?? null
      : null;
  const latestViewAudit = state.auditEvents.find(
    (e) => e.action === "ATTACHMENT_ORIGINAL_VIEWED",
  );

  const handleSelectPreset = (preset: ScenarioPresetId) => {
    setState((prev) => ({
      ...buildPresetState(preset),
      workerViewport: prev.workerViewport,
    }));
  };

  return (
    <div className="u-host-root" data-variant={variant}>
      {/* 极轻量原型身份切换壳（用于跨端演示，非产品自身 Chrome） */}
      <header className="u-dev-ribbon">
        <div className="u-dev-brand">
          <span className="u-dev-pill">AI-Native 统一体验原型 #82</span>
          <span className="u-muted-xs">B/C 端手机优先 · 运营端桌面优先 · 共享同一聊天框语言</span>
        </div>

        <nav className="u-portal-switcher" aria-label="切换体验身份">
          <button
            type="button"
            className={state.activePortal === "worker" ? "is-active" : ""}
            onClick={() => actions.setPortal("worker")}
          >
            <User size={13} />
            <span>零工端 (/worker/*)</span>
            <span className="u-count">{workerOpenTickets}</span>
          </button>
          <button
            type="button"
            className={state.activePortal === "client" ? "is-active" : ""}
            onClick={() => actions.setPortal("client")}
          >
            <Building2 size={13} />
            <span>企业端 (/client/*)</span>
            {clientPendingCount > 0 && <span className="u-count is-alert">{clientPendingCount}</span>}
          </button>
          <button
            type="button"
            className={state.activePortal === "operator" ? "is-active" : ""}
            onClick={() => actions.setPortal("operator")}
          >
            <Shield size={13} />
            <span>运营端 (/)</span>
            {operatorPendingCount > 0 && (
              <span className="u-count is-alert">{operatorPendingCount}</span>
            )}
          </button>
        </nav>

        <div className="u-dev-tools">
          {state.activePortal !== "operator" ? (
            <button
              type="button"
              className="u-ghost-btn"
              onClick={() =>
                setState((prev) => ({
                  ...prev,
                  workerViewport: prev.workerViewport === "desktop" ? "mobile" : "desktop",
                }))
              }
            >
              {state.workerViewport === "mobile" ? (
                <>
                  <Monitor size={13} /> 手机端预览（点切桌面）
                </>
              ) : (
                <>
                  <Smartphone size={13} /> 桌面预览（点切手机端）
                </>
              )}
            </button>
          ) : (
            <span className="u-pill">运营端 · 桌面宽屏</span>
          )}
        </div>
      </header>

      {state.lastTransitionBanner && (
        <div className="u-transition-strip" role="status" aria-live="polite">
          <span>{state.lastTransitionBanner}</span>
        </div>
      )}

      <div className="u-stage-fill">
        {variant === "A" && <VariantAInlineNarrative state={state} actions={actions} />}
        {variant === "B" && <VariantBHybridDrawer state={state} actions={actions} />}
        {variant === "C" && <VariantCStepperDock state={state} actions={actions} />}
      </div>

      <AuditOriginalDialog
        attachment={dialogAttachment}
        latestViewAudit={latestViewAudit}
        onClose={actions.closeOriginalAttachment}
      />

      <Flagship1PrototypeSwitcher
        current={variant}
        onSelectVariant={handleSelectVariant}
        state={state}
        onSelectPreset={handleSelectPreset}
        onSimulateTimeout24h={() => {
          const pendingSv = Object.values(state.siteVerifications).find(
            (s) => s.status === "pending",
          );
          if (pendingSv) actions.simulateTimeout24h(pendingSv.id);
        }}
        onSimulateStaleAppend={() => {
          const pendingApr = Object.values(state.approvalRequests).find(
            (a) => a.status === "pending",
          );
          if (pendingApr) actions.appendEvidenceDuringReview(pendingApr.ticketId);
        }}
        onReset={() => handleSelectPreset("1a_start")}
      />
    </div>
  );
}
