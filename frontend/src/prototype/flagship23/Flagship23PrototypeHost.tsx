/**
 * 旗舰 2 & 3 B 端门户（/client/*）AI-Native Hybrid UI 一次性原型宿主（仅在 import.meta.env.DEV 下挂载）。
 *
 * 计划摘要：
 * 「基于旗舰 1 锁定的三端统一 AI-Native 手机优先聊天框基线，在 /prototype/flagship23 路由下通过 ?variant=A|B|C
 * 对比三种结构截然不同的高密度信息组织方案（内联手风琴流 / 置顶胶囊+聚焦工作层 / 内联分段 Tab 工作卡），
 * 覆盖旗舰 2 非标用工需求拆解与防假外包陪跑、以及旗舰 3 关账 1 步列映射 + 四维全景体检全部交互边界。」
 */

import { useMemo, useState } from "react";
import {
  Database,
  FileSpreadsheet,
  FileText,
  Monitor,
  Smartphone,
  UserCheck,
  UserCog,
} from "lucide-react";
import {
  ArchiveTemplateDialog,
  FastReuseTemplateDialog,
  LiveStateInspectorDialog,
} from "./ClientShellPrimitives";
import { Flagship23PrototypeSwitcher } from "./Flagship23PrototypeSwitcher";
import { VariantAInlineAccordion } from "./VariantAInlineAccordion";
import { VariantBPinnedFocusSheet } from "./VariantBPinnedFocusSheet";
import { VariantCTabbedWorkstation } from "./VariantCTabbedWorkstation";
import type { Flagship23Actions } from "./flagship23Actions";
import {
  adoptOperatorRevisionAction,
  applyCompliantRewrite,
  archiveTemplateByClient,
  buildPresetState,
  confirmMappingAndRunCheckup,
  excludeOverlapEmployeeAction,
  pushDiffsToReconciliationAction,
  reopenColumnMapping,
  resolveUnmatchedRowAction,
  runDemandComplianceCheckAction,
  runNoFileDirectCheckup,
  selfServicePublishTemplate,
  sendClientChatMessage,
  simulateIncrementalReuploadAction,
  simulateInternalDualTrackClosed,
  simulateRevisionExpiryOrRuleUpdate,
  startNonStandardUploadDemand,
  submitBatchPreconfirmationAction,
  submitDraftToComplianceReview,
  submitFastTemplateReuse,
  toggleTax810Acknowledge,
  triggerExcelUpload,
  updateDemandDraftFields,
  updateExcelMapping,
  uploadFourFlowSupplementAction,
  type ActiveScenarioFocus,
  type ClientRole,
  type Flagship23State,
  type ScenarioPresetId,
  type VariantKey,
} from "./flagship23State";
import "./flagship23.css";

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

