/**
 * 方案 A：内联手风琴卡片流（Inline Accordion Narrative）。
 *
 * 核心结构主张（延续旗舰 1 方案 A 纯对话内联基因）：
 * - 零悬浮胶囊、零底部弹窗工作层、零 Tab 模式切换；
 * - 所有高密度结构化产物（备案模板表、可编辑 DemandDraft、1 步列映射、四维全景 ClosingCheckup）
 *   均以语义化原生 <details> 非排他折叠卡直接嵌入对话流；
 * - 支持四维体检「全部展开 / 全部收起」一键切换（aria-expanded 同步），方便同屏并排对照多维度。
 */

import { useEffect, useRef, useState } from "react";
import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  FileSpreadsheet,
  FileText,
  Scale,
  ShieldAlert,
  Sparkles,
  Users,
} from "lucide-react";
import {
  ClientChatMessageList,
  ClientMobileHeader,
  ClientUnifiedComposer,
  ClientUnifiedSidebar,
} from "./ClientShellPrimitives";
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
import type { Flagship23State } from "./flagship23State";

export function VariantAInlineAccordion({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [openDims, setOpenDims] = useState<Record<string, boolean>>({
    dim1: true,
    dim2: false,
    dim3: true,
    dim4: true,
  });
  const streamRef = useRef<HTMLDivElement | null>(null);

  const isMobile = state.viewport === "mobile";
  const messages =
    state.activeFocus === "flagship2" ? state.flagship2Messages : state.flagship3Messages;

  useEffect(() => {
    const el = streamRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, state.activeScenario]);

  const allDimsOpen = Object.values(openDims).every(Boolean);
  const toggleAllDims = () => {
    const nextVal = !allDimsOpen;
    setOpenDims({ dim1: nextVal, dim2: nextVal, dim3: nextVal, dim4: nextVal });
  };

  const openDiffCount = state.closing.financialDiffs.filter((d) => d.status === "open").length;
  const unmatchedPending = state.closing.excel.unmatchedRows.filter(
    (r) => r.resolution === "pending",
  ).length;
  const openDisputeCount = state.closing.openCDisputes
    .filter((d) => !d.resolved)
    .reduce((a, b) => a + b.count, 0);
  const blockingRedlines = state.closing.hardRedlines.filter((r) => r.status !== "cleared").length;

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
            rightSlot={<span className="b-pill-mini">方案 A · 内联流</span>}
          />
        )}

        <div ref={streamRef} className="b-stream scroll-y">
          <div className="b-column">
            <ClientChatMessageList messages={messages} clientRole={state.clientRole} />

            {/* 旗舰 2：纯内联手风琴卡片 */}
            {state.activeFocus === "flagship2" && (
              <div className="b-widget-stack">
                <details className="b-accordion-card" open={!state.demandDraft}>
                  <summary className="b-accordion-summary">
                    <span className="b-summary-label">
                      <FileText size={14} /> 已有备案用工模板（2 秒纯表单快复）
                    </span>
                    <span className="b-pill-mini">
                      {state.templates.filter((t) => t.status === "active").length} 份生效
                    </span>
                  </summary>
                  <div className="b-accordion-content">
                    <DemandTemplateTableCard state={state} actions={actions} />
                  </div>
                </details>

                <NeedsReviewDiffBanner state={state} actions={actions} />

                {state.demandDraft?.operatorRevision && (
                  <OperatorRevisionProposalCard
                    state={state}
                    draft={state.demandDraft}
                    actions={actions}
                  />
                )}

                {state.demandDraft && (
                  <details className="b-accordion-card is-primary-card" open>
                    <summary className="b-accordion-summary">
                      <span className="b-summary-label">
                        <Sparkles size={14} /> 用工需求草案：{state.demandDraft.title}
                      </span>
                      <span
                        className={
                          state.demandDraft.highRiskSessionLocked
                            ? "b-tag-danger"
                            : state.demandDraft.checkStatus === "clean" ||
                                state.demandDraft.checkStatus === "published"
                              ? "b-tag-ok"
                              : "b-tag-warn"
                        }
                      >
                        {state.demandDraft.highRiskSessionLocked
                          ? "高危会话锁"
                          : state.demandDraft.checkStatus === "published"
                            ? "已备案生效"
                            : state.demandDraft.checkStatus === "clean"
                              ? "可自助备案"
                              : `${state.demandDraft.findings.length} 项待改`}
                      </span>
                    </summary>
                    <div className="b-accordion-content">
                      <DemandDraftEditorForm
                        state={state}
                        draft={state.demandDraft}
                        actions={actions}
                      />
                    </div>
                  </details>
                )}
              </div>
            )}

            {/* 旗舰 3：双模式入口 + 1 步列映射 + 四维非排他手风琴 */}
            {state.activeFocus === "flagship3" && (
              <div className="b-widget-stack">
                <ClosingBatchEntryCard state={state} actions={actions} />
                <ColumnMappingPreviewCard state={state} actions={actions} />

                {state.closing.checkupGenerated && (
                  <section
                    className="b-checkup-shell"
                    aria-label="四维全景关账体检报告（ClosingCheckup）"
                  >
                    <div className="b-checkup-header">
                      <div>
                        <strong>四维全景《关账体检报告（ClosingCheckup）》</strong>
                        <span className="b-ai-pill">在线只读 · 确定性算账 + AI 归因</span>
                      </div>
                      <button
                        type="button"
                        className="b-btn-ghost b-btn-sm"
                        aria-expanded={allDimsOpen}
                        onClick={toggleAllDims}
                      >
                        {allDimsOpen ? "全部收起" : "全部展开"}
                      </button>
                    </div>

                    {/* 维度 ① */}
                    <details
                      className="b-accordion-card"
                      open={openDims.dim1}
                      onToggle={(e) =>
                        setOpenDims((prev) => ({
                          ...prev,
                          dim1: (e.currentTarget as HTMLDetailsElement).open,
                        }))
                      }
                    >
                      <summary className="b-accordion-summary">
                        <span className="b-summary-label">
                          <FileSpreadsheet size={14} /> ① 账务/工时差异与局部析出
                        </span>
                        <span
                          className={
                            openDiffCount > 0 || unmatchedPending > 0 ? "b-tag-warn" : "b-tag-ok"
                          }
                        >
                          {openDiffCount > 0 || unmatchedPending > 0
                            ? `${openDiffCount} 差异 · ${unmatchedPending} 未匹配`
                            : "已清零"}
                        </span>
                      </summary>
                      <div className="b-accordion-content">
                        <ClosingDim1Financial state={state} actions={actions} />
                      </div>
                    </details>

                    {/* 维度 ② */}
                    <details
                      className="b-accordion-card"
                      open={openDims.dim2}
                      onToggle={(e) =>
                        setOpenDims((prev) => ({
                          ...prev,
                          dim2: (e.currentTarget as HTMLDetailsElement).open,
                        }))
                      }
                    >
                      <summary className="b-accordion-summary">
                        <span className="b-summary-label">
                          <Users size={14} /> ② 未决 C 端考勤争议（脱敏）
                        </span>
                        <span className={openDisputeCount > 0 ? "b-tag-warn" : "b-tag-ok"}>
                          {openDisputeCount > 0 ? `${openDisputeCount} 笔在途` : "0 笔"}
                        </span>
                      </summary>
                      <div className="b-accordion-content">
                        <ClosingDim2CDisputes state={state} />
                      </div>
                    </details>

                    {/* 维度 ③ */}
                    <details
                      className="b-accordion-card"
                      open={openDims.dim3}
                      onToggle={(e) =>
                        setOpenDims((prev) => ({
                          ...prev,
                          dim3: (e.currentTarget as HTMLDetailsElement).open,
                        }))
                      }
                    >
                      <summary className="b-accordion-summary">
                        <span className="b-summary-label">
                          {blockingRedlines > 0 ? (
                            <AlertOctagon size={14} className="b-danger-icon" />
                          ) : (
                            <CheckCircle2 size={14} className="b-ok-icon" />
                          )}{" "}
                          ③ 四流合一与在册员工硬红线
                        </span>
                        <span className={blockingRedlines > 0 ? "b-tag-danger" : "b-tag-ok"}>
                          {blockingRedlines > 0 ? `${blockingRedlines} 项阻断放行` : "已全部解除"}
                        </span>
                      </summary>
                      <div className="b-accordion-content">
                        <ClosingDim3HardRedlines state={state} actions={actions} />
                      </div>
                    </details>

                    {/* 维度 ④ */}
                    <details
                      className="b-accordion-card"
                      open={openDims.dim4}
                      onToggle={(e) =>
                        setOpenDims((prev) => ({
                          ...prev,
                          dim4: (e.currentTarget as HTMLDetailsElement).open,
                        }))
                      }
                    >
                      <summary className="b-accordion-summary">
                        <span className="b-summary-label">
                          {state.closing.tax810Alerts.length > 0 ? (
                            <AlertTriangle size={14} className="b-warn-icon" />
                          ) : (
                            <Scale size={14} />
                          )}{" "}
                          ④ 810 号令涉税累计预警
                        </span>
                        <span
                          className={
                            state.closing.tax810Alerts.length === 0
                              ? "b-tag-ok"
                              : state.closing.tax810Acknowledged
                                ? "b-tag-ok"
                                : "b-tag-warn"
                          }
                        >
                          {state.closing.tax810Alerts.length === 0
                            ? "常规区间"
                            : state.closing.tax810Acknowledged
                              ? "已确认知悉"
                              : `${state.closing.tax810Alerts.length} 人需确认`}
                        </span>
                      </summary>
                      <div className="b-accordion-content">
                        <ClosingDim4Tax810 state={state} actions={actions} />
                      </div>
                    </details>

                    <ClosingDualTrackAndPreconfirmBar state={state} actions={actions} />
                  </section>
                )}

                {state.clientRole === "site_verifier" && (
                  <div className="b-role-guard-strip">
                    <ShieldAlert size={14} /> 站点核认员无权查看企业关账详情。
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        <ClientUnifiedComposer state={state} actions={actions} />
      </main>
    </div>
  );
}
