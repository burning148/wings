import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Info } from "lucide-react";
import {
  fetchCurrentStaff,
  logoutStaff,
  type StaffAccountProfile,
} from "./api/auth";
import { streamCopilotMessage, type CopilotDraftPayload } from "./api/copilot";
import type { AgentTraceStep, ProgressMeta } from "./api/sse";
import {
  confirmThreadAction,
  confirmWorkspaceThread,
  consumeThreadProgress,
  fetchWorkspaceThreadDetail,
  fetchWorkspaceThreads,
  streamNewThreadMessage,
  streamThreadMessage,
  updateThreadViewState,
  type ThreadListView,
  type WorkThreadDetail,
  type WorkThreadMessageView,
  type WorkThreadSummary,
  type WorkspaceActionConfirm,
} from "./api/workspace";
import { StaffLoginPage } from "./components/StaffLoginPage";
import { ThreadSearchModal } from "./components/ThreadSearchModal";
import { WorkspaceCanvas } from "./components/WorkspaceCanvas";
import { WorkspaceSidebar } from "./components/WorkspaceSidebar";
import { useTypewriterStream } from "./hooks/useTypewriterStream";
import {
  parseThreadIdFromPath,
  pushThreadUrl,
  replaceThreadUrl,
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

export function App() {
  const [staffChecking, setStaffChecking] = useState(true);
  const [currentStaff, setCurrentStaff] = useState<StaffAccountProfile | null>(null);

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
  const [pendingDraftMessage, setPendingDraftMessage] = useState<WorkThreadMessageView | null>(
    null,
  );

  const typewriter = useTypewriterStream();
  const [activeTraceSteps, setActiveTraceSteps] = useState<AgentTraceStep[]>([]);
  const activeTraceStepsRef = useRef<AgentTraceStep[]>([]);
  const [traceElapsedSeconds, setTraceElapsedSeconds] = useState(0);
  const traceStartedAtRef = useRef<number | null>(null);
  const [hasDeltaStarted, setHasDeltaStarted] = useState(false);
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
  const [sendingMessage, setSendingMessage] = useState(false);

  const [toast, setToast] = useState<ToastMessage | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const autoTitleTimersRef = useRef<Record<string, number[]>>({});
  const manuallyRenamedIdsRef = useRef<Set<string>>(new Set());
  const streamAbortRef = useRef<AbortController | null>(null);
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
      const delays = [250, 800, 1800];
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

  const clearTraceAndTypewriter = useCallback(() => {
    typewriter.reset();
    traceStartedAtRef.current = null;
    activeTraceStepsRef.current = [];
    setActiveTraceSteps([]);
    setTraceElapsedSeconds(0);
    setHasDeltaStarted(false);
  }, [typewriter]);

  const upsertTraceStep = useCallback((text: string, meta?: ProgressMeta) => {
    const id = meta?.stepId ?? `step-${text}`;
    const status = meta?.status ?? "running";
    const kind = meta?.kind ?? "thinking";
    setActiveTraceSteps((prev) => {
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
      activeTraceStepsRef.current = next;
      return next;
    });
  }, []);

  const markRunningStepsDone = useCallback(() => {
    setActiveTraceSteps((prev) => {
      let changed = false;
      const next = prev.map((step) => {
        if (step.status === "running") {
          changed = true;
          return { ...step, status: "done" as const };
        }
        return step;
      });
      if (changed) {
        activeTraceStepsRef.current = next;
        return next;
      }
      return prev;
    });
  }, []);

  const sidebarViewRef = useRef<ThreadListView>(sidebarView);
  sidebarViewRef.current = sidebarView;
  const listReqSeqRef = useRef(0);
  const loadingMoreRef = useRef(false);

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
        setCurrentStaff(null);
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
      return res.data;
    },
    [showToast],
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
        setCurrentStaff(null);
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
    showToast,
  ]);

  const loadThreadDetail = useCallback(
    async (threadId: string) => {
      const seq = ++detailSeqRef.current;
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
      clearTraceAndTypewriter();
      setPendingDraftMessage(null);
      setLoadingThread(true);
      try {
        const res = await fetchWorkspaceThreadDetail(threadId);
        if (seq !== detailSeqRef.current) {
          return;
        }
        if (res.status === 401) {
          setCurrentStaff(null);
          return;
        }
        if (res.ok && res.data) {
          const detail = res.data;
          activeThreadIdRef.current = detail.id;
          activeThreadRef.current = detail;
          setActiveThreadId(detail.id);
          setActiveThread(detail);
          if (detail.category !== "Copilot" && detail.status === "chatting") {
            const controller = new AbortController();
            streamAbortRef.current = controller;
            traceStartedAtRef.current = Date.now();
            setTraceElapsedSeconds(0);
            upsertTraceStep("正在核查业务台账与合规规则…", {
              stepId: "chatting-init",
              status: "running",
              kind: "thinking",
            });
            void consumeThreadProgress(threadId, {
              signal: controller.signal,
              onProgress: (text, meta) => {
                upsertTraceStep(text, meta);
              },
              onDone: (updated) => {
                if (streamAbortRef.current === controller) {
                  streamAbortRef.current = null;
                }
                clearTraceAndTypewriter();
                setActiveThread(updated);
                void refreshThreadLists(searchQueryRef.current);
              },
              onError: (msg) => {
                if (streamAbortRef.current === controller) {
                  streamAbortRef.current = null;
                }
                clearTraceAndTypewriter();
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
    [clearTraceAndTypewriter, refreshThreadLists, showToast, upsertTraceStep],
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
      streamAbortRef.current?.abort();
      clearAutoTitleTimers();
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, [clearAutoTitleTimers]);

  useEffect(() => {
    if ((!sendingMessage && activeTraceSteps.length === 0) || traceStartedAtRef.current === null) {
      return;
    }
    const timer = window.setInterval(() => {
      if (traceStartedAtRef.current !== null) {
        setTraceElapsedSeconds((Date.now() - traceStartedAtRef.current) / 1000);
      }
    }, 100);
    return () => {
      window.clearInterval(timer);
    };
  }, [sendingMessage, activeTraceSteps.length]);

  useEffect(() => {
    if (!currentStaff) return;
    const urlThreadId = parseThreadIdFromPath(window.location.pathname);
    if (urlThreadId) {
      activeThreadIdRef.current = urlThreadId;
      setActiveThreadId(urlThreadId);
      void loadThreadDetail(urlThreadId);
    } else {
      activeThreadIdRef.current = null;
      activeThreadRef.current = null;
      setActiveThreadId(null);
      setActiveThread(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentStaff?.id]);

  useEffect(() => {
    if (!currentStaff) return;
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
  }, [currentStaff?.id, searchQuery, sidebarView]);

  useEffect(() => {
    if (!currentStaff) return;
    const handlePopState = () => {
      const nextId = parseThreadIdFromPath(window.location.pathname);
      if (!nextId) {
        detailSeqRef.current += 1;
        streamAbortRef.current?.abort();
        streamAbortRef.current = null;
        clearTraceAndTypewriter();
        setPendingDraftMessage(null);
        setLoadingThread(false);
        activeThreadIdRef.current = null;
        activeThreadRef.current = null;
        setActiveThreadId(null);
        setActiveThread(null);
        return;
      }
      activeThreadIdRef.current = nextId;
      setActiveThreadId(nextId);
      void loadThreadDetail(nextId);
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, [clearTraceAndTypewriter, currentStaff, loadThreadDetail]);

  useEffect(() => {
    if (!currentStaff) return;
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
  }, [currentStaff]);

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
        setCurrentStaff(null);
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
    [clearAutoTitleTimers, showToast],
  );

  const handleTogglePin = useCallback(
    async (item: WorkThreadSummary) => {
      const nextPinned = !item.is_pinned;
      const res = await updateThreadViewState(item.id, { pinned: nextPinned });
      if (res.status === 401) {
        setCurrentStaff(null);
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
    [refreshThreadLists, searchQuery, showToast],
  );

  const executeArchive = useCallback(
    async (item: WorkThreadSummary) => {
      const nextArchived = !item.is_archived;
      const res = await updateThreadViewState(item.id, { archived: nextArchived });
      if (res.status === 401) {
        setCurrentStaff(null);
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
    [refreshThreadLists, searchQuery, showToast],
  );

  const executeDelete = useCallback(
    async (item: WorkThreadSummary) => {
      const res = await updateThreadViewState(item.id, { deleted: true });
      if (res.status === 401) {
        setCurrentStaff(null);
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
              setCurrentStaff(null);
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
    [refreshThreadLists, searchQuery, showToast],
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
    // 懒创建：仅切换到 / 空白对话画布，不向后端创建空工作会话
    detailSeqRef.current += 1;
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    clearTraceAndTypewriter();
    setPendingDraftMessage(null);
    setLoadingThread(false);
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    pushThreadUrl(null);
  }, [clearTraceAndTypewriter]);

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
          setCurrentStaff(null);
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
        setActiveThreadId(confirmedDetail.id);
        setActiveThread(confirmedDetail);
        await refreshThreadLists(searchQuery);
        showToast("已确认发出并完成存证留痕", "ok");
      } finally {
        setConfirmingThreadId(null);
      }
    },
    [confirmingThreadId, draftOverrides, refreshThreadLists, searchQuery, showToast],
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
          setCurrentStaff(null);
          return;
        }
        if (!res.ok || !res.data) {
          showToast(res.errorDetail ?? "执行确认操作失败，请重试", "danger");
          await loadThreadDetail(threadId);
          return;
        }

        const updatedDetail = res.data;
        setDraftOverrides((prev) => {
          const next = { ...prev };
          delete next[threadId];
          return next;
        });
        setActiveThreadId(updatedDetail.id);
        setActiveThread(updatedDetail);
        await refreshThreadLists(searchQuery);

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
    [loadThreadDetail, refreshThreadLists, resolvingConfirmId, searchQuery, showToast],
  );

  const handleStopStreaming = useCallback(() => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    const partial = typewriter.displayedText.trim();
    if (partial && activeThreadId) {
      setActiveThread((prev) =>
        prev && prev.id === activeThreadId
          ? {
              ...prev,
              messages: [
                ...(prev.messages ?? []),
                {
                  id: `tmp-stopped-${Date.now()}`,
                  sender: "ai" as const,
                  sender_name: "Wings 助手",
                  timestamp: "已停止",
                  text: partial,
                  fact_summary_card: null,
                  action_confirm: null,
                  created_at: new Date().toISOString(),
                },
              ],
            }
          : prev,
      );
    }
    setPendingDraftMessage(null);
    clearTraceAndTypewriter();
    setSendingMessage(false);
    showToast("已停止生成", "warn");
  }, [activeThreadId, clearTraceAndTypewriter, showToast, typewriter.displayedText]);

  const handleSendMessage = useCallback(
    async (threadId: string | null, text: string) => {
      const trimmed = text.trim();
      if (!trimmed || sendingMessage) {
        return;
      }

      const isLazyNewChat = threadId === null;
      if (!isLazyNewChat) {
        if (!activeThread || activeThread.id !== threadId) {
          return;
        }
        if (activeThread.read_only_reason) {
          showToast(activeThread.read_only_reason, "warn");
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

      const isCopilot = isLazyNewChat || activeThread?.category === "Copilot";
      const previousThreadTitle = isLazyNewChat ? "" : (activeThread?.title ?? "").trim();
      const shouldSyncAutoTitle =
        isLazyNewChat ||
        (isCopilot && (previousThreadTitle === "" || previousThreadTitle === "新对话"));
      const previousDraftContent = isLazyNewChat ? null : (activeThread?.draft?.content ?? null);

      streamAbortRef.current?.abort();
      const controller = new AbortController();
      streamAbortRef.current = controller;

      clearTraceAndTypewriter();
      traceStartedAtRef.current = Date.now();
      setTraceElapsedSeconds(0);
      setSendingMessage(true);
      upsertTraceStep(
        isCopilot
          ? "正在只读检索业务记录与合规口径…"
          : "正在处理你的指令并复检合规边界…",
        {
          stepId: "init",
          status: "running",
          kind: "thinking",
        },
      );
      if (isLazyNewChat) {
        setPendingDraftMessage(optimisticUserMsg);
      } else {
        setActiveThread((prev) =>
          prev && prev.id === threadId
            ? {
                ...prev,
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

      let deltaStartedInTurn = false;
      const handleDelta = (chunk: string) => {
        if (!deltaStartedInTurn) {
          deltaStartedInTurn = true;
          setHasDeltaStarted(true);
          markRunningStepsDone();
        }
        typewriter.enqueueDelta(chunk);
      };

      const finishPlayback = (finalThread: WorkThreadDetail, nextDraft: CopilotDraftPayload | null) =>
        new Promise<void>((resolve) => {
          if (controller.signal.aborted) {
            resolve();
            return;
          }
          const resolvedId = finalThread.id;
          const aiMessages = (finalThread.messages ?? []).filter((m) => m.sender === "ai");
          const finalAiMsg = aiMessages[aiMessages.length - 1] ?? null;
          const finalAiText = finalAiMsg?.text ?? "";
          const finalElapsed =
            traceStartedAtRef.current !== null
              ? (Date.now() - traceStartedAtRef.current) / 1000
              : 0;

          if (!deltaStartedInTurn && finalAiText) {
            setHasDeltaStarted(true);
            markRunningStepsDone();
          }

          const onAbort = () => resolve();
          controller.signal.addEventListener("abort", onAbort, { once: true });

          typewriter.finishWithFinalText(finalAiText, () => {
            controller.signal.removeEventListener("abort", onAbort);
            if (controller.signal.aborted) {
              resolve();
              return;
            }
            const finalSteps = activeTraceStepsRef.current.map((s) => ({
              ...s,
              status: "done" as const,
            }));
            if (finalAiMsg && finalSteps.length > 0) {
              setCompletedTracesByMsgId((prev) => ({
                ...prev,
                [finalAiMsg.id]: { steps: finalSteps, elapsedSeconds: finalElapsed },
              }));
            }
            clearTraceAndTypewriter();
            setPendingDraftMessage(null);
            activeThreadIdRef.current = resolvedId;
            activeThreadRef.current = finalThread;
            setActiveThreadId(resolvedId);
            setActiveThread(finalThread);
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
            resolve();
          });
        });

      try {
        if (isLazyNewChat) {
          await streamNewThreadMessage(trimmed, {
            signal: controller.signal,
            onUnauthorized: () => {
              streamOutcome.unauthorized = true;
            },
            onThreadCreated: ({ threadId: newId, title }) => {
              if (controller.signal.aborted) {
                return;
              }
              streamOutcome.createdThreadId = newId;
              activeThreadIdRef.current = newId;
              setActiveThreadId(newId);
              replaceThreadUrl(newId);
              const stubSummary: WorkThreadSummary = {
                id: newId,
                category: "Copilot",
                entity_type: null,
                entity_id: null,
                assigned_role: currentStaff?.role ?? null,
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
                match_snippet: null,
              };
              setRecentThreads((prev) =>
                prev.some((item) => item.id === newId) ? prev : [stubSummary, ...prev],
              );
            },
            onProgress: (stepText, meta) => {
              upsertTraceStep(stepText, meta);
            },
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
            setCurrentStaff(null);
            return;
          }
          if (!streamOutcome.thread) {
            if (!controller.signal.aborted) {
              setPendingDraftMessage(null);
              showToast(streamOutcome.error ?? "发送对话失败，请稍后重试", "danger");
              if (streamOutcome.createdThreadId) {
                await loadThreadDetail(streamOutcome.createdThreadId);
              }
            }
            return;
          }

          await finishPlayback(streamOutcome.thread, streamOutcome.copilotDraft);
          return;
        }

        if (isCopilot) {
          await streamCopilotMessage(threadId, trimmed, {
            signal: controller.signal,
            onUnauthorized: () => {
              streamOutcome.unauthorized = true;
            },
            onProgress: (stepText, meta) => {
              upsertTraceStep(stepText, meta);
            },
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
            setCurrentStaff(null);
            return;
          }
          if (!streamOutcome.thread) {
            if (!controller.signal.aborted) {
              showToast(streamOutcome.error ?? "发送对话失败，请稍后重试", "danger");
              await loadThreadDetail(threadId);
            }
            return;
          }

          await finishPlayback(streamOutcome.thread, streamOutcome.copilotDraft);
          return;
        }

        await streamThreadMessage(threadId, trimmed, {
          signal: controller.signal,
          onUnauthorized: () => {
            streamOutcome.unauthorized = true;
          },
          onProgress: (stepText, meta) => {
            upsertTraceStep(stepText, meta);
          },
          onDelta: handleDelta,
          onDone: (updatedThread) => {
            streamOutcome.thread = updatedThread;
          },
          onError: (msg) => {
            streamOutcome.error = msg;
          },
        });

        if (streamOutcome.unauthorized) {
          setCurrentStaff(null);
          return;
        }
        if (!streamOutcome.thread) {
          if (!controller.signal.aborted) {
            showToast(streamOutcome.error ?? "处理指令失败，请稍后重试", "danger");
            await loadThreadDetail(threadId);
          }
          return;
        }

        await finishPlayback(streamOutcome.thread, null);
      } finally {
        if (streamAbortRef.current === controller) {
          streamAbortRef.current = null;
        }
        setSendingMessage(false);
        clearTraceAndTypewriter();
      }
    },
    [
      activeThread,
      clearTraceAndTypewriter,
      currentStaff?.display_name,
      currentStaff?.role,
      loadThreadDetail,
      markRunningStepsDone,
      refreshThreadLists,
      scheduleAutoTitleSync,
      sendingMessage,
      showToast,
      typewriter,
      upsertTraceStep,
    ],
  );

  const handleLogout = useCallback(async () => {
    detailSeqRef.current += 1;
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    clearTraceAndTypewriter();
    clearAutoTitleTimers();
    manuallyRenamedIdsRef.current.clear();
    setPendingDraftMessage(null);
    await logoutStaff();
    setCurrentStaff(null);
    setSidebarView("active");
    setPendingThreads([]);
    setPinnedThreads([]);
    setRecentThreads([]);
    setArchivedThreads([]);
    setActiveNextCursor(null);
    setActiveHasMore(false);
    setArchivedNextCursor(null);
    setArchivedHasMore(false);
    setLoadingMoreThreads(false);
    setSearchModalOpen(false);
    setSidebarCollapsedDesktop(false);
    setPendingConfirmAction(null);
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    setSearchQuery("");
    setDraftOverrides({});
    setCopilotDrafts({});
    setCopilotDraftTexts({});
    setCompletedTracesByMsgId({});
    replaceThreadUrl(null);
  }, [clearAutoTitleTimers, clearTraceAndTypewriter]);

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
        onAuthenticated={(profile) => {
          setCurrentStaff(profile);
          setActiveThreadId(null);
          setActiveThread(null);
        }}
      />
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
          onLogout={() => void handleLogout()}
        />

        <WorkspaceCanvas
          activeThread={activeThread}
          loadingThread={loadingThread}
          confirmingDraft={Boolean(activeThread && confirmingThreadId === activeThread.id)}
          resolvingConfirmId={resolvingConfirmId}
          pendingCount={pendingThreads.length}
          evidenceExpanded={evidenceExpanded}
          draftOverride={activeDraftOverride}
          copilotDraft={activeCopilotDraft}
          copilotDraftText={activeCopilotDraftText}
          streamingReplyText={typewriter.displayedText}
          activeTraceSteps={activeTraceSteps}
          traceElapsedSeconds={traceElapsedSeconds}
          hasDeltaStarted={hasDeltaStarted}
          completedTracesByMsgId={completedTracesByMsgId}
          sendingMessage={sendingMessage}
          pendingDraftMessage={pendingDraftMessage}
          onStopStreaming={handleStopStreaming}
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
        fallbackThreads={[...pinnedThreads, ...pendingThreads, ...recentThreads]}
        onClose={() => setSearchModalOpen(false)}
        onSelectThread={handleSelectThread}
        onUnauthorized={() => setCurrentStaff(null)}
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
