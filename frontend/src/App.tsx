import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { consumeAgUiRunStream, type AgUiDisplayStep } from "./api/agUiStream";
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
import { ApprovalCockpit } from "./components/ApprovalCockpit";
import { ApprovalQueueSidebar } from "./components/ApprovalQueueSidebar";
import { makeEntityKey } from "./utils/format";
import { EntityTypeBadge, RiskBadge, StatusBadge } from "./components/badges";
import { EventSimulatorModal } from "./components/EventSimulatorModal";
import { SlideOverDrawer, type DrawerTab } from "./components/SlideOverDrawer";
import { TopBar, type WorkbenchTab } from "./components/TopBar";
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

const ROLE_STORAGE_KEY = "wings.actor_role";
const SELECTED_STORAGE_KEY = "wings.selected_entity";

function loadInitialRole(): ActorRole {
  try {
    const saved = window.localStorage.getItem(ROLE_STORAGE_KEY);
    if (saved === "CaseSpecialist" || saved === "ComplianceReviewer") {
      return saved;
    }
  } catch {
    // Ignore storage access errors
  }
  return "CaseSpecialist";
}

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
  const [accessToken, setAccessToken] = useState<string>(() => readStoredAccessToken());
  const [tokenInput, setTokenInput] = useState<string>(() => readStoredAccessToken());
  const [authRequiredError, setAuthRequiredError] = useState(false);

  const [activeTab, setActiveTab] = useState<WorkbenchTab>("approvals");
  const [actorRole, setActorRole] = useState<ActorRole>(() => loadInitialRole());
  const [onlyMyRole, setOnlyMyRole] = useState(false);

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

  // Slide-over drawer & simulator modal
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<DrawerTab>("evidence");
  const [simulatorOpen, setSimulatorOpen] = useState(false);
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

  const handleRoleChange = useCallback((role: ActorRole) => {
    setActorRole(role);
    try {
      window.localStorage.setItem(ROLE_STORAGE_KEY, role);
    } catch {
      // Ignore storage errors
    }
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
        if (casesRes.ok && casesRes.data) {
          setBudgetStatus(casesRes.data.budget_status);
        }

        // Resolve active selection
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
    void refreshWorkbenchData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken]);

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
        // Default collapsed on normal case selection; auto-expands only if processing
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

      // Load initial `processing` state into cockpit immediately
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
          showToast(`AG-UI 流式执行异常：${outcome.errorMessage}`, "danger");
        } else if (outcome.alreadyClaimed) {
          showToast("该轮次已被认领或执行完成，已从领域实表与 trace 无损恢复", "warn");
        } else {
          showToast(`${params.entityId} AG-UI 实时查证流已完成`, "ok");
        }
      } catch (err) {
        if (!(err instanceof DOMException && err.name === "AbortError")) {
          showToast(
            `AG-UI 连接中断：${err instanceof Error ? err.message : "未知错误"}`,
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
          showToast(`服务工单事件投递失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }

        const data = res.data;
        setSimulatorOpen(false);

        if (res.status === 202) {
          showToast(`已受理 ${data.ticket_id} (202 Accepted)，正在展开 AG-UI 实时查证流...`, "ok");
          void startLiveAgUiStream({
            entityType: "Ticket",
            entityId: data.ticket_id,
            turnNo: data.turn_no,
            threadId: data.thread_id,
          });
          return;
        }

        // 200 OK (concurrent pending escalation or zero-LLM direct takeover)
        setActiveTab("approvals");
        await refreshWorkbenchData({
          preferredSelection: { entityType: "Ticket", entityId: data.ticket_id },
        });
        const escalated = data.guardrail_reasons.includes("concurrent_pending_escalation");
        showToast(
          escalated
            ? `挂起期并发追问触发确定性升危：${data.ticket_id} → RiskLevel=${data.risk_level}，改派 ${data.assigned_role}`
            : `服务工单事件已即时处理 (200 OK)：${data.ticket_id} → status=${data.status}`,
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
          showToast(`合规预审单投递失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }

        const data = res.data;
        setSimulatorOpen(false);

        if (res.status === 202) {
          showToast(`已受理 ${data.review_id} (202 Accepted)，正在展开 AG-UI 实时预审流...`, "ok");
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
        showToast(`合规预审单已处理 (200 OK)：${data.review_id} → status=${data.status}`, "ok");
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
        showToast(`Reset Sandbox 已禁用 (403)：${res.errorDetail ?? "需要开启双重门禁"}`, "warn");
        return;
      }
      if (!res.ok || !res.data) {
        showToast(`Reset Sandbox 失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
        return;
      }
      await refreshWorkbenchData({ preferredSelection: null, keepEmptySelection: true });
      showToast(
        `Demo Sandbox 已重置（版本 ${res.data.seed_version} · ${res.data.scenario_count} 个预置剧本就绪）`,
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
          showToast(`角色门禁拦截 (403)：${res.errorDetail ?? "无权操作此审批单"}`, "danger");
          return;
        }
        if (!res.ok || !res.data) {
          showToast(`审裁执行失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        const out = res.data;
        await refreshWorkbenchData({ preferredSelection: selected });
        if (payload.action === "escalate") {
          showToast(
            `${out.entity_id} 已升级转交至 ${out.assigned_role}（RiskLevel=${out.risk_level}，原审批单保持 pending）`,
            "warn",
          );
        } else if (payload.action === "reject_and_takeover") {
          showToast(
            `${out.entity_id} 已执行 Reject & Takeover（${out.outbound_ai_label ?? "已转人工接管"}）`,
            "warn",
          );
        } else if (payload.action === "edit_and_approve") {
          showToast(
            `${out.entity_id} 已执行 Edit & Approve（Diff 已落库，${out.outbound_ai_label ?? ""}）`,
            "ok",
          );
        } else {
          showToast(
            `${out.entity_id} 已执行 Approve 放行（${out.outbound_ai_label ?? ""}）`,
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
          showToast(`人工接管答复失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        await refreshWorkbenchData({ preferredSelection: selected });
        showToast(`${res.data.entity_id} 已发送人工接管对外答复并结案`, "ok");
      } finally {
        setActionSubmitting(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, selected, showToast],
  );

  const handleReopenAmend = useCallback(
    async (reason: string, amendedReply: string) => {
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
            finalize_after_amend: true,
          },
          accessToken,
        );
        if (!res.ok || !res.data) {
          showToast(`Reopen & Amend 失败 (${res.status})：${res.errorDetail ?? ""}`, "danger");
          return;
        }
        await refreshWorkbenchData({ preferredSelection: selected });
        showToast(`${res.data.entity_id} 已追加更正对外答复（Append-Only 存证）`, "warn");
      } finally {
        setActionSubmitting(false);
      }
    },
    [accessToken, actorRole, refreshWorkbenchData, selected, showToast],
  );

  const specialistPendingCount = useMemo(
    () => approvals.filter((a) => a.assigned_role === "CaseSpecialist").length,
    [approvals],
  );
  const reviewerPendingCount = useMemo(
    () => approvals.filter((a) => a.assigned_role === "ComplianceReviewer").length,
    [approvals],
  );
  const pendingTickets = useMemo(
    () => approvals.filter((a) => a.entity_type === "Ticket"),
    [approvals],
  );
  const selectedKey = selected ? makeEntityKey(selected.entityType, selected.entityId) : null;

  return (
    <div className="workbench-app">
      <TopBar
        activeTab={activeTab}
        onTabChange={setActiveTab}
        actorRole={actorRole}
        onRoleChange={handleRoleChange}
        pendingTotal={approvals.length}
        specialistPendingCount={specialistPendingCount}
        reviewerPendingCount={reviewerPendingCount}
        allCasesTotal={cases.length}
        budgetStatus={budgetStatus}
        systemInfo={systemInfo}
        resettingSandbox={resettingSandbox}
        onOpenSimulator={() => setSimulatorOpen(true)}
        onResetSandbox={() => void handleResetSandbox()}
      />

      {authRequiredError ? (
        <div
          style={{
            padding: 24,
            maxWidth: 460,
            margin: "48px auto",
          }}
          className="card"
          data-testid="auth-token-gate"
        >
          <h2 style={{ marginTop: 0, fontSize: 16 }}>需要 DEMO_ACCESS_TOKEN 访问凭证</h2>
          <p className="muted">
            当前环境已启用 Bearer Token 门禁（401 Unauthorized），请输入访问令牌以解锁工作台。
          </p>
          <div className="field">
            <label htmlFor="demo-token-input">DEMO_ACCESS_TOKEN</label>
            <input
              id="demo-token-input"
              type="password"
              data-testid="demo-token-input"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
            />
          </div>
          <button
            type="button"
            className="btn-primary"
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
            aguiExpanded={aguiExpanded}
            aguiLiveSteps={aguiLiveSteps}
            aguiStreaming={aguiStreaming}
            actionSubmitting={actionSubmitting}
            onToggleAgui={() => setAguiExpanded((prev) => !prev)}
            onOpenDrawer={(tab) => {
              setDrawerTab(tab);
              setDrawerOpen(true);
            }}
            onSwitchRole={handleRoleChange}
            onExecuteApproval={handleExecuteApproval}
            onSubmitTakeoverReply={handleSubmitTakeoverReply}
            onReopenAmend={handleReopenAmend}
          />
        </main>
      ) : activeTab === "all" ? (
        <main className="flex-1 scroll-y" data-testid="all-cases-placeholder">
          <div className="shell-placeholder">
            <div className="alert-banner alert-info">
              <strong>全部单据视图（T10 扩展壳已就位）</strong>
              <span>
                此处汇总全部服务工单（Ticket）与合规预审单（ComplianceReview），点击任一行可在审裁驾驶舱检视完整存证与执行
                Reopen &amp; Amend；完整高信号回流筛选与 JSONL 导出将于 T10 接入。
              </span>
            </div>

            <div className="card">
              <div className="card-header">
                <span>全部业务单据 ({cases.length})</span>
                <button
                  type="button"
                  className="btn-xs"
                  onClick={() => void refreshWorkbenchData()}
                >
                  刷新列表
                </button>
              </div>
              <div className="card-body" style={{ padding: 0 }}>
                {cases.length === 0 ? (
                  <div style={{ padding: 20, textAlign: "center" }} className="muted">
                    暂无历史单据，可通过「事件仿真投递器」投递剧本。
                  </div>
                ) : (
                  cases.map((c) => (
                    <div
                      key={`${c.entity_type}-${c.entity_id}`}
                      style={{
                        padding: "10px 14px",
                        borderBottom: "1px solid var(--border)",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 10,
                        flexWrap: "wrap",
                      }}
                    >
                      <div className="flex items-center gap-6 wrap">
                        <EntityTypeBadge entityType={c.entity_type} />
                        <strong className="mono">{c.entity_id}</strong>
                        <RiskBadge level={c.risk_level} />
                        <StatusBadge status={c.status} />
                        <span className="muted">
                          {c.subject_masked_name} ({c.subject_code})
                        </span>
                        {c.is_high_signal ? (
                          <span className="badge badge-signal">高信号回流</span>
                        ) : null}
                      </div>
                      <button
                        type="button"
                        className="btn-xs"
                        onClick={() => {
                          setActiveTab("approvals");
                          void handleSelectEntity(c.entity_type, c.entity_id);
                        }}
                      >
                        在驾驶舱打开
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        </main>
      ) : (
        <main className="flex-1 scroll-y" data-testid="versions-placeholder">
          <div className="shell-placeholder">
            <div className="alert-banner alert-info">
              <strong>只读版本库（T10 扩展壳已就位）</strong>
              <span>
                Git 唯一真相源只读检视区：用于展示版本化 Prompt 模板（Code-as-Config）与结构化
                ComplianceRule 合规规则库（上海 / 深圳 + 全国红线），完整视图将于 T10 交付。
              </span>
            </div>
          </div>
        </main>
      )}

      <SlideOverDrawer
        open={drawerOpen}
        tab={drawerTab}
        detail={selectedDetail}
        onTabChange={setDrawerTab}
        onClose={() => setDrawerOpen(false)}
      />

      <EventSimulatorModal
        open={simulatorOpen}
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
          {toast.text}
        </div>
      ) : null}
    </div>
  );
}

export default App;
