import type {
  ActorRole,
  BudgetStatusSummary,
  SystemInfoResponse,
} from "../api/client";

export type WorkbenchTab = "approvals" | "all" | "versions";

interface TopBarProps {
  activeTab: WorkbenchTab;
  onTabChange: (tab: WorkbenchTab) => void;
  actorRole: ActorRole;
  onRoleChange: (role: ActorRole) => void;
  pendingTotal: number;
  specialistPendingCount: number;
  reviewerPendingCount: number;
  allCasesTotal: number;
  budgetStatus: BudgetStatusSummary | null;
  systemInfo: SystemInfoResponse | null;
  resettingSandbox: boolean;
  onOpenSimulator: () => void;
  onResetSandbox: () => void;
}

export function TopBar({
  activeTab,
  onTabChange,
  actorRole,
  onRoleChange,
  pendingTotal,
  specialistPendingCount,
  reviewerPendingCount,
  allCasesTotal,
  budgetStatus,
  systemInfo,
  resettingSandbox,
  onOpenSimulator,
  onResetSandbox,
}: TopBarProps) {
  const sandboxResetAllowed = systemInfo ? systemInfo.sandbox_reset_enabled : true;

  return (
    <>
      <header className="va-header" data-testid="workbench-topbar">
        <div className="flex items-center gap-12 wrap">
          <strong className="brand-title">Wings 灵活用工协作工作台</strong>
          <nav className="tabs" aria-label="主视图切换">
            <button
              type="button"
              className={`tab-btn ${activeTab === "approvals" ? "active" : ""}`}
              data-testid="tab-approvals"
              onClick={() => onTabChange("approvals")}
            >
              待审批队列 ({pendingTotal})
            </button>
            <button
              type="button"
              className={`tab-btn ${activeTab === "all" ? "active" : ""}`}
              data-testid="tab-all-cases"
              onClick={() => onTabChange("all")}
            >
              全部单据 ({allCasesTotal})
            </button>
            <button
              type="button"
              className={`tab-btn ${activeTab === "versions" ? "active" : ""}`}
              data-testid="tab-versions"
              onClick={() => onTabChange("versions")}
            >
              只读版本库
            </button>
          </nav>
        </div>

        <div className="flex items-center gap-8 wrap">
          <div
            className="role-switch"
            role="group"
            aria-label="角色视角切换"
            data-testid="role-switcher"
          >
            <button
              type="button"
              data-testid="role-btn-CaseSpecialist"
              className={actorRole === "CaseSpecialist" ? "active-specialist" : ""}
              onClick={() => onRoleChange("CaseSpecialist")}
            >
              处置专员 CaseSpecialist ({specialistPendingCount})
            </button>
            <button
              type="button"
              data-testid="role-btn-ComplianceReviewer"
              className={actorRole === "ComplianceReviewer" ? "active-reviewer" : ""}
              onClick={() => onRoleChange("ComplianceReviewer")}
            >
              风控审核员 ComplianceReviewer ({reviewerPendingCount})
            </button>
          </div>

          <button
            type="button"
            className="btn-primary btn-sm"
            data-testid="open-simulator-btn"
            onClick={onOpenSimulator}
          >
            事件仿真投递器
          </button>

          <button
            type="button"
            className="btn-sm"
            data-testid="reset-sandbox-btn"
            disabled={resettingSandbox || !sandboxResetAllowed}
            title={
              sandboxResetAllowed
                ? "一键重置 Demo Sandbox 种子数据"
                : "当前环境未开启 ALLOW_SANDBOX_RESET 双重门禁（403 禁用）"
            }
            onClick={onResetSandbox}
          >
            {resettingSandbox ? "重置中..." : "Reset Sandbox"}
          </button>
        </div>
      </header>

      <BudgetBanner budgetStatus={budgetStatus} />
    </>
  );
}

function BudgetBanner({ budgetStatus }: { budgetStatus: BudgetStatusSummary | null }) {
  if (!budgetStatus) {
    return null;
  }

  const dailySpend = Number(budgetStatus.daily_spend_cny).toFixed(3);
  const dailyBudget = Number(budgetStatus.daily_budget_cny).toFixed(2);
  const monthlySpend = Number(budgetStatus.monthly_spend_cny).toFixed(3);
  const monthlyBudget = Number(budgetStatus.monthly_budget_cny).toFixed(2);

  if (budgetStatus.circuit_open) {
    return (
      <div
        className="budget-strip danger"
        role="alert"
        data-testid="budget-banner"
        data-budget-state="circuit_open"
      >
        <span>
          全局 LLM 预算硬熔断已触发（circuit_open）：新进单据已自动跳过模型调用，降级转入人工审批单兜底。
        </span>
        <span className="mono">
          日消耗 ¥{dailySpend} / ¥{dailyBudget} ({budgetStatus.daily_utilization_pct}%) · 月消耗 ¥
          {monthlySpend} / ¥{monthlyBudget} ({budgetStatus.monthly_utilization_pct}%)
        </span>
      </div>
    );
  }

  if (budgetStatus.warning_active) {
    return (
      <div
        className="budget-strip warn"
        role="status"
        data-testid="budget-banner"
        data-budget-state="warning"
      >
        <span>
          全局 LLM 预算预警（≥ 80% 阈值）：请关注调用成本，触顶后将自动触发 Fail-Closed 硬熔断。
        </span>
        <span className="mono">
          日消耗 ¥{dailySpend} / ¥{dailyBudget} ({budgetStatus.daily_utilization_pct}%) · 月消耗 ¥
          {monthlySpend} / ¥{monthlyBudget} ({budgetStatus.monthly_utilization_pct}%)
        </span>
      </div>
    );
  }

  return (
    <div
      className="budget-strip ok"
      data-testid="budget-banner"
      data-budget-state="normal"
    >
      <span>全局模型预算状态正常（Fail-Closed 熔断保护就绪）</span>
      <span className="mono">
        日消耗 ¥{dailySpend} / ¥{dailyBudget} ({budgetStatus.daily_utilization_pct}%) · 月消耗 ¥
        {monthlySpend} / ¥{monthlyBudget} ({budgetStatus.monthly_utilization_pct}%)
      </span>
    </div>
  );
}
