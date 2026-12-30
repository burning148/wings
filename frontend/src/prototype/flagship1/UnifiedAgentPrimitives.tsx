/**
 * 三端统一通用 Agent 外壳共享原语：
 * - UnifiedAgentSidebar：延续 Wings 现有 WorkspaceSidebar 的极简 268px 可收起侧栏语法，按身份渲染专属待办与必要表入口
 * - UnifiedChatComposer：延续 Wings 现有 ws-composer-pill 底部圆角聊天框，支持自由发消息、Enter 提交、+ 号快捷传证/指令与法定 AI/PIPL 提示条
 * - SharedLedgerTables / SharedCards：三端通用精简表格、异议确认卡、脱敏核认卡、三方证据对照与两步联动审批卡（统一遵循 ws-* 暖灰极简质感）
 */

import { useState, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowUp,
  BellRing,
  CheckCircle2,
  Clock,
  Eye,
  FileImage,
  Lock,
  Menu,
  MessageSquarePlus,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Table2,
  Upload,
  UserCheck,
  X,
} from "lucide-react";
import { ThemeToggleButton } from "../../components/ThemeToggleButton";
import type { Flagship1Actions } from "./flagship1Actions";
import {
  computeWorkerMilestones,
  type Flagship1State,
  type SiteVerification,
  type Ticket,
} from "./flagship1State";

export function translateTicketStatus(status: Ticket["status"]): string {
  switch (status) {
    case "processing":
      return "初审处理中";
    case "awaiting_site_verification":
      return "等待站点核认";
    case "awaiting_worker_evidence":
      return "等待零工补证";
    case "pending_approval":
      return "待专员审裁";
    case "resolved":
      return "已闭环结案";
    case "human_takeover":
      return "人工接管";
  }
}

/** 手机端（B/C 端）顶部 AI-Native 应用头栏（打开同一套统一侧栏抽屉 + 必要表快捷入口） */
export function MobileAgentHeader({
  state,
  onOpenDrawer,
  onOpenStructuredView,
  structuredLabel,
}: {
  state: Flagship1State;
  onOpenDrawer: () => void;
  onOpenStructuredView: () => void;
  structuredLabel: string;
}) {
  const unreadCount =
    state.activePortal === "client"
      ? state.proactiveNotices.filter((n) => n.active).length
      : state.tickets.filter((t) => t.status !== "resolved").length;

  return (
    <header className="u-mobile-topbar">
      <button
        type="button"
        className="u-mobile-menu-btn"
        aria-label="打开会话与待办侧栏"
        onClick={onOpenDrawer}
      >
        <Menu size={17} />
        {unreadCount > 0 && <span className="u-mobile-badge">{unreadCount}</span>}
      </button>

      <div className="u-brand-left">
        <span className="u-brand-mark" aria-hidden="true">
          <Sparkles size={13} />
        </span>
        <span className="u-brand-name">Wings</span>
        <span className="u-role-pill">
          {state.activePortal === "worker" ? "零工端" : "企业端"}
        </span>
      </div>

      <button type="button" className="u-ghost-btn" onClick={onOpenStructuredView}>
        <Table2 size={13} />
        <span>{structuredLabel}</span>
      </button>
    </header>
  );
}

