/**
 * 方案 A：对话内联表格与卡片（Pure Chat-Inline Generative UI）。
 *
 * 三端共用完全一致的「左极简侧栏 + 中央 740px 纯对话画布 + 底部圆角聊天框」通用 Agent 外壳：
 * - 零额外分屏、零模式切换；必要表格（班次与结算速查表、脱敏核认对比表、三方证据对照表）与结构化确认卡/两步审批卡全以内联卡片嵌入统一对话流。
 * - 原件审计采用原生模态 <dialog>。
 */

import { useEffect, useRef, useState } from "react";
import { Lock, Sparkles, Table2 } from "lucide-react";
import {
  ClientVerificationCard,
  MobileAgentHeader,
  OperatorUnifiedWorkBlock,
  UnifiedAgentSidebar,
  UnifiedChatComposer,
  WorkerDraftCardsBlock,
  WorkerLedgerTable,
  WorkerMilestoneBlock,
} from "./UnifiedAgentPrimitives";
import type { Flagship1Actions } from "./flagship1Actions";
import type { Flagship1State } from "./flagship1State";

interface VariantProps {
  state: Flagship1State;
  actions: Flagship1Actions;
}

export function VariantAInlineNarrative({ state, actions }: VariantProps) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const streamRef = useRef<HTMLDivElement | null>(null);
  const isMobileShell = state.activePortal !== "operator" && state.workerViewport === "mobile";

  const messages =
    state.activePortal === "worker"
      ? state.externalMessages
      : state.activePortal === "client"
        ? state.clientMessages
        : state.operatorMessages;

  useEffect(() => {
    const el = streamRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, state.draftCards.length]);

  const activeTicket =
    state.tickets.find((t) => t.id === state.selectedTicketId) ?? state.tickets[0] ?? null;
  const activeSv =
    (state.selectedVerificationId && state.siteVerifications[state.selectedVerificationId]) ||
    Object.values(state.siteVerifications)[0] ||
    null;

  return (
    <div className={`u-ws-shell ${isMobileShell ? "is-mobile-frame" : ""}`}>
      <UnifiedAgentSidebar
        state={state}
        actions={actions}
        collapsed={sidebarCollapsed}
        isMobileDrawer={isMobileShell}
        mobileOpen={mobileDrawerOpen}
        onCloseMobile={() => setMobileDrawerOpen(false)}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        onOpenStructuredView={() => {
          if (state.activePortal === "worker") {
            actions.setWorkerInlineTableOpen(!state.workerInlineTableOpen);
          } else {
            actions.setSurfaceTab("chat");
          }
        }}
      />

      <main className="u-ws-main">
        {isMobileShell && (
          <MobileAgentHeader
            state={state}
            onOpenDrawer={() => setMobileDrawerOpen(true)}
            onOpenStructuredView={() =>
              actions.setWorkerInlineTableOpen(!state.workerInlineTableOpen)
            }
            structuredLabel={state.activePortal === "worker" ? "班次表" : "待核认"}
          />
        )}
        <div ref={streamRef} className="u-stream scroll-y">
          <div className="u-column">
            {/* 统一通用 Agent 聊天消息流 */}
            <div className="u-msg-list">
              {messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`u-msg is-${msg.role} ${msg.securityBlocked ? "is-blocked" : ""} ${
                    msg.highRiskEscalation ? "is-high-risk" : ""
                  }`}
                >
                  {msg.role === "system_receipt" ? (
                    <div className="u-sys-bubble">
                      <p>{msg.content}</p>
                      {msg.receiptHash && (
                        <span className="u-hash-tag">
                          <Lock size={11} /> 存证 {msg.receiptHash}
                        </span>
                      )}
                    </div>
                  ) : (
                    <>
                      <div className="u-msg-author">
                        <span>
                          {msg.role === "worker"
                            ? state.activePortal === "worker"
                              ? "林小满"
                              : state.activePortal === "client"
                                ? "陈志远"
                                : "周敏"
                            : "Wings 助手"}
                        </span>
                        <small>{msg.timestamp}</small>
                        {msg.aiLabel && <span className="u-inline-ai-tag">{msg.aiLabel}</span>}
                      </div>
                      <div className="u-msg-body">{msg.content}</div>
                    </>
                  )}
                </div>
              ))}
            </div>

            {/* C 端：内联班次与结算速查表 + 结构化异议确认卡 + 四段进度里程碑 */}
            {state.activePortal === "worker" && (
              <div className="u-inline-widgets">
                {state.workerInlineTableOpen ? (
                  <details className="u-details-card" open>
                    <summary className="u-details-summary">
                      <span className="u-details-title">
                        <Table2 size={14} /> 我的近期班次与结算明细（点任意行带锚点核薪）
                      </span>
                      <span className="u-pill">确定性台账内联</span>
                    </summary>
                    <div className="u-details-body">
                      <WorkerLedgerTable state={state} actions={actions} />
                    </div>
                  </details>
                ) : (
                  <button
                    type="button"
                    className="u-ghost-btn"
                    onClick={() => actions.setWorkerInlineTableOpen(true)}
                  >
                    <Table2 size={13} /> 在对话中展开我的班次与结算表
                  </button>
                )}

                <WorkerDraftCardsBlock state={state} actions={actions} />

                {activeTicket && (
                  <WorkerMilestoneBlock
                    ticket={activeTicket}
                    sv={
                      activeTicket.siteVerificationId
                        ? state.siteVerifications[activeTicket.siteVerificationId]
                        : undefined
                    }
                    onAppend={() => actions.appendEvidenceDuringReview(activeTicket.id)}
                  />
                )}
              </div>
            )}

            {/* B 端：点击左侧待办项后在同一个对话流内联呈现最小脱敏核认包 */}
            {state.activePortal === "client" && (
              <div className="u-inline-widgets">
                {activeSv ? (
                  <ClientVerificationCard
                    sv={activeSv}
                    extract={activeSv.extractId ? state.attachments[activeSv.extractId] : undefined}
                    actions={actions}
                  />
                ) : (
                  <div className="u-subtle-box">
                    <Sparkles size={14} /> 当前暂无待核认考勤项，可直接在下方聊天框咨询合规口径。
                  </div>
                )}
              </div>
            )}

            {/* 内部：延续 Wings 智能工作空间，对话流内联三方证据对照 + 两步联动审批卡 */}
            {state.activePortal === "operator" && activeTicket && (
              <div className="u-inline-widgets">
                <OperatorUnifiedWorkBlock state={state} ticket={activeTicket} actions={actions} />
              </div>
            )}
          </div>
        </div>

        <UnifiedChatComposer state={state} actions={actions} />
      </main>
    </div>
  );
}
