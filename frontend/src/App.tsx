import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Info } from "lucide-react";
import {
  fetchCurrentStaff,
  logoutStaff,
  type StaffAccountProfile,
} from "./api/auth";
import {
  createCopilotThread,
  fetchWorkspaceThreadDetail,
  fetchWorkspaceThreads,
  type WorkThreadDetail,
  type WorkThreadSummary,
  type WorkspaceActionConfirm,
} from "./api/workspace";
import { StaffLoginPage } from "./components/StaffLoginPage";
import { WorkspaceCanvas } from "./components/WorkspaceCanvas";
import { WorkspaceSidebar } from "./components/WorkspaceSidebar";
import "./App.css";

interface ToastMessage {
  id: number;
  text: string;
  tone: "ok" | "warn" | "danger";
}

export function App() {
  const [staffChecking, setStaffChecking] = useState(true);
  const [currentStaff, setCurrentStaff] = useState<StaffAccountProfile | null>(null);

  const [pendingThreads, setPendingThreads] = useState<WorkThreadSummary[]>([]);
  const [recentThreads, setRecentThreads] = useState<WorkThreadSummary[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [activeThread, setActiveThread] = useState<WorkThreadDetail | null>(null);
  const [loadingThread, setLoadingThread] = useState(false);
  const [creatingChat, setCreatingChat] = useState(false);

  const [sidebarOpenMobile, setSidebarOpenMobile] = useState(false);
  const [expandedEvidenceIds, setExpandedEvidenceIds] = useState<Record<string, boolean>>({});
  const [draftOverrides, setDraftOverrides] = useState<
    Record<string, { content: string; editedByHuman: boolean }>
  >({});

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
    }, 4500);
  }, []);

  const loadThreadDetail = useCallback(
    async (threadId: string) => {
      setLoadingThread(true);
      try {
        const res = await fetchWorkspaceThreadDetail(threadId);
        if (res.status === 401) {
          setCurrentStaff(null);
          return;
        }
        if (res.ok && res.data) {
          setActiveThread(res.data);
          return;
        }
        showToast(res.errorDetail ?? "无法加载会话详情", "warn");
      } finally {
        setLoadingThread(false);
      }
    },
    [showToast],
  );

  const loadThreads = useCallback(
    async (query: string, preferredId?: string | null) => {
      const res = await fetchWorkspaceThreads(query);
      if (res.status === 401) {
        setCurrentStaff(null);
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "会话列表加载失败", "warn");
        return;
      }

      const nextPending = res.data.pending;
      const nextRecent = res.data.recent;
      setPendingThreads(nextPending);
      setRecentThreads(nextRecent);

      const allItems = [...nextPending, ...nextRecent];
      const targetId =
        preferredId !== undefined
          ? preferredId
          : activeThreadId && allItems.some((item) => item.id === activeThreadId)
            ? activeThreadId
            : (nextPending[0]?.id ?? nextRecent[0]?.id ?? null);

      setActiveThreadId(targetId);
      if (targetId) {
        await loadThreadDetail(targetId);
      } else {
        setActiveThread(null);
      }
    },
    [activeThreadId, loadThreadDetail, showToast],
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
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!currentStaff) return;
    const handle = window.setTimeout(() => {
      void loadThreads(searchQuery);
    }, 120);
    return () => {
      window.clearTimeout(handle);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentStaff?.id, searchQuery]);

  const handleSelectThread = useCallback(
    (id: string) => {
      setActiveThreadId(id);
      void loadThreadDetail(id);
    },
    [loadThreadDetail],
  );

  const handleStartNewChat = useCallback(async () => {
    setCreatingChat(true);
    try {
      const res = await createCopilotThread();
      if (res.status === 401) {
        setCurrentStaff(null);
        return;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "创建新对话失败", "danger");
        return;
      }
      const created = res.data;
      setActiveThreadId(created.id);
      setActiveThread(created);
      await loadThreads(searchQuery, created.id);
    } finally {
      setCreatingChat(false);
    }
  }, [loadThreads, searchQuery, showToast]);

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

  const handleConfirmPrimary = useCallback(
    (threadId: string) => {
      void threadId;
      showToast("确认发送动作已就绪，将在后续确认流任务中接通执行", "warn");
    },
    [showToast],
  );

  const handleResolveConfirmCard = useCallback(
    (threadId: string, confirmId: string, kind: WorkspaceActionConfirm["kind"]) => {
      void threadId;
      void confirmId;
      void kind;
      showToast("内联确认卡片将在后续对话流转任务中接通执行", "warn");
    },
    [showToast],
  );

  const handleSendMessage = useCallback(
    (threadId: string, text: string) => {
      void threadId;
      void text;
      showToast("自由对话与自然语言改稿编排将在后续任务中接通", "warn");
    },
    [showToast],
  );

  const handleLogout = useCallback(async () => {
    await logoutStaff();
    setCurrentStaff(null);
    setPendingThreads([]);
    setRecentThreads([]);
    setActiveThreadId(null);
    setActiveThread(null);
    setSearchQuery("");
    setDraftOverrides({});
  }, []);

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
  const evidenceExpanded = activeThread ? Boolean(expandedEvidenceIds[activeThread.id]) : false;

  return (
    <div className="ws-root">
      <div className="ws-shell">
        <WorkspaceSidebar
          staff={currentStaff}
          pendingThreads={pendingThreads}
          recentThreads={recentThreads}
          activeThreadId={activeThreadId}
          searchQuery={searchQuery}
          sidebarOpenMobile={sidebarOpenMobile}
          creatingChat={creatingChat}
          onSearchChange={setSearchQuery}
          onSelectThread={handleSelectThread}
          onStartNewChat={() => void handleStartNewChat()}
          onCloseMobile={() => setSidebarOpenMobile(false)}
          onLogout={() => void handleLogout()}
        />

        <WorkspaceCanvas
          activeThread={activeThread}
          loadingThread={loadingThread}
          pendingCount={pendingThreads.length}
          evidenceExpanded={evidenceExpanded}
          draftOverride={activeDraftOverride}
          onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          onToggleEvidence={handleToggleEvidence}
          onUpdateDraftText={handleUpdateDraftText}
          onConfirmPrimary={handleConfirmPrimary}
          onResolveConfirmCard={handleResolveConfirmCard}
          onSendMessage={handleSendMessage}
          onStartNewChat={() => void handleStartNewChat()}
        />
      </div>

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
    </div>
  );
}