/** 三端统一的 Wings 极简左侧边栏 */
export function UnifiedAgentSidebar({
  state,
  actions,
  collapsed,
  isMobileDrawer = false,
  mobileOpen = false,
  onCloseMobile,
  onToggleCollapse,
  onOpenStructuredView,
}: {
  state: Flagship1State;
  actions: Flagship1Actions;
  collapsed: boolean;
  isMobileDrawer?: boolean;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
  onToggleCollapse: () => void;
  onOpenStructuredView: () => void;
}) {
  const portalMeta =
    state.activePortal === "worker"
      ? {
          badge: "零工端",
          route: "/worker/*",
          newChatLabel: "新核薪咨询",
          tableLabel: "我的班次与结算表",
          avatar: "林",
          name: "林小满",
          role: "零工账号 · W-2026-0819",
        }
      : state.activePortal === "client"
        ? {
            badge: "企业端",
            route: "/client/*",
            newChatLabel: "新合规 / 核认咨询",
            tableLabel: "站点核认台账",
            avatar: "陈",
            name: "陈志远",
            role: "站点核认员 · 徐汇店",
          }
        : {
            badge: "运营端",
            route: "/",
            newChatLabel: "新对话",
            tableLabel: "三方证据与审批台账",
            avatar: "周",
            name: "周敏",
            role: "运营专员 · 一岗通办",
          };

  const activeNotices = state.proactiveNotices.filter((n) => n.active);
  const allSvs = Object.values(state.siteVerifications);
  const pendingOperatorTickets = state.tickets.filter(
    (t) => t.status === "pending_approval" || t.status === "human_takeover",
  );
  const otherOperatorTickets = state.tickets.filter(
    (t) => t.status !== "pending_approval" && t.status !== "human_takeover",
  );

  if (isMobileDrawer && !mobileOpen) {
    return null;
  }

  if (!isMobileDrawer && collapsed) {
    return (
      <aside className="u-sidebar is-collapsed" aria-label="已收起的侧边栏">
        <div className="u-side-rail">
          <div className="u-side-rail-top">
            <button
              type="button"
              className="u-icon-btn"
              onClick={onToggleCollapse}
              title="展开侧栏"
              aria-label="展开侧栏"
            >
              <PanelLeftOpen size={16} />
            </button>
            <button
              type="button"
              className="u-icon-btn"
              onClick={() => actions.setSurfaceTab("chat")}
              title={portalMeta.newChatLabel}
              aria-label={portalMeta.newChatLabel}
            >
              <MessageSquarePlus size={16} />
            </button>
            <button
              type="button"
              className="u-icon-btn"
              onClick={onOpenStructuredView}
              title={portalMeta.tableLabel}
              aria-label={portalMeta.tableLabel}
            >
              <Table2 size={16} />
            </button>
          </div>
          <div className="u-side-rail-bottom">
            <ThemeToggleButton className="u-icon-btn" iconSize={15} />
            <span className="u-avatar" title={`${portalMeta.name}（${portalMeta.role}）`}>
              {portalMeta.avatar}
            </span>
          </div>
        </div>
      </aside>
    );
  }

  const handleCloseIfMobile = () => {
    if (isMobileDrawer && onCloseMobile) onCloseMobile();
  };

  return (
    <>
      {isMobileDrawer && (
        <div
          className="u-mobile-drawer-backdrop"
          aria-hidden="true"
          onClick={handleCloseIfMobile}
        />
      )}
      <aside
        className={`u-sidebar ${isMobileDrawer ? "is-mobile-drawer" : ""}`}
        aria-label="Wings 统一工作空间侧栏"
      >
        <div className="u-side-top">
          <div className="u-brand-row">
            <div className="u-brand-left">
              <span className="u-brand-mark" aria-hidden="true">
                <Sparkles size={14} />
              </span>
              <span className="u-brand-name">Wings</span>
              <span className="u-role-pill">{portalMeta.badge}</span>
            </div>
            <button
              type="button"
              className="u-icon-btn"
              onClick={isMobileDrawer ? handleCloseIfMobile : onToggleCollapse}
              title={isMobileDrawer ? "关闭侧栏" : "收起侧栏"}
              aria-label={isMobileDrawer ? "关闭侧栏" : "收起侧栏"}
            >
              {isMobileDrawer ? <X size={15} /> : <PanelLeftClose size={15} />}
            </button>
          </div>

          <button
            type="button"
            className="u-btn-new-chat"
            onClick={() => {
              actions.setSurfaceTab("chat");
              actions.setWorkerView("thread");
              handleCloseIfMobile();
            }}
          >
            <MessageSquarePlus size={15} />
            <span>{portalMeta.newChatLabel}</span>
          </button>

          <button
            type="button"
            className="u-btn-table-entry"
            onClick={() => {
              onOpenStructuredView();
              handleCloseIfMobile();
            }}
          >
            <Table2 size={14} />
            <span>{portalMeta.tableLabel}</span>
          </button>
        </div>

      <div className="u-side-scroll scroll-y">
        {state.activePortal === "worker" && (
          <>
            <section className="u-side-group">
              <div className="u-side-heading">我的核查进度 ({state.tickets.length})</div>
              {state.tickets.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className={`u-thread-row ${state.selectedTicketId === t.id ? "is-active" : ""}`}
                  onClick={() => {
                    actions.setSelectedTicket(t.id);
                    actions.setWorkerView("tickets");
                    actions.setSurfaceTab("chat");
                    handleCloseIfMobile();
                  }}
                >
                  <span
                    className={`u-dot ${
                      t.status === "resolved" ? "is-ok" : "is-cobalt"
                    }`}
                  />
                  <span className="u-thread-copy">
                    <span className="u-thread-title">{t.title}</span>
                    <span className="u-thread-sub">
                      {t.id} · {translateTicketStatus(t.status)}
                    </span>
                  </span>
                </button>
              ))}
            </section>

            <section className="u-side-group">
              <div className="u-side-heading">快速带锚点核薪</div>
              {state.shifts.map((sh) => (
                <button
                  key={sh.id}
                  type="button"
                  className="u-thread-row"
                  onClick={() => {
                    actions.openAnchoredShift(sh.id);
                    actions.setSurfaceTab("chat");
                    handleCloseIfMobile();
                  }}
                >
                  <span className={`u-dot ${sh.existingOpenTicketId ? "is-warn" : "is-muted"}`} />
                  <span className="u-thread-copy">
                    <span className="u-thread-title">
                      {sh.shiftDate} · {sh.siteName.replace("星辉便利 · ", "")}
                    </span>
                    <span className="u-thread-sub">
                      核定 {sh.approvedHours.toFixed(1)}h · ¥
                      {(sh.approvedHours * sh.hourlyRateCny).toFixed(0)}
                      {sh.existingOpenTicketId ? " · 在途防重" : ""}
                    </span>
                  </span>
                </button>
              ))}
            </section>
          </>
        )}

        {state.activePortal === "client" && (
          <>
            <section className="u-side-group">
              <div className="u-side-heading">
                <BellRing size={12} /> 待你核认 · 前置提醒 ({activeNotices.length})
              </div>
              {allSvs.map((sv) => {
                const rem = Math.max(0, sv.slaTotalHours - sv.slaElapsedHours);
                return (
                  <button
                    key={sv.id}
                    type="button"
                    className={`u-thread-row ${state.selectedVerificationId === sv.id ? "is-active" : ""}`}
                    onClick={() => {
                      actions.setSelectedVerification(sv.id);
                      actions.setArtifactOpen(true);
                      actions.setSurfaceTab("chat");
                      handleCloseIfMobile();
                    }}
                  >
                    <span
                      className={`u-dot ${
                        sv.status !== "pending"
                          ? "is-ok"
                          : sv.remindedAt12h
                            ? "is-high"
                            : "is-warn"
                      }`}
                    />
                    <span className="u-thread-copy">
                      <span className="u-thread-title">
                        {sv.shiftDate} · {sv.maskedWorkerName}（{sv.workerCode}）
                      </span>
                      <span className="u-thread-sub">
                        {sv.id} ·{" "}
                        {sv.status === "pending"
                          ? `剩余 ${rem}h SLA${sv.remindedAt12h ? " · 已催办" : ""}`
                          : `已处理 (${sv.status})`}
                      </span>
                    </span>
                  </button>
                );
              })}
            </section>
            <div className="u-side-hint-box">
              <Lock size={12} />
              <span>前置待办由确定性规则聚合，不自动侵入对话流；C 端原图物理不可见。</span>
            </div>
          </>
        )}

        {state.activePortal === "operator" && (
          <>
            {pendingOperatorTickets.length > 0 && (
              <section className="u-side-group">
                <div className="u-side-heading">待你确认 ({pendingOperatorTickets.length})</div>
                {pendingOperatorTickets.map((t) => {
                  const apr = t.approvalRequestId
                    ? state.approvalRequests[t.approvalRequestId]
                    : undefined;
                  return (
                    <button
                      key={t.id}
                      type="button"
                      className={`u-thread-row ${state.selectedTicketId === t.id ? "is-active" : ""}`}
                      onClick={() => {
                        actions.setSelectedTicket(t.id);
                        actions.setSurfaceTab("chat");
                      }}
                    >
                      <span className={`u-dot is-${t.riskLevel}`} />
                      <span className="u-thread-copy">
                        <span className="u-thread-title">{t.title}</span>
                        <span className="u-thread-sub">
                          {t.id} ·{" "}
                          {apr?.status === "stale_needs_recheck"
                            ? "证据更新需重核"
                            : "待一步审批"}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </section>
            )}

            <section className="u-side-group">
              <div className="u-side-heading">全部事项 ({otherOperatorTickets.length})</div>
              {otherOperatorTickets.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className={`u-thread-row ${state.selectedTicketId === t.id ? "is-active" : ""}`}
                  onClick={() => {
                    actions.setSelectedTicket(t.id);
                    actions.setSurfaceTab("chat");
                  }}
                >
                  <span
                    className={`u-dot ${t.status === "resolved" ? "is-ok" : "is-muted"}`}
                  />
                  <span className="u-thread-copy">
                    <span className="u-thread-title">{t.title}</span>
                    <span className="u-thread-sub">
                      {t.id} · {translateTicketStatus(t.status)}
                    </span>
                  </span>
                </button>
              ))}
            </section>
          </>
        )}
      </div>

      <div className="u-side-footer">
        <div className="u-staff-chip">
          <span className="u-avatar">{portalMeta.avatar}</span>
          <span className="u-staff-meta">
            <strong>{portalMeta.name}</strong>
            <small>{portalMeta.role}</small>
          </span>
        </div>
        <ThemeToggleButton className="u-icon-btn" iconSize={15} />
      </div>
    </aside>
    </>
  );
}

