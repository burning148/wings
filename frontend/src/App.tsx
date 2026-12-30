import type { ActionEdits } from "./components/ledgerProposal";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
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
import type { CopilotDraftPayload } from "./api/copilot";
import type { AgentTraceStep } from "./api/sse";
import {
  confirmThreadAction,
  confirmWorkspaceThread,
  fetchWorkspaceThreadDetail,
  fetchWorkspaceThreads,
  updateThreadViewState,
  type ThreadListView,
  type WorkThreadDetail,
  type WorkThreadMessageView,
  type WorkThreadSummary,
  type ResolveThreadActionRequest,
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
import { WorkThreadRuns } from "./workspace/threadRuns";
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

  const [threadRuns] = useState(() => new WorkThreadRuns());
  const runViews = useSyncExternalStore(threadRuns.subscribe, threadRuns.getSnapshot);
  const activeRun = threadRuns.activeView(runViews, activeThreadId);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  useEffect(() => {
    const startedAt = activeRun?.startedAt;
    if (startedAt === undefined) return;
    const tick = () => setElapsedSeconds(Math.max(0, (Date.now() - startedAt) / 1000));
    tick();
    const timer = window.setInterval(tick, 100);
    return () => window.clearInterval(timer);
  }, [activeRun?.startedAt]);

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

  const sidebarViewRef = useRef<ThreadListView>(sidebarView);
  sidebarViewRef.current = sidebarView;
  const listReqSeqRef = useRef(0);
  const loadingMoreRef = useRef(false);

  // 清空员工工作区的全部客户端状态，供主动登出与 401 强制登出共用
  const resetWorkspaceClientState = useCallback(() => {
    detailSeqRef.current += 1;
    listReqSeqRef.current += 1;
    threadRuns.clearAccount();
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
  }, [clearAutoTitleTimers, threadRuns]);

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
      threadRuns.reconcileList([...res.data.pending, ...(res.data.pinned ?? []), ...res.data.recent]);
      return res.data;
    },
    [forceLogoutWithNotice, showToast, threadRuns],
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

  const loadThreadDetail = useCallback(
    async (threadId: string) => {
      const seq = ++detailSeqRef.current;
      threadRuns.viewThread(threadId);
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
          threadRuns.open(detail);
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
        threadRuns.viewThread(null);
        replaceThreadUrl(null);
      } finally {
        if (seq === detailSeqRef.current) {
          setLoadingThread(false);
        }
      }
    },
    [forceLogoutWithNotice, showToast, threadRuns],
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      const profile = await fetchCurrentStaff();
      if (!active) return;
      if (!profile) threadRuns.clearAccount();
      setCurrentStaff(profile);
      setStaffChecking(false);
    })();
    return () => {
      active = false;
      threadRuns.reset();
      clearAutoTitleTimers();
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, [clearAutoTitleTimers, threadRuns]);

  const sidebarRows = [...pendingThreads, ...pinnedThreads, ...recentThreads, ...archivedThreads];
  const hasDetachedRun = [...runViews.values()].some((run) => run.phase === "detached") ||
    sidebarRows.some((row) => row.id !== activeThreadId && row.is_running && !runViews.has(row.id));

  useEffect(() => {
    if (!currentStaff || currentStaff.must_change_password || viewMode !== "workspace" || !hasDetachedRun) return;
    const timer = window.setInterval(() => {
      void refreshThreadLists(searchQueryRef.current);
    }, 1200);
    return () => window.clearInterval(timer);
  }, [currentStaff, hasDetachedRun, refreshThreadLists, viewMode]);

  const applyRouteForStaff = useCallback(
    (profile: StaffAccountProfile, options?: { replace?: boolean }) => {
      if (profile.must_change_password) {
        return;
      }
      threadRuns.setAccount(profile.id);
      const route = parseAppRoute(window.location.pathname);
      const canAdmin = hasAdminPermission(profile);
      const canWorkspace = hasWorkspacePermission(profile);

      if (route.kind === "admin") {
        if (!canAdmin) {
          detailSeqRef.current += 1;
          threadRuns.viewThread(null);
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
        threadRuns.viewThread(undefined);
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
        threadRuns.viewThread(undefined);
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
        threadRuns.viewThread(null);
        setLoadingThread(false);
        activeThreadIdRef.current = null;
        activeThreadRef.current = null;
        setActiveThreadId(null);
        setActiveThread(null);
      }
    },
    [loadThreadDetail, showToast, threadRuns],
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
    threadRuns.viewThread(null);
    setLoadingThread(false);
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    pushThreadUrl(null);
  }, [threadRuns]);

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
    async (threadId: string, actionEdits: ActionEdits, note: string) => {
      if (confirmingThreadId === threadId) {
        return;
      }
      const override = draftOverrides[threadId];
      const editedContent = override?.editedByHuman ? override.content : null;

      setConfirmingThreadId(threadId);
      try {
        const res = await confirmWorkspaceThread(threadId, editedContent, note, actionEdits);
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
    async (
      threadId: string,
      confirm: WorkspaceActionConfirm,
      payload?: ResolveThreadActionRequest,
    ) => {
      if (resolvingConfirmId !== null) {
        return;
      }
      setResolvingConfirmId(confirm.id);
      try {
        const res = await confirmThreadAction(threadId, confirm.id, payload);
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
          takeover: "已确认转为人工接管",
          amend: "已追加发出更正说明并完成存证留痕",
        };
        const successText =
          confirm.success_message ??
          (payload?.action === "reject" ? "已拒绝拟议动作" : undefined) ??
          (payload?.action === "cancel" ? "已取消拟议动作" : undefined) ??
          defaultConfirmToasts[confirm.kind] ??
          "已完成确认操作并完成存证留痕";
        showToast(successText, "ok");
      } finally {
        setResolvingConfirmId(null);
      }
    },
    [forceLogoutWithNotice, loadThreadDetail, refreshThreadLists, resolvingConfirmId, showToast],
  );

  useEffect(() => threadRuns.observe((update) => {
    if (update.type === "unauthorized") {
      forceLogoutWithNotice();
      return;
    }
    if (update.type === "warning") {
      showToast(update.message, "warn");
      if (update.refresh) void refreshThreadLists(searchQueryRef.current);
      return;
    }
    if (update.type === "created") {
      const { threadId: newId, title, focused } = update;
      if (focused) {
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
          currentStaffRef.current?.roles?.includes("Operator") ||
          currentStaffRef.current?.role === "Operator"
            ? "Operator"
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
      return;
    }

    const { thread } = update;
    const previous = activeThreadRef.current;
    if (activeThreadIdRef.current === thread.id) {
      activeThreadRef.current = thread;
      setActiveThread(thread);
    }
    if (update.type === "detail") return;
    const settled = (row: WorkThreadSummary) => row.id === thread.id
      ? { ...row, is_running: thread.is_running, run_status: thread.run_status }
      : row;
    setPendingThreads((rows) => rows.map(settled));
    setPinnedThreads((rows) => rows.map(settled));
    setRecentThreads((rows) => rows.map(settled));
    setArchivedThreads((rows) => rows.map(settled));
    const lastAi = thread.messages?.filter((message) => message.sender === "ai").at(-1);
    if (lastAi && !lastAi.trace && update.trace.steps.length > 0 && update.sent &&
        (!update.reason || update.reason === "completed")) {
      setCompletedTracesByMsgId((prev) => ({ ...prev, [lastAi.id]: update.trace }));
    }
    if (thread.category === "Copilot" && update.draft !== undefined) {
      const draft = update.draft;
      setCopilotDrafts((prev) => ({ ...prev, [thread.id]: draft }));
      if (draft) setCopilotDraftTexts((prev) => ({ ...prev, [thread.id]: draft.rewritten_text }));
    }
    if (thread.draft && previous?.id === thread.id && thread.draft.content !== previous.draft?.content) {
      setDraftOverrides((prev) => {
        const next = { ...prev };
        delete next[thread.id];
        return next;
      });
    }
    const previousTitle = previous?.id === thread.id ? previous.title.trim() : undefined;
    if ((update.created || (update.sent && (previousTitle === "" || previousTitle === "新对话"))) &&
        thread.category === "Copilot" && !thread.title_locked && !thread.custom_title) {
      scheduleAutoTitleSync(thread.id, thread.title);
    }
    const notice = getTraceFinishReasonMeta(update.reason).toastText;
    if (notice || update.reason === "stopped") showToast(notice ?? "已停止生成", "warn");
    void refreshThreadLists(searchQueryRef.current);
  }), [forceLogoutWithNotice, refreshThreadLists, scheduleAutoTitleSync, showToast, threadRuns]);

  const handleSendMessage = useCallback((threadId: string | null, text: string) => {
    const trimmed = text.trim();
    const detail = activeThreadRef.current;
    if (!trimmed || (threadId !== null && detail?.id !== threadId)) return;
    if (detail?.read_only_reason) {
      showToast(detail.read_only_reason, "warn");
      return;
    }
    const optimisticMessage: WorkThreadMessageView = {
      id: `tmp-user-${Date.now()}`,
      sender: "user",
      sender_name: currentStaffRef.current?.display_name ?? "我",
      timestamp: "刚刚",
      text: trimmed,
      fact_summary_card: null,
      action_confirm: null,
      created_at: new Date().toISOString(),
    };
    if (threadRuns.send(threadId, detail?.category ?? "Copilot", optimisticMessage) && threadId !== null) {
      setActiveThread((prev) => prev?.id === threadId
        ? { ...prev, messages: [...(prev.messages ?? []), optimisticMessage] }
        : prev);
    }
  }, [showToast, threadRuns]);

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
    threadRuns.viewThread(undefined);
    setSearchModalOpen(false);
    setAdminSection(targetSection);
    setViewMode("admin");
    pushAdminUrl(targetSection);
  }, [showToast, threadRuns]);

  const handleChangeAdminSection = useCallback((nextSection: AdminSection) => {
    setAdminSection(nextSection);
    pushAdminUrl(nextSection);
  }, []);

  const handleBackToWorkspace = useCallback(() => {
    threadRuns.viewThread(null);
    setViewMode("workspace");
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    pushThreadUrl(null);
  }, [threadRuns]);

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
  const runningThreadIdSet = new Set<string>();
  const stoppingThreadIdSet = new Set<string>();
  for (const row of sidebarRows) {
    const run = runViews.get(row.id);
    if (row.is_running || run) runningThreadIdSet.add(row.id);
    if (row.run_status === "stopping" || run?.stopping) stoppingThreadIdSet.add(row.id);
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
          streamingReplyText={activeRun?.text ?? ""}
          activeTraceSteps={activeRun?.steps ?? []}
          traceElapsedSeconds={activeRun ? elapsedSeconds : 0}
          hasDeltaStarted={Boolean(activeRun?.text)}
          completedTracesByMsgId={completedTracesByMsgId}
          sendingMessage={Boolean(activeRun)}
          isStopping={Boolean(
            activeRun?.stopping || activeThread?.run_status === "stopping",
          )}
          pendingDraftMessage={activeRun?.optimisticMessage}
          runDisconnected={activeRun?.phase === "disconnected"}
          onReconnectRun={activeThreadId ? () => threadRuns.reconnect(activeThreadId) : undefined}
          onStopStreaming={() => threadRuns.stop(activeThreadId)}
          onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          onToggleEvidence={handleToggleEvidence}
          onUpdateDraftText={handleUpdateDraftText}
          onUpdateCopilotDraftText={handleUpdateCopilotDraftText}
          onCopyCopilotDraft={(text) => void handleCopyCopilotDraft(text)}
          onConfirmPrimary={(threadId, edits, note) => void handleConfirmPrimary(threadId, edits, note)}
          onResolveConfirmCard={(threadId, confirm, payload) =>
            void handleResolveConfirmCard(threadId, confirm, payload)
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
