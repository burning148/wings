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
import { useTypewriterStream } from "./hooks/useTypewriterStream";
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
  const [creatingChat, setCreatingChat] = useState(false);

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
  const streamAbortRef = useRef<AbortController | null>(null);
  const activeThreadIdRef = useRef<string | null>(activeThreadId);
  const activeThreadRef = useRef<WorkThreadDetail | null>(activeThread);
  const loadThreadsSeqRef = useRef(0);
  activeThreadIdRef.current = activeThreadId;
  activeThreadRef.current = activeThread;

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
      clearTraceAndTypewriter();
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
                void refreshThreadLists(searchQuery);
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
        showToast(res.errorDetail ?? "无法加载工作会话详情", "warn");
      } finally {
        setLoadingThread(false);
      }
    },
    [clearTraceAndTypewriter, refreshThreadLists, searchQuery, showToast, upsertTraceStep],
  );

  const loadThreads = useCallback(
    async (query: string, preferredId?: string | null) => {
      const seq = ++loadThreadsSeqRef.current;
      const data = await refreshThreadLists(query);
      if (!data || seq !== loadThreadsSeqRef.current) {
        return;
      }

      const nextPending = data.pending;
      const nextRecent = data.recent;
      const allItems = [...nextPending, ...nextRecent];
      const currentId = activeThreadIdRef.current;
      const targetId =
        preferredId !== undefined
          ? preferredId
          : currentId && allItems.some((item) => item.id === currentId)
            ? currentId
            : (nextPending[0]?.id ?? nextRecent[0]?.id ?? null);

      activeThreadIdRef.current = targetId;
      setActiveThreadId(targetId);
      if (targetId) {
        if (
          preferredId === undefined &&
          targetId === currentId &&
          activeThreadRef.current?.id === targetId
        ) {
          return;
        }
        await loadThreadDetail(targetId);
      } else {
        activeThreadRef.current = null;
        setActiveThread(null);
      }
    },
    [loadThreadDetail, refreshThreadLists],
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
      loadThreadsSeqRef.current += 1;
      activeThreadIdRef.current = id;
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
      loadThreadsSeqRef.current += 1;
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
      clearTraceAndTypewriter();
      activeThreadIdRef.current = created.id;
      activeThreadRef.current = created;
      setActiveThreadId(created.id);
      setActiveThread(created);
      await refreshThreadLists(searchQuery);
    } finally {
      setCreatingChat(false);
    }
  }, [clearTraceAndTypewriter, refreshThreadLists, searchQuery, showToast]);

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
    clearTraceAndTypewriter();
    setSendingMessage(false);
    showToast("已停止生成", "warn");
  }, [activeThreadId, clearTraceAndTypewriter, showToast, typewriter.displayedText]);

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
            setActiveThreadId(finalThread.id);
            setActiveThread(finalThread);
            if (isCopilot) {
              setCopilotDrafts((prev) => ({
                ...prev,
                [threadId]: nextDraft,
              }));
              if (nextDraft) {
                setCopilotDraftTexts((prev) => ({
                  ...prev,
                  [threadId]: nextDraft.rewritten_text,
                }));
              }
            } else if (
              finalThread.draft &&
              finalThread.draft.content !== previousDraftContent
            ) {
              setDraftOverrides((prev) => {
                const next = { ...prev };
                delete next[threadId];
                return next;
              });
            }
            void refreshThreadLists(searchQuery);
            resolve();
          });
        });

      try {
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
      loadThreadDetail,
      markRunningStepsDone,
      refreshThreadLists,
      searchQuery,
      sendingMessage,
      showToast,
      typewriter,
      upsertTraceStep,
    ],
  );

  const handleLogout = useCallback(async () => {
    loadThreadsSeqRef.current += 1;
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    clearTraceAndTypewriter();
    await logoutStaff();
    setCurrentStaff(null);
    setPendingThreads([]);
    setRecentThreads([]);
    activeThreadIdRef.current = null;
    activeThreadRef.current = null;
    setActiveThreadId(null);
    setActiveThread(null);
    setSearchQuery("");
    setDraftOverrides({});
    setCopilotDrafts({});
    setCopilotDraftTexts({});
    setCompletedTracesByMsgId({});
  }, [clearTraceAndTypewriter]);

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
          streamingReplyText={typewriter.displayedText}
          activeTraceSteps={activeTraceSteps}
          traceElapsedSeconds={traceElapsedSeconds}
          hasDeltaStarted={hasDeltaStarted}
          completedTracesByMsgId={completedTracesByMsgId}
          sendingMessage={sendingMessage}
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