/** 三端统一的 Wings 底部圆角聊天输入框（延续 ws-composer-pill） */
export function UnifiedChatComposer({
  state,
  actions,
}: {
  state: Flagship1State;
  actions: Flagship1Actions;
}) {
  const [text, setText] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);

  const placeholder =
    state.activePortal === "worker"
      ? "输入班次/薪酬疑问，或点「+」传考勤图..."
      : state.activePortal === "client"
        ? "询问核认口径、隐私规则或 24h SLA..."
        : "向助手追问，或说「把工时改为 13 小时」...";

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    actions.sendChat(state.activePortal, text);
    setText("");
    setMenuOpen(false);
  };

  return (
    <div className="u-composer-wrap">
      <div className="u-composer-inner">
        {menuOpen && (
          <div className="u-composer-plus-menu" role="menu" aria-label="快捷附件与情境动作">
            {state.activePortal === "worker" && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    actions.simulateMultiUpload("ATT-W-01");
                    setMenuOpen(false);
                  }}
                >
                  <Upload size={13} /> 上传清晰考勤截图（OCR 96% + 跨站点 3 条拆解）
                </button>
                <button
                  type="button"
                  onClick={() => {
                    actions.simulateMultiUpload("ATT-W-BLUR");
                    setMenuOpen(false);
                  }}
                >
                  <FileImage size={13} /> 上传反光模糊截图（OCR 42% 跳过站点直推内部）
                </button>
                <button
                  type="button"
                  onClick={() => {
                    actions.triggerHighRisk();
                    setMenuOpen(false);
                  }}
                >
                  <AlertTriangle size={13} /> 模拟「违法押金/扣薪」高危红线拦截
                </button>
                <button
                  type="button"
                  onClick={() => {
                    actions.triggerPromptInjection();
                    setMenuOpen(false);
                  }}
                >
                  <ShieldAlert size={13} /> 模拟极端提示词注入（Fail-Closed 零建单）
                </button>
              </>
            )}
            {state.activePortal === "client" && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    actions.sendChat("client", "为什么我看不到零工上传的原始考勤截图？");
                    setMenuOpen(false);
                  }}
                >
                  <Lock size={13} /> 询问：为什么 B 端看不到 C 端原图？
                </button>
                <button
                  type="button"
                  onClick={() => {
                    actions.sendChat("client", "如果门店超过 24 小时忘记核认会怎么样？");
                    setMenuOpen(false);
                  }}
                >
                  <Clock size={13} /> 询问：24h SLA 超时会怎么处理？
                </button>
              </>
            )}
            {state.activePortal === "operator" && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    actions.sendChat("operator", "把核定工时改为 13 小时");
                    setMenuOpen(false);
                  }}
                >
                  <Sparkles size={13} /> 指令联动：把核定工时试调至 13 小时（触高影响）
                </button>
                <button
                  type="button"
                  onClick={() => {
                    actions.viewOriginalAttachment("ATT-W-01");
                    setMenuOpen(false);
                  }}
                >
                  <Eye size={13} /> 审计查阅 C 端加密原件（ATT-W-01）
                </button>
              </>
            )}
          </div>
        )}

        <form className="u-composer-pill" onSubmit={handleSubmit}>
          <button
            type="button"
            className={`u-composer-plus-btn ${menuOpen ? "is-open" : ""}`}
            aria-label="添加附件或快捷指令"
            title="上传截图 / 快捷测试动作"
            onClick={() => setMenuOpen((prev) => !prev)}
          >
            <Plus size={16} />
          </button>

          <textarea
            className="u-composer-input"
            rows={1}
            placeholder={placeholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (text.trim()) {
                  actions.sendChat(state.activePortal, text);
                  setText("");
                  setMenuOpen(false);
                }
              }
            }}
          />

          <button
            type="submit"
            className="u-send-circle"
            disabled={!text.trim()}
            aria-label="发送消息"
          >
            <ArrowUp size={16} />
          </button>
        </form>

        <div className="u-composer-footnote">
          <span className="u-footnote-ai">
            <Sparkles size={11} />
            {state.activePortal === "worker"
              ? "AI 核薪助手 · 仅提供只读查证与举证整理，所有异议提交须本人确认"
              : state.activePortal === "client"
                ? "AI 辅助答疑 · 严禁对话隐式修改台账，核认结果仅以显式提交回执为准"
                : "Wings 内部智能工作空间 · 全部台账写动作均经人工审批并落盘不可变审计事件"}
          </span>
          {state.activePortal === "worker" && (
            <button
              type="button"
              className="u-footnote-pipl"
              onClick={actions.triggerPipl}
              title="依据《个人信息保护法》第 24 条，随时转人工专员复核"
            >
              <UserCheck size={12} />
              要求人工专员复核（PIPL 第 24 条）
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** 通用精简表格：C 端班次与结算速查表 */
export function WorkerLedgerTable({
  state,
  actions,
}: {
  state: Flagship1State;
  actions: Flagship1Actions;
}) {
  return (
    <section className="u-card-block" aria-label="C 端班次与结算明细表">
      <div className="u-card-head">
        <div>
          <strong>我的班次记录与结算明细</strong>
          <span className="u-muted-xs">点击任意记录「核薪/有疑问」，自动带锚点回到聊天框核查</span>
        </div>
        <button type="button" className="u-ghost-btn" onClick={actions.toggleBankCardStatus}>
          收款卡态：{state.workerBankCardStatus === "verified" ? "已校验" : "未校验异常"}（点切换）
        </button>
      </div>

      <div className="u-table-wrap" tabIndex={0} role="region" aria-label="班次记录表">
        <table className="u-table">
          <thead>
            <tr>
              <th>日期 / 用工站点</th>
              <th>系统打卡</th>
              <th>核定工时与金额</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {state.shifts.map((sh) => {
              const pay = state.payouts.find((p) => p.id === sh.payoutItemId);
              return (
                <tr key={sh.id}>
                  <th>
                    {sh.shiftDate}
                    <div className="u-muted-xs">{sh.siteName}</div>
                  </th>
                  <td>
                    {sh.actualCheckIn}–{sh.actualCheckOut}
                  </td>
                  <td>
                    <strong>{sh.approvedHours.toFixed(1)}h</strong> · ¥
                    {(pay?.netAmountCny ?? sh.approvedHours * sh.hourlyRateCny).toFixed(2)}
                    {pay && pay.adjustmentCny > 0 && (
                      <div className="u-ok-xs">已补差 +¥{pay.adjustmentCny.toFixed(2)}</div>
                    )}
                  </td>
                  <td>
                    {sh.existingOpenTicketId ? (
                      <span className="u-pill is-warn">在途 {sh.existingOpenTicketId}</span>
                    ) : (
                      <span className="u-pill">待关账</span>
                    )}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="u-link-action"
                      onClick={() => {
                        actions.openAnchoredShift(sh.id);
                        actions.setSurfaceTab("chat");
                      }}
                    >
                      {sh.existingOpenTicketId ? "去追补" : "核薪/有疑问"}
                    </button>
                  </td>
                </tr>
              );
            })}
            {state.payouts
              .filter((p) => p.payoutStatus === "failed")
              .map((pay) => (
                <tr key={pay.id}>
                  <th>
                    {pay.periodLabel}
                    <div className="u-muted-xs">{pay.siteName}</div>
                  </th>
                  <td>{pay.failureReason}</td>
                  <td>
                    <strong>¥{pay.netAmountCny.toFixed(2)}</strong>
                  </td>
                  <td>
                    <span className="u-pill is-danger">发薪失败</span>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="u-link-action"
                      onClick={() => {
                        actions.openPayoutFailed(state.workerBankCardStatus);
                        actions.setSurfaceTab("chat");
                      }}
                    >
                      核查退票
                    </button>
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** 通用内联组件：C 端结构化异议确认卡列表 */
export function WorkerDraftCardsBlock({
  state,
  actions,
}: {
  state: Flagship1State;
  actions: Flagship1Actions;
}) {
  if (state.draftCards.length === 0) return null;
  return (
    <section className="u-stack-sm" aria-label="结构化异议确认卡">
      {state.draftCards.map((card) => {
        const att = card.attachmentId ? state.attachments[card.attachmentId] : null;
        const deltaH = Number((card.claimedHours - card.systemHours).toFixed(1));
        const estCny = Math.round(Math.max(0, deltaH) * card.hourlyRateCny);
        return (
          <details
            key={card.draftId}
            className={`u-details-card ${
              card.duplicateOpenTicketId
                ? "is-warn"
                : card.submittedTicketId
                  ? "is-ok"
                  : card.claimKind === "illegal_deduction"
                    ? "is-danger"
                    : ""
            }`}
            open={!card.submittedTicketId}
          >
            <summary className="u-details-summary">
              <span className="u-details-title">
                {card.siteName} · {card.shiftDate} · {card.claimLabel}
              </span>
              <span
                className={`u-pill ${
                  card.duplicateOpenTicketId
                    ? "is-warn"
                    : card.submittedTicketId
                      ? "is-ok"
                      : card.willAutoDispatchSite
                        ? "is-cobalt"
                        : "is-warn"
                }`}
              >
                {card.duplicateOpenTicketId
                  ? "同记录防重拦阻"
                  : card.submittedTicketId
                    ? `已建单 ${card.submittedTicketId}`
                    : card.willAutoDispatchSite
                      ? "将派站点核认"
                      : "直推平台专员"}
              </span>
            </summary>

            <div className="u-details-body">
              {card.duplicateOpenTicketId ? (
                <div className="u-row-between">
                  <span className="u-muted-xs">
                    班次 <code>{card.shiftId}</code> 已有未结案服务工单{" "}
                    <strong>{card.duplicateOpenTicketId}</strong>，防重禁止新建单。
                  </span>
                  <button
                    type="button"
                    className="u-ghost-btn"
                    onClick={() => {
                      actions.setSelectedTicket(card.duplicateOpenTicketId!);
                      actions.setWorkerView("tickets");
                    }}
                  >
                    前往原单追补证据
                  </button>
                </div>
              ) : (
                <>
                  <div className="u-form-2">
                    <label className="u-field">
                      <span>系统当前核定</span>
                      <input type="text" readOnly value={`${card.systemHours.toFixed(1)}h`} />
                    </label>
                    <label className="u-field">
                      <span>我主张的实际工时（可微调）</span>
                      <input
                        type="number"
                        step="0.5"
                        min="0.5"
                        max="24"
                        disabled={Boolean(card.submittedTicketId)}
                        value={card.claimedHours}
                        onChange={(e) =>
                          actions.updateDraft(card.draftId, {
                            claimedHours: Number(e.target.value),
                          })
                        }
                      />
                    </label>
                  </div>

                  <label className="u-field">
                    <span>异议说明</span>
                    <textarea
                      rows={2}
                      disabled={Boolean(card.submittedTicketId)}
                      value={card.reason}
                      onChange={(e) =>
                        actions.updateDraft(card.draftId, { reason: e.target.value })
                      }
                    />
                  </label>

                  {att && (
                    <div className="u-subtle-box">
                      <div className="u-row-between">
                        <strong>OCR 脱敏摘要 · {att.fileName}</strong>
                        <span className={`u-pill ${att.parseStatus === "ready" ? "is-ok" : "is-warn"}`}>
                          置信度 {Math.round(att.ocrConfidence * 100)}% · 原图加密隔离
                        </span>
                      </div>
                      <p className="u-muted-xs">{att.redactedSummary}</p>
                    </div>
                  )}

                  <div className="u-row-between">
                    <span className="u-muted-xs">
                      预估增幅 {deltaH >= 0 ? "+" : ""}
                      {deltaH}h（≈ ¥{estCny}）· {card.gateSummary}
                    </span>
                    {card.submittedTicketId ? (
                      <button
                        type="button"
                        className="u-ghost-btn"
                        onClick={() => {
                          actions.setSelectedTicket(card.submittedTicketId!);
                          actions.setWorkerView("tickets");
                        }}
                      >
                        查看四段进度 ({card.submittedTicketId})
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="u-btn-dark"
                        onClick={() => actions.submitDraft(card.draftId)}
                      >
                        <Send size={13} />
                        {card.claimKind === "illegal_deduction"
                          ? "提交人工专员优先核查"
                          : "确认提交异议核查"}
                      </button>
                    )}
                  </div>
                </>
              )}
            </div>
          </details>
        );
      })}
    </section>
  );
}

/** 通用内联组件：C 端脱敏四段进度里程碑 */
export function WorkerMilestoneBlock({
  ticket,
  sv,
  onAppend,
}: {
  ticket: Ticket;
  sv?: SiteVerification;
  onAppend: () => void;
}) {
  const milestones = computeWorkerMilestones(ticket, sv);
  const canAppend =
    ticket.status === "awaiting_site_verification" ||
    ticket.status === "pending_approval" ||
    ticket.status === "awaiting_worker_evidence";

  return (
    <section className="u-card-block">
      <div className="u-card-head">
        <div>
          <strong>{ticket.title}</strong>
          <span className="u-muted-xs">
            单号 {ticket.id} · 脱敏进度追踪（隐藏内部风控评级与审批人姓名）
          </span>
        </div>
        <span className={`u-pill ${ticket.status === "resolved" ? "is-ok" : "is-cobalt"}`}>
          {ticket.status === "resolved" ? "已出正式回执" : "核查推进中"}
        </span>
      </div>

      <ol className="u-milestone-row">
        {milestones.map((step, idx) => (
          <li key={step.key} className={`u-milestone-step is-${step.status}`}>
            <span className="u-ms-dot">{step.status === "done" ? "✓" : idx + 1}</span>
            <div>
              <strong>{step.label}</strong>
              {step.detail && <p>{step.detail}</p>}
            </div>
          </li>
        ))}
      </ol>

      {canAppend && (
        <div className="u-row-between">
          <span className="u-muted-xs">追补证据不重置 24h SLA；若内部已挂起待审将自动触发重核防盲批</span>
          <button type="button" className="u-ghost-btn" onClick={onAppend}>
            <Upload size={13} /> 追补 POS 交接单新证
          </button>
        </div>
      )}

      {ticket.outboundMessages.map((out) => (
        <div key={out.id} className="u-receipt-box">
          <div className="u-row-between">
            <span className="u-pill is-ok">{out.labelPrefix}</span>
            <span className="u-muted-xs">{out.sentAt}</span>
          </div>
          <p>{out.body}</p>
          <span className="u-hash-tag">
            <Lock size={11} /> 730 天防篡改存证 {out.sha256}
          </span>
        </div>
      ))}
    </section>
  );
}

/** 通用内联组件：B 端最小脱敏只读核认包卡片 */
export function ClientVerificationCard({
  sv,
  extract,
  actions,
}: {
  sv: SiteVerification;
  extract?: Flagship1State["attachments"][string];
  actions: Flagship1Actions;
}) {
  const [verdict, setVerdict] = useState<"confirmed" | "partially_confirmed" | "disputed">(
    "confirmed",
  );
  const [hours, setHours] = useState("8.0");
  const [note, setNote] = useState("");
  const [attachEvidence, setAttachEvidence] = useState(true);
  const [attempted, setAttempted] = useState(false);

  const rem = Math.max(0, sv.slaTotalHours - sv.slaElapsedHours);
  const noteMissing = (verdict === "partially_confirmed" || verdict === "disputed") && !note.trim();
  const hoursBad =
    verdict === "partially_confirmed" &&
    (Number.isNaN(Number(hours)) || Number(hours) <= 0 || Number(hours) > 16);

  return (
    <section className="u-card-block">
      <div className="u-card-head">
        <div>
          <strong>
            站点核认包 {sv.id} · {sv.siteName} · {sv.shiftDate}
          </strong>
          <span className="u-muted-xs">
            零工脱敏身份：{sv.maskedWorkerName}（{sv.workerCode} / {sv.maskedPhone}）· 排班{" "}
            {sv.scheduledWindow}
          </span>
        </div>
        <span
          className={`u-pill ${
            sv.status === "pending" ? (sv.remindedAt12h ? "is-danger" : "is-warn") : "is-ok"
          }`}
        >
          <Clock size={12} />{" "}
          {sv.status === "pending"
            ? `剩 ${rem}h SLA${sv.remindedAt12h ? "（满 12h 催办）" : ""}`
            : `已回执：${sv.status}`}
        </span>
      </div>

      <div className="u-curtain-strip">
        <Lock size={14} />
        <span>
          最小脱敏只读包：物理屏蔽 C 端微信/打卡原图（attachment_blobs）、强 PII 与内部风控评级；回执仅作只追加协查事实，不直写台账。
        </span>
      </div>

      <div className="u-table-wrap" tabIndex={0} role="region" aria-label="脱敏考勤核认对比表">
        <table className="u-table">
          <thead>
            <tr>
              <th>系统当前考勤</th>
              <th>零工脱敏主张</th>
              <th>脱敏 OCR 关键提取（原图锁死）</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>{sv.systemAttendanceSummary}</td>
              <td>{sv.workerClaimRedactedSummary}</td>
              <td>
                {extract ? (
                  <>
                    <strong>OCR {Math.round(extract.ocrConfidence * 100)}%</strong> ·{" "}
                    {extract.extractedPunchWindow}
                    <div className="u-muted-xs">{extract.redactedSummary}</div>
                  </>
                ) : (
                  <span className="u-muted-xs">无外部图片提取片段</span>
                )}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      {sv.status === "pending" ? (
        <form
          className="u-stack-sm"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            setAttempted(true);
            if (noteMissing || hoursBad) return;
            actions.submitSiteVerdict(sv.id, {
              verdict,
              verdictHours: verdict === "partially_confirmed" ? Number(hours) : undefined,
              verdictNote: note,
              attachClientEvidence: verdict !== "confirmed" && attachEvidence,
            });
          }}
        >
          <div className="u-seg-3" role="group" aria-label="回执选项">
            <button
              type="button"
              className={verdict === "confirmed" ? "is-selected" : ""}
              onClick={() => {
                setVerdict("confirmed");
                setAttempted(false);
              }}
            >
              确认属实
            </button>
            <button
              type="button"
              className={verdict === "partially_confirmed" ? "is-selected" : ""}
              onClick={() => {
                setVerdict("partially_confirmed");
                setAttempted(false);
              }}
            >
              部分认可（必填工时与说明）
            </button>
            <button
              type="button"
              className={verdict === "disputed" ? "is-selected" : ""}
              onClick={() => {
                setVerdict("disputed");
                setAttempted(false);
              }}
            >
              驳回并附证（必填理由）
            </button>
          </div>

          {verdict !== "confirmed" && (
            <div className="u-form-2">
              {verdict === "partially_confirmed" && (
                <label className="u-field">
                  <span>门店认可工时（0.5–16h）</span>
                  <input
                    type="number"
                    step="0.5"
                    min="0.5"
                    max="16"
                    required
                    className={attempted && hoursBad ? "is-invalid" : ""}
                    value={hours}
                    onChange={(e) => setHours(e.target.value)}
                  />
                  {attempted && hoursBad && (
                    <span className="u-error-text">错误：请输入 0.5 至 16 之间有效工时。</span>
                  )}
                </label>
              )}
              <label className="u-field">
                <span>{verdict === "partially_confirmed" ? "差异说明（必填）" : "驳回理由（必填）"}</span>
                <input
                  type="text"
                  required
                  className={attempted && noteMissing ? "is-invalid" : ""}
                  placeholder="填写门店核对事实..."
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                />
                {attempted && noteMissing && (
                  <span className="u-error-text">错误：提交部分认可或驳回时必须填写事实说明。</span>
                )}
              </label>
            </div>
          )}

          {verdict !== "confirmed" && (
            <label className="u-check-row">
              <input
                type="checkbox"
                checked={attachEvidence}
                onChange={(e) => setAttachEvidence(e.target.checked)}
              />
              <span>附带门店门禁导出表 ATT-C-01（加密隔离，严禁 C 端解密原图）</span>
            </label>
          )}

          <div className="u-row-between">
            <button
              type="button"
              className="u-ghost-btn"
              onClick={() => actions.simulateTimeout24h(sv.id)}
            >
              <Clock size={13} /> 模拟满 24h 超时兜底
            </button>
            <button type="submit" className="u-btn-dark">
              <CheckCircle2 size={13} /> 提交只追加回执
            </button>
          </div>
        </form>
      ) : (
        <div className="u-receipt-box">
          <strong>
            回执已固化（{sv.respondedAt}）：
            {sv.status === "timed_out" ? "满 24h 自动转交平台运营专员兜底审裁" : sv.verdictNote}
          </strong>
        </div>
      )}
    </section>
  );
}

/** 通用内联组件：内部三方证据对照表 + 两步有序联动审批卡 */
export function OperatorUnifiedWorkBlock({
  state,
  ticket,
  actions,
  showCompareTable = true,
}: {
  state: Flagship1State;
  ticket: Ticket;
  actions: Flagship1Actions;
  showCompareTable?: boolean;
}) {
  const [attempted, setAttempted] = useState<"approve" | "reject" | null>(null);
  const sv = ticket.siteVerificationId ? state.siteVerifications[ticket.siteVerificationId] : undefined;
  const approval = ticket.approvalRequestId
    ? state.approvalRequests[ticket.approvalRequestId]
    : undefined;
  const shift = state.shifts.find((s) => s.id === ticket.shiftId);
  const payout = state.payouts.find((p) => p.id === ticket.payoutItemId);

  return (
    <div className="u-stack-sm">
      {showCompareTable && (
        <section className="u-card-block">
          <div className="u-card-head">
            <div>
              <strong>三方证据同屏对照 · {ticket.id}</strong>
              <span className="u-muted-xs">
                {ticket.siteName} · {ticket.gateBypassReason ?? "经站点核认回流"}
              </span>
            </div>
            <div className="u-row-inline">
              {!ticket.siteVerificationId &&
                !ticket.manualSiteDispatchUsed &&
                ticket.status === "pending_approval" && (
                  <button
                    type="button"
                    className="u-ghost-btn"
                    onClick={() => actions.manualDispatchSite(ticket.id)}
                  >
                    人工补发站点核认
                  </button>
                )}
              <span className={`u-pill is-${ticket.riskLevel}`}>风险 {ticket.riskLevel}</span>
            </div>
          </div>

          <div className="u-table-wrap" tabIndex={0} role="region" aria-label="三方证据对照表">
            <table className="u-table">
              <thead>
                <tr>
                  <th>系统权威台账</th>
                  <th>C 端零工举证</th>
                  <th>B 端站点回执</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>
                    <strong>
                      {shift
                        ? `${shift.approvedHours.toFixed(1)}h`
                        : payout?.id ?? "-"}
                    </strong>
                    <div className="u-muted-xs">
                      原应发 ¥
                      {(payout?.baseAmountCny ?? ticket.systemHours * ticket.hourlyRateCny).toFixed(
                        2,
                      )}
                      {payout && payout.adjustmentCny !== 0
                        ? ` → 调后净额 ¥${payout.netAmountCny.toFixed(2)}`
                        : ""}
                    </div>
                  </td>
                  <td>
                    <strong>主张 {ticket.claimedHours.toFixed(1)}h</strong>
                    <div className="u-muted-xs">{ticket.workerClaimSummary}</div>
                    {ticket.workerAttachmentIds.map((attId) => (
                      <button
                        key={attId}
                        type="button"
                        className="u-link-action"
                        onClick={() => actions.viewOriginalAttachment(attId)}
                      >
                        <Eye size={12} /> 审计查 C 端原件 ({attId})
                      </button>
                    ))}
                  </td>
                  <td>
                    <strong>
                      {sv
                        ? sv.status === "partially_confirmed"
                          ? `部分认可 ${sv.verdictHours}h`
                          : sv.status === "confirmed"
                            ? "确认属实"
                            : sv.status === "disputed"
                              ? "驳回异议"
                              : sv.status === "timed_out"
                                ? "24h 超时兜底"
                                : "等待回执中"
                        : "跳过站点直推内部"}
                    </strong>
                    {sv?.verdictNote && <div className="u-muted-xs">{sv.verdictNote}</div>}
                    {sv?.clientAttachmentId && (
                      <button
                        type="button"
                        className="u-link-action"
                        onClick={() => actions.viewOriginalAttachment(sv.clientAttachmentId!)}
                      >
                        <Eye size={12} /> 审计查 B 端原件 ({sv.clientAttachmentId})
                      </button>
                    )}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      )}

      {approval ? (
        approval.status === "approved" || approval.status === "rejected" ? (
          <details className="u-details-card is-ok">
            <summary className="u-details-summary">
              <span className="u-details-title">
                {approval.status === "approved"
                  ? `✓ 已一步原子闭环（顺序执行 ${approval.steps.length} 步台账写工具）`
                  : "✓ 已驳回异议（零写工具执行）并发送人工审定回执"}
              </span>
              <span className="u-pill is-ok">
                {approval.decidedBy} · {approval.decidedAt}
              </span>
            </summary>
            <div className="u-details-body">
              {approval.steps.map((s) => (
                <div key={s.stepIndex} className="u-row-between">
                  <span className="u-muted-xs">
                    {s.label}（<code>{s.toolName}</code>）
                  </span>
                  <strong className="u-muted-xs">
                    {s.afterSummary}
                    {s.auditEventId ? ` · ${s.auditEventId}` : ""}
                  </strong>
                </div>
              ))}
              <div className="u-receipt-box">
                <strong>{approval.replyLabelPrefix}</strong>
                <p>{approval.draftReply}</p>
                {approval.outboundHash && (
                  <span className="u-hash-tag">
                    <Lock size={11} /> 存证 {approval.outboundHash}
                  </span>
                )}
              </div>
            </div>
          </details>
        ) : (
          <section
            className={`u-card-block ${
              approval.status === "stale_needs_recheck" ? "is-stale-border" : ""
            }`}
          >
            <div className="u-card-head">
              <div>
                <strong>两步有序原子审批卡（同事务一步闭环）</strong>
                <span className="u-muted-xs">
                  单工具单表职责 · 改参实时由确定性公式联动重算补差净额
                </span>
              </div>
              <span className="u-pill is-cobalt">{approval.id}</span>
            </div>

            {approval.status === "stale_needs_recheck" && (
              <div className="u-alert-danger" role="alert">
                <ShieldAlert size={16} />
                <div>
                  <strong>证据已更新，当前待审方案已失效（防盲批锁死）</strong>
                  <p>{approval.staleReason}</p>
                  <button
                    type="button"
                    className="u-btn-dark"
                    onClick={() => actions.recheckStale(approval.id)}
                  >
                    <RefreshCw size={13} /> 融合新证重核刷新
                  </button>
                </div>
              </div>
            )}

            {approval.highImpactFlags.length > 0 && (
              <div className="u-alert-warn">
                <AlertTriangle size={15} />
                <div>
                  <strong>已触发高影响警示（强制必填 decision_note）</strong>
                  <ul>
                    {approval.highImpactFlags.map((f) => (
                      <li key={f}>{f}</li>
                    ))}
                  </ul>
                </div>
              </div>
            )}

            {approval.hardBlockedTakeover && (
              <div className="u-alert-danger" role="alert">
                <ShieldAlert size={15} />
                <strong>硬红线阻断：{approval.hardBlockReason}</strong>
              </div>
            )}

            <div className="u-stack-xs">
              {approval.steps.map((step) => (
                <div key={step.stepIndex} className="u-subtle-box">
                  <div className="u-row-between">
                    <strong>{step.label}</strong>
                    <code>{step.toolName}</code>
                  </div>
                  <div className="u-row-inline">
                    <span className="u-muted-xs">改前：{step.beforeSummary}</span>
                    <strong className="u-ok-xs">改后：{step.afterSummary}</strong>
                  </div>
                  {step.toolName === "correct_shift_record" && (
                    <div className="u-row-between">
                      <label className="u-inline-num">
                        <span>核定工时：</span>
                        <input
                          type="number"
                          step="0.5"
                          min="0"
                          max="24"
                          disabled={approval.status !== "pending"}
                          value={step.editableHours ?? 0}
                          onChange={(e) =>
                            actions.editApproval(approval.id, {
                              approvedHours: Number(e.target.value),
                            })
                          }
                        />
                        <span>h（¥{step.hourlyRateCny}/h）</span>
                      </label>
                      <div className="u-row-inline">
                        {[8, 10, 13].map((h) => (
                          <button
                            key={h}
                            type="button"
                            className="u-ghost-btn"
                            disabled={approval.status !== "pending"}
                            onClick={() => actions.editApproval(approval.id, { approvedHours: h })}
                          >
                            {h}h{h >= 13 ? "·高影响" : ""}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>

            <label className="u-field">
              <span>
                对外答复草稿（自动拼接{" "}
                <code>
                  {approval.editedByHuman
                    ? "【运营专员人工微调审定】"
                    : "【平台人工智能辅助生成 · 经运营专员复核】"}
                </code>
                ）
              </span>
              <textarea
                rows={3}
                disabled={approval.status !== "pending"}
                value={approval.draftReply}
                onChange={(e) => actions.editApproval(approval.id, { draftReply: e.target.value })}
              />
            </label>

            <label className="u-field">
              <span>
                审批裁决说明 decision_note
                {approval.highImpactFlags.length > 0 ? "（已触高影响 · 必填）" : "（驳回必填）"}
              </span>
              <input
                type="text"
                disabled={approval.status !== "pending"}
                placeholder="填写核验依据、改参说明或驳回理由..."
                className={
                  attempted &&
                  ((attempted === "approve" && approval.highImpactFlags.length > 0) ||
                    attempted === "reject") &&
                  !approval.decisionNote.trim()
                    ? "is-invalid"
                    : ""
                }
                value={approval.decisionNote}
                onChange={(e) =>
                  actions.editApproval(approval.id, { decisionNote: e.target.value })
                }
              />
              {attempted &&
                ((attempted === "approve" && approval.highImpactFlags.length > 0) ||
                  attempted === "reject") &&
                !approval.decisionNote.trim() && (
                  <span className="u-error-text">错误：请先填写 decision_note 审批说明。</span>
                )}
            </label>

            <div className="u-row-between">
              <div className="u-row-inline">
                <button
                  type="button"
                  className="u-ghost-btn"
                  disabled={approval.status !== "pending"}
                  onClick={() => actions.appendEvidenceDuringReview(ticket.id)}
                >
                  模拟追补防盲批
                </button>
                <button
                  type="button"
                  className="u-btn-danger-soft"
                  disabled={approval.status !== "pending"}
                  onClick={() => {
                    setAttempted("reject");
                    if (approval.decisionNote.trim()) {
                      actions.rejectZeroWrite(approval.id);
                    }
                  }}
                >
                  驳回（零写结案）
                </button>
              </div>
              <button
                type="button"
                className="u-btn-dark"
                disabled={approval.status !== "pending" || approval.hardBlockedTakeover}
                onClick={() => {
                  setAttempted("approve");
                  if (approval.highImpactFlags.length === 0 || approval.decisionNote.trim()) {
                    actions.approveAtomic(approval.id);
                  }
                }}
              >
                <CheckCircle2 size={14} /> 批准并一步闭环（{approval.steps.length} 步）
              </button>
            </div>
          </section>
        )
      ) : (
        <div className="u-subtle-box">
          <Clock size={14} /> 当前工单处于「{translateTicketStatus(ticket.status)}」，站点回执或满 24h 超时后自动呈审审批卡。
        </div>
      )}
    </div>
  );
}
