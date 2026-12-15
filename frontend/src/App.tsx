import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Info, Lock } from "lucide-react";
import { consumeAgUiRunStream, type AgUiDisplayStep } from "./api/agUiStream";
import {
  fetchCurrentStaff,
  logoutStaff,
  type StaffAccountProfile,
} from "./api/auth";
import {
  executeApprovalAction,
  fetchApprovals,
  fetchCaseDetail,
  fetchCases,
  fetchSandboxScenarios,
  fetchSystemInfo,
  ingestComplianceReviewEvent,
  ingestTicketMessageEvent,
  readStoredAccessToken,
  reopenAndAmendEntity,
  resetSandbox,
  storeAccessToken,
  submitHumanTakeoverReply,
  type ActorRole,
  type ApprovalActionRequest,
  type ApprovalQueueItem,
  type BudgetStatusSummary,
  type CaseDetailResponse,
  type CaseListItem,
  type ComplianceReviewEventRequest,
  type EntityType,
  type SandboxScenarioItem,
  type SystemInfoResponse,
  type TicketMessageEventRequest,
} from "./api/client";
import { AllCasesView } from "./components/AllCasesView";
import { ApprovalCockpit } from "./components/ApprovalCockpit";
import { ApprovalQueueSidebar } from "./components/ApprovalQueueSidebar";
import { EventSimulatorModal, type NewCaseModalMode } from "./components/EventSimulatorModal";
import { PromptProvenanceModal } from "./components/PromptProvenanceModal";
import {
  RegressionExportModal,
  type RegressionExportTarget,
} from "./components/RegressionExportModal";
import { SlideOverDrawer, type DrawerTab } from "./components/SlideOverDrawer";
import { StaffLoginPage } from "./components/StaffLoginPage";
import { TopBar, type WorkbenchTab } from "./components/TopBar";
import { VersionLibraryView } from "./components/VersionLibraryView";
import { formatRoleLabel, makeEntityKey } from "./utils/format";
import "./App.css";

interface SelectedEntity {
  entityType: EntityType;
  entityId: string;
}

interface ToastMessage {
  id: number;
  text: string;
  tone: "ok" | "warn" | "danger";
}

const SELECTED_STORAGE_KEY = "wings.selected_entity";

function loadInitialSelection(): SelectedEntity | null {
  try {
    const raw = window.sessionStorage.getItem(SELECTED_STORAGE_KEY);
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<SelectedEntity>;
    if (
      (parsed.entityType === "Ticket" || parsed.entityType === "ComplianceReview") &&
      typeof parsed.entityId === "string" &&
      parsed.entityId.length > 0
    ) {
      return { entityType: parsed.entityType, entityId: parsed.entityId };
    }
  } catch {
    // Ignore parse/storage errors
  }
  return null;
}

