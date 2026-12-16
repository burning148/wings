import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Loader2, Sparkles } from "lucide-react";
import type { AgentTraceStep } from "../api/sse";

interface AgentProcessTraceProps {
  steps: AgentTraceStep[];
  isRunning: boolean;
  elapsedSeconds: number;
  defaultExpanded?: boolean;
}

export function AgentProcessTrace({
  steps,
  isRunning,
  elapsedSeconds,
  defaultExpanded,
}: AgentProcessTraceProps) {
  const [manualExpanded, setManualExpanded] = useState<boolean | null>(null);

  if (steps.length === 0) {
    return null;
  }

  const resolvedDefault = defaultExpanded ?? isRunning;
  const expanded = manualExpanded !== null ? manualExpanded : resolvedDefault;
  const runningStep = [...steps].reverse().find((s) => s.status === "running");
  const doneCount = steps.filter((s) => s.status === "done").length;

  const summaryText = isRunning
    ? (runningStep?.label ?? "正在核查业务事实与合规边界…")
    : `已完成 ${doneCount || steps.length} 步核查`;

  const durationText =
    elapsedSeconds > 0 ? ` · ${elapsedSeconds.toFixed(1)}s` : "";

  return (
    <div
      className={`ws-trace-wrap ${isRunning ? "is-running" : "is-done"}`}
      data-testid={isRunning ? "workspace-thinking-line" : "agent-process-trace"}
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
          {steps.map((step) => (
            <div
              key={step.id}
              className={`ws-trace-step ${step.status === "running" ? "is-running" : "is-done"}`}
            >
              <span className="ws-trace-icon" aria-hidden="true">
                {step.status === "done" ? (
                  <Check size={12} />
                ) : (
                  <span className="ws-thinking-dot" />
                )}
              </span>
              <span className="ws-trace-step-label">{step.label}</span>
              {step.detail && <span className="ws-trace-detail">{step.detail}</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