export default function Flagship23PrototypeHost() {
  const [variant, setVariant] = useState<VariantKey>(readVariantFromUrl);
  const [state, setState] = useState<Flagship23State>(() =>
    buildPresetState("f2_copilot_low_med"),
  );

  const handleSelectVariant = (next: VariantKey) => {
    setVariant(next);
    writeVariantToUrl(next);
  };

  const actions: Flagship23Actions = useMemo(
    () => ({
      setFocus: (focus: ActiveScenarioFocus) =>
        setState((prev) => {
          if (focus === prev.activeFocus) return prev;
          const fallbackPreset: ScenarioPresetId =
            focus === "flagship2" ? "f2_copilot_low_med" : "f3_four_dim_dual_track";
          if (
            (focus === "flagship2" && prev.flagship2Messages.length === 0) ||
            (focus === "flagship3" && prev.flagship3Messages.length === 0)
          ) {
            return {
              ...buildPresetState(fallbackPreset),
              viewport: prev.viewport,
              clientRole: prev.clientRole,
            };
          }
          return { ...prev, activeFocus: focus };
        }),
      setClientRole: (clientRole: ClientRole) =>
        setState((prev) => ({
          ...prev,
          clientRole,
          lastTransitionBanner:
            clientRole === "primary_contact"
              ? "已切换角色：企业主联系人（拥有模板备案/修订/停用与全覆盖关账权责）"
              : "已切换角色：站点核认员（仅可查看/2 秒复用 active 模板，禁用模板变更与关账对账）",
        })),
      setViewport: (viewport) => setState((prev) => ({ ...prev, viewport })),
      selectPreset: (preset) =>
        setState((prev) => ({
          ...buildPresetState(preset),
          viewport: prev.viewport,
          clientRole: prev.clientRole,
        })),
      sendChat: (text) => setState((prev) => sendClientChatMessage(prev, text)),

      openReuseModal: (reusingTemplateId) =>
        setState((prev) => ({ ...prev, reusingTemplateId })),
      confirmFastReuse: (payload) =>
        setState((prev) => submitFastTemplateReuse(prev, payload)),
      uploadNonStandardExcel: () =>
        setState((prev) => startNonStandardUploadDemand(prev)),
      updateDraft: (patch) => setState((prev) => updateDemandDraftFields(prev, patch)),
      applyCompliantRewrite: () => setState((prev) => applyCompliantRewrite(prev)),
      runComplianceCheck: () =>
        setState((prev) => runDemandComplianceCheckAction(prev)),
      selfPublishTemplate: () => setState((prev) => selfServicePublishTemplate(prev)),
      submitComplianceReview: () =>
        setState((prev) => submitDraftToComplianceReview(prev)),
      adoptOperatorRevision: () =>
        setState((prev) => adoptOperatorRevisionAction(prev)),
      simulateRevisionDrift: () =>
        setState((prev) => simulateRevisionExpiryOrRuleUpdate(prev)),
      openArchiveModal: (archivingTemplateId) =>
        setState((prev) => ({ ...prev, archivingTemplateId })),
      confirmArchiveTemplate: (templateId) =>
        setState((prev) => archiveTemplateByClient(prev, templateId)),

      runNoFileCheckup: () => setState((prev) => runNoFileDirectCheckup(prev)),
      uploadClosingExcel: (mode) =>
        setState((prev) => triggerExcelUpload(prev, mode)),
      updateExcelMapping: (field, header) =>
        setState((prev) => updateExcelMapping(prev, field, header)),
      confirmMappingAndCompare: () =>
        setState((prev) => confirmMappingAndRunCheckup(prev)),
      reopenColumnMapping: () => setState((prev) => reopenColumnMapping(prev)),
      resolveUnmatchedRow: (rowId, resolution, matchedWorkerLabel) =>
        setState((prev) =>
          resolveUnmatchedRowAction(prev, rowId, resolution, matchedWorkerLabel),
        ),
      pushDiffsToReconciliation: () =>
        setState((prev) => pushDiffsToReconciliationAction(prev)),
      uploadFourFlowSupplement: (redlineId) =>
        setState((prev) => uploadFourFlowSupplementAction(prev, redlineId)),
      excludeOverlapEmployee: (redlineId) =>
        setState((prev) => excludeOverlapEmployeeAction(prev, redlineId)),
      toggleTax810Ack: () => setState((prev) => toggleTax810Acknowledge(prev)),
      simulateIncrementalReupload: () =>
        setState((prev) => simulateIncrementalReuploadAction(prev)),
      simulateInternalClosed: () =>
        setState((prev) => simulateInternalDualTrackClosed(prev)),
      submitBatchPreconfirmation: () =>
        setState((prev) => submitBatchPreconfirmationAction(prev)),

      setStateInspectorOpen: (stateInspectorOpen) =>
        setState((prev) => ({ ...prev, stateInspectorOpen })),
    }),
    [],
  );

  const reusingTemplate = state.reusingTemplateId
    ? state.templates.find((t) => t.id === state.reusingTemplateId) ?? null
    : null;
  const archivingTemplate = state.archivingTemplateId
    ? state.templates.find((t) => t.id === state.archivingTemplateId) ?? null
    : null;

  return (
    <div className="b-host-root" data-variant={variant}>
      {/* 顶部极轻原型控制条（非产品自身 Chrome，用于切换旗舰 2/3、B 端权限与手机/桌面视口） */}
      <header className="b-dev-ribbon">
        <div className="b-dev-brand">
          <span className="b-dev-pill">B 端 AI-Native 原型 #83</span>
          <span className="b-muted-xs">手机端优先 · 旗舰 2 合规陪跑 & 旗舰 3 关账体检</span>
        </div>

        <nav className="b-focus-switcher" aria-label="切换旗舰场景">
          <button
            type="button"
            className={state.activeFocus === "flagship2" ? "is-active" : ""}
            onClick={() => actions.setFocus("flagship2")}
          >
            <FileText size={13} /> 旗舰 2 · 非标需求合规陪跑
          </button>
          <button
            type="button"
            className={state.activeFocus === "flagship3" ? "is-active" : ""}
            onClick={() => actions.setFocus("flagship3")}
          >
            <FileSpreadsheet size={13} /> 旗舰 3 · 关账对账与四流体检
          </button>
        </nav>

        <div className="b-dev-tools">
          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={() =>
              actions.setClientRole(
                state.clientRole === "primary_contact"
                  ? "site_verifier"
                  : "primary_contact",
              )
            }
          >
            {state.clientRole === "primary_contact" ? (
              <>
                <UserCheck size={13} /> 企业主联系人（点切核认员）
              </>
            ) : (
              <>
                <UserCog size={13} /> 站点核认员（点切主联系人）
              </>
            )}
          </button>

          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={() =>
              actions.setViewport(state.viewport === "mobile" ? "desktop" : "mobile")
            }
          >
            {state.viewport === "mobile" ? (
              <>
                <Monitor size={13} /> 手机 404px（切桌面）
              </>
            ) : (
              <>
                <Smartphone size={13} /> 桌面宽屏（切手机）
              </>
            )}
          </button>

          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={() => actions.setStateInspectorOpen(true)}
          >
            <Database size={13} /> 状态 ({state.auditEvents.length})
          </button>
        </div>
      </header>

      {state.lastTransitionBanner && (
        <div className="b-transition-strip" role="status" aria-live="polite">
          {state.lastTransitionBanner}
        </div>
      )}

      <div className="b-stage-fill">
        {variant === "A" && <VariantAInlineAccordion state={state} actions={actions} />}
        {variant === "B" && <VariantBPinnedFocusSheet state={state} actions={actions} />}
        {variant === "C" && <VariantCTabbedWorkstation state={state} actions={actions} />}
      </div>

      <FastReuseTemplateDialog
        template={reusingTemplate}
        onClose={() => actions.openReuseModal(null)}
        onConfirm={actions.confirmFastReuse}
      />

      <ArchiveTemplateDialog
        template={archivingTemplate}
        onClose={() => actions.openArchiveModal(null)}
        onConfirm={actions.confirmArchiveTemplate}
      />

      <LiveStateInspectorDialog
        state={state}
        onClose={() => actions.setStateInspectorOpen(false)}
      />

      <Flagship23PrototypeSwitcher
        current={variant}
        onSelectVariant={handleSelectVariant}
        state={state}
        onSelectPreset={actions.selectPreset}
        onSimulateInternalClosed={actions.simulateInternalClosed}
        onSimulateReupload={actions.simulateIncrementalReupload}
        onOpenStateInspector={() => actions.setStateInspectorOpen(true)}
        onReset={() => actions.selectPreset("f2_copilot_low_med")}
      />
    </div>
  );
}
