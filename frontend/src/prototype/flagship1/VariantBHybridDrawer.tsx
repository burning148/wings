/**
 * 方案 B：对话为主 + 按需右侧 Artifact 表格/核认/审计工作板（Chat + Canvas 模式）。
 *
 * 三端共用完全一致的「左极简侧栏 + 中央通用聊天框 + 底部圆角输入框」通用 Agent 基调：
 * - 左侧主画布始终保持纯净对话流（确认卡与两步审批卡内联可点）；
 * - 右侧按需平滑展开统一风格的 Artifact 工作板：
 *   · C 端：常驻班次/结算台账表 + 实时四段里程碑，边聊边核对数字；
 *   · B 端：展示最小脱敏核认包与回执表单，左侧随时向 AI 咨询隐私/SLA 口径；
 *   · 内部：展示三方证据对照表 + 常驻双端加密原件审计台与四主体实时审计流（无需弹窗遮挡）。
 */

import { useEffect, useRef, useState } from "react";
import { Eye, Lock, PanelRightClose, PanelRightOpen, Table2 } from "lucide-react";
import { AuditOriginalContent } from "./AuditOriginalDialog";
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

export function VariantBHybridDrawer({ state, actions }: VariantProps) {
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
  const inspectedAtt = state.viewingOriginalAttachmentId
    ? state.attachments[state.viewingOriginalAttachmentId] ?? null
    : null;
  const latestViewAudit = state.auditEvents.find(
    (e) => e.action === "ATTACHMENT_ORIGINAL_VIEWED",
  );

  const artifactTitle =
    state.activePortal === "worker"
      ? "我的班次与结算台账 · 进度追踪"
      : state.activePortal === "client"
        ? `最小脱敏核认包 · ${activeSv?.id ?? "无待办"}`
        : `三方证据对照与原件审计 · ${activeTicket?.id ?? ""}`;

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
        onOpenStructuredView={() => actions.setArtifactOpen(!state.artifactOpen)}
      />

      <div className={`u-b-canvas-grid ${state.artifactOpen ? "has-artifact" : ""} ${isMobileShell ? "is-mobile-canvas" : ""}`}>
        {/* 左侧统一通用 Agent 对话区 */}
        <main className="u-ws-main">
          {isMobileShell ? (
            <MobileAgentHeader
              state={state}
              onOpenDrawer={() => setMobileDrawerOpen(true)}
              onOpenStructuredView={() => actions.setArtifactOpen(!state.artifactOpen)}
              structuredLabel={
                state.artifactOpen
                  ? "收起工作板"
                  : state.activePortal === "worker"
                    ? "班次工作板"
                    : "核认工作板"
              }
            />
          ) : (
            <div className="u-canvas-top-strip">
              <span className="u-muted-xs">通用 Agent 对话画布 · 与右侧工作板实时联动</span>
              <button
                type="button"
                className="u-ghost-btn"
                onClick={() => actions.setArtifactOpen(!state.artifactOpen)}
              >
                {state.artifactOpen ? (
                  <>
                    <PanelRightClose size={14} /> 收起右侧工作板
                  </>
                ) : (
                  <>
                    <PanelRightOpen size={14} /> 展开右侧表格/工作板
                  </>
                )}
              </button>
            </div>
          )}

          <div ref={streamRef} className="u-stream scroll-y">
            <div className="u-column">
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

              {/* 关键确认卡/审批卡保持在对话流内就近闭环 */}
              {state.activePortal === "worker" && (
                <div className="u-inline-widgets">
                  <WorkerDraftCardsBlock state={state} actions={actions} />
                </div>
              )}

              {state.activePortal === "operator" && activeTicket && (
                <div className="u-inline-widgets">
                  <OperatorUnifiedWorkBlock
                    state={state}
                    ticket={activeTicket}
                    actions={actions}
                    showCompareTable={false}
                  />
                </div>
              )}
            </div>
          </div>

          <UnifiedChatComposer state={state} actions={actions} />
        </main>

        {/* 右侧按需 Artifact 工作板 */}
        {state.artifactOpen && (
          <aside className="u-artifact-pane scroll-y" aria-label="右侧 Artifact 表格与核验工作板">
            <header className="u-artifact-head">
              <div className="u-row-inline">
                <Table2 size={15} />
                <strong>{artifactTitle}</strong>
              </div>
              <button
                type="button"
                className="u-icon-btn"
                aria-label="关闭右侧工作板"
                onClick={() => actions.setArtifactOpen(false)}
              >
                <PanelRightClose size={15} />
              </button>
            </header>

            <div className="u-artifact-body">
              {state.activePortal === "worker" && (
                <>
                  <WorkerLedgerTable state={state} actions={actions} />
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
                </>
              )}

              {state.activePortal === "client" && activeSv && (
                <ClientVerificationCard
                  sv={activeSv}
                  extract={activeSv.extractId ? state.attachments[activeSv.extractId] : undefined}
                  actions={actions}
                />
              )}

              {state.activePortal === "operator" && activeTicket && (
                <>
                  <section className="u-card-block">
                    <div className="u-card-head">
                      <strong>三方证据明细与原件抽屉</strong>
                      <span className="u-pill">点击右侧即刻解密留痕</span>
                    </div>
                    <div className="u-stack-xs">
                      <div className="u-subtle-box">
                        <strong>1 · 系统台账</strong>
                        <p className="u-muted-xs">
                          核定 {activeTicket.systemHours.toFixed(1)}h · 锚定{" "}
                          {activeTicket.shiftId ?? activeTicket.payoutItemId}
                        </p>
                      </div>
                      <div className="u-subtle-box">
                        <div className="u-row-between">
                          <strong>2 · C 端举证（主张 {activeTicket.claimedHours.toFixed(1)}h）</strong>
                          {activeTicket.workerAttachmentIds[0] && (
                            <button
                              type="button"
                              className="u-link-action"
                              onClick={() =>
                                actions.viewOriginalAttachment(activeTicket.workerAttachmentIds[0]!)
                              }
                            >
                              <Eye size={12} /> 审计查原件
                            </button>
                          )}
                        </div>
                        <p className="u-muted-xs">{activeTicket.workerClaimSummary}</p>
                      </div>
                      <div className="u-subtle-box">
                        <div className="u-row-between">
                          <strong>3 · B 端站点回执</strong>
                          {activeTicket.siteVerificationId &&
                            state.siteVerifications[activeTicket.siteVerificationId]
                              ?.clientAttachmentId && (
                              <button
                                type="button"
                                className="u-link-action"
                                onClick={() =>
                                  actions.viewOriginalAttachment(
                                    state.siteVerifications[activeTicket.siteVerificationId!]!
                                      .clientAttachmentId!,
                                  )
                                }
                              >
                                <Eye size={12} /> 审计查 B 端原件
                              </button>
                            )}
                        </div>
                        <p className="u-muted-xs">
                          {activeTicket.siteVerificationId
                            ? state.siteVerifications[activeTicket.siteVerificationId]?.verdictNote ??
                              state.siteVerifications[activeTicket.siteVerificationId]?.status
                            : activeTicket.gateBypassReason ?? "跳过站点直推内部"}
                        </p>
                      </div>
                    </div>
                  </section>

                  {inspectedAtt ? (
                    <section className="u-card-block">
                      <AuditOriginalContent
                        attachment={inspectedAtt}
                        latestViewAudit={latestViewAudit}
                      />
                    </section>
                  ) : (
                    <div className="u-subtle-box">
                      <Eye size={14} /> 点击上方「审计查原件」即可直接在此右侧工作板查看加密原图（不弹窗遮挡审批卡）。
                    </div>
                  )}

                  <section className="u-card-block">
                    <div className="u-card-head">
                      <strong>四主体不可变审计流（最新 5 条）</strong>
                    </div>
                    <div className="u-stack-xs">
                      {state.auditEvents.slice(0, 5).map((evt) => (
                        <div key={evt.id} className="u-subtle-box">
                          <div className="u-row-between">
                            <code>{evt.id}</code>
                            <span className="u-muted-xs">{evt.timestamp}</span>
                          </div>
                          <strong>{evt.actorLabel}</strong>
                          <p className="u-muted-xs">{evt.detail}</p>
                        </div>
                      ))}
                    </div>
                  </section>
                </>
              )}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
