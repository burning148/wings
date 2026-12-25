import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Info } from "lucide-react";
import {
  fetchCurrentStaff,
  hasAdminPermission,
  hasPermission,
  hasWorkspacePermission,
  logoutStaff,
  type StaffAccountProfile,
} from "./api/auth";
import { setAuthEventHandlers } from "./api/client";
import { streamCopilotMessage, type CopilotDraftPayload } from "./api/copilot";
import type { AgentTraceStep, ProgressMeta } from "./api/sse";
import {
  confirmThreadAction,
  confirmWorkspaceThread,
  consumeThreadProgress,
  fetchWorkspaceThreadDetail,
  fetchWorkspaceThreads,
  reconnectThreadRunStream,
  stopThreadRun,
  streamNewThreadMessage,
  streamThreadMessage,
  updateThreadViewState,
  type ThreadListView,
  type WorkThreadDetail,
  type WorkThreadMessageView,
  type WorkThreadRunStatus,
  type WorkThreadSummary,
  type WorkspaceActionConfirm,
} from "./api/workspace";
import { AdminCenter } from "./components/admin/AdminCenter";
import { ForceChangePasswordPage } from "./components/ForceChangePasswordPage";
import { StaffLoginPage } from "./components/StaffLoginPage";
import { ThreadSearchModal } from "./components/ThreadSearchModal";
import { WorkspaceCanvas } from "./components/WorkspaceCanvas";
import { WorkspaceSidebar } from "./components/WorkspaceSidebar";
import { getTraceFinishReasonMeta } from "./utils/traceFinishReason";
import {
  parseAppRoute,
  pushAdminUrl,
  pushThreadUrl,
  replaceAdminUrl,
  replaceThreadUrl,
  type AdminSection,
} from "./utils/threadRoute";
import "./App.css";

interface ToastMessage {
  id: number;
  text: string;
  tone: "ok" | "warn" | "danger";
  actionLabel?: string;
  onAction?: () => void;
}

interface PendingThreadConfirmAction {
  thread: WorkThreadSummary;
  kind: "archive" | "delete";
}

interface ThreadRunState {
  isRunning: boolean;
  isStopping?: boolean;
  lastEventId?: string | null;
  steps: AgentTraceStep[];
  startedAt: number;
  elapsedSeconds: number;
  streamingText: string;
  hasDeltaStarted: boolean;
  optimisticUserMessage?: WorkThreadMessageView | null;
}

const LAZY_RUN_KEY = "__pending_new__";
const RUN_SNAPSHOT_STORAGE_KEY = "wings_active_run_snapshots_v1";
const RECONNECT_RETRY_DELAYS_MS: readonly number[] = [300, 800, 1500];

interface PersistedRunSnapshot {
  lastEventId: string;
  steps: AgentTraceStep[];
  streamingText: string;
  hasDeltaStarted: boolean;
  startedAt: number;
  isStopping?: boolean;
}

function readAllRunSnapshots(): Record<string, PersistedRunSnapshot> {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.sessionStorage.getItem(RUN_SNAPSHOT_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === "object"
      ? (parsed as Record<string, PersistedRunSnapshot>)
      : {};
  } catch {
    return {};
  }
}

function loadRunSnapshot(threadId: string): PersistedRunSnapshot | null {
  const snap = readAllRunSnapshots()[threadId];
  if (!snap || typeof snap.lastEventId !== "string" || !snap.lastEventId.trim()) {
    return null;
  }
  return snap;
}

function saveRunSnapshot(threadId: string, state: ThreadRunState): void {
  if (typeof window === "undefined" || threadId === LAZY_RUN_KEY || !state.lastEventId) {
    return;
  }
  try {
    const all = readAllRunSnapshots();
    all[threadId] = {
      lastEventId: state.lastEventId,
      steps: state.steps,
      streamingText: state.streamingText,
      hasDeltaStarted: state.hasDeltaStarted,
      startedAt: state.startedAt,
      isStopping: Boolean(state.isStopping),
    };
    window.sessionStorage.setItem(RUN_SNAPSHOT_STORAGE_KEY, JSON.stringify(all));
  } catch {
    // 忽略隐私模式下 sessionStorage 配额异常
  }
}

function clearRunSnapshot(threadId: string): void {
  if (typeof window === "undefined" || threadId === LAZY_RUN_KEY) {
    return;
  }
  try {
    const all = readAllRunSnapshots();
    if (!(threadId in all)) return;
    delete all[threadId];
    if (Object.keys(all).length === 0) {
      window.sessionStorage.removeItem(RUN_SNAPSHOT_STORAGE_KEY);
    } else {
      window.sessionStorage.setItem(RUN_SNAPSHOT_STORAGE_KEY, JSON.stringify(all));
    }
  } catch {
    // 忽略异常
  }
}

function clearAllRunSnapshots(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(RUN_SNAPSHOT_STORAGE_KEY);
  } catch {
    // 忽略异常
  }
}

function upsertStepIntoList(
  prev: AgentTraceStep[],
  text: string,
  meta?: ProgressMeta,
): AgentTraceStep[] {
  const id = meta?.stepId ?? `step-${text}`;
  const status = meta?.status ?? "running";
  const kind = meta?.kind ?? "thinking";
  const next = prev.map((step) => {
    if (step.id === id) {
      return {
        ...step,
        label: text,
        status,
        kind,
        detail: meta?.detail ?? step.detail,
      };
    }
    if (status === "running" && step.status === "running" && step.kind !== "tool") {
      return { ...step, status: "done" as const };
    }
    return step;
  });
  if (!next.some((s) => s.id === id)) {
    next.push({ id, label: text, status, kind, detail: meta?.detail });
  }
  return next;
}

function markStepsDoneInList(prev: AgentTraceStep[]): AgentTraceStep[] {
  let changed = false;
  const next = prev.map((step) => {
    if (step.status === "running") {
      changed = true;
      return { ...step, status: "done" as const };
    }
    return step;
  });
  return changed ? next : prev;
}

const SESSION_EXPIRED_NOTICE = "会话已失效或账号已被停用，请重新登录";

function resolveDefaultAdminSection(profile: StaffAccountProfile): AdminSection {
  if (hasPermission(profile, "admin:staff:manage")) return "staff";
  if (hasPermission(profile, "admin:role:manage")) return "roles";
  if (hasPermission(profile, "admin:data_scope:manage")) return "data-scopes";
  if (hasPermission(profile, "admin:audit:read")) return "audit";
  return "staff";
}

