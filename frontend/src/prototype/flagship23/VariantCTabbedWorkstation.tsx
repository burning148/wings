/**
 * 方案 C：内联分段工作卡 + 顶部水平阶段步进条（Inline Tabbed Workstation Card + Sticky Phase Stepper）。
 *
 * 与方案 A、B 的结构性差异：
 * - 零遮罩弹层（保留对话上下文与 AI 追问同屏可见，不切离上下文）；
 * - 顶部提供紧凑 4 步水平阶段步进条，清晰指引当前所处合规/关账节点；
 * - 底部内联一张单行可滑动 role="tablist" 分段工作卡（严格遵循 modern-web-guidance tabs 规范：
 *   单行不换行、非颜色下划线指示、键盘左右键切换且阻止冒泡冲突），把高密度表单与四维体检压缩在 1 屏视口内，
 *   并在工作卡底部常驻始终可见的双轨与预确认操作坞。
 */

import { useEffect, useRef, useState } from "react";
import {
  AlertOctagon,
  CheckCircle2,
  Lock,
  RefreshCw,
  Send,
} from "lucide-react";
import {
  ClientChatMessageList,
  ClientMobileHeader,
  ClientUnifiedComposer,
  ClientUnifiedSidebar,
} from "./ClientShellPrimitives";
import {
  DemandComplianceFindingsBlock,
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

type F2Tab = "draft" | "findings" | "templates";
type F3Tab = "dim1" | "dim2" | "dim3" | "dim4";

export function VariantCTabbedWorkstation({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [f2Tab, setF2Tab] = useState<F2Tab>("draft");
  const [f3Tab, setF3Tab] = useState<F3Tab>("dim1");
  const streamRef = useRef<HTMLDivElement | null>(null);

  const isMobile = state.viewport === "mobile";
  const messages =
    state.activeFocus === "flagship2" ? state.flagship2Messages : state.flagship3Messages;

  // 场景切换时自动聚焦最关键的 Tab
  useEffect(() => {
    if (state.activeScenario === "f2_fast_reuse") {
      setF2Tab("templates");
    } else if (
      state.activeScenario === "f2_anti_greenwashing_lock" ||
      state.activeScenario === "f2_operator_revision_adopt" ||
      state.activeScenario === "f2_needs_review_archive"
    ) {
      setF2Tab("findings");
    } else if (state.activeFocus === "flagship2") {
      setF2Tab("draft");
    }

    if (state.activeScenario === "f3_four_dim_dual_track") {
      setF3Tab("dim3");
    } else {
      setF3Tab("dim1");
    }
  }, [state.activeScenario, state.activeFocus]);

  // 键盘 ←/→ 在 tablist 内切换并阻断向上冒泡，避免误触发底部原型方案切换器
  const handleTablistKeyDown = <T extends string>(
    e: React.KeyboardEvent,
    tabs: T[],
    current: T,
    onSelect: (next: T) => void,
  ) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    e.stopPropagation();
    const idx = tabs.indexOf(current);
    const nextIdx = (idx + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    onSelect(tabs[nextIdx]!);
  };

  // 计算顶部阶段步进条当前步（1..4）
  const f2Step = !state.demandDraft
    ? 1
    : state.demandDraft.checkStatus === "published"
      ? 4
      : state.demandDraft.checkStatus === "submitted_review" ||
          state.demandDraft.highRiskSessionLocked ||
          state.demandDraft.checkStatus === "clean"
        ? 3
        : 2;

  const f3Step = !state.closing.checkupGenerated
    ? state.closing.excel.status === "awaiting_mapping" ||
      state.closing.excel.status === "fail_closed_rejected"
      ? 2
      : 1
    : state.closing.preconfirmation
      ? 4
      : 3;

  const openDiffCount = state.closing.financialDiffs.filter((d) => d.status === "open").length;
  const openDisputeCount = state.closing.openCDisputes
    .filter((d) => !d.resolved)
    .reduce((a, b) => a + b.count, 0);
  const blockingRedlines = state.closing.hardRedlines.filter((r) => r.status !== "cleared").length;

  const isPrimary = state.clientRole === "primary_contact";
  const draft = state.demandDraft;
  const canEditDraft =
    Boolean(draft) &&
    isPrimary &&
    draft!.checkStatus !== "published" &&
    draft!.checkStatus !== "submitted_review";
  const canSelfPublish =
    canEditDraft && !draft!.highRiskSessionLocked && draft!.checkStatus === "clean";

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
            rightSlot={<span className="b-pill-mini">方案 C · 分段卡</span>}
          />
        )}

        {/* 顶部紧凑水平阶段步进条 */}
        <nav className="b-phase-stepper" aria-label="当前业务流程阶段">
          {(state.activeFocus === "flagship2"
            ? ["1. 模板/入口", "2. 草案拆解", "3. 合规体检", "4. 备案/审裁"]
            : ["1. 双模式入口", "2. 1步列映射", "3. 四维体检", "4. 双轨预确认"]
          ).map((label, idx) => {
            const stepNum = idx + 1;
            const activeNum = state.activeFocus === "flagship2" ? f2Step : f3Step;
            const statusClass =
              stepNum < activeNum
                ? "is-done"
                : stepNum === activeNum
                  ? "is-current"
                  : "is-upcoming";
            return (
              <span
                key={label}
                className={`b-phase-step ${statusClass}`}
                aria-current={stepNum === activeNum ? "step" : undefined}
              >
                {label}
              </span>
            );
          })}
        </nav>

        <div ref={streamRef} className="b-stream scroll-y">
          <div className="b-column">
            {/* 对话消息流保留在上方，方便边对照追问边切 Tab 操作 */}
            <ClientChatMessageList messages={messages} clientRole={state.clientRole} compact />

            {/* 旗舰 2：原地单行可滑 Tab 工作卡 */}
            {state.activeFocus === "flagship2" && (
              <section className="b-workstation-card" aria-label="用工需求合规陪跑工作卡">
                <div
                  className="b-tablist scroll-x"
                  role="tablist"
                  aria-label="用工需求工作区标签"
                  onKeyDown={(e) =>
                    handleTablistKeyDown<F2Tab>(e, ["draft", "findings", "templates"], f2Tab, setF2Tab)
                  }
                >
                  <button
                    type="button"
                    role="tab"
                    id="c-f2-tab-draft"
                    aria-selected={f2Tab === "draft"}
                    onClick={() => setF2Tab("draft")}
                  >
                    草案编辑 {draft ? `(${draft.followupRound}/3)` : "(无)"}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    id="c-f2-tab-findings"
                    aria-selected={f2Tab === "findings"}
                    onClick={() => setF2Tab("findings")}
                  >
                    合规红线与差异{" "}
                    {draft?.highRiskSessionLocked
                      ? "· 硬锁"
                      : draft?.findings.length
                        ? `(${draft.findings.length})`
                        : draft?.operatorRevision
                          ? "· 修订版"
                          : ""}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    id="c-f2-tab-templates"
                    aria-selected={f2Tab === "templates"}
                    onClick={() => setF2Tab("templates")}
                  >
                    备案模板库 ({state.templates.filter((t) => t.status === "active").length})
                  </button>
                </div>

                <div className="b-tabpanel-shell">
                  <div
                    role="tabpanel"
                    aria-labelledby="c-f2-tab-draft"
                    hidden={f2Tab !== "draft"}
                  >
                    {draft ? (
                      <DemandDraftEditorForm
                        state={state}
                        draft={draft}
                        actions={actions}
                        hideFindings
                      />
                    ) : (
                      <div className="b-empty-panel">
                        <p>当前尚未起草非标需求：老模板可直接切至「备案模板库」2 秒复用，或在下方输入口语/上传需求表进入合规陪跑。</p>
                      </div>
                    )}
                  </div>

                  <div
                    role="tabpanel"
                    aria-labelledby="c-f2-tab-findings"
                    hidden={f2Tab !== "findings"}
                  >
                    <div className="b-widget-stack">
                      <NeedsReviewDiffBanner state={state} actions={actions} />
                      {draft?.operatorRevision && (
                        <OperatorRevisionProposalCard
                          state={state}
                          draft={draft}
                          actions={actions}
                        />
                      )}
                      {draft ? (
                        <DemandComplianceFindingsBlock
                          draft={draft}
                          actions={actions}
                          canEdit={canEditDraft}
                        />
                      ) : (
                        <p className="b-muted-sm">暂无在编草案的合规体检项。</p>
                      )}
                    </div>
                  </div>

                  <div
                    role="tabpanel"
                    aria-labelledby="c-f2-tab-templates"
                    hidden={f2Tab !== "templates"}
                  >
                    <DemandTemplateTableCard state={state} actions={actions} />
                  </div>
                </div>

                {/* 常驻底部草案放行/锁定坞（无论在哪个 Tab 都一眼看清红线锁状态） */}
                {draft && canEditDraft && (
                  <footer className="b-workstation-dock">
                    <div className="b-dock-status">
                      {draft.highRiskSessionLocked ? (
                        <span className="b-danger-text">
                          <AlertOctagon size={13} /> 高危会话锁定 · 禁自助备案
                        </span>
                      ) : draft.checkStatus === "clean" ? (
                        <span className="b-ok-text">
                          <CheckCircle2 size={13} /> 0 告警 · 可确定性自助备案
                        </span>
                      ) : (
                        <span className="b-warn-text">
                          待改写 {draft.findings.length} 项后复检
                        </span>
                      )}
                    </div>
                    <div className="b-inline-btns">
                      <button
                        type="button"
                        className="b-btn-ghost b-btn-sm"
                        onClick={actions.runComplianceCheck}
                      >
                        <RefreshCw size={12} /> 复检
                      </button>
                      {draft.highRiskSessionLocked ? (
                        <button
                          type="button"
                          className="b-btn-danger b-btn-sm"
                          onClick={actions.submitComplianceReview}
                        >
                          <Send size={12} /> 转合规预审单
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="b-btn-ok b-btn-sm"
                          disabled={!canSelfPublish}
                          onClick={actions.selfPublishTemplate}
                        >
                          {canSelfPublish ? <CheckCircle2 size={12} /> : <Lock size={12} />} 自助备案
                        </button>
                      )}
                    </div>
                  </footer>
                )}
              </section>
            )}

            {/* 旗舰 3：双模式入口 + 列映射 + 四维 Tab 工作卡 + 常驻底部双轨坞 */}
            {state.activeFocus === "flagship3" && (
              <div className="b-widget-stack">
                <ClosingBatchEntryCard state={state} actions={actions} />
                <ColumnMappingPreviewCard state={state} actions={actions} />

                {state.closing.checkupGenerated && (
                  <section
                    className="b-workstation-card"
                    aria-label="四维全景关账体检分段工作卡"
                  >
                    <div
                      className="b-tablist scroll-x"
                      role="tablist"
                      aria-label="关账体检四个维度"
                      onKeyDown={(e) =>
                        handleTablistKeyDown<F3Tab>(
                          e,
                          ["dim1", "dim2", "dim3", "dim4"],
                          f3Tab,
                          setF3Tab,
                        )
                      }
                    >
                      <button
                        type="button"
                        role="tab"
                        id="c-f3-tab-dim1"
                        aria-selected={f3Tab === "dim1"}
                        onClick={() => setF3Tab("dim1")}
                      >
                        ① 账务差异 ({openDiffCount})
                      </button>
                      <button
                        type="button"
                        role="tab"
                        id="c-f3-tab-dim2"
                        aria-selected={f3Tab === "dim2"}
                        onClick={() => setF3Tab("dim2")}
                      >
                        ② C端争议 ({openDisputeCount})
                      </button>
                      <button
                        type="button"
                        role="tab"
                        id="c-f3-tab-dim3"
                        aria-selected={f3Tab === "dim3"}
                        onClick={() => setF3Tab("dim3")}
                      >
                        ③ 四流红线 ({blockingRedlines})
                      </button>
                      <button
                        type="button"
                        role="tab"
                        id="c-f3-tab-dim4"
                        aria-selected={f3Tab === "dim4"}
                        onClick={() => setF3Tab("dim4")}
                      >
                        ④ 810涉税 ({state.closing.tax810Alerts.length})
                      </button>
                    </div>

                    <div className="b-tabpanel-shell">
                      <div role="tabpanel" aria-labelledby="c-f3-tab-dim1" hidden={f3Tab !== "dim1"}>
                        <ClosingDim1Financial state={state} actions={actions} />
                      </div>
                      <div role="tabpanel" aria-labelledby="c-f3-tab-dim2" hidden={f3Tab !== "dim2"}>
                        <ClosingDim2CDisputes state={state} />
                      </div>
                      <div role="tabpanel" aria-labelledby="c-f3-tab-dim3" hidden={f3Tab !== "dim3"}>
                        <ClosingDim3HardRedlines state={state} actions={actions} />
                      </div>
                      <div role="tabpanel" aria-labelledby="c-f3-tab-dim4" hidden={f3Tab !== "dim4"}>
                        <ClosingDim4Tax810 state={state} actions={actions} />
                      </div>
                    </div>

                    {/* 无论停留在哪一个维度 Tab，底部始终可见双轨进度与预确认锁 */}
                    <div className="b-workstation-footer-full">
                      <ClosingDualTrackAndPreconfirmBar state={state} actions={actions} />
                    </div>
                  </section>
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
