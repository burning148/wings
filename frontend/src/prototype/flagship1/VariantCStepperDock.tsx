/**
 * 方案 C：对话为主 + 顶部轻胶囊直达精简台账表（Chat + Minimal Surface Pill）。
 *
 * 三端共用完全一致的「左极简侧栏 + 中央 740px 通用聊天框 + 底部圆角输入框」：
 * - 顶部仅放 1 枚极克制的双态胶囊（对话 | 精简台账表），彻底消除重型多栏 Chrome；
 * - 默认停留在纯净「对话」态，所有异议确认卡、站点核认卡、两步联动审批卡内联完成；
 * - 需要扫一眼全量班次/待核认清单/工单总表时，一键切到「台账表」，点任一行动作按钮即刻带锚点平滑回到「对话」态。
 */

import { useEffect, useRef, useState } from "react";
import { Lock, MessageSquare, Table2 } from "lucide-react";
import {
  ClientVerificationCard,
  MobileAgentHeader,
  OperatorUnifiedWorkBlock,
  UnifiedAgentSidebar,
  UnifiedChatComposer,
  WorkerDraftCardsBlock,
  WorkerLedgerTable,
  WorkerMilestoneBlock,
  translateTicketStatus,
} from "./UnifiedAgentPrimitives";
import type { Flagship1Actions } from "./flagship1Actions";
import type { Flagship1State } from "./flagship1State";

interface VariantProps {
  state: Flagship1State;
  actions: Flagship1Actions;
}