export function App() {
  const [staffChecking, setStaffChecking] = useState(true);
  const [currentStaff, setCurrentStaff] = useState<StaffAccountProfile | null>(null);
  const [loginNotice, setLoginNotice] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"workspace" | "admin">("workspace");
  const [adminSection, setAdminSection] = useState<AdminSection>("staff");
  const currentStaffRef = useRef<StaffAccountProfile | null>(null);
  currentStaffRef.current = currentStaff;
  const viewModeRef = useRef<"workspace" | "admin">(viewMode);
  viewModeRef.current = viewMode;

  const [sidebarView, setSidebarView] = useState<ThreadListView>("active");
  const [pendingThreads, setPendingThreads] = useState<WorkThreadSummary[]>([]);
  const [pinnedThreads, setPinnedThreads] = useState<WorkThreadSummary[]>([]);
  const [recentThreads, setRecentThreads] = useState<WorkThreadSummary[]>([]);
  const [archivedThreads, setArchivedThreads] = useState<WorkThreadSummary[]>([]);
  const [activeNextCursor, setActiveNextCursor] = useState<string | null>(null);
  const [activeHasMore, setActiveHasMore] = useState(false);
  const [archivedNextCursor, setArchivedNextCursor] = useState<string | null>(null);
  const [archivedHasMore, setArchivedHasMore] = useState(false);
  const [loadingMoreThreads, setLoadingMoreThreads] = useState(false);
  const [pendingConfirmAction, setPendingConfirmAction] =
    useState<PendingThreadConfirmAction | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchModalOpen, setSearchModalOpen] = useState(false);
  const [sidebarCollapsedDesktop, setSidebarCollapsedDesktop] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [activeThread, setActiveThread] = useState<WorkThreadDetail | null>(null);
  const [loadingThread, setLoadingThread] = useState(false);
  const [confirmingThreadId, setConfirmingThreadId] = useState<string | null>(null);
  const [resolvingConfirmId, setResolvingConfirmId] = useState<string | null>(null);

  // 按 thread_id 管理多会话后台并行运行态与本地 SSE 订阅
  const [runStatesByThreadId, setRunStatesByThreadId] = useState<Record<string, ThreadRunState>>({});
  const runStatesRef = useRef<Record<string, ThreadRunState>>({});
  const [backgroundRunningIds, setBackgroundRunningIds] = useState<string[]>([]);
  const backgroundRunningIdsRef = useRef<Set<string>>(new Set());
  const abortControllersRef = useRef<Record<string, AbortController>>({});
  const stoppingThreadIdsRef = useRef<Set<string>>(new Set());
  const [completedTracesByMsgId, setCompletedTracesByMsgId] = useState<
    Record<string, { steps: AgentTraceStep[]; elapsedSeconds: number }>
  >({});

  const [sidebarOpenMobile, setSidebarOpenMobile] = useState(false);
  const [expandedEvidenceIds, setExpandedEvidenceIds] = useState<Record<string, boolean>>({});
  const [draftOverrides, setDraftOverrides] = useState<
    Record<string, { content: string; editedByHuman: boolean }>
  >({});
  const [copilotDrafts, setCopilotDrafts] = useState<
    Record<string, CopilotDraftPayload | null>
  >({});
  const [copilotDraftTexts, setCopilotDraftTexts] = useState<Record<string, string>>({});

  const [toast, setToast] = useState<ToastMessage | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const autoTitleTimersRef = useRef<Record<string, number[]>>({});
  const manuallyRenamedIdsRef = useRef<Set<string>>(new Set());
  const activeThreadIdRef = useRef<string | null>(activeThreadId);
  const activeThreadRef = useRef<WorkThreadDetail | null>(activeThread);
  const detailSeqRef = useRef(0);
  const searchQueryRef = useRef(searchQuery);
  activeThreadIdRef.current = activeThreadId;
  activeThreadRef.current = activeThread;
  searchQueryRef.current = searchQuery;
  runStatesRef.current = runStatesByThreadId;

  const showToast = useCallback(
    (
      text: string,
      tone: ToastMessage["tone"] = "ok",
      options?: { actionLabel?: string; onAction?: () => void; durationMs?: number },
    ) => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
      setToast({
        id: Date.now(),
        text,
        tone,
        actionLabel: options?.actionLabel,
        onAction: options?.onAction,
      });
      toastTimerRef.current = window.setTimeout(() => {
        setToast(null);
        toastTimerRef.current = null;
      }, options?.durationMs ?? 4500);
    },
    [],
  );

  const clearAutoTitleTimers = useCallback((threadId?: string) => {
    if (threadId) {
      const timers = autoTitleTimersRef.current[threadId];
      if (timers) {
        timers.forEach((id) => window.clearTimeout(id));
        delete autoTitleTimersRef.current[threadId];
      }
      return;
    }
    Object.values(autoTitleTimersRef.current).forEach((timers) => {
      timers.forEach((id) => window.clearTimeout(id));
    });
    autoTitleTimersRef.current = {};
  }, []);

  const scheduleAutoTitleSync = useCallback(
    (threadId: string, initialTitle: string) => {
      clearAutoTitleTimers(threadId);
      if (manuallyRenamedIdsRef.current.has(threadId)) {
        return;
      }
      const delays = [250, 800, 1800, 4000, 8000, 14000];
      const timers: number[] = [];
      delays.forEach((delayMs, index) => {
        const timerId = window.setTimeout(() => {
          void (async () => {
            if (manuallyRenamedIdsRef.current.has(threadId)) {
              clearAutoTitleTimers(threadId);
              return;
            }
            const res = await fetchWorkspaceThreadDetail(threadId);
            if (!res.ok || !res.data) {
              if (res.status === 401 || index === delays.length - 1) {
                clearAutoTitleTimers(threadId);
              }
              return;
            }
            const detail = res.data;
            if (
              manuallyRenamedIdsRef.current.has(threadId) ||
              detail.title_locked ||
              detail.custom_title
            ) {
              clearAutoTitleTimers(threadId);
              return;
            }
            if (detail.title && detail.title !== initialTitle) {
              const patchTitle = (row: WorkThreadSummary) =>
                row.id === threadId && !row.title_locked && !row.custom_title
                  ? { ...row, title: detail.title }
                  : row;
              setPendingThreads((prev) => prev.map(patchTitle));
              setPinnedThreads((prev) => prev.map(patchTitle));
              setRecentThreads((prev) => prev.map(patchTitle));
              setArchivedThreads((prev) => prev.map(patchTitle));
              setActiveThread((prev) =>
                prev &&
                prev.id === threadId &&
                !prev.title_locked &&
                !prev.custom_title
                  ? { ...prev, title: detail.title }
                  : prev,
              );
              clearAutoTitleTimers(threadId);
            } else if (index === delays.length - 1) {
              clearAutoTitleTimers(threadId);
            }
          })();
        }, delayMs);
        timers.push(timerId);
      });
      autoTitleTimersRef.current[threadId] = timers;
    },
    [clearAutoTitleTimers],
  );

  const patchSummaryRunning = useCallback(
    (threadId: string, running: boolean, nextRunStatus?: WorkThreadRunStatus) => {
      const resolvedStatus: WorkThreadRunStatus =
        nextRunStatus ?? (running ? "running" : "idle");
      const patch = (row: WorkThreadSummary) =>
        row.id === threadId &&
        (Boolean(row.is_running) !== running || (row.run_status ?? "idle") !== resolvedStatus)
          ? { ...row, is_running: running, run_status: resolvedStatus }
          : row;
      setPendingThreads((prev) => prev.map(patch));
      setPinnedThreads((prev) => prev.map(patch));
      setRecentThreads((prev) => prev.map(patch));
      setArchivedThreads((prev) => prev.map(patch));
      setActiveThread((prev) =>
        prev &&
        prev.id === threadId &&
        (Boolean(prev.is_running) !== running || (prev.run_status ?? "idle") !== resolvedStatus)
          ? { ...prev, is_running: running, run_status: resolvedStatus }
          : prev,
      );
    },
    [],
  );

  const setBackgroundRunning = useCallback(
    (threadId: string, running: boolean, nextRunStatus?: WorkThreadRunStatus) => {
      if (threadId === LAZY_RUN_KEY) {
        return;
      }
      const next = new Set(backgroundRunningIdsRef.current);
      if (running) {
        next.add(threadId);
      } else {
        next.delete(threadId);
      }
      backgroundRunningIdsRef.current = next;
      setBackgroundRunningIds(Array.from(next));
      patchSummaryRunning(threadId, running, nextRunStatus);
    },
    [patchSummaryRunning],
  );

  const updateRunState = useCallback(
    (threadId: string, updater: (prev: ThreadRunState | undefined) => ThreadRunState | null) => {
      setRunStatesByThreadId((prev) => {
        const nextVal = updater(prev[threadId]);
        if (nextVal === null) {
          clearRunSnapshot(threadId);
          if (!(threadId in prev)) {
            return prev;
          }
          const copy = { ...prev };
          delete copy[threadId];
          runStatesRef.current = copy;
          return copy;
        }
        if (nextVal.lastEventId) {
          saveRunSnapshot(threadId, nextVal);
        }
        const copy = { ...prev, [threadId]: nextVal };
        runStatesRef.current = copy;
        return copy;
      });
    },
    [],
  );

  const detachLocalStreams = useCallback(
    (keepBackgroundIndicator = true) => {
      const entries = Object.entries(abortControllersRef.current);
      abortControllersRef.current = {};
      for (const [tid, controller] of entries) {
        if (keepBackgroundIndicator && runStatesRef.current[tid]?.isRunning && tid !== LAZY_RUN_KEY) {
          setBackgroundRunning(tid, true);
        }
        controller.abort();
      }
    },
    [setBackgroundRunning],
  );

  const releaseStreamController = useCallback((threadId: string, controller: AbortController) => {
    if (abortControllersRef.current[threadId] === controller) {
      delete abortControllersRef.current[threadId];
    }
  }, []);

  const clearRunState = useCallback(
    (threadId: string) => {
      updateRunState(threadId, () => null);
    },
    [updateRunState],
  );

  const sidebarViewRef = useRef<ThreadListView>(sidebarView);
  sidebarViewRef.current = sidebarView;
  const listReqSeqRef = useRef(0);
  const loadingMoreRef = useRef(false);

  // 清空员工工作区的全部客户端状态，供主动登出与 401 强制登出共用
  const resetWorkspaceClientState = useCallback(() => {
    detailSeqRef.current += 1;
    listReqSeqRef.current += 1;
    detachLocalStreams(false);
    stoppingThreadIdsRef.current.clear();
    backgroundRunningIdsRef.current.clear();
    setBackgroundRunningIds([]);
    runStatesRef.current = {};
    setRunStatesByThreadId({});
    clearAllRunSnapshots();
    clearAutoTitleTimers();
    manuallyRenamedIdsRef.current.clear();
    setPendingThreads([]);
    setPinnedThreads([]);
    setRecentThreads([]);
    setArchivedThreads([]);
    setActiveNextCursor(null);
    setActiveHasMore(false);
    setArchivedNextCursor(null);
    setArchivedHasMore(false);
    setLoadingMoreThreads(false);
    loadingMoreRef.current = false;
    setLoadingThread(false);
    setSidebarView("active");
    sidebarViewRef.current = "active";
    setSearchQuery("");
    searchQueryRef.current = "";
    setSearchModalOpen(false);
    setSidebarCollapsedDesktop(false);
    setActiveThreadId(null);
    setActiveThread(null);
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setPendingConfirmAction(null);
    setConfirmingThreadId(null);
    setResolvingConfirmId(null);
    setDraftOverrides({});
    setCopilotDrafts({});
    setCopilotDraftTexts({});
    setCompletedTracesByMsgId({});
    setExpandedEvidenceIds({});
    replaceThreadUrl(null);
  }, [clearAutoTitleTimers, detachLocalStreams]);

  // 全局会话失效（401）与强制改密（403 password_change_required）处理
  const forceLogoutWithNotice = useCallback(
    (notice: string = SESSION_EXPIRED_NOTICE) => {
      if (!currentStaffRef.current) {
        return;
      }
      resetWorkspaceClientState();
      currentStaffRef.current = null;
      setCurrentStaff(null);
      setLoginNotice(notice);
      setViewMode("workspace");
    },
    [resetWorkspaceClientState],
  );

  useEffect(() => {
    setAuthEventHandlers({
      onUnauthorized: () => {
        forceLogoutWithNotice(SESSION_EXPIRED_NOTICE);
      },
      onPasswordChangeRequired: () => {
        setCurrentStaff((prev) =>
          prev && !prev.must_change_password
            ? { ...prev, must_change_password: true }
            : prev,
        );
      },
    });
    return () => {
      setAuthEventHandlers({});
    };
  }, [forceLogoutWithNotice]);

  const mergeUniqueById = useCallback(
    (prev: WorkThreadSummary[], incoming: WorkThreadSummary[]): WorkThreadSummary[] => {
      const seen = new Set(prev.map((item) => item.id));
      const appended = incoming.filter((item) => {
        if (seen.has(item.id)) return false;
        seen.add(item.id);
        return true;
      });
      return appended.length > 0 ? [...prev, ...appended] : prev;
    },
    [],
  );

  const refreshThreadLists = useCallback(
    async (query: string, targetView?: ThreadListView) => {
      const view = targetView ?? sidebarViewRef.current;
      const seq = ++listReqSeqRef.current;
      const res = await fetchWorkspaceThreads(query, view, { limit: 30 });
      if (seq !== listReqSeqRef.current) {
        return null;
      }
      if (res.status === 401) {
        forceLogoutWithNotice();
        return null;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "工作会话列表加载失败", "warn");
        return null;
      }
      if (view === "archived") {
        setArchivedThreads([...res.data.pending, ...res.data.recent]);
        setArchivedNextCursor(res.data.next_cursor ?? null);
        setArchivedHasMore(Boolean(res.data.has_more));
      } else {
        setPendingThreads(res.data.pending);
        setPinnedThreads(res.data.pinned ?? []);
        setRecentThreads(res.data.recent);
        setActiveNextCursor(res.data.next_cursor ?? null);
        setActiveHasMore(Boolean(res.data.has_more));
      }
      // 根据服务端最新运行态同步并回收已结束的后台标记与运行状态
      const allRows = [
        ...res.data.pending,
        ...(res.data.pinned ?? []),
        ...res.data.recent,
      ];
      const hasLocalRunning = Object.values(runStatesRef.current).some((s) => s.isRunning);
      if (
        backgroundRunningIdsRef.current.size > 0 ||
        hasLocalRunning ||
        allRows.some((r) => r.is_running)
      ) {
        const nextBg = new Set(backgroundRunningIdsRef.current);
        const finishedRunIds: string[] = [];
        for (const row of allRows) {
          if (row.is_running) {
            nextBg.add(row.id);
          } else if (!abortControllersRef.current[row.id]) {
            nextBg.delete(row.id);
            if (runStatesRef.current[row.id]?.isRunning) {
              finishedRunIds.push(row.id);
            }
          }
        }
        backgroundRunningIdsRef.current = nextBg;
        setBackgroundRunningIds(Array.from(nextBg));
        if (finishedRunIds.length > 0) {
          setRunStatesByThreadId((prev) => {
            let changed = false;
            const copy = { ...prev };
            for (const tid of finishedRunIds) {
              clearRunSnapshot(tid);
              if (tid in copy) {
                delete copy[tid];
                changed = true;
              }
            }
            if (changed) {
              runStatesRef.current = copy;
              return copy;
            }
            return prev;
          });
        }
      }
      return res.data;
    },
    [forceLogoutWithNotice, showToast],
  );

  const handleLoadMoreThreads = useCallback(async () => {
    if (loadingMoreRef.current) return;
    const view = sidebarViewRef.current;
    const cursor = view === "archived" ? archivedNextCursor : activeNextCursor;
    const hasMore = view === "archived" ? archivedHasMore : activeHasMore;
    if (!hasMore || !cursor) return;

    const seq = listReqSeqRef.current;
    loadingMoreRef.current = true;
    setLoadingMoreThreads(true);
    try {
      const res = await fetchWorkspaceThreads(searchQueryRef.current, view, {
        cursor,
        limit: 30,
      });
      if (seq !== listReqSeqRef.current) {
        return;
      }
      if (res.status === 401) {
        forceLogoutWithNotice();
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "加载更多会话失败", "warn");
        return;
      }
      if (view === "archived") {
        const nextItems = [...res.data.pending, ...res.data.recent];
        setArchivedThreads((prev) => mergeUniqueById(prev, nextItems));
        setArchivedNextCursor(res.data.next_cursor ?? null);
        setArchivedHasMore(Boolean(res.data.has_more));
      } else {
        setRecentThreads((prev) => mergeUniqueById(prev, res.data!.recent));
        setActiveNextCursor(res.data.next_cursor ?? null);
        setActiveHasMore(Boolean(res.data.has_more));
      }
    } finally {
      loadingMoreRef.current = false;
      setLoadingMoreThreads(false);
    }
  }, [
    activeHasMore,
    activeNextCursor,
    archivedHasMore,
    archivedNextCursor,
    mergeUniqueById,
    forceLogoutWithNotice,
    showToast,
  ]);

  const attachReconnectStream = useCallback(
    (threadId: string, options?: { serverStopping?: boolean; retryAttempt?: number }) => {
      if (abortControllersRef.current[threadId]) {
        return;
      }
      const controller = new AbortController();
      abortControllersRef.current[threadId] = controller;

      // 优先恢复内存运行态，其次尝试 sessionStorage 中带游标的快照（用于刷新零重复续流）
      const memState = runStatesRef.current[threadId];
      const storedSnap = !memState?.lastEventId ? loadRunSnapshot(threadId) : null;
      const resumeLastEventId = memState?.lastEventId ?? storedSnap?.lastEventId ?? null;
      const hasCursor = Boolean(resumeLastEventId);
      const startedAt = hasCursor
        ? (memState?.startedAt ?? storedSnap?.startedAt ?? Date.now())
        : Date.now();
      const initialStopping = Boolean(
        options?.serverStopping || memState?.isStopping || storedSnap?.isStopping,
      );
      const retryAttempt = options?.retryAttempt ?? 0;

      setBackgroundRunning(threadId, true, initialStopping ? "stopping" : "running");
      updateRunState(threadId, () => ({
        isRunning: true,
        isStopping: initialStopping,
        lastEventId: resumeLastEventId,
        steps: hasCursor ? (memState?.steps ?? storedSnap?.steps ?? []) : [],
        startedAt,
        elapsedSeconds: hasCursor ? Math.max(0, (Date.now() - startedAt) / 1000) : 0,
        streamingText: hasCursor ? (memState?.streamingText ?? storedSnap?.streamingText ?? "") : "",
        hasDeltaStarted: hasCursor
          ? Boolean(memState?.hasDeltaStarted ?? storedSnap?.hasDeltaStarted)
          : false,
      }));

      let receivedDone = false;
      let receivedFatalError = false;
      let receivedUnauthorized = false;

      void reconnectThreadRunStream(threadId, {
        lastEventId: resumeLastEventId,
        signal: controller.signal,
        onUnauthorized: () => {
          receivedUnauthorized = true;
          forceLogoutWithNotice();
        },
        onEventId: (eventId) => {
          if (controller.signal.aborted) return;
          updateRunState(threadId, (prev) => {
            if (!prev) {
              return {
                isRunning: true,
                isStopping: initialStopping,
                lastEventId: eventId,
                steps: [],
                startedAt,
                elapsedSeconds: 0,
                streamingText: "",
                hasDeltaStarted: false,
              };
            }
            if (prev.lastEventId === eventId) {
              return prev;
            }
            return { ...prev, lastEventId: eventId };
          });
        },
        onProgress: (text, meta) => {
          if (controller.signal.aborted) return;
          updateRunState(threadId, (prev) => {
            const base = prev ?? {
              isRunning: true,
              isStopping: initialStopping,
              lastEventId: resumeLastEventId,
              steps: [],
              startedAt,
              elapsedSeconds: 0,
              streamingText: "",
              hasDeltaStarted: false,
            };
            return {
              ...base,
              isRunning: true,
              steps: upsertStepIntoList(base.steps, text, meta),
            };
          });
        },
        onDelta: (chunk) => {
          if (controller.signal.aborted) return;
          updateRunState(threadId, (prev) => {
            const base = prev ?? {
              isRunning: true,
              isStopping: initialStopping,
              lastEventId: resumeLastEventId,
              steps: [],
              startedAt,
              elapsedSeconds: 0,
              streamingText: "",
              hasDeltaStarted: false,
            };
            return {
              ...base,
              isRunning: true,
              hasDeltaStarted: true,
              steps: markStepsDoneInList(base.steps),
              streamingText: `${base.streamingText}${chunk}`,
            };
          });
        },
        onDone: (updated, draft, stopped, finishReason) => {
          receivedDone = true;
          if (abortControllersRef.current[threadId] === controller) {
            delete abortControllersRef.current[threadId];
          }
          clearRunState(threadId);
          setBackgroundRunning(threadId, false, "idle");
          if (activeThreadIdRef.current === updated.id) {
            activeThreadRef.current = updated;
            setActiveThread(updated);
          }
          if (updated.category === "Copilot" && draft) {
            setCopilotDrafts((prev) => ({ ...prev, [updated.id]: draft }));
            setCopilotDraftTexts((prev) => ({ ...prev, [updated.id]: draft.rewritten_text }));
          }
          const finishReasonMeta = getTraceFinishReasonMeta(finishReason);
          if (finishReasonMeta.toastText) {
            showToast(finishReasonMeta.toastText, "warn");
          } else if (stopped && initialStopping) {
            showToast("已停止生成", "warn");
          }
          void refreshThreadLists(searchQueryRef.current);
        },
        onError: (msg, status) => {
          if (abortControllersRef.current[threadId] === controller) {
            delete abortControllersRef.current[threadId];
          }
          if (controller.signal.aborted) {
            return;
          }
          if (status === 404 || status === 403) {
            receivedFatalError = true;
            clearRunState(threadId);
            setBackgroundRunning(threadId, false, "idle");
            if (status === 404) {
              // 重连瞬间任务已自然完成，静默刷新最新详情
              void (async () => {
                const latest = await fetchWorkspaceThreadDetail(threadId);
                if (latest.ok && latest.data && activeThreadIdRef.current === threadId) {
                  activeThreadRef.current = latest.data;
                  setActiveThread(latest.data);
                }
                void refreshThreadLists(searchQueryRef.current);
              })();
              return;
            }
            showToast(msg, "warn");
            return;
          }
          // 网络闪断且仍有有效游标时允许自动退避续传
          if (!status && runStatesRef.current[threadId]?.lastEventId && retryAttempt < RECONNECT_RETRY_DELAYS_MS.length) {
            return;
          }
          receivedFatalError = true;
          clearRunState(threadId);
          setBackgroundRunning(threadId, false, "idle");
          showToast(msg, "warn");
        },
      }).then(() => {
        if (abortControllersRef.current[threadId] === controller) {
          delete abortControllersRef.current[threadId];
        }
        if (controller.signal.aborted || receivedDone || receivedFatalError || receivedUnauthorized) {
          return;
        }
        // 流在未收到 done 的情况下断开（网络闪断或已消费至终态游标）
        const currentCursor = runStatesRef.current[threadId]?.lastEventId;
        if (currentCursor && retryAttempt < RECONNECT_RETRY_DELAYS_MS.length) {
          const delayMs = RECONNECT_RETRY_DELAYS_MS[retryAttempt];
          window.setTimeout(() => {
            if (activeThreadIdRef.current !== threadId || abortControllersRef.current[threadId]) {
              return;
            }
            attachReconnectStream(threadId, {
              serverStopping: Boolean(runStatesRef.current[threadId]?.isStopping),
              retryAttempt: retryAttempt + 1,
            });
          }, delayMs);
          return;
        }
        // 重试耗尽或无游标提前收流时，以服务端最新详情对齐终态
        void (async () => {
          const latest = await fetchWorkspaceThreadDetail(threadId);
          if (latest.ok && latest.data && !latest.data.is_running) {
            clearRunState(threadId);
            setBackgroundRunning(threadId, false, "idle");
            if (activeThreadIdRef.current === threadId) {
              activeThreadRef.current = latest.data;
              setActiveThread(latest.data);
            }
            void refreshThreadLists(searchQueryRef.current);
          }
        })();
      });
    },
    [clearRunState, forceLogoutWithNotice, refreshThreadLists, setBackgroundRunning, showToast, updateRunState],
  );

  const loadThreadDetail = useCallback(
    async (threadId: string) => {
      const seq = ++detailSeqRef.current;
      // 切换会话时仅解除旧会话的本地 SSE 订阅，绝不中止服务端后台任务
      detachLocalStreams(true);
      setLoadingThread(true);
      try {
        const res = await fetchWorkspaceThreadDetail(threadId);
        if (seq !== detailSeqRef.current) {
          return;
        }
        if (res.status === 401) {
          forceLogoutWithNotice();
          return;
        }
        if (res.ok && res.data) {
          const detail = res.data;
          activeThreadIdRef.current = detail.id;
          activeThreadRef.current = detail;
          setActiveThreadId(detail.id);
          setActiveThread(detail);
          if (detail.is_running || detail.run_status === "stopping") {
            attachReconnectStream(detail.id, {
              serverStopping: detail.run_status === "stopping",
            });
            return;
          }
          clearRunState(detail.id);
          setBackgroundRunning(detail.id, false, "idle");
          if (detail.category !== "Copilot" && detail.status === "chatting") {
            const controller = new AbortController();
            abortControllersRef.current[detail.id] = controller;
            const startedAt = Date.now();
            updateRunState(detail.id, () => ({
              isRunning: true,
              steps: upsertStepIntoList([], "正在核查业务台账与合规规则…", {
                stepId: "chatting-init",
                status: "running",
                kind: "thinking",
              }),
              startedAt,
              elapsedSeconds: 0,
              streamingText: "",
              hasDeltaStarted: false,
            }));
            void consumeThreadProgress(threadId, {
              signal: controller.signal,
              onProgress: (text, meta) => {
                updateRunState(detail.id, (prev) =>
                  prev
                    ? { ...prev, steps: upsertStepIntoList(prev.steps, text, meta) }
                    : null,
                );
              },
              onDone: (updated) => {
                if (abortControllersRef.current[detail.id] === controller) {
                  delete abortControllersRef.current[detail.id];
                }
                clearRunState(detail.id);
                setActiveThread(updated);
                void refreshThreadLists(searchQueryRef.current);
              },
              onError: (msg) => {
                if (abortControllersRef.current[detail.id] === controller) {
                  delete abortControllersRef.current[detail.id];
                }
                clearRunState(detail.id);
                showToast(msg, "warn");
              },
            });
          }
          return;
        }
        // 访问不存在或无权访问的会话深链时，提示并平滑回落至 / 空白工作空间
        const friendlyMsg =
          res.status === 403
            ? "无权访问该工作会话，已返回工作空间"
            : res.status === 404
              ? "该工作会话不存在或已被移除，已返回工作空间"
              : (res.errorDetail ?? "无法加载该工作会话，已返回工作空间");
        showToast(friendlyMsg, "warn");
        activeThreadIdRef.current = null;
        activeThreadRef.current = null;
        setActiveThreadId(null);
        setActiveThread(null);
        replaceThreadUrl(null);
      } finally {
        if (seq === detailSeqRef.current) {
          setLoadingThread(false);
        }
      }
    },
    [
      attachReconnectStream,
      clearRunState,
      detachLocalStreams,
      forceLogoutWithNotice,
      refreshThreadLists,
      setBackgroundRunning,
      showToast,
      updateRunState,
    ],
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
      detachLocalStreams(false);
      clearAutoTitleTimers();
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, [clearAutoTitleTimers, detachLocalStreams]);

  useEffect(() => {
    const runningEntries = Object.entries(runStatesByThreadId).filter(
      ([, state]) => state.isRunning,
    );
    if (runningEntries.length === 0) {
      return;
    }
    const timer = window.setInterval(() => {
      const now = Date.now();
      setRunStatesByThreadId((prev) => {
        let changed = false;
        const copy = { ...prev };
        for (const [tid, state] of Object.entries(prev)) {
          if (!state.isRunning) continue;
          const nextElapsed = Math.max(0, (now - state.startedAt) / 1000);
          if (Math.abs(nextElapsed - state.elapsedSeconds) >= 0.08) {
            changed = true;
            copy[tid] = { ...state, elapsedSeconds: nextElapsed };
          }
        }
        if (changed) {
          runStatesRef.current = copy;
          return copy;
        }
        return prev;
      });
    }, 100);
    return () => {
      window.clearInterval(timer);
    };
  }, [runStatesByThreadId]);

  // 当存在切走后仍在后台运行的会话时，轻量轮询列表直到全部自然完成
  useEffect(() => {
    if (!currentStaff || currentStaff.must_change_password || viewMode !== "workspace") return;
    const hasDetachedBackgroundRun =
      backgroundRunningIds.some((tid) => !abortControllersRef.current[tid]) ||
      [...pendingThreads, ...pinnedThreads, ...recentThreads].some(
        (item) => item.is_running && !abortControllersRef.current[item.id],
      );
    if (!hasDetachedBackgroundRun) {
      return;
    }
    const timer = window.setInterval(() => {
      void refreshThreadLists(searchQueryRef.current);
    }, 1200);
    return () => {
      window.clearInterval(timer);
    };
  }, [
    backgroundRunningIds,
    currentStaff,
    pendingThreads,
    pinnedThreads,
    recentThreads,
    refreshThreadLists,
    viewMode,
  ]);

  const applyRouteForStaff = useCallback(
    (profile: StaffAccountProfile, options?: { replace?: boolean }) => {
      if (profile.must_change_password) {
        return;
      }
      const route = parseAppRoute(window.location.pathname);
      const canAdmin = hasAdminPermission(profile);
      const canWorkspace = hasWorkspacePermission(profile);

      if (route.kind === "admin") {
        if (!canAdmin) {
          detailSeqRef.current += 1;
          detachLocalStreams(true);
          setViewMode("workspace");
          activeThreadIdRef.current = null;
          activeThreadRef.current = null;
          setActiveThreadId(null);
          setActiveThread(null);
          replaceThreadUrl(null);
          showToast("无权访问权限与组织管理中心，已返回工作空间", "warn");
          return;
        }
        detailSeqRef.current += 1;
        detachLocalStreams(true);
        setViewMode("admin");
        setAdminSection(route.section);
        if (options?.replace && window.location.pathname === "/admin") {
          replaceAdminUrl(route.section);
        }
        return;
      }

      // 纯系统管理员（无工作空间权限）登录后或访问 / 时自动直达 /admin 管理中心
      if (!canWorkspace && canAdmin) {
        const defaultSection = resolveDefaultAdminSection(profile);
        detailSeqRef.current += 1;
        detachLocalStreams(true);
        setViewMode("admin");
        setAdminSection(defaultSection);
        replaceAdminUrl(defaultSection);
        return;
      }

      setViewMode("workspace");
      if (route.threadId) {
        activeThreadIdRef.current = route.threadId;
        setActiveThreadId(route.threadId);
        void loadThreadDetail(route.threadId);
      } else {
        detailSeqRef.current += 1;
        detachLocalStreams(true);
        setLoadingThread(false);
        activeThreadIdRef.current = null;
        activeThreadRef.current = null;
        setActiveThreadId(null);
        setActiveThread(null);
      }
    },
    [detachLocalStreams, loadThreadDetail, showToast],
  );

  useEffect(() => {
    if (!currentStaff || currentStaff.must_change_password) return;
    applyRouteForStaff(currentStaff, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentStaff?.id, currentStaff?.must_change_password]);

  useEffect(() => {
    if (!currentStaff || currentStaff.must_change_password || viewMode !== "workspace") return;
    const handle = window.setTimeout(() => {
      if (sidebarView === "archived") {
        void refreshThreadLists(searchQuery, "archived");
      } else {
        void refreshThreadLists(searchQuery);
      }
    }, 120);
    return () => {
      window.clearTimeout(handle);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentStaff?.id, currentStaff?.must_change_password, searchQuery, sidebarView, viewMode]);

  useEffect(() => {
    if (!currentStaff || currentStaff.must_change_password) return;
    const handlePopState = () => {
      applyRouteForStaff(currentStaff);
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, [applyRouteForStaff, currentStaff]);

  useEffect(() => {
    if (!currentStaff || currentStaff.must_change_password || viewMode !== "workspace") return;
    const handleGlobalKeyDown = (evt: KeyboardEvent) => {
      if ((evt.metaKey || evt.ctrlKey) && evt.key.toLowerCase() === "k") {
        evt.preventDefault();
        setSearchModalOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => {
      window.removeEventListener("keydown", handleGlobalKeyDown);
    };
  }, [currentStaff, viewMode]);

  const handleSelectThread = useCallback(
    (id: string) => {
      pushThreadUrl(id);
      activeThreadIdRef.current = id;
      setActiveThreadId(id);
      void loadThreadDetail(id);
    },
    [loadThreadDetail],
  );

  const handleRenameThread = useCallback(
    async (item: WorkThreadSummary, newTitle: string) => {
      manuallyRenamedIdsRef.current.add(item.id);
      clearAutoTitleTimers(item.id);
      const res = await updateThreadViewState(item.id, { custom_title: newTitle });
      if (res.status === 401) {
        forceLogoutWithNotice();
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "重命名失败，请重试", "danger");
        return;
      }
      const updated = res.data;
      const patchItem = (row: WorkThreadSummary) =>
        row.id === item.id
          ? {
              ...row,
              title: updated.title,
              custom_title: updated.custom_title,
              title_locked: updated.title_locked,
            }
          : row;
      setPendingThreads((prev) => prev.map(patchItem));
      setPinnedThreads((prev) => prev.map(patchItem));
      setRecentThreads((prev) => prev.map(patchItem));
      setArchivedThreads((prev) => prev.map(patchItem));
      setActiveThread((prev) =>
        prev && prev.id === item.id
          ? {
              ...prev,
              title: updated.title,
              custom_title: updated.custom_title,
              title_locked: updated.title_locked,
            }
          : prev,
      );
      showToast("已更新会话标题", "ok");
    },
    [clearAutoTitleTimers, forceLogoutWithNotice, showToast],
  );

  const handleTogglePin = useCallback(
    async (item: WorkThreadSummary) => {
      const nextPinned = !item.is_pinned;
      const res = await updateThreadViewState(item.id, { pinned: nextPinned });
      if (res.status === 401) {
        forceLogoutWithNotice();
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "置顶操作失败，请重试", "danger");
        return;
      }
      const updated = res.data;
      setActiveThread((prev) =>
        prev && prev.id === item.id
          ? {
              ...prev,
              is_pinned: updated.is_pinned,
              pinned_at: updated.pinned_at,
            }
          : prev,
      );
      await refreshThreadLists(searchQuery, sidebarViewRef.current);
      showToast(nextPinned ? "已置顶该会话" : "已取消置顶", "ok");
    },
    [forceLogoutWithNotice, refreshThreadLists, searchQuery, showToast],
  );

  const executeArchive = useCallback(
    async (item: WorkThreadSummary) => {
      const nextArchived = !item.is_archived;
      const res = await updateThreadViewState(item.id, { archived: nextArchived });
      if (res.status === 401) {
        forceLogoutWithNotice();
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "归档操作失败，请重试", "danger");
        return;
      }
      const updated = res.data;
      setActiveThread((prev) =>
        prev && prev.id === item.id
          ? {
              ...prev,
              is_archived: updated.is_archived,
              archived_at: updated.archived_at,
            }
          : prev,
      );
      await refreshThreadLists(searchQuery, sidebarViewRef.current);
      showToast(nextArchived ? "已归档该会话" : "已取消归档并恢复至活跃列表", "ok");
    },
    [forceLogoutWithNotice, refreshThreadLists, searchQuery, showToast],
  );

  const executeDelete = useCallback(
    async (item: WorkThreadSummary) => {
      const res = await updateThreadViewState(item.id, { deleted: true });
      if (res.status === 401) {
        forceLogoutWithNotice();
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "删除失败，请重试", "danger");
        return;
      }
      setPendingThreads((prev) => prev.filter((row) => row.id !== item.id));
      setPinnedThreads((prev) => prev.filter((row) => row.id !== item.id));
      setRecentThreads((prev) => prev.filter((row) => row.id !== item.id));
      setArchivedThreads((prev) => prev.filter((row) => row.id !== item.id));
      if (activeThreadIdRef.current === item.id) {
        activeThreadIdRef.current = null;
        activeThreadRef.current = null;
        setActiveThreadId(null);
        setActiveThread(null);
        pushThreadUrl(null);
      }
      showToast("已删除该会话", "warn", {
        actionLabel: "撤销",
        durationMs: 5000,
        onAction: () => {
          void (async () => {
            const undoRes = await updateThreadViewState(item.id, { deleted: false });
            if (undoRes.status === 401) {
              forceLogoutWithNotice();
              return;
            }
            if (!undoRes.ok) {
              showToast(undoRes.errorDetail ?? "撤销删除失败", "danger");
              return;
            }
            await refreshThreadLists(searchQuery, sidebarViewRef.current);
            showToast("已恢复该会话", "ok");
          })();
        },
      });
    },
    [forceLogoutWithNotice, refreshThreadLists, searchQuery, showToast],
  );

  const handleRequestArchive = useCallback(
    (item: WorkThreadSummary) => {
      if (item.status === "pending" && !item.is_archived) {
        setPendingConfirmAction({ thread: item, kind: "archive" });
        return;
      }
      void executeArchive(item);
    },
    [executeArchive],
  );

  const handleRequestDelete = useCallback(
    (item: WorkThreadSummary) => {
      if (item.status === "pending") {
        setPendingConfirmAction({ thread: item, kind: "delete" });
        return;
      }
      void executeDelete(item);
    },
    [executeDelete],
  );

  const handleStartNewChat = useCallback(() => {
    // 懒创建：仅切换到 / 空白对话画布，不向后端创建空工作会话，且不中止后台运行任务
    detailSeqRef.current += 1;
    detachLocalStreams(true);
    setLoadingThread(false);
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    pushThreadUrl(null);
  }, [detachLocalStreams]);

  const handleToggleEvidence = useCallback((threadId: string) => {
    setExpandedEvidenceIds((prev) => ({
      ...prev,
      [threadId]: !prev[threadId],
    }));
  }, []);

  const handleUpdateDraftText = useCallback((threadId: string, content: string) => {
    setDraftOverrides((prev) => ({
      ...prev,
      [threadId]: { content, editedByHuman: true },
    }));
  }, []);

  const handleUpdateCopilotDraftText = useCallback((threadId: string, content: string) => {
    setCopilotDraftTexts((prev) => ({
      ...prev,
      [threadId]: content,
    }));
  }, []);

  const handleCopyCopilotDraft = useCallback(
    async (text: string) => {
      try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          await navigator.clipboard.writeText(text);
        }
        showToast("已复制合规文案到剪贴板", "ok");
      } catch {
        showToast("已选中合规文案，请手动复制", "warn");
      }
    },
    [showToast],
  );

  const handleConfirmPrimary = useCallback(
    async (threadId: string) => {
      if (confirmingThreadId === threadId) {
        return;
      }
      const override = draftOverrides[threadId];
      const editedContent = override?.editedByHuman ? override.content : null;

      setConfirmingThreadId(threadId);
      try {
        const res = await confirmWorkspaceThread(threadId, editedContent);
        if (res.status === 401) {
          forceLogoutWithNotice();
          return;
        }
        if (!res.ok || !res.data) {
          showToast(res.errorDetail ?? "确认发送失败，请重试", "danger");
          return;
        }

        const confirmedDetail = res.data;
        setDraftOverrides((prev) => {
          const next = { ...prev };
          delete next[threadId];
          return next;
        });
        if (activeThreadIdRef.current === threadId) {
          activeThreadRef.current = confirmedDetail;
          setActiveThreadId(confirmedDetail.id);
          setActiveThread(confirmedDetail);
        }
        await refreshThreadLists(searchQueryRef.current);
        showToast("已确认发出并完成存证留痕", "ok");
      } finally {
        setConfirmingThreadId(null);
      }
    },
    [confirmingThreadId, draftOverrides, forceLogoutWithNotice, refreshThreadLists, showToast],
  );

  const handleResolveConfirmCard = useCallback(
    async (threadId: string, confirm: WorkspaceActionConfirm) => {
      if (resolvingConfirmId !== null) {
        return;
      }
      setResolvingConfirmId(confirm.id);
      try {
        const res = await confirmThreadAction(threadId, confirm.id);
        if (res.status === 401) {
          forceLogoutWithNotice();
          return;
        }
        if (!res.ok || !res.data) {
          showToast(res.errorDetail ?? "执行确认操作失败，请重试", "danger");
          if (activeThreadIdRef.current === threadId) {
            await loadThreadDetail(threadId);
          }
          return;
        }

        const updatedDetail = res.data;
        setDraftOverrides((prev) => {
          const next = { ...prev };
          delete next[threadId];
          return next;
        });
        if (activeThreadIdRef.current === threadId) {
          activeThreadRef.current = updatedDetail;
          setActiveThreadId(updatedDetail.id);
          setActiveThread(updatedDetail);
        }
        await refreshThreadLists(searchQueryRef.current);

        const defaultConfirmToasts: Record<string, string> = {
          escalate: "已升级转交风控审核员，当前工作会话切换为只读跟进",
          takeover: "已确认转为人工接管",
          amend: "已追加发出更正说明并完成存证留痕",
        };
        const successText =
          confirm.success_message ??
          defaultConfirmToasts[confirm.kind] ??
          "已完成确认操作并完成存证留痕";
        showToast(successText, "ok");
      } finally {
        setResolvingConfirmId(null);
      }
    },
    [forceLogoutWithNotice, loadThreadDetail, refreshThreadLists, resolvingConfirmId, showToast],
  );

  const handleStopStreaming = useCallback(async () => {
    const targetId = activeThreadIdRef.current;
    if (!targetId) {
      // 懒创建尚未返回 thread_created 时仅中止本地发起连接
      const lazyController = abortControllersRef.current[LAZY_RUN_KEY];
      delete abortControllersRef.current[LAZY_RUN_KEY];
      lazyController?.abort();
      clearRunState(LAZY_RUN_KEY);
      showToast("已停止生成", "warn");
      return;
    }
    if (stoppingThreadIdsRef.current.has(targetId)) {
      return;
    }
    stoppingThreadIdsRef.current.add(targetId);

    const controller = abortControllersRef.current[targetId];
    delete abortControllersRef.current[targetId];
    controller?.abort();

    try {
      const res = await stopThreadRun(targetId);
      if (res.status === 401) {
        forceLogoutWithNotice();
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "停止生成失败，请刷新确认", "danger");
        await loadThreadDetail(targetId);
        return;
      }
      const resultDetail = res.data;
      if (resultDetail.run_status === "stopping") {
        // 宿主存活但超 10s 仍在收尾：进入「正在停止…」过渡态并重连等待终态
        setBackgroundRunning(targetId, true, "stopping");
        updateRunState(targetId, (prev) => ({
          ...(prev ?? {
            isRunning: true,
            steps: [],
            startedAt: Date.now(),
            elapsedSeconds: 0,
            streamingText: "",
            hasDeltaStarted: false,
          }),
          isRunning: true,
          isStopping: true,
        }));
        if (activeThreadIdRef.current === resultDetail.id) {
          activeThreadRef.current = resultDetail;
          setActiveThread(resultDetail);
        }
        void refreshThreadLists(searchQueryRef.current);
        showToast("正在停止…，正在等待后台收尾", "warn");
        attachReconnectStream(targetId, { serverStopping: true });
        return;
      }
      clearRunState(targetId);
      setBackgroundRunning(targetId, false, "idle");
      if (activeThreadIdRef.current === resultDetail.id) {
        activeThreadRef.current = resultDetail;
        setActiveThread(resultDetail);
      }
      void refreshThreadLists(searchQueryRef.current);
      showToast("已停止生成", "warn");
    } finally {
      stoppingThreadIdsRef.current.delete(targetId);
    }
  }, [
    attachReconnectStream,
    clearRunState,
    forceLogoutWithNotice,
    loadThreadDetail,
    refreshThreadLists,
    setBackgroundRunning,
    showToast,
    updateRunState,
  ]);

  const handleSendMessage = useCallback(
    async (threadId: string | null, text: string) => {
      const trimmed = text.trim();
      if (!trimmed) {
        return;
      }

      const isLazyNewChat = threadId === null;
      const initialKey = isLazyNewChat ? LAZY_RUN_KEY : threadId;
      if (runStatesRef.current[initialKey]?.isRunning) {
        return;
      }

      if (!isLazyNewChat) {
        if (!activeThreadRef.current || activeThreadRef.current.id !== threadId) {
          return;
        }
        if (activeThreadRef.current.read_only_reason) {
          showToast(activeThreadRef.current.read_only_reason, "warn");
          return;
        }
      }

      const nowIso = new Date().toISOString();
      const optimisticUserMsg: WorkThreadMessageView = {
        id: `tmp-user-${Date.now()}`,
        sender: "user" as const,
        sender_name: currentStaff?.display_name ?? "我",
        timestamp: "刚刚",
        text: trimmed,
        fact_summary_card: null,
        action_confirm: null,
        created_at: nowIso,
      };

      const isCopilot = isLazyNewChat || activeThreadRef.current?.category === "Copilot";
      const previousThreadTitle = isLazyNewChat ? "" : (activeThreadRef.current?.title ?? "").trim();
      const shouldSyncAutoTitle =
        isLazyNewChat ||
        (isCopilot && (previousThreadTitle === "" || previousThreadTitle === "新对话"));
      const previousDraftContent = isLazyNewChat
        ? null
        : (activeThreadRef.current?.draft?.content ?? null);

      const controller = new AbortController();
      abortControllersRef.current[initialKey] = controller;
      let currentKey = initialKey;
      const startedAt = Date.now();

      updateRunState(currentKey, () => ({
        isRunning: true,
        steps: upsertStepIntoList(
          [],
          isCopilot
            ? "正在只读检索业务记录与合规口径…"
            : "正在处理你的指令并复检合规边界…",
          {
            stepId: "init",
            status: "running",
            kind: "thinking",
          },
        ),
        startedAt,
        elapsedSeconds: 0,
        streamingText: "",
        hasDeltaStarted: false,
        optimisticUserMessage: isLazyNewChat ? optimisticUserMsg : null,
      }));

      if (!isLazyNewChat) {
        setBackgroundRunning(threadId, true);
        setActiveThread((prev) =>
          prev && prev.id === threadId
            ? {
                ...prev,
                is_running: true,
                messages: [...(prev.messages ?? []), optimisticUserMsg],
              }
            : prev,
        );
      }

      const streamOutcome: {
        unauthorized: boolean;
        error: string | null;
        thread: WorkThreadDetail | null;
        copilotDraft: CopilotDraftPayload | null;
        createdThreadId: string | null;
      } = {
        unauthorized: false,
        error: null,
        thread: null,
        copilotDraft: null,
        createdThreadId: null,
      };

      const handleEventId = (eventId: string) => {
        if (controller.signal.aborted) return;
        updateRunState(currentKey, (prev) => {
          if (!prev) {
            return {
              isRunning: true,
              lastEventId: eventId,
              steps: [],
              startedAt,
              elapsedSeconds: 0,
              streamingText: "",
              hasDeltaStarted: false,
            };
          }
          if (prev.lastEventId === eventId) {
            return prev;
          }
          return { ...prev, lastEventId: eventId };
        });
      };

      const handleProgress = (stepText: string, meta?: ProgressMeta) => {
        if (controller.signal.aborted) return;
        updateRunState(currentKey, (prev) => {
          const base = prev ?? {
            isRunning: true,
            steps: [],
            startedAt,
            elapsedSeconds: 0,
            streamingText: "",
            hasDeltaStarted: false,
          };
          return {
            ...base,
            isRunning: true,
            steps: upsertStepIntoList(base.steps, stepText, meta),
          };
        });
      };

      const handleDelta = (chunk: string) => {
        if (controller.signal.aborted) return;
        updateRunState(currentKey, (prev) => {
          const base = prev ?? {
            isRunning: true,
            steps: [],
            startedAt,
            elapsedSeconds: 0,
            streamingText: "",
            hasDeltaStarted: false,
          };
          return {
            ...base,
            isRunning: true,
            hasDeltaStarted: true,
            steps: markStepsDoneInList(base.steps),
            streamingText: `${base.streamingText}${chunk}`,
          };
        });
      };

      const applyCompleted = (
        finalThread: WorkThreadDetail,
        nextDraft: CopilotDraftPayload | null,
      ) => {
        const resolvedId = finalThread.id;
        const aiMessages = (finalThread.messages ?? []).filter((m) => m.sender === "ai");
        const finalAiMsg = aiMessages[aiMessages.length - 1] ?? null;
        const runSnapshot = runStatesRef.current[currentKey];
        const finalElapsed = runSnapshot ? (Date.now() - runSnapshot.startedAt) / 1000 : 0;
        const finalSteps = (runSnapshot?.steps ?? []).map((s) => ({
          ...s,
          status: "done" as const,
        }));
        if (finalAiMsg && finalSteps.length > 0 && !finalAiMsg.trace) {
          setCompletedTracesByMsgId((prev) => ({
            ...prev,
            [finalAiMsg.id]: { steps: finalSteps, elapsedSeconds: finalElapsed },
          }));
        }
        clearRunState(currentKey);
        if (resolvedId !== currentKey) {
          clearRunState(resolvedId);
        }
        setBackgroundRunning(resolvedId, false);
        if (activeThreadIdRef.current === resolvedId || activeThreadIdRef.current === null) {
          activeThreadIdRef.current = resolvedId;
          activeThreadRef.current = finalThread;
          setActiveThreadId(resolvedId);
          setActiveThread(finalThread);
        }
        if (isCopilot) {
          setCopilotDrafts((prev) => ({
            ...prev,
            [resolvedId]: nextDraft,
          }));
          if (nextDraft) {
            setCopilotDraftTexts((prev) => ({
              ...prev,
              [resolvedId]: nextDraft.rewritten_text,
            }));
          }
        } else if (
          finalThread.draft &&
          finalThread.draft.content !== previousDraftContent
        ) {
          setDraftOverrides((prev) => {
            const next = { ...prev };
            delete next[resolvedId];
            return next;
          });
        }
        void refreshThreadLists(searchQueryRef.current);
        if (
          shouldSyncAutoTitle &&
          !finalThread.title_locked &&
          !finalThread.custom_title
        ) {
          scheduleAutoTitleSync(resolvedId, finalThread.title);
        }
      };

      try {
        if (isLazyNewChat) {
          await streamNewThreadMessage(trimmed, {
            signal: controller.signal,
            onUnauthorized: () => {
              streamOutcome.unauthorized = true;
            },
            onThreadCreated: ({ threadId: newId, title }) => {
              streamOutcome.createdThreadId = newId;
              // 将懒创建运行态与 AbortController 迁移至真实 thread_id
              if (abortControllersRef.current[LAZY_RUN_KEY] === controller) {
                delete abortControllersRef.current[LAZY_RUN_KEY];
                abortControllersRef.current[newId] = controller;
              }
              const oldLazyState = runStatesRef.current[LAZY_RUN_KEY];
              clearRunState(LAZY_RUN_KEY);
              if (!controller.signal.aborted) {
                updateRunState(newId, () => ({
                  ...(oldLazyState ?? {
                    isRunning: true,
                    steps: [],
                    startedAt,
                    elapsedSeconds: 0,
                    streamingText: "",
                    hasDeltaStarted: false,
                  }),
                  isRunning: true,
                  optimisticUserMessage: null,
                }));
              }
              currentKey = newId;
              setBackgroundRunning(newId, true);

              if (!controller.signal.aborted && activeThreadIdRef.current === null) {
                activeThreadIdRef.current = newId;
                setActiveThreadId(newId);
                replaceThreadUrl(newId);
              }
              const stubSummary: WorkThreadSummary = {
                id: newId,
                category: "Copilot",
                entity_type: null,
                entity_id: null,
                assigned_role:
                  currentStaff?.role === "CaseSpecialist" ||
                  currentStaff?.role === "ComplianceReviewer"
                    ? currentStaff.role
                    : null,
                title,
                subtitle: "正在生成回复…",
                status: "chatting",
                risk_level: "neutral",
                risk_label: "对话中",
                updated_at: new Date().toISOString(),
                updated_at_label: "刚刚",
                custom_title: null,
                title_locked: false,
                is_pinned: false,
                pinned_at: null,
                is_archived: false,
                archived_at: null,
                is_running: true,
                run_status: "running",
                match_snippet: null,
                uncovered_scope_warning: false,
              };
              setRecentThreads((prev) =>
                prev.some((item) => item.id === newId) ? prev : [stubSummary, ...prev],
              );
            },
            onEventId: handleEventId,
            onProgress: handleProgress,
            onDelta: handleDelta,
            onDone: (updatedThread, nextDraft) => {
              streamOutcome.thread = updatedThread;
              streamOutcome.copilotDraft = nextDraft;
            },
            onError: (msg) => {
              streamOutcome.error = msg;
            },
          });

          if (streamOutcome.unauthorized) {
            forceLogoutWithNotice();
            return;
          }
          if (!streamOutcome.thread) {
            if (!controller.signal.aborted) {
              clearRunState(currentKey);
              if (streamOutcome.createdThreadId) {
                setBackgroundRunning(streamOutcome.createdThreadId, false);
                await loadThreadDetail(streamOutcome.createdThreadId);
              }
              showToast(streamOutcome.error ?? "发送对话失败，请稍后重试", "danger");
            }
            return;
          }

          if (!controller.signal.aborted) {
            applyCompleted(streamOutcome.thread, streamOutcome.copilotDraft);
          }
          return;
        }

        if (isCopilot) {
          await streamCopilotMessage(threadId, trimmed, {
            signal: controller.signal,
            onUnauthorized: () => {
              streamOutcome.unauthorized = true;
            },
            onEventId: handleEventId,
            onProgress: handleProgress,
            onDelta: handleDelta,
            onDone: (updatedThread, nextDraft) => {
              streamOutcome.thread = updatedThread;
              streamOutcome.copilotDraft = nextDraft;
            },
            onError: (msg) => {
              streamOutcome.error = msg;
            },
          });

          if (streamOutcome.unauthorized) {
            forceLogoutWithNotice();
            return;
          }
          if (!streamOutcome.thread) {
            if (!controller.signal.aborted) {
              if (runStatesRef.current[threadId]?.lastEventId) {
                // 网络闪断但已有有效游标：保留快照并自动重连增量续流
                releaseStreamController(threadId, controller);
                attachReconnectStream(threadId, { retryAttempt: 0 });
                return;
              }
              clearRunState(threadId);
              setBackgroundRunning(threadId, false);
              showToast(streamOutcome.error ?? "发送对话失败，请稍后重试", "danger");
              await loadThreadDetail(threadId);
            }
            return;
          }

          if (!controller.signal.aborted) {
            applyCompleted(streamOutcome.thread, streamOutcome.copilotDraft);
          }
          return;
        }

        await streamThreadMessage(threadId, trimmed, {
          signal: controller.signal,
          onUnauthorized: () => {
            streamOutcome.unauthorized = true;
          },
          onEventId: handleEventId,
          onProgress: handleProgress,
          onDelta: handleDelta,
          onDone: (updatedThread) => {
            streamOutcome.thread = updatedThread;
          },
          onError: (msg) => {
            streamOutcome.error = msg;
          },
        });

        if (streamOutcome.unauthorized) {
          forceLogoutWithNotice();
          return;
        }
        if (!streamOutcome.thread) {
          if (!controller.signal.aborted) {
            if (runStatesRef.current[threadId]?.lastEventId) {
              releaseStreamController(threadId, controller);
              attachReconnectStream(threadId, { retryAttempt: 0 });
              return;
            }
            clearRunState(threadId);
            setBackgroundRunning(threadId, false);
            showToast(streamOutcome.error ?? "处理指令失败，请稍后重试", "danger");
            await loadThreadDetail(threadId);
          }
          return;
        }

        if (!controller.signal.aborted) {
          applyCompleted(streamOutcome.thread, null);
        }
      } finally {
        if (abortControllersRef.current[currentKey] === controller) {
          delete abortControllersRef.current[currentKey];
        }
        if (abortControllersRef.current[initialKey] === controller) {
          delete abortControllersRef.current[initialKey];
        }
        if (!controller.signal.aborted && !streamOutcome.thread) {
          if (!runStatesRef.current[currentKey]?.lastEventId) {
            clearRunState(currentKey);
          }
        } else if (!controller.signal.aborted) {
          clearRunState(currentKey);
        } else if (currentKey === LAZY_RUN_KEY) {
          clearRunState(currentKey);
        }
      }
    },
    [
      attachReconnectStream,
      clearRunState,
      forceLogoutWithNotice,
      currentStaff?.display_name,
      currentStaff?.role,
      loadThreadDetail,
      refreshThreadLists,
      releaseStreamController,
      scheduleAutoTitleSync,
      setBackgroundRunning,
      showToast,
      updateRunState,
    ],
  );

  const handleLogout = useCallback(async () => {
    resetWorkspaceClientState();
    await logoutStaff();
    setCurrentStaff(null);
    setLoginNotice(null);
    setViewMode("workspace");
    replaceThreadUrl(null);
  }, [resetWorkspaceClientState]);

  const handleOpenAdmin = useCallback(() => {
    const profile = currentStaffRef.current;
    if (!profile || !hasAdminPermission(profile)) {
      showToast("无权访问权限与组织管理中心", "warn");
      return;
    }
    const targetSection = resolveDefaultAdminSection(profile);
    detailSeqRef.current += 1;
    detachLocalStreams(true);
    setSearchModalOpen(false);
    setAdminSection(targetSection);
    setViewMode("admin");
    pushAdminUrl(targetSection);
  }, [detachLocalStreams, showToast]);

  const handleChangeAdminSection = useCallback((nextSection: AdminSection) => {
    setAdminSection(nextSection);
    pushAdminUrl(nextSection);
  }, []);

  const handleBackToWorkspace = useCallback(() => {
    setViewMode("workspace");
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    pushThreadUrl(null);
  }, []);

  const handleCloseSearchModal = useCallback(() => {
    setSearchModalOpen(false);
  }, []);

  const searchModalFallbackThreads = useMemo(
    () => [...pinnedThreads, ...pendingThreads, ...recentThreads],
    [pinnedThreads, pendingThreads, recentThreads],
  );

  if (staffChecking) {
    return (
      <div className="staff-login-page">
        <div className="ws-loading-muted">正在验证登录状态...</div>
      </div>
    );
  }

  if (!currentStaff) {
    return (
      <StaffLoginPage
        notice={loginNotice}
        onAuthenticated={(profile) => {
          setLoginNotice(null);
          setCurrentStaff(profile);
          setActiveThreadId(null);
          setActiveThread(null);
        }}
      />
    );
  }

  if (currentStaff.must_change_password) {
    return (
      <ForceChangePasswordPage
        staff={currentStaff}
        onPasswordChanged={(updatedProfile) => {
          setCurrentStaff(updatedProfile);
          showToast("密码已修改，欢迎进入系统", "ok");
        }}
        onLogout={() => void handleLogout()}
      />
    );
  }

  if (viewMode === "admin" && hasAdminPermission(currentStaff)) {
    return (
      <>
        <AdminCenter
          staff={currentStaff}
          section={adminSection}
          onChangeSection={handleChangeAdminSection}
          onBackToWorkspace={handleBackToWorkspace}
          onLogout={() => void handleLogout()}
          onNotify={(text, tone = "ok") => showToast(text, tone)}
        />
        {toast && (
          <div
            key={toast.id}
            role="status"
            data-testid="workspace-toast"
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
        )}
      </>
    );
  }

  const activeDraftOverride = activeThread ? (draftOverrides[activeThread.id] ?? null) : null;
  const activeCopilotDraft = activeThread
    ? copilotDrafts[activeThread.id] !== undefined
      ? copilotDrafts[activeThread.id]
      : (activeThread.copilot_draft ?? null)
    : null;
  const activeCopilotDraftText = activeThread
    ? copilotDraftTexts[activeThread.id]
    : undefined;
  const evidenceExpanded = activeThread ? Boolean(expandedEvidenceIds[activeThread.id]) : false;
  const activeRunKey = activeThreadId ?? LAZY_RUN_KEY;
  const activeRunState = runStatesByThreadId[activeRunKey] ?? null;
  const runningThreadIdSet = new Set<string>(backgroundRunningIds);
  const stoppingThreadIdSet = new Set<string>();
  for (const [tid, state] of Object.entries(runStatesByThreadId)) {
    if (state.isRunning && tid !== LAZY_RUN_KEY) {
      runningThreadIdSet.add(tid);
      if (state.isStopping) {
        stoppingThreadIdSet.add(tid);
      }
    }
  }
  for (const row of [...pendingThreads, ...pinnedThreads, ...recentThreads, ...archivedThreads]) {
    if (row.run_status === "stopping") {
      runningThreadIdSet.add(row.id);
      stoppingThreadIdSet.add(row.id);
    }
  }
  if (activeThread?.run_status === "stopping") {
    runningThreadIdSet.add(activeThread.id);
    stoppingThreadIdSet.add(activeThread.id);
  }

  const pinnedIdSet = new Set(
    [...pinnedThreads, ...pendingThreads, ...recentThreads]
      .filter((item) => item.is_pinned)
      .map((item) => item.id),
  );
  const unpinnedPendingCount = pendingThreads.filter(
    (item) => !item.is_pinned && !pinnedIdSet.has(item.id),
  ).length;

  return (
    <div className="ws-root">
      <div className="ws-shell">
        <WorkspaceSidebar
          staff={currentStaff}
          sidebarView={sidebarView}
          pendingThreads={pendingThreads}
          pinnedThreads={pinnedThreads}
          recentThreads={recentThreads}
          archivedThreads={archivedThreads}
          hasMore={sidebarView === "archived" ? archivedHasMore : activeHasMore}
          loadingMore={loadingMoreThreads}
          activeThreadId={activeThreadId}
          runningThreadIds={runningThreadIdSet}
          stoppingThreadIds={stoppingThreadIdSet}
          searchQuery={searchQuery}
          sidebarOpenMobile={sidebarOpenMobile}
          sidebarCollapsedDesktop={sidebarCollapsedDesktop}
          creatingChat={false}
          onSearchChange={setSearchQuery}
          onOpenSearchModal={() => setSearchModalOpen(true)}
          onChangeView={(nextView) => {
            setSidebarView(nextView);
            void refreshThreadLists(searchQuery, nextView);
          }}
          onLoadMore={() => void handleLoadMoreThreads()}
          onToggleCollapseDesktop={() => setSidebarCollapsedDesktop((prev) => !prev)}
          onSelectThread={handleSelectThread}
          onRenameThread={(item, title) => void handleRenameThread(item, title)}
          onTogglePin={(item) => void handleTogglePin(item)}
          onRequestArchive={handleRequestArchive}
          onRequestDelete={handleRequestDelete}
          onStartNewChat={handleStartNewChat}
          onCloseMobile={() => setSidebarOpenMobile(false)}
          onOpenAdmin={handleOpenAdmin}
          onLogout={() => void handleLogout()}
        />

        <WorkspaceCanvas
          activeThread={activeThread}
          loadingThread={loadingThread}
          confirmingDraft={Boolean(activeThread && confirmingThreadId === activeThread.id)}
          resolvingConfirmId={resolvingConfirmId}
          pendingCount={unpinnedPendingCount}
          evidenceExpanded={evidenceExpanded}
          draftOverride={activeDraftOverride}
          copilotDraft={activeCopilotDraft}
          copilotDraftText={activeCopilotDraftText}
          streamingReplyText={activeRunState?.streamingText ?? ""}
          activeTraceSteps={activeRunState?.steps ?? []}
          traceElapsedSeconds={activeRunState?.elapsedSeconds ?? 0}
          hasDeltaStarted={Boolean(activeRunState?.hasDeltaStarted)}
          completedTracesByMsgId={completedTracesByMsgId}
          sendingMessage={Boolean(activeRunState?.isRunning)}
          isStopping={Boolean(
            activeRunState?.isStopping || activeThread?.run_status === "stopping",
          )}
          pendingDraftMessage={
            activeThreadId === null ? (activeRunState?.optimisticUserMessage ?? null) : null
          }
          onStopStreaming={() => void handleStopStreaming()}
          onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          onToggleEvidence={handleToggleEvidence}
          onUpdateDraftText={handleUpdateDraftText}
          onUpdateCopilotDraftText={handleUpdateCopilotDraftText}
          onCopyCopilotDraft={(text) => void handleCopyCopilotDraft(text)}
          onConfirmPrimary={(threadId) => void handleConfirmPrimary(threadId)}
          onResolveConfirmCard={(threadId, confirm) =>
            void handleResolveConfirmCard(threadId, confirm)
          }
          onSendMessage={(threadId, text) => void handleSendMessage(threadId, text)}
        />
      </div>

      <ThreadSearchModal
        open={searchModalOpen}
        initialQuery={searchQuery}
        fallbackThreads={searchModalFallbackThreads}
        onClose={handleCloseSearchModal}
        onSelectThread={handleSelectThread}
        onUnauthorized={forceLogoutWithNotice}
      />

      {pendingConfirmAction && (
        <div
          className="ws-modal-backdrop"
          role="dialog"
          aria-modal="true"
          data-testid="thread-action-confirm-modal"
          onClick={() => setPendingConfirmAction(null)}
        >
          <div
            className="ws-confirm-modal"
            onClick={(e) => e.stopPropagation()}
          >
            <h2>
              {pendingConfirmAction.kind === "archive"
                ? "确认归档待处理会话？"
                : "确认删除待处理会话？"}
            </h2>
            <p>
              「{pendingConfirmAction.thread.title}」当前仍处于待你确认状态。
              {pendingConfirmAction.kind === "archive"
                ? "归档仅影响你的个人侧栏视图，不会影响同事或底层业务与合规记录；若收到新的外部跟进事件，系统将自动唤醒回待你确认区。"
                : "删除仅在你的个人侧栏隐藏该会话（5 秒内可撤销），不会影响同事或底层业务与合规记录；若收到新的外部跟进事件，系统将自动唤醒回待你确认区。"}
            </p>
            <div className="ws-confirm-modal-actions">
              <button
                type="button"
                className="ws-btn-secondary"
                data-testid="thread-action-confirm-cancel"
                onClick={() => setPendingConfirmAction(null)}
              >
                取消
              </button>
              <button
                type="button"
                className={`ws-btn-primary ${
                  pendingConfirmAction.kind === "delete" ? "is-danger" : ""
                }`}
                data-testid="thread-action-confirm-submit"
                onClick={() => {
                  const action = pendingConfirmAction;
                  setPendingConfirmAction(null);
                  if (action.kind === "archive") {
                    void executeArchive(action.thread);
                  } else {
                    void executeDelete(action.thread);
                  }
                }}
              >
                {pendingConfirmAction.kind === "archive" ? "确认归档" : "确认删除"}
              </button>
            </div>
          </div>
        </div>
      )}

      {toast && (
        <div
          key={toast.id}
          role="status"
          data-testid="workspace-toast"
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
          {toast.actionLabel && toast.onAction && (
            <button
              type="button"
              className="toast-action-btn"
              data-testid="workspace-toast-undo-btn"
              onClick={() => {
                const cb = toast.onAction;
                if (toastTimerRef.current !== null) {
                  window.clearTimeout(toastTimerRef.current);
                  toastTimerRef.current = null;
                }
                setToast(null);
                cb?.();
              }}
            >
              {toast.actionLabel}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
