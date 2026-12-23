import { useState } from "react";
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronRight,
  Loader2,
  RefreshCw,
  Sparkles,
  Square,
} from "lucide-react";
import type { AgentTraceStep } from "../api/sse";
import type { TraceFinishReason } from "../api/workspace";

interface AgentProcessTraceProps {
  steps: AgentTraceStep[];
  isRunning: boolean;
  elapsedSeconds: number;
  finishReason?: TraceFinishReason;
  defaultExpanded?: boolean;
}

export function AgentProcessTrace({
  steps,
  isRunning,
  elapsedSeconds,
  finishReason = "completed",
  defaultExpanded,
}: AgentProcessTraceProps) {
  const [manualExpanded, setManualExpanded] = useState<boolean | null>(null);

  if (steps.length === 0) {
    return null;
  }

  const isStopped = !isRunning && finishReason === "stopped";
  const isRestartInterrupted = !isRunning && finishReason === "interrupted_by_restart";
  const isWorkerCrashed = !isRunning && finishReason === "worker_crashed";
  const isInterrupted = isRestartInterrupted || isWorkerCrashed;
  const resolvedDefault = defaultExpanded ?? isRunning;
  const expanded = manualExpanded !== null ? manualExpanded : resolvedDefault;
  const runningStep = [...steps].reverse().find((s) => s.status === "running");
  const doneCount = steps.filter((s) => s.status === "done").length;
  const stepCount = doneCount || steps.length;

  const summaryText = isRunning
    ? (runningStep?.label ?? "正在核查业务事实与合规边界…")
    : isStopped
      ? `已停止生成 · 已执行 ${stepCount} 步`
      : isRestartInterrupted
        ? `服务更新已暂停 · 已执行 ${stepCount} 步`
        : isWorkerCrashed
          ? `处理意外中断 · 已执行 ${stepCount} 步`
          : `已完成 ${stepCount} 步核查`;

  const durationText =
    elapsedSeconds > 0 ? ` · ${elapsedSeconds.toFixed(1)}s` : "";

  const interruptedNoteText = isRestartInterrupted
    ? "服务更新重启，本次回复已暂停，可点击「重试 / 继续」恢复推进对话。"
    : isWorkerCrashed
      ? "后台处理意外中断，已保留当前进度，可点击「重试 / 继续」恢复推进对话。"
      : null;

  const wrapStateClass = isRunning
    ? "is-running"
    : isStopped
      ? "is-stopped"
      : isInterrupted
        ? "is-interrupted"
        : "is-done";

  return (
    <div
      className={`ws-trace-wrap ${wrapStateClass}`}
      data-testid={isRunning ? "workspace-thinking-line" : "agent-process-trace"}
      data-finish-reason={isRunning ? "running" : finishReason}
    >
      <button
        type="button"
        className="ws-trace-pill"
        aria-expanded={expanded}
        onClick={() => setManualExpanded((prev) => !(prev ?? resolvedDefault))}
      >
        <span className="ws-trace-pill-left">
          {isRunning ? (
            <Loader2 size={13} className="ws-trace-spinner" aria-hidden="true" />
          ) : isStopped ? (
            <Square size={10} className="ws-trace-stopped-icon" fill="currentColor" aria-hidden="true" />
          ) : isRestartInterrupted ? (
            <RefreshCw size={12} className="ws-trace-interrupted-icon" aria-hidden="true" />
          ) : isWorkerCrashed ? (
            <AlertCircle size={13} className="ws-trace-interrupted-icon" aria-hidden="true" />
          ) : (
            <Sparkles size={13} className="ws-trace-sparkle" aria-hidden="true" />
          )}
          <span className={isRunning ? "ws-trace-shimmer" : undefined}>{summaryText}</span>
          {durationText && <span className="ws-trace-time">{durationText}</span>}
        </span>
        {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      </button>

      {expanded && (
        <div className="ws-trace-timeline">
          {steps.map((step) => {
            const stepInterrupted = !isRunning && step.status === "running";
            return (
              <div
                key={step.id}
                className={`ws-trace-step ${
                  step.status === "done"
                    ? "is-done"
                    : stepInterrupted
                      ? isInterrupted
                        ? "is-interrupted"
                        : "is-stopped"
                      : "is-running"
                }`}
              >
                <span className="ws-trace-icon" aria-hidden="true">
                  {step.status === "done" ? (
                    <Check size={12} />
                  ) : stepInterrupted ? (
                    isInterrupted ? (
                      <AlertCircle size={11} />
                    ) : (
                      <Square size={7} fill="currentColor" />
                    )
                  ) : (
                    <span className="ws-thinking-dot" />
                  )}
                </span>
                <span className="ws-trace-step-label">{step.label}</span>
                {step.detail && <span className="ws-trace-detail">{step.detail}</span>}
              </div>
            );
          })}
          {isStopped && (
            <div className="ws-trace-stopped-note" data-testid="agent-process-trace-stopped-note">
              已停止生成
            </div>
          )}
          {interruptedNoteText && (
            <div
              className="ws-trace-interrupted-note"
              data-testid="agent-process-trace-interrupted-note"
            >
              {interruptedNoteText}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
