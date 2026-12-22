/**
 * 一次性原型宿主组件（仅在 import.meta.env.DEV 下由 main.tsx 懒加载挂载）。
 * 复用真实的 WorkspaceSidebar（含真实浅色/暗黑 ThemeToggleButton），确保原型贴靠产品真实外壳与视觉密度。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import "../App.css";
import "./prototype.css";
import { WorkspaceSidebar } from "../components/WorkspaceSidebar";
import {
  applyPhasePreset,
  buildDefaultStep3Message,
  createInitialState,
  DEFAULT_STEP1_PARAMS,
  MOCK_PENDING_THREADS,
  MOCK_RECENT_THREADS,
  MOCK_STAFF,
  PROTO_ACTIVE_THREAD_ID,
  type PrototypeActions,
  type PrototypePhase,
  type PrototypeState,
  type PrototypeVariantKey,
} from "./multistepHitlData";
import { PrototypeSwitcher } from "./PrototypeSwitcher";
import { VariantAInlineNarrative } from "./VariantAInlineNarrative";
import { VariantBPinnedDock } from "./VariantBPinnedDock";
import { VariantCSplitDossier } from "./VariantCSplitDossier";

function parseVariantFromUrl(): PrototypeVariantKey {
  if (typeof window === "undefined") {
    return "A";
  }
  const raw = new URLSearchParams(window.location.search).get("variant")?.toUpperCase();
  if (raw === "B" || raw === "C") {
    return raw;
  }
  return "A";
}

function nowTimeLabel(): string {
  const now = new Date();
  return `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}:${String(now.getSeconds()).padStart(2, "0")}`;
}

export default function MultistepHitlPrototypeHost() {
  const [variant, setVariant] = useState<PrototypeVariantKey>(() => parseVariantFromUrl());
  const [state, setState] = useState<PrototypeState>(() => createInitialState("awaiting_step_1", true));
  const [sidebarOpenMobile, setSidebarOpenMobile] = useState(false);
  const [sidebarCollapsedDesktop, setSidebarCollapsedDesktop] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const timersRef = useRef<number[]>([]);

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) {
      window.clearTimeout(id);
    }
    timersRef.current = [];
  }, []);

  useEffect(() => clearTimers, [clearTimers]);

  const handleSelectVariant = useCallback((next: PrototypeVariantKey) => {
    setVariant(next);
    const url = new URL(window.location.href);
    url.searchParams.set("variant", next);
    window.history.replaceState(null, "", url.toString());
  }, []);

  const replayLiveFlow = useCallback(() => {
    clearTimers();
    setState((prev) => createInitialState("planning_running", prev.simulatePartialTimeout));

    const steps = [1, 2, 3, 4];
    steps.forEach((tick, idx) => {
      const id = window.setTimeout(() => {
        setState((prev) => ({
          ...prev,
          planningTick: tick,
          elapsedSeconds: Number((1.2 + idx * 1.0).toFixed(1)),
        }));
      }, (idx + 1) * 750);
      timersRef.current.push(id);
    });

    const endId = window.setTimeout(() => {
      setState((prev) => applyPhasePreset(prev, "awaiting_step_1"));
    }, 3600);
    timersRef.current.push(endId);
  }, [clearTimers]);

  const approveStep: PrototypeActions["approveStep"] = useCallback(
    (step, opts) => {
      clearTimers();
      const decidedAt = nowTimeLabel();
      const edited = Boolean(opts?.edited);

      if (step === 1) {
        const saved1 = opts?.step1Params ?? state.step1Params;
        const isActuallyEdited =
          edited || Math.abs(saved1.liHours - DEFAULT_STEP1_PARAMS.liHours) > 0.01;
        setState((prev) => ({
          ...prev,
          phase: "resuming_after_1",
          step1Params: { ...saved1 },
          step1Saved: { ...saved1 },
          decisions: {
            ...prev.decisions,
            1: {
              decision: isActuallyEdited ? "edited_approved" : "approved",
              decidedAt,
              decidedBy: "林知夏（风控审核员）",
              auditEventId: "AE-20261119-401",
              decisionNote: opts?.note || (isActuallyEdited ? saved1.editReason : "按核定轨迹确认补录"),
              editedByHuman: isActuallyEdited,
            },
          },
        }));
        const timerId = window.setTimeout(() => {
          setState((prev) => ({
            ...prev,
            phase: "awaiting_step_2",
            elapsedSeconds: 7.4,
            decisions: {
              ...prev.decisions,
              2: { ...prev.decisions[2], decision: "pending" },
            },
          }));
        }, 1200);
        timersRef.current.push(timerId);
        return;
      }

      if (step === 2) {
        setState((prev) => ({
          ...prev,
          phase: "resuming_after_2",
          decisions: {
            ...prev.decisions,
            2: {
              decision: "approved",
              decidedAt,
              decidedBy: "林知夏（风控审核员）",
              auditEventId: "AE-20261119-402",
              decisionNote: "按人工锚定工时重算差额无误，准予调账",
              editedByHuman: false,
            },
          },
        }));
        const timerId = window.setTimeout(() => {
          setState((prev) => {
            const liHours = prev.step1Saved?.liHours ?? prev.step1Params.liHours;
            return {
              ...prev,
              phase: "awaiting_step_3",
              elapsedSeconds: 10.6,
              step3Params: {
                replyMessage: buildDefaultStep3Message(liHours, prev.simulatePartialTimeout),
                editReason: "",
              },
              decisions: {
                ...prev.decisions,
                3: { ...prev.decisions[3], decision: "pending" },
              },
            };
          });
        }, 1200);
        timersRef.current.push(timerId);
        return;
      }

      // 第 3 步完成闭环
      const saved3 = opts?.step3Params ?? state.step3Params;
      setState((prev) => ({
        ...prev,
        phase: "completed",
        elapsedSeconds: 11.4,
        step3Saved: { ...saved3 },
        decisions: {
          ...prev.decisions,
          3: {
            decision: edited ? "edited_approved" : "approved",
            decidedAt,
            decidedBy: "林知夏（风控审核员）",
            auditEventId: "AE-20261119-404",
            decisionNote: opts?.note || "已附 AI 来源标识并正式发送存证",
            editedByHuman: edited,
          },
        },
      }));
    },
    [clearTimers, state.step1Params, state.step3Params],
  );

  const rejectStep: PrototypeActions["rejectStep"] = useCallback(
    (step, reason) => {
      clearTimers();
      const decidedAt = nowTimeLabel();
      setState((prev) => ({
        ...prev,
        phase: "rejected_midway",
        rejectedAtStep: step,
        rejectedReason: reason || "风控审核员人工驳回，已干净终结当前挂起流程",
        decisions: {
          ...prev.decisions,
          [step]: {
            decision: "rejected",
            decidedAt,
            decidedBy: "林知夏（风控审核员）",
            auditEventId: `AE-20261119-40${step + 1}`,
            decisionNote: reason || "人工驳回，前序已批准事实保留不回滚",
            editedByHuman: false,
          },
        },
      }));
    },
    [clearTimers],
  );

  const triggerStaleConflict: PrototypeActions["triggerStaleConflict"] = useCallback(
    (step) => {
      clearTimers();
      setState((prev) => {
        const next = applyPhasePreset(prev, "stale_conflict");
        return { ...next, staleAtStep: step };
      });
    },
    [clearTimers],
  );

  const jumpToPhase = useCallback(
    (phase: PrototypePhase) => {
      clearTimers();
      if (phase === "planning_running") {
        replayLiveFlow();
        return;
      }
      setState((prev) => applyPhasePreset(prev, phase));
    },
    [clearTimers, replayLiveFlow],
  );

  const togglePartialTimeout = useCallback(() => {
    setState((prev) => {
      const nextPartial = !prev.simulatePartialTimeout;
      const liHours = prev.step1Saved?.liHours ?? prev.step1Params.liHours;
      return {
        ...prev,
        simulatePartialTimeout: nextPartial,
        step3Params: {
          ...prev.step3Params,
          replyMessage: buildDefaultStep3Message(liHours, nextPartial),
        },
      };
    });
  }, []);

  const reset = useCallback(() => {
    clearTimers();
    setState(createInitialState("awaiting_step_1", true));
  }, [clearTimers]);

  const actions: PrototypeActions = {
    approveStep,
    rejectStep,
    triggerStaleConflict,
    jumpToPhase,
    replayLiveFlow,
    togglePartialTimeout,
    reset,
  };

  const noop = () => {};

  return (
    <div className="ws-root">
      <div className="ws-shell">
        <WorkspaceSidebar
          staff={MOCK_STAFF}
          sidebarView="active"
          pendingThreads={MOCK_PENDING_THREADS}
          pinnedThreads={[]}
          recentThreads={MOCK_RECENT_THREADS}
          archivedThreads={[]}
          hasMore={false}
          loadingMore={false}
          activeThreadId={PROTO_ACTIVE_THREAD_ID}
          searchQuery={searchQuery}
          sidebarOpenMobile={sidebarOpenMobile}
          sidebarCollapsedDesktop={sidebarCollapsedDesktop}
          creatingChat={false}
          onSearchChange={setSearchQuery}
          onOpenSearchModal={noop}
          onChangeView={noop}
          onLoadMore={noop}
          onToggleCollapseDesktop={() => setSidebarCollapsedDesktop((prev) => !prev)}
          onSelectThread={noop}
          onRenameThread={noop}
          onTogglePin={noop}
          onRequestArchive={noop}
          onRequestDelete={noop}
          onStartNewChat={reset}
          onCloseMobile={() => setSidebarOpenMobile(false)}
          onLogout={noop}
        />

        {variant === "A" && (
          <VariantAInlineNarrative
            state={state}
            actions={actions}
            onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          />
        )}
        {variant === "B" && (
          <VariantBPinnedDock
            state={state}
            actions={actions}
            onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          />
        )}
        {variant === "C" && (
          <VariantCSplitDossier
            state={state}
            actions={actions}
            onOpenMobileSidebar={() => setSidebarOpenMobile((v) => !v)}
          />
        )}
      </div>

      <PrototypeSwitcher
        current={variant}
        onSelect={handleSelectVariant}
        state={state}
        actions={actions}
      />
    </div>
  );
}