export function VariantCStepperDock({ state, actions }: VariantProps) {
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
    if (el && state.surfaceTab === "chat") el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, state.draftCards.length, state.surfaceTab]);

  const activeTicket =
    state.tickets.find((t) => t.id === state.selectedTicketId) ?? state.tickets[0] ?? null;
  const activeSv =
    (state.selectedVerificationId && state.siteVerifications[state.selectedVerificationId]) ||
    Object.values(state.siteVerifications)[0] ||
    null;

  const tableTabLabel =
    state.activePortal === "worker"
      ? "班次与结算表"
      : state.activePortal === "client"
        ? "待核认台账表"
        : "统一收件箱总表";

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
        onOpenStructuredView={() =>
          actions.setSurfaceTab(state.surfaceTab === "table" ? "chat" : "table")
        }
      />

      <main className="u-ws-main">
        {isMobileShell && (
          <MobileAgentHeader
            state={state}
            onOpenDrawer={() => setMobileDrawerOpen(true)}
            onOpenStructuredView={() =>
              actions.setSurfaceTab(state.surfaceTab === "table" ? "chat" : "table")
            }
            structuredLabel={state.surfaceTab === "table" ? "回对话" : tableTabLabel}
          />
        )}
        {/* 顶部极简双态胶囊（对话 | 必要表格） */}
        <div className="u-c-pill-bar">
          <div className="u-c-surface-pill" role="tablist" aria-label="画布视图切换">
            <button
              type="button"
              role="tab"
              aria-selected={state.surfaceTab === "chat"}
              className={state.surfaceTab === "chat" ? "is-active" : ""}
              onClick={() => actions.setSurfaceTab("chat")}
            >
              <MessageSquare size={13} /> 对话助手
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={state.surfaceTab === "table"}
              className={state.surfaceTab === "table" ? "is-active" : ""}
              onClick={() => actions.setSurfaceTab("table")}
            >
              <Table2 size={13} /> {tableTabLabel}
            </button>
          </div>
        </div>

        <div ref={streamRef} className="u-stream scroll-y">
          {state.surfaceTab === "table" ? (
            <div className="u-column is-wide-table">
              {state.activePortal === "worker" && (
                <WorkerLedgerTable state={state} actions={actions} />
              )}

              {state.activePortal === "client" && (
                <section className="u-card-block">
                  <div className="u-card-head">
                    <div>
                      <strong>站点考勤待核认总表（最小脱敏只读列表）</strong>
                      <span className="u-muted-xs">点任意一条进入聊天画布展开脱敏核认包并提交回执</span>
                    </div>
                  </div>
                  <div className="u-table-wrap" tabIndex={0} role="region" aria-label="B 端核认台账">
                    <table className="u-table">
                      <thead>
                        <tr>
                          <th>核认单号 / 班次</th>
                          <th>零工脱敏身份</th>
                          <th>系统考勤 vs 主张</th>
                          <th>SLA / 状态</th>
                          <th>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.values(state.siteVerifications).map((sv) => {
                          const rem = Math.max(0, sv.slaTotalHours - sv.slaElapsedHours);
                          return (
                            <tr key={sv.id}>
                              <th>
                                {sv.id}
                                <div className="u-muted-xs">
                                  {sv.siteName} · {sv.shiftDate}
                                </div>
                              </th>
                              <td>
                                {sv.maskedWorkerName}（{sv.workerCode}）
                                <div className="u-muted-xs">{sv.maskedPhone}</div>
                              </td>
                              <td>
                                <div>{sv.systemAttendanceSummary}</div>
                                <div className="u-muted-xs">{sv.workerClaimRedactedSummary}</div>
                              </td>
                              <td>
                                <span
                                  className={`u-pill ${
                                    sv.status === "pending"
                                      ? sv.remindedAt12h
                                        ? "is-danger"
                                        : "is-warn"
                                      : "is-ok"
                                  }`}
                                >
                                  {sv.status === "pending" ? `剩 ${rem}h` : sv.status}
                                </span>
                              </td>
                              <td>
                                <button
                                  type="button"
                                  className="u-link-action"
                                  onClick={() => {
                                    actions.setSelectedVerification(sv.id);
                                    actions.setSurfaceTab("chat");
                                  }}
                                >
                                  在对话中核认
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}

              {state.activePortal === "operator" && (
                <section className="u-card-block">
                  <div className="u-card-head">
                    <div>
                      <strong>内部统一扁平收件箱总表（单一 Operator）</strong>
                      <span className="u-muted-xs">点任意工单切回对话画布进行三方对照与一步闭环审批</span>
                    </div>
                  </div>
                  <div className="u-table-wrap" tabIndex={0} role="region" aria-label="内部审批总表">
                    <table className="u-table">
                      <thead>
                        <tr>
                          <th>工单 / 站点</th>
                          <th>争议主张</th>
                          <th>风险 / 状态</th>
                          <th>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {state.tickets.map((t) => (
                          <tr key={t.id}>
                            <th>
                              {t.id}
                              <div className="u-muted-xs">{t.siteName}</div>
                            </th>
                            <td>
                              {t.title}
                              <div className="u-muted-xs">
                                系统 {t.systemHours}h → 主张 {t.claimedHours}h
                              </div>
                            </td>
                            <td>
                              <span className={`u-pill is-${t.riskLevel}`}>{t.riskLevel}</span>{" "}
                              <span className="u-pill">{translateTicketStatus(t.status)}</span>
                            </td>
                            <td>
                              <button
                                type="button"
                                className="u-link-action"
                                onClick={() => {
                                  actions.setSelectedTicket(t.id);
                                  actions.setSurfaceTab("chat");
                                }}
                              >
                                在对话中审裁
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
            </div>
          ) : (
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

              {state.activePortal === "worker" && (
                <div className="u-inline-widgets">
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

              {state.activePortal === "client" && activeSv && (
                <div className="u-inline-widgets">
                  <ClientVerificationCard
                    sv={activeSv}
                    extract={activeSv.extractId ? state.attachments[activeSv.extractId] : undefined}
                    actions={actions}
                  />
                </div>
              )}

              {state.activePortal === "operator" && activeTicket && (
                <div className="u-inline-widgets">
                  <OperatorUnifiedWorkBlock state={state} ticket={activeTicket} actions={actions} />
                </div>
              )}
            </div>
          )}
        </div>

        <UnifiedChatComposer state={state} actions={actions} />
      </main>
    </div>
  );
}
