import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Info } from "lucide-react";
import {
  fetchCurrentStaff,
  logoutStaff,
  type StaffAccountProfile,
} from "./api/auth";
import { streamCopilotMessage, type CopilotDraftPayload } from "./api/copilot";
import {
  confirmThreadAction,
  confirmWorkspaceThread,
  consumeThreadProgress,
  createCopilotThread,
  fetchWorkspaceThreadDetail,
  fetchWorkspaceThreads,
  streamThreadMessage,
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
  const [confirmingThreadId, setConfirmingThreadId] = useState<string | null>(null);
  const [resolvingConfirmId, setResolvingConfirmId] = useState<string | null>(null);
  const [thinkingText, setThinkingText] = useState<string | null>(null);
  const [streamingReplyText, setStreamingReplyText] = useState<string>("");
  const [creatingChat, setCreatingChat] = useState(false);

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
  const streamAbortRef = useRef<AbortController | null>(null);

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

  const refreshThreadLists = useCallback(
    async (query: string) => {
      const res = await fetchWorkspaceThreads(query);
      if (res.status === 401) {
        setCurrentStaff(null);
        return null;
      }
      if (!res.ok || !res.data) {
        showToast(res.errorDetail ?? "工作会话列表加载失败", "warn");
        return null;
      }
      setPendingThreads(res.data.pending);
      setRecentThreads(res.data.recent);
      return res.data;
    },
    [showToast],
  );

  const loadThreadDetail = useCallback(
    async (threadId: string) => {
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
      setThinkingText(null);
      setStreamingReplyText("");
      setLoadingThread(true);
      try {
        const res = await fetchWorkspaceThreadDetail(threadId);
        if (res.status === 401) {
          setCurrentStaff(null);
          return;
        }
        if (res.ok && res.data) {
          const detail = res.data;
          setActiveThread(detail);
          if (detail.category !== "Copilot" && detail.status === "chatting") {
            const controller = new AbortController();
            streamAbortRef.current = controller;
            setThinkingText("正在核查业务台账与合规规则…");
            void consumeThreadProgress(threadId, {
              signal: controller.signal,
              onProgress: (text) => {
                setThinkingText(text);
              },
              onDone: (updated) => {
                if (streamAbortRef.current === controller) {
                  streamAbortRef.current = null;
                }
                setThinkingText(null);
                setActiveThread(updated);
                void refreshThreadLists(searchQuery);
              },
              onError: (msg) => {
                if (streamAbortRef.current === controller) {
                  streamAbortRef.current = null;
                }
                setThinkingText(null);
                showToast(msg, "warn");
              },
            });
          }
          return;
        }
        showToast(res.errorDetail ?? "无法加载工作会话详情", "warn");
      } finally {
        setLoadingThread(false);
      }
    },
    [refreshThreadLists, searchQuery, showToast],
  );

  const loadThreads = useCallback(
    async (query: string, preferredId?: string | null) => {
      const data = await refreshThreadLists(query);
      if (!data) {
        return;
      }

      const nextPending = data.pending;
      const nextRecent = data.recent;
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
    [activeThreadId, loadThreadDetail, refreshThreadLists],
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
    async (threadId: string, confirmId: string, kind: WorkspaceActionConfirm["kind"]) => {
      if (resolvingConfirmId !== null) {
        return;
      }
      setResolvingConfirmId(confirmId);
      try {
        const res = await confirmThreadAction(threadId, confirmId);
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

        const successText =
          kind === "escalate"
            ? "已升级转交风控审核员，当前工作会话切换为只读跟进"
            : kind === "takeover"
              ? "已确认转为人工接管"
              : "已追加发出更正说明并完成存证留痕";
        showToast(successText, "ok");
      } finally {
        setResolvingConfirmId(null);
      }
    },
    [loadThreadDetail, refreshThreadLists, resolvingConfirmId, searchQuery, showToast],
  );

  const handleSendMessage = useCallback(
    async (threadId: string, text: string) => {
      if (!activeThread || activeThread.id !== threadId) {
        return;
      }

      const trimmed = text.trim();
      if (!trimmed || sendingMessage) {
        return;
      }
      if (activeThread.read_only_reason) {
        showToast(activeThread.read_only_reason, "warn");
        return;
      }

      const nowIso = new Date().toISOString();
      const optimisticUserMsg = {
        id: `tmp-user-${Date.now()}`,
        sender: "user" as const,
        sender_name: currentStaff?.display_name ?? "我",
        timestamp: "刚刚",
        text: trimmed,
        fact_summary_card: null,
        action_confirm: null,
        created_at: nowIso,
      };

      const isCopilot = activeThread.category === "Copilot";
      const previousDraftContent = activeThread.draft?.content ?? null;

      streamAbortRef.current?.abort();
      const controller = new AbortController();
      streamAbortRef.current = controller;

      setSendingMessage(true);
      setStreamingReplyText("");
      setThinkingText(
        isCopilot
          ? "正在只读检索业务记录与合规口径…"
          : "正在处理你的指令并复检合规边界…",
      );
      setActiveThread((prev) =>
        prev && prev.id === threadId
          ? {
              ...prev,
              messages: [...(prev.messages ?? []), optimisticUserMsg],
            }
          : prev,
      );

      const streamOutcome: {
        unauthorized: boolean;
        error: string | null;
        thread: WorkThreadDetail | null;
        copilotDraft: CopilotDraftPayload | null;
      } = {
        unauthorized: false,
        error: null,
        thread: null,
        copilotDraft: null,
      };

      try {
        if (isCopilot) {
          await streamCopilotMessage(threadId, trimmed, {
            signal: controller.signal,
            onUnauthorized: () => {
              streamOutcome.unauthorized = true;
            },
            onProgress: (stepText) => {
              setThinkingText(stepText);
            },
            onDelta: (chunk) => {
              setThinkingText(null);
              setStreamingReplyText((prev) => prev + chunk);
            },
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

          const finalThread = streamOutcome.thread;
          const finalDraft = streamOutcome.copilotDraft;
          setStreamingReplyText("");
          setActiveThread(finalThread);
          setCopilotDrafts((prev) => ({
            ...prev,
            [threadId]: finalDraft,
          }));
          if (finalDraft) {
            setCopilotDraftTexts((prev) => ({
              ...prev,
              [threadId]: finalDraft.rewritten_text,
            }));
          }
          await refreshThreadLists(searchQuery);
          return;
        }

        await streamThreadMessage(threadId, trimmed, {
          signal: controller.signal,
          onUnauthorized: () => {
            streamOutcome.unauthorized = true;
          },
          onProgress: (stepText) => {
            setThinkingText(stepText);
          },
          onDelta: (chunk) => {
            setThinkingText(null);
            setStreamingReplyText((prev) => prev + chunk);
          },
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

        const updatedThread = streamOutcome.thread;
        setStreamingReplyText("");
        if (
          updatedThread.draft &&
          updatedThread.draft.content !== previousDraftContent
        ) {
          setDraftOverrides((prev) => {
            const next = { ...prev };
            delete next[threadId];
            return next;
          });
        }
        setActiveThreadId(updatedThread.id);
        setActiveThread(updatedThread);
        await refreshThreadLists(searchQuery);
      } finally {
        if (streamAbortRef.current === controller) {
          streamAbortRef.current = null;
        }
        setSendingMessage(false);
        setThinkingText(null);
        setStreamingReplyText("");
      }
    },
    [
      activeThread,
      currentStaff?.display_name,
      loadThreadDetail,
      refreshThreadLists,
      searchQuery,
      sendingMessage,
      showToast,
    ],
  );

  const handleLogout = useCallback(async () => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setThinkingText(null);
    setStreamingReplyText("");
    await logoutStaff();
    setCurrentStaff(null);
    setPendingThreads([]);
    setRecentThreads([]);
    setActiveThreadId(null);
    setActiveThread(null);
    setSearchQuery("");
    setDraftOverrides({});
    setCopilotDrafts({});
    setCopilotDraftTexts({});
    setThinkingText(null);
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
          confirmingDraft={Boolean(activeThread && confirmingThreadId === activeThread.id)}
          resolvingConfirmId={resolvingConfirmId}
          pendingCount={pendingThreads.length}
          evidenceExpanded={evidenceExpanded}
          draftOverride={activeDraftOverride}
          copilotDraft={activeCopilotDraft}
          copilotDraftText={activeCopilotDraftText}
          thinkingText={thinkingText}
          streamingReplyText={streamingReplyText}
          sendingMessage={sendingMessage}
          onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          onToggleEvidence={handleToggleEvidence}
          onUpdateDraftText={handleUpdateDraftText}
          onUpdateCopilotDraftText={handleUpdateCopilotDraftText}
          onCopyCopilotDraft={(text) => void handleCopyCopilotDraft(text)}
          onConfirmPrimary={(threadId) => void handleConfirmPrimary(threadId)}
          onResolveConfirmCard={(threadId, confirmId, kind) =>
            void handleResolveConfirmCard(threadId, confirmId, kind)
          }
          onSendMessage={(threadId, text) => void handleSendMessage(threadId, text)}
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
