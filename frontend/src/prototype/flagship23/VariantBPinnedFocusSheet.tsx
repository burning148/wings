/**
 * 方案 B：轻对话流 + 顶部 44px 置顶活体胶囊 & 原生 <dialog> 聚焦工作层（Pinned Context Pill + Focus Sheet）。
 *
 * 与方案 A 的结构性差异：
 * - 对话流保持极致轻盈只读（不把长表单/宽表格硬塞进消息流撑爆滚动条），仅保留紧凑单行摘要触发卡；
 * - 聊天画布顶部常驻 44px「活体单据胶囊」，随时一眼看见草案锁定状态或四维体检红绿灯；
 * - 点击胶囊或触发卡，拉起原生模态 <dialog> 聚焦工作层（手机 86% 屏高底抽屉形态 / 桌面宽屏聚焦层），
 *   集中完成草案编辑、1 步列映射、局部行勾兑、在线补件与双轨操作后一键收起回落对话流。
 */

import { useEffect, useRef, useState } from "react";
import {
  AlertOctagon,
  ArrowUpRight,
  CheckCircle2,
  FileSpreadsheet,
  FileText,
  Layers,
  Lock,
  Sparkles,
  X,
} from "lucide-react";
import {
  ClientChatMessageList,
  ClientMobileHeader,
  ClientUnifiedComposer,
  ClientUnifiedSidebar,
} from "./ClientShellPrimitives";
import { useNativeDialog } from "./useNativeDialog";
import {
  DemandDraftEditorForm,
  DemandTemplateTableCard,
  NeedsReviewDiffBanner,
  OperatorRevisionProposalCard,
} from "./Flagship2Widgets";
import {
  ClosingBatchEntryCard,
  ClosingDim1Financial,
  ClosingDim2CDisputes,
  ClosingDim3HardRedlines,
  ClosingDim4Tax810,
  ClosingDualTrackAndPreconfirmBar,
  ColumnMappingPreviewCard,
} from "./Flagship3Widgets";
import type { Flagship23Actions } from "./flagship23Actions";
import { getClosingPreconfirmBlockers, type Flagship23State } from "./flagship23State";

type SheetMode =
  | null
  | "f2_templates"
  | "f2_draft"
  | "f2_revision"
  | "f3_mapping"
  | "f3_checkup";

