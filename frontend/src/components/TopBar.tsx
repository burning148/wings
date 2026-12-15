import { useId, useRef } from "react";
import {
  AlertTriangle,
  BookOpenCheck,
  ChevronDown,
  ClipboardCheck,
  FolderKanban,
  Gauge,
  LogOut,
  Plus,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import type { StaffAccountProfile } from "../api/auth";
import type {
  BudgetStatusSummary,
  SystemInfoResponse,
} from "../api/client";
import { formatRoleLabel } from "../utils/format";

export type WorkbenchTab = "approvals" | "all" | "versions";

interface TopBarProps {
  activeTab: WorkbenchTab;
  onTabChange: (tab: WorkbenchTab) => void;
  staff: StaffAccountProfile;
  pendingTotal: number;
  overdueCount: number;
  allCasesTotal: number;
  budgetStatus: BudgetStatusSummary | null;
  systemInfo: SystemInfoResponse | null;
  resettingSandbox: boolean;
  onOpenNewCase: () => void;
  onOpenPresets: () => void;
  onResetSandbox: () => void;
  onLogout: () => void;
}

export function TopBar({
  activeTab,
  onTabChange,
  staff,
  pendingTotal,
  overdueCount,
  allCasesTotal,
  budgetStatus,
  systemInfo,
  resettingSandbox,
  onOpenNewCase,
  onOpenPresets,
  onResetSandbox,
  onLogout,
}: TopBarProps) {
  const popoverId = useId();
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const sandboxResetAllowed = systemInfo ? systemInfo.sandbox_reset_enabled : true;

  const hidePopover = () => {
    const el = popoverRef.current as (HTMLDivElement & { hidePopover?: () => void }) | null;
    try {
      el?.hidePopover?.();
    } catch {
      // Ignore if already hidden
    }
  };

  const dailyPct = Math.min(100, Math.max(0, Number(budgetStatus?.daily_utilization_pct ?? 0)));
  const monthlyPct = Math.min(100, Math.max(0, Number(budgetStatus?.monthly_utilization_pct ?? 0)));
  const budgetTone = budgetStatus?.circuit_open
    ? "danger"
    : budgetStatus?.warning_active
      ? "warn"
      : "normal";

  return (
    <>
      <header className="va-header" data-testid="workbench-topbar">
        <div className="flex items-center gap-12 min-w-0">
          <div className="brand-lockup">
            <span className="brand-mark" aria-hidden="true">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                <path
                  d="M4.5 7.5L9.2 17.5L12 11.4L14.8 17.5L19.5 7.5"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            <div className="brand-wordmark">
              <span className="brand-title">Wings 智翼</span>
              <span className="brand-subtitle">灵活用工合规工作台</span>
            </div>
          </div>

          <span className="header-divider" aria-hidden="true" />

          <nav className="nav-tabs" aria-label="主视图切换">
            <button
              type="button"
              className={`nav-tab ${activeTab === "approvals" ? "active" : ""}`}
              data-testid="tab-approvals"
              onClick={() => onTabChange("approvals")}
            >
              <ClipboardCheck size={16} strokeWidth={1.8} aria-hidden="true" />
              <span>待办审批</span>
              <span className={`nav-count ${overdueCount > 0 ? "urgent" : ""}`}>
                {pendingTotal}
              </span>
            </button>
            <button
              type="button"
              className={`nav-tab ${activeTab === "all" ? "active" : ""}`}
              data-testid="tab-all-cases"
              onClick={() => onTabChange("all")}
            >
              <FolderKanban size={16} strokeWidth={1.8} aria-hidden="true" />
              <span>全部单据</span>
              <span className="nav-count">{allCasesTotal}</span>
            </button>
            <button
              type="button"
              className={`nav-tab ${activeTab === "versions" ? "active" : ""}`}
              data-testid="tab-versions"
              onClick={() => onTabChange("versions")}
            >
              <BookOpenCheck size={16} strokeWidth={1.8} aria-hidden="true" />
              <span>规则与模板库</span>
            </button>
          </nav>
        </div>

        <div className="flex items-center gap-8">
          <div className="staff-session-pill" data-testid="staff-session-pill">
            <span className="staff-session-name">{staff.display_name}</span>
            <span className="staff-session-role">{formatRoleLabel(staff.role)}</span>
            <button
              type="button"
              className="staff-logout-btn"
              data-testid="staff-logout-btn"
              onClick={onLogout}
              title="退出登录"
              aria-label="退出登录"
            >
              <LogOut size={14} strokeWidth={1.8} aria-hidden="true" />
              <span>退出</span>
            </button>
          </div>

          <button
            type="button"
            className="btn-primary btn-sm"
            data-testid="open-new-case-btn"
            onClick={onOpenNewCase}
          >
            <Plus size={15} strokeWidth={2.2} aria-hidden="true" />
            <span>新建单据</span>
          </button>

          <div className="tools-menu-wrap">
            <button
              type="button"
              className="tools-trigger-btn"
              data-testid="demo-tools-trigger"
              {...({ popoverTarget: popoverId } as Record<string, unknown>)}
              aria-label="演示与系统工具"
            >
              <SlidersHorizontal size={15} strokeWidth={1.8} aria-hidden="true" />
              <span>演示工具</span>
              {budgetTone === "danger" ? (
                <span className="tools-dot-alert" aria-label="预算已熔断" />
              ) : budgetTone === "warn" ? (
                <span className="tools-dot-warn" aria-label="预算预警" />
              ) : null}
              <ChevronDown size={14} strokeWidth={1.8} aria-hidden="true" />
            </button>

            <div
              id={popoverId}
              ref={popoverRef}
              {...({ popover: "auto" } as Record<string, unknown>)}
              className="tools-popover"
              data-testid="demo-tools-popover"
            >
              <div className="tools-popover-section">
                <div className="tools-section-title">
                  <span>演示与沙盒快捷操作</span>
                </div>
                <div className="flex-col gap-4">
                  <button
                    type="button"
                    className="tools-menu-item"
                    data-testid="open-simulator-btn"
                    onClick={() => {
                      hidePopover();
                      onOpenPresets();
                    }}
                  >
                    <Sparkles size={15} strokeWidth={1.8} style={{ color: "var(--primary)", flexShrink: 0 }} />
                    <div>
                      <div>预置业务场景演练（10 剧本）</div>
                      <span className="tools-menu-item-desc">
                        一键体验考勤发薪、红线拦截、四流合一等真实流转
                      </span>
                    </div>
                  </button>

                  <button
                    type="button"
                    className="tools-menu-item"
                    data-testid="reset-sandbox-btn"
                    disabled={resettingSandbox || !sandboxResetAllowed}
                    title={
                      sandboxResetAllowed
                        ? "清空当前演练单据并恢复初始演示底表"
                        : "当前环境未开启沙盒重置权限"
                    }
                    onClick={() => {
                      hidePopover();
                      onResetSandbox();
                    }}
                  >
                    <RotateCcw size={15} strokeWidth={1.8} style={{ color: "var(--text-muted)", flexShrink: 0 }} />
                    <div>
                      <div>{resettingSandbox ? "正在重置演示数据..." : "重置演示数据"}</div>
                      <span className="tools-menu-item-desc">
                        恢复初始基础台账，便于重新完整演示
                      </span>
                    </div>
                  </button>
                </div>
              </div>

              {budgetStatus ? (
                <div className="tools-popover-section">
                  <div className="tools-section-title">
                    <span className="flex items-center gap-6">
                      <Gauge size={14} strokeWidth={1.8} />
                      AI 调用预算监控
                    </span>
                    <span
                      className={`status-pill ${
                        budgetTone === "danger"
                          ? "pill-high"
                          : budgetTone === "warn"
                            ? "pill-medium"
                            : "pill-low"
                      }`}
                    >
                      {budgetTone === "danger"
                        ? "已熔断"
                        : budgetTone === "warn"
                          ? "接近上限"
                          : "运行正常"}
                    </span>
                  </div>

                  <div
                    className="budget-meter"
                    data-testid="budget-banner"
                    data-budget-state={budgetTone}
                  >
                    <div className="flex items-center justify-between text-sm">
                      <span className="muted">今日消耗</span>
                      <span className="tabular" style={{ fontWeight: 600 }}>
                        ¥{Number(budgetStatus.daily_spend_cny).toFixed(3)} / ¥
                        {Number(budgetStatus.daily_budget_cny).toFixed(2)}
                      </span>
                    </div>
                    <div className="budget-bar-track">
                      <div
                        className={`budget-bar-fill ${budgetTone !== "normal" ? budgetTone : ""}`}
                        style={{ width: `${Math.max(dailyPct, 2)}%` }}
                      />
                    </div>

                    <div
                      className="flex items-center justify-between text-sm"
                      style={{ marginTop: 10 }}
                    >
                      <span className="muted">本月累计</span>
                      <span className="tabular" style={{ fontWeight: 600 }}>
                        ¥{Number(budgetStatus.monthly_spend_cny).toFixed(3)} / ¥
                        {Number(budgetStatus.monthly_budget_cny).toFixed(2)}
                      </span>
                    </div>
                    <div className="budget-bar-track">
                      <div
                        className={`budget-bar-fill ${budgetTone !== "normal" ? budgetTone : ""}`}
                        style={{ width: `${Math.max(monthlyPct, 2)}%` }}
                      />
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </header>

      {/* Only surface a top alert strip when budget is genuinely in warning or tripped */}
      {budgetStatus?.circuit_open ? (
        <div
          className="budget-alert-strip danger"
          role="alert"
          data-testid="budget-critical-alert"
        >
          <span className="flex items-center gap-8">
            <ShieldAlert size={16} strokeWidth={2} />
            AI 调用预算已触顶并触发保护：新进单据将自动跳过模型推理，直接转入人工审批队列兜底。
          </span>
          <span className="tabular">
            今日 ¥{Number(budgetStatus.daily_spend_cny).toFixed(3)} / ¥
            {Number(budgetStatus.daily_budget_cny).toFixed(2)}
          </span>
        </div>
      ) : budgetStatus?.warning_active ? (
        <div
          className="budget-alert-strip warn"
          role="status"
          data-testid="budget-warning-alert"
        >
          <span className="flex items-center gap-8">
            <AlertTriangle size={16} strokeWidth={2} />
            AI 调用预算已超过 80% 预警线，触顶后将自动切换为人工兜底模式。
          </span>
          <span className="tabular">
            今日 ¥{Number(budgetStatus.daily_spend_cny).toFixed(3)} / ¥
            {Number(budgetStatus.daily_budget_cny).toFixed(2)}
          </span>
        </div>
      ) : null}
    </>
  );
}