export function App() {
  const [staffChecking, setStaffChecking] = useState(true);
  const [currentStaff, setCurrentStaff] = useState<StaffAccountProfile | null>(null);
  const [accessToken, setAccessToken] = useState<string>(() => readStoredAccessToken());
  const [tokenInput, setTokenInput] = useState<string>(() => readStoredAccessToken());
  const [authRequiredError, setAuthRequiredError] = useState(false);

  const [activeTab, setActiveTab] = useState<WorkbenchTab>("approvals");
  const actorRole: ActorRole = currentStaff?.role ?? "CaseSpecialist";
  const [onlyMyRole, setOnlyMyRole] = useState(true);

  const [systemInfo, setSystemInfo] = useState<SystemInfoResponse | null>(null);
  const [scenarios, setScenarios] = useState<SandboxScenarioItem[]>([]);
  const [approvals, setApprovals] = useState<ApprovalQueueItem[]>([]);
  const [overdueCount, setOverdueCount] = useState(0);
  const [cases, setCases] = useState<CaseListItem[]>([]);
  const [budgetStatus, setBudgetStatus] = useState<BudgetStatusSummary | null>(null);

  const [selected, setSelected] = useState<SelectedEntity | null>(() => loadInitialSelection());
  const [selectedDetail, setSelectedDetail] = useState<CaseDetailResponse | null>(null);
  const [loadingQueue, setLoadingQueue] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);

  // AG-UI live stream state
  const [aguiExpanded, setAguiExpanded] = useState(false);
  const [aguiStreaming, setAguiStreaming] = useState(false);
  const [aguiLiveSteps, setAguiLiveSteps] = useState<AgUiDisplayStep[]>([]);
  const streamAbortRef = useRef<AbortController | null>(null);

  // Slide-over drawer, new case / simulator modal, provenance & regression export modals
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<DrawerTab>("evidence");
  const [simulatorOpen, setSimulatorOpen] = useState(false);
  const [simulatorInitialMode, setSimulatorInitialMode] = useState<NewCaseModalMode>("custom");
  const [promptModalVersion, setPromptModalVersion] = useState<string | null>(null);
  const [exportModalTarget, setExportModalTarget] = useState<RegressionExportTarget | null>(null);
  const [casesRefreshNonce, setCasesRefreshNonce] = useState(0);
  const [dispatchingEvent, setDispatchingEvent] = useState(false);
  const [actionSubmitting, setActionSubmitting] = useState(false);
  const [resettingSandbox, setResettingSandbox] = useState(false);

  // Toast notifications
  const [toast, setToast] = useState<ToastMessage | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  const showToast = useCallback((text: string, tone: ToastMessage["tone"] = "ok") => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    setToast({ id: Date.now(), text, tone });
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null);
      toastTimerRef.current = null;
    }, 5000);
  }, []);

  const openCaseModal = useCallback((mode: NewCaseModalMode) => {
    setSimulatorInitialMode(mode);
    setSimulatorOpen(true);
  }, []);

  const handleLogout = useCallback(async () => {
    await logoutStaff();
    setCurrentStaff(null);
    setSelectedDetail(null);
    setSelected(null);
    setApprovals([]);
    setCases([]);
  }, []);

  const updateSelection = useCallback((next: SelectedEntity | null) => {
    setSelected(next);
    try {
      if (next) {
        window.sessionStorage.setItem(SELECTED_STORAGE_KEY, JSON.stringify(next));
      } else {
        window.sessionStorage.removeItem(SELECTED_STORAGE_KEY);
      }
    } catch {
      // Ignore storage errors
    }
  }, []);

  const loadDetail = useCallback(
    async (entityType: EntityType, entityId: string, tokenOverride?: string) => {
      setLoadingDetail(true);
      try {
        const res = await fetchCaseDetail(
          actorRole,
          entityType,
          entityId,
          tokenOverride ?? accessToken,
        );
        if (res.status === 401) {
          setAuthRequiredError(true);
          return null;
        }
        if (res.ok && res.data) {
          setSelectedDetail(res.data);
          return res.data;
        }
        if (res.status === 404) {
          setSelectedDetail(null);
        }
        return null;
      } finally {
        setLoadingDetail(false);
      }
    },
    [actorRole, accessToken],
  );

  const refreshWorkbenchData = useCallback(
    async (options?: {
      tokenOverride?: string;
      preferredSelection?: SelectedEntity | null;
      keepEmptySelection?: boolean;
    }) => {
      const effectiveToken = options?.tokenOverride ?? accessToken;
      setLoadingQueue(true);
      try {
        const [sysRes, apprRes, casesRes, scnRes] = await Promise.all([
          fetchSystemInfo(actorRole, effectiveToken),
          fetchApprovals(actorRole, { status: "pending", accessToken: effectiveToken }),
          fetchCases(actorRole, { accessToken: effectiveToken }),
          fetchSandboxScenarios(actorRole, effectiveToken),
        ]);

        if (
          sysRes.status === 401 ||
          apprRes.status === 401 ||
          casesRes.status === 401 ||
          scnRes.status === 401
        ) {
          setAuthRequiredError(true);
          return;
        }
        setAuthRequiredError(false);

        if (sysRes.ok && sysRes.data) {
          setSystemInfo(sysRes.data);
        }
        if (scnRes.ok && scnRes.data) {
          setScenarios(scnRes.data.items);
        }

        const nextApprovals = apprRes.ok && apprRes.data ? apprRes.data.items : [];
        setApprovals(nextApprovals);
        setOverdueCount(apprRes.ok && apprRes.data ? apprRes.data.overdue_count : 0);

        const nextCases = casesRes.ok && casesRes.data ? casesRes.data.items : [];
        setCases(nextCases);
        setCasesRefreshNonce((n) => n + 1);
        if (casesRes.ok && casesRes.data) {
          setBudgetStatus(casesRes.data.budget_status);
        }

        let target: SelectedEntity | null =
          options?.preferredSelection !== undefined ? options.preferredSelection : selected;

        if (!target && !options?.keepEmptySelection) {
          if (nextApprovals.length > 0) {
            target = {
              entityType: nextApprovals[0].entity_type,
              entityId: nextApprovals[0].entity_id,
            };
          } else if (nextCases.length > 0) {
            target = {
              entityType: nextCases[0].entity_type,
              entityId: nextCases[0].entity_id,
            };
          }
        }

        if (target) {
          updateSelection(target);
          await loadDetail(target.entityType, target.entityId, effectiveToken);
        } else {
          updateSelection(null);
          setSelectedDetail(null);
        }
      } finally {
        setLoadingQueue(false);
      }
    },
    [accessToken, actorRole, loadDetail, selected, updateSelection],
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      const profile = await fetchCurrentStaff();
      if (!active) return;
      setCurrentStaff(profile);
      setStaffChecking(false);
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!currentStaff) return;
    void refreshWorkbenchData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentStaff?.id, accessToken]);

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  const handleSelectEntity = useCallback(
    async (entityType: EntityType, entityId: string) => {
      const next = { entityType, entityId };
      const changed =
        !selected || selected.entityType !== entityType || selected.entityId !== entityId;
      updateSelection(next);
      if (changed) {
        setAguiExpanded(false);
        setAguiLiveSteps([]);
      }
      const detail = await loadDetail(entityType, entityId);
      if (detail && detail.status === "processing") {
        setAguiExpanded(true);
      }
    },
    [loadDetail, selected, updateSelection],
  );

  const startLiveAgUiStream = useCallback(
    async (params: {
      entityType: EntityType;
      entityId: string;
      turnNo: number;
      threadId?: string | null;
    }) => {
      streamAbortRef.current?.abort();
      const controller = new AbortController();
      streamAbortRef.current = controller;

      setActiveTab("approvals");
      updateSelection({ entityType: params.entityType, entityId: params.entityId });
      setAguiLiveSteps([]);
      setAguiExpanded(true);
      setAguiStreaming(true);

      await loadDetail(params.entityType, params.entityId);

      try {
        const outcome = await consumeAgUiRunStream({
          entityType: params.entityType,
          entityId: params.entityId,
          turnNo: params.turnNo,
          threadId: params.threadId,
          actorRole,
          accessToken,
          signal: controller.signal,
          onStep: (step) => {
            setAguiLiveSteps((prev) => [...prev, step]);
          },
        });

        if (outcome.errorMessage) {
          showToast(`AI 查证执行异常：${outcome.errorMessage}`, "danger");
        } else if (outcome.alreadyClaimed) {
          showToast("该轮次已处理完成，已同步最新结果", "warn");
        } else {
          showToast(`${params.entityId} 智能查证与评估已完成`, "ok");
        }
      } catch (err) {
        if (!(err instanceof DOMException && err.name === "AbortError")) {
          showToast(
            `实时连接中断：${err instanceof Error ? err.message : "未知错误"}`,
            "warn",
          );
        }
      } finally {
        setAguiStreaming(false);
        await refreshWorkbenchData({
          preferredSelection: { entityType: params.entityType, entityId: params.entityId },
        });
      }
    },
    [accessToken, actorRole, loadDetail, refreshWorkbenchData, showToast, updateSelection],
  );

  const handleDispatchTicket = useCallback(
    async (payload: TicketMessageEventRequest) => {
      setDispatchingEvent(true);
      try {
        const res = await ingestTicketMessageEvent(actorRole, payload, accessToken);
        if (res.status === 401) {
          setAuthRequiredError(true);
          return;
        }
        if (!res.ok || !res.data) {
          showToast(`服务工单提交失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }

        const data = res.data;
        setSimulatorOpen(false);

        if (res.status === 202) {
          showToast(`已受理服务工单 ${data.ticket_id}，正在实时查证...`, "ok");
          void startLiveAgUiStream({
            entityType: "Ticket",
            entityId: data.ticket_id,
            turnNo: data.turn_no,
            threadId: data.thread_id,
          });
          return;
        }

        setActiveTab("approvals");
        await refreshWorkbenchData({
          preferredSelection: { entityType: "Ticket", entityId: data.ticket_id },
        });
        const escalated = data.guardrail_reasons.includes("concurrent_pending_escalation");
        showToast(
          escalated
            ? `挂起期追问触发确定性升危：${data.ticket_id} 已升级并改派给${formatRoleLabel(data.assigned_role)}`
            : `服务工单 ${data.ticket_id} 已即时受理完成 (200 OK)`,
          escalated ? "warn" : "ok",
        );
      } finally {
        setDispatchingEvent(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, showToast, startLiveAgUiStream],
  );

  const handleDispatchComplianceReview = useCallback(
    async (payload: ComplianceReviewEventRequest) => {
      setDispatchingEvent(true);
      try {
        const res = await ingestComplianceReviewEvent(actorRole, payload, accessToken);
        if (res.status === 401) {
          setAuthRequiredError(true);
          return;
        }
        if (!res.ok || !res.data) {
          showToast(`合规预审提交失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }

        const data = res.data;
        setSimulatorOpen(false);

        if (res.status === 202) {
          showToast(`已受理合规预审单 ${data.review_id}，正在实时核验...`, "ok");
          void startLiveAgUiStream({
            entityType: "ComplianceReview",
            entityId: data.review_id,
            turnNo: data.turn_no,
            threadId: data.thread_id,
          });
          return;
        }

        setActiveTab("approvals");
        await refreshWorkbenchData({
          preferredSelection: { entityType: "ComplianceReview", entityId: data.review_id },
        });
        showToast(`合规预审单 ${data.review_id} 已即时受理完成 (200 OK)`, "ok");
      } finally {
        setDispatchingEvent(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, showToast, startLiveAgUiStream],
  );

  const handleResetSandbox = useCallback(async () => {
    setResettingSandbox(true);
    try {
      streamAbortRef.current?.abort();
      setAguiStreaming(false);
      setAguiExpanded(false);
      setAguiLiveSteps([]);
      const res = await resetSandbox(actorRole, accessToken);
      if (res.status === 401) {
        setAuthRequiredError(true);
        return;
      }
      if (res.status === 403) {
        showToast(`演示数据重置未开启：${res.errorDetail ?? "当前环境已禁用"}`, "warn");
        return;
      }
      if (!res.ok || !res.data) {
        showToast(`重置演示数据失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
        return;
      }
      await refreshWorkbenchData({ preferredSelection: null, keepEmptySelection: true });
      showToast(
        `演示数据已重置（Demo Sandbox 已重置 · ${res.data.scenario_count} 个业务场景就绪）`,
        "ok",
      );
    } finally {
      setResettingSandbox(false);
    }
  }, [accessToken, actorRole, refreshWorkbenchData, showToast]);

  const handleExecuteApproval = useCallback(
    async (approvalId: string, payload: ApprovalActionRequest) => {
      if (!selected) {
        return;
      }
      setActionSubmitting(true);
      try {
        const res = await executeApprovalAction(approvalId, actorRole, payload, accessToken);
        if (res.status === 403) {
          showToast(`当前角色无权操作此审批单：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        if (!res.ok || !res.data) {
          showToast(`审裁提交失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        const out = res.data;
        await refreshWorkbenchData({ preferredSelection: selected });
        if (payload.action === "escalate") {
          showToast(
            `${out.entity_id} 已升级转交至${formatRoleLabel(out.assigned_role)}（${out.assigned_role}）`,
            "warn",
          );
        } else if (payload.action === "reject_and_takeover") {
          showToast(
            `${out.entity_id} 已执行驳回接管（Reject & Takeover）并发送人工答复`,
            "warn",
          );
        } else if (payload.action === "edit_and_approve") {
          showToast(
            `${out.entity_id} 已保存修改并放行（Edit & Approve）`,
            "ok",
          );
        } else {
          showToast(
            `${out.entity_id} 已执行原样放行（Approve）`,
            "ok",
          );
        }
      } finally {
        setActionSubmitting(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, selected, showToast],
  );

  const handleSubmitTakeoverReply = useCallback(
    async (content: string, decisionNote?: string) => {
      if (!selected) {
        return;
      }
      setActionSubmitting(true);
      try {
        const res = await submitHumanTakeoverReply(
          selected.entityType,
          selected.entityId,
          actorRole,
          { content, decision_note: decisionNote },
          accessToken,
        );
        if (!res.ok || !res.data) {
          showToast(`人工答复发送失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        await refreshWorkbenchData({ preferredSelection: selected });
        showToast(`${res.data.entity_id} 已发送人工接管答复并结案`, "ok");
      } finally {
        setActionSubmitting(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, selected, showToast],
  );

  const handleReopenAmend = useCallback(
    async (reason: string, amendedReply: string, finalizeAfterAmend = true) => {
      if (!selected) {
        return;
      }
      setActionSubmitting(true);
      try {
        const res = await reopenAndAmendEntity(
          selected.entityType,
          selected.entityId,
          actorRole,
          {
            reason,
            amended_reply: amendedReply,
            finalize_after_amend: finalizeAfterAmend,
          },
          accessToken,
        );
        if (!res.ok || !res.data) {
          showToast(`追加更正失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        await refreshWorkbenchData({ preferredSelection: selected });
        showToast(
          `${res.data.entity_id} 已追加更正对外答复（Append-Only 存证完成）`,
          "warn",
        );
      } finally {
        setActionSubmitting(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, selected, showToast],
  );

  const pendingTickets = useMemo(
    () => approvals.filter((a) => a.entity_type === "Ticket"),
    [approvals],
  );
  const selectedKey = selected ? makeEntityKey(selected.entityType, selected.entityId) : null;

  if (staffChecking) {
    return (
      <div className="staff-login-page">
        <div className="muted">正在验证登录状态...</div>
      </div>
    );
  }

  if (!currentStaff) {
    return (
      <StaffLoginPage
        onAuthenticated={(profile) => {
          setCurrentStaff(profile);
          setSelected(null);
          setSelectedDetail(null);
        }}
      />
    );
  }

  return (
    <div className="workbench-app">
      <TopBar
        activeTab={activeTab}
        onTabChange={setActiveTab}
        staff={currentStaff}
        pendingTotal={approvals.length}
        overdueCount={overdueCount}
        allCasesTotal={cases.length}
        budgetStatus={budgetStatus}
        systemInfo={systemInfo}
        resettingSandbox={resettingSandbox}
        onOpenNewCase={() => openCaseModal("custom")}
        onOpenPresets={() => openCaseModal("presets")}
        onResetSandbox={() => void handleResetSandbox()}
        onLogout={() => void handleLogout()}
      />

      {authRequiredError ? (
        <div className="auth-gate-wrap">
          <div className="auth-gate-card" data-testid="auth-token-gate">
            <div className="flex items-center gap-8" style={{ marginBottom: 10 }}>
              <Lock size={20} style={{ color: "var(--primary)" }} />
              <h1 className="modal-title">请输入工作台访问口令</h1>
            </div>
            <p className="muted" style={{ marginTop: 0, marginBottom: 18 }}>
              当前环境已启用访问保护，请输入管理员分发的访问令牌后进入工作台。
            </p>
            <div className="field">
              <label htmlFor="demo-token-input">访问令牌</label>
              <input
                id="demo-token-input"
                type="password"
                data-testid="demo-token-input"
                value={tokenInput}
                placeholder="输入访问令牌..."
                onChange={(e) => setTokenInput(e.target.value)}
              />
            </div>
            <button
              type="button"
              className="btn-primary"
              style={{ width: "100%", marginTop: 6 }}
              data-testid="demo-token-submit-btn"
              onClick={() => {
                storeAccessToken(tokenInput);
                setAccessToken(tokenInput.trim());
                void refreshWorkbenchData({ tokenOverride: tokenInput.trim() });
              }}
            >
              验证并进入工作台
            </button>
          </div>
        </div>
      ) : activeTab === "approvals" ? (
        <main className="va-body">
          <ApprovalQueueSidebar
            items={approvals}
            overdueCount={overdueCount}
            selectedKey={selectedKey}
            actorRole={actorRole}
            onlyMyRole={onlyMyRole}
            loading={loadingQueue}
            onToggleOnlyMyRole={setOnlyMyRole}
            onSelect={(entityType, entityId) => void handleSelectEntity(entityType, entityId)}
            onRefresh={() => void refreshWorkbenchData()}
          />

          <ApprovalCockpit
            detail={selectedDetail}
            loading={loadingDetail}
            actorRole={actorRole}
            pendingCount={approvals.length}
            allCasesCount={cases.length}
            aguiExpanded={aguiExpanded}
            aguiLiveSteps={aguiLiveSteps}
            aguiStreaming={aguiStreaming}
            actionSubmitting={actionSubmitting}
            onToggleAgui={() => setAguiExpanded((prev) => !prev)}
            onOpenDrawer={(tab) => {
              setDrawerTab(tab);
              setDrawerOpen(true);
            }}
            onOpenPromptProvenance={setPromptModalVersion}
            onOpenRegressionExport={(entityType, entityId) =>
              setExportModalTarget({ mode: "single", entityType, entityId })
            }
            onOpenNewCase={() => openCaseModal("custom")}
            onOpenPresets={() => openCaseModal("presets")}
            onSwitchRole={() => undefined}
            onExecuteApproval={handleExecuteApproval}
            onSubmitTakeoverReply={handleSubmitTakeoverReply}
            onReopenAmend={handleReopenAmend}
          />
        </main>
      ) : activeTab === "all" ? (
        <AllCasesView
          actorRole={actorRole}
          accessToken={accessToken}
          refreshNonce={casesRefreshNonce}
          selectedKey={selectedKey}
          selectedDetail={selectedDetail}
          loadingDetail={loadingDetail}
          aguiExpanded={aguiExpanded}
          aguiLiveSteps={aguiLiveSteps}
          aguiStreaming={aguiStreaming}
          actionSubmitting={actionSubmitting}
          onSelect={(entityType, entityId) => void handleSelectEntity(entityType, entityId)}
          onToggleAgui={() => setAguiExpanded((prev) => !prev)}
          onOpenDrawer={(tab) => {
            setDrawerTab(tab);
            setDrawerOpen(true);
          }}
          onOpenPromptProvenance={setPromptModalVersion}
          onOpenRegressionExport={setExportModalTarget}
          onOpenNewCase={() => openCaseModal("custom")}
          onOpenPresets={() => openCaseModal("presets")}
          onSwitchRole={() => undefined}
          onExecuteApproval={handleExecuteApproval}
          onSubmitTakeoverReply={handleSubmitTakeoverReply}
          onReopenAmend={handleReopenAmend}
        />
      ) : (
        <VersionLibraryView actorRole={actorRole} accessToken={accessToken} />
      )}

      <SlideOverDrawer
        open={drawerOpen}
        tab={drawerTab}
        detail={selectedDetail}
        onTabChange={setDrawerTab}
        onOpenPromptProvenance={setPromptModalVersion}
        onClose={() => setDrawerOpen(false)}
      />

      <PromptProvenanceModal
        promptVersion={promptModalVersion}
        actorRole={actorRole}
        accessToken={accessToken}
        onClose={() => setPromptModalVersion(null)}
      />

      <RegressionExportModal
        target={exportModalTarget}
        actorRole={actorRole}
        accessToken={accessToken}
        onClose={() => setExportModalTarget(null)}
        onNotify={showToast}
      />

      <EventSimulatorModal
        open={simulatorOpen}
        initialMode={simulatorInitialMode}
        scenarios={scenarios}
        pendingTickets={pendingTickets}
        submitting={dispatchingEvent}
        onClose={() => setSimulatorOpen(false)}
        onDispatchTicket={handleDispatchTicket}
        onDispatchComplianceReview={handleDispatchComplianceReview}
      />

      {toast ? (
        <div
          key={toast.id}
          role="status"
          data-testid="workbench-toast"
          className={`toast ${toast.tone !== "ok" ? toast.tone : ""}`}
        >
          {toast.tone === "danger" ? (
            <AlertCircle size={17} style={{ color: "#f87171", flexShrink: 0 }} />
          ) : toast.tone === "warn" ? (
            <Info size={17} style={{ color: "#fbbf24", flexShrink: 0 }} />
          ) : (
            <CheckCircle2 size={17} style={{ color: "#34d399", flexShrink: 0 }} />
          )}
          <span>{toast.text}</span>
        </div>
      ) : null}
    </div>
  );
}

export default App;