export function VariantBPinnedFocusSheet({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [sheetMode, setSheetMode] = useState<SheetMode>(null);
  const sheetDialogRef = useNativeDialog(Boolean(sheetMode), () => setSheetMode(null));
  const streamRef = useRef<HTMLDivElement | null>(null);

  const isMobile = state.viewport === "mobile";
  const messages =
    state.activeFocus === "flagship2" ? state.flagship2Messages : state.flagship3Messages;

  // 切换场景预设时先收起工作层，方便用户先看轻对话流 + 置顶胶囊
  useEffect(() => {
    setSheetMode(null);
  }, [state.activeScenario]);

  useEffect(() => {
    const el = streamRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length]);

  // 计算顶部 44px 活体胶囊摘要
  const preBlockers = getClosingPreconfirmBlockers(state.closing);
  const openDiffCount = state.closing.financialDiffs.filter((d) => d.status === "open").length;
  const blockingRedlines = state.closing.hardRedlines.filter((r) => r.status !== "cleared").length;

  const getDefaultSheetForPill = (): SheetMode => {
    if (state.activeFocus === "flagship2") {
      if (state.demandDraft?.operatorRevision && !state.demandDraft.operatorRevision.adopted) {
        return "f2_revision";
      }
      if (state.demandDraft) return "f2_draft";
      return "f2_templates";
    }
    if (
      state.closing.excel.status === "awaiting_mapping" ||
      state.closing.excel.status === "fail_closed_rejected"
    ) {
      return "f3_mapping";
    }
    return "f3_checkup";
  };

  const pillTone =
    state.activeFocus === "flagship2"
      ? state.demandDraft?.highRiskSessionLocked
        ? "is-danger"
        : state.demandDraft?.checkStatus === "clean" ||
            state.demandDraft?.checkStatus === "published"
          ? "is-ok"
          : "is-warn"
      : state.closing.excel.status === "fail_closed_rejected" || blockingRedlines > 0
        ? "is-danger"
        : state.closing.checkupGenerated && preBlockers.length === 0
          ? "is-ok"
          : "is-warn";

  const pillLabel =
    state.activeFocus === "flagship2"
      ? state.demandDraft?.operatorRevision && !state.demandDraft.operatorRevision.adopted
        ? `专员修订建议版待采纳 · ${state.demandDraft.operatorRevision.reviewId}`
        : state.demandDraft
          ? `活体草案：${state.demandDraft.title} · ${
              state.demandDraft.highRiskSessionLocked
                ? "高危锁死"
                : state.demandDraft.checkStatus === "clean"
                  ? "0 告警可备案"
                  : `${state.demandDraft.findings.length} 项待改`
            }`
          : `备案模板库 · ${state.templates.filter((t) => t.status === "active").length} 份可 2 秒复用`
      : state.closing.excel.status === "fail_closed_rejected"
        ? "Excel 安全拒检（含公式/隐藏表）"
        : state.closing.excel.status === "awaiting_mapping"
          ? `1 步列映射待确认 · ${state.closing.excel.fileName}`
          : state.closing.checkupGenerated
            ? preBlockers.length === 0
              ? `四维全绿 · ${state.closing.batchCode} 已解锁预确认`
              : `四维体检：${openDiffCount} 差异 · ${blockingRedlines} 硬红线 · ${preBlockers.length} 阻塞`
            : `批次 ${state.closing.batchCode} · 待发起直检或上传表`;

  const sheetTitleMap: Record<Exclude<SheetMode, null>, string> = {
    f2_templates: "备案用工模板库 · 2 秒纯表单快复",
    f2_draft: `聚焦编辑《用工需求草案》· ${state.demandDraft?.title ?? ""}`,
    f2_revision: "审阅平台专员修订建议版（7 天 / 法规绑定）",
    f3_mapping: "1 步列映射预览与前 3 行脱敏样例核对",
    f3_checkup: `四维全景《关账体检报告》· ${state.closing.batchCode}`,
  };

  return (
    <div className={`b-ws-shell ${isMobile ? "is-mobile-frame" : ""}`}>
      <ClientUnifiedSidebar
        state={state}
        actions={actions}
        collapsed={sidebarCollapsed}
        isMobileDrawer={isMobile}
        mobileOpen={mobileDrawerOpen}
        onCloseMobile={() => setMobileDrawerOpen(false)}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
      />

      <main className="b-ws-main">
        {isMobile && (
          <ClientMobileHeader
            state={state}
            onOpenDrawer={() => setMobileDrawerOpen(true)}
            rightSlot={<span className="b-pill-mini">方案 B · 聚焦层</span>}
          />
        )}

        {/* 方案 B 标志性结构：顶部 44px 常驻置顶「活体单据胶囊」 */}
        <div className={`b-pinned-pill-bar ${pillTone}`}>
          <div className="b-pinned-pill-info">
            <Layers size={14} />
            <span className="b-pinned-pill-text">{pillLabel}</span>
          </div>
          <button
            type="button"
            className="b-pinned-pill-cta"
            onClick={() => setSheetMode(getDefaultSheetForPill())}
          >
            打开聚焦层 <ArrowUpRight size={13} />
          </button>
        </div>

        {/* 极致轻盈只读对话流 + 小巧单行入口触发卡 */}
        <div ref={streamRef} className="b-stream scroll-y">
          <div className="b-column">
            <ClientChatMessageList messages={messages} clientRole={state.clientRole} compact />

            {state.activeFocus === "flagship2" ? (
              <div className="b-light-trigger-stack">
                {state.demandDraft?.highRiskSessionLocked && (
                  <div className="b-mini-lock-alert" role="alert">
                    <AlertOctagon size={14} />
                    <span>会话已触发高危红线硬锁（禁止自助备案），点下方聚焦层提交内部预审单。</span>
                  </div>
                )}

                <button
                  type="button"
                  className="b-trigger-card"
                  onClick={() => setSheetMode("f2_templates")}
                >
                  <div className="b-trigger-card-left">
                    <FileText size={16} />
                    <div>
                      <strong>备案用工模板（2 秒确定性复用）</strong>
                      <span>
                        {state.templates.filter((t) => t.status === "active").length} 份生效 ·{" "}
                        {state.templates.filter((t) => t.status === "needs_review").length} 份法规更新待复核
                      </span>
                    </div>
                  </div>
                  <span className="b-trigger-action">查看 / 复用</span>
                </button>

                {state.demandDraft && (
                  <button
                    type="button"
                    className="b-trigger-card is-highlight"
                    onClick={() => setSheetMode("f2_draft")}
                  >
                    <div className="b-trigger-card-left">
                      <Sparkles size={16} />
                      <div>
                        <strong>用工需求草案：{state.demandDraft.title}</strong>
                        <span>
                          {state.demandDraft.jurisdiction} · ¥{state.demandDraft.hourlyRate}/h · 追问{" "}
                          {state.demandDraft.followupRound}/3 轮
                        </span>
                      </div>
                    </div>
                    <span className="b-trigger-action">展开编辑</span>
                  </button>
                )}

                {state.demandDraft?.operatorRevision && (
                  <button
                    type="button"
                    className="b-trigger-card is-ok"
                    onClick={() => setSheetMode("f2_revision")}
                  >
                    <div className="b-trigger-card-left">
                      <CheckCircle2 size={16} />
                      <div>
                        <strong>平台专员审定修订建议版（{state.demandDraft.operatorRevision.reviewId}）</strong>
                        <span>{state.demandDraft.operatorRevision.expiresAtLabel}</span>
                      </div>
                    </div>
                    <span className="b-trigger-action">对比采纳</span>
                  </button>
                )}
              </div>
            ) : (
              <div className="b-light-trigger-stack">
                <ClosingBatchEntryCard state={state} actions={actions} />

                {state.closing.excel.status !== "idle" && (
                  <button
                    type="button"
                    className="b-trigger-card is-highlight"
                    onClick={() => setSheetMode("f3_mapping")}
                  >
                    <div className="b-trigger-card-left">
                      <FileSpreadsheet size={16} />
                      <div>
                        <strong>1 步列映射与 3 行脱敏样例：{state.closing.excel.fileName}</strong>
                        <span>
                          状态：
                          {state.closing.excel.status === "fail_closed_rejected"
                            ? "Fail-Closed 拒检"
                            : state.closing.excel.status === "awaiting_mapping"
                              ? "等待微调确认映射"
                              : `已确认（工时列：${state.closing.excel.mapping.hours}）`}
                        </span>
                      </div>
                    </div>
                    <span className="b-trigger-action">核对映射</span>
                  </button>
                )}

                {state.closing.checkupGenerated && (
                  <button
                    type="button"
                    className={`b-trigger-card ${preBlockers.length === 0 ? "is-ok" : "is-warn"}`}
                    onClick={() => setSheetMode("f3_checkup")}
                  >
                    <div className="b-trigger-card-left">
                      {preBlockers.length === 0 ? <CheckCircle2 size={16} /> : <Lock size={16} />}
                      <div>
                        <strong>四维全景《关账体检报告（ClosingCheckup）》</strong>
                        <span>
                          ① 差异 {openDiffCount} · ② C端争议{" "}
                          {state.closing.openCDisputes.filter((d) => !d.resolved).length} · ③ 红线{" "}
                          {blockingRedlines} · ④ 810{" "}
                          {state.closing.tax810Acknowledged ? "已确认" : "待确认"}
                        </span>
                      </div>
                    </div>
                    <span className="b-trigger-action">聚焦处置</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>

        <ClientUnifiedComposer state={state} actions={actions} />
      </main>

      {/* 原生 <dialog> 聚焦工作层（手机端滑升底抽屉、桌面端宽屏聚焦弹窗） */}
      <dialog
        ref={sheetDialogRef}
        className={`b-focus-sheet-dialog ${isMobile ? "is-mobile-sheet" : ""}`}
        aria-labelledby="focus-sheet-title"
        {...({ closedby: "any" } as Record<string, string>)}
      >
        {sheetMode && (
          <div className="b-focus-sheet-shell">
            <header className="b-focus-sheet-head">
              <div>
                <span className="b-pill-mini">方案 B · 原生聚焦工作层（改完回落轻对话流）</span>
                <h1 id="focus-sheet-title" className="b-focus-sheet-title">
                  {sheetTitleMap[sheetMode]}
                </h1>
              </div>
              <button
                type="button"
                className="b-icon-btn"
                aria-label="收起聚焦工作层"
                autoFocus
                onClick={() => setSheetMode(null)}
              >
                <X size={16} />
              </button>
            </header>

            <div className="b-focus-sheet-body scroll-y">
              {sheetMode === "f2_templates" && (
                <DemandTemplateTableCard state={state} actions={actions} />
              )}

              {sheetMode === "f2_draft" && state.demandDraft && (
                <div className="b-widget-stack">
                  <NeedsReviewDiffBanner state={state} actions={actions} />
                  <DemandDraftEditorForm
                    state={state}
                    draft={state.demandDraft}
                    actions={actions}
                  />
                </div>
              )}

              {sheetMode === "f2_revision" && state.demandDraft && (
                <OperatorRevisionProposalCard
                  state={state}
                  draft={state.demandDraft}
                  actions={actions}
                />
              )}

              {sheetMode === "f3_mapping" && (
                <ColumnMappingPreviewCard state={state} actions={actions} />
              )}

              {sheetMode === "f3_checkup" && (
                <div className="b-widget-stack">
                  <div className="b-sheet-section">
                    <h2>① 账务/工时差异与局部未匹配析出</h2>
                    <ClosingDim1Financial state={state} actions={actions} />
                  </div>
                  <div className="b-sheet-section">
                    <h2>② 未决 C 端考勤争议（脱敏只读接缝）</h2>
                    <ClosingDim2CDisputes state={state} />
                  </div>
                  <div className="b-sheet-section">
                    <h2>③ 四流合一与在册员工硬红线（支持在线补件）</h2>
                    <ClosingDim3HardRedlines state={state} actions={actions} />
                  </div>
                  <div className="b-sheet-section">
                    <h2>④ 国务院 810 号令涉税两级预警</h2>
                    <ClosingDim4Tax810 state={state} actions={actions} />
                  </div>
                </div>
              )}
            </div>

            {sheetMode === "f3_checkup" && (
              <footer className="b-focus-sheet-foot">
                <ClosingDualTrackAndPreconfirmBar state={state} actions={actions} />
              </footer>
            )}
          </div>
        )}
      </dialog>
    </div>
  );
}
