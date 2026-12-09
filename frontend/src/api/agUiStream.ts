import {
  buildAuthHeaders,
  type ActorRole,
  type AgentRunTraceDetail,
  type EntityType,
} from "./client";

export type AgUiStepTone = "done" | "running" | "warn";

export interface AgUiDisplayStep {
  id: string;
  eventType: string;
  label: string;
  tone: AgUiStepTone;
  meta: string;
}

export interface AgUiStreamOutcome {
  finished: boolean;
  alreadyClaimed: boolean;
  errorMessage: string | null;
}

function asString(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return "";
}

export function formatLiveAgUiEvent(
  event: Record<string, unknown>,
  seq: number,
): AgUiDisplayStep {
  const eventType = asString(event.type) || "EVENT";
  const ts = asString(event.timestamp);
  const timeLabel = ts.length >= 19 ? ts.slice(11, 19) : `#${seq}`;

  if (eventType === "RUN_STARTED") {
    const threadId = asString(event.threadId);
    const turnNo = asString(event.turnNo);
    return {
      id: `live-${seq}`,
      eventType,
      label: `启动运行 · thread_id = ${threadId} (Turn ${turnNo})`,
      tone: "running",
      meta: timeLabel,
    };
  }

  if (eventType === "STEP_STARTED") {
    const stepName = asString(event.stepName);
    const detail = asString(event.detail);
    return {
      id: `live-${seq}`,
      eventType,
      label: detail ? `${stepName}：${detail}` : `执行节点：${stepName}`,
      tone: "done",
      meta: timeLabel,
    };
  }

  if (eventType === "TOOL_CALL_START") {
    const name = asString(event.toolCallName);
    let argsStr = "";
    try {
      argsStr = JSON.stringify(event.args ?? {});
    } catch {
      argsStr = "{}";
    }
    return {
      id: `live-${seq}`,
      eventType,
      label: `只读工具调用 ${name}(${argsStr})`,
      tone: "running",
      meta: timeLabel,
    };
  }

  if (eventType === "TOOL_CALL_RESULT") {
    const name = asString(event.toolCallName);
    const summary = asString(event.summary);
    const count = asString(event.evidenceCount);
    const emptyReason = asString(event.emptyReason);
    return {
      id: `live-${seq}`,
      eventType,
      label: `${name} → ${summary}${count ? `（引证 ${count} 条）` : ""}${emptyReason ? ` [empty: ${emptyReason}]` : ""}`,
      tone: emptyReason ? "warn" : "done",
      meta: timeLabel,
    };
  }

  if (eventType === "STATE_SNAPSHOT") {
    const snapshot = (event.snapshot ?? {}) as Record<string, unknown>;
    const status = asString(snapshot.status);
    const risk = asString(snapshot.risk_level);
    const reasons = Array.isArray(snapshot.guardrail_reasons)
      ? (snapshot.guardrail_reasons as unknown[]).map(asString).filter(Boolean).join(", ")
      : "";
    return {
      id: `live-${seq}`,
      eventType,
      label: `状态快照：status=${status} · RiskLevel=${risk}${reasons ? ` · 护栏=[${reasons}]` : ""}`,
      tone: risk === "high" ? "warn" : "done",
      meta: timeLabel,
    };
  }

  if (eventType === "INTERRUPT") {
    const payload = (event.payload ?? {}) as Record<string, unknown>;
    const approvalId = asString(payload.approval_request_id);
    const role = asString(payload.assigned_role);
    const risk = asString(payload.risk_level);
    return {
      id: `live-${seq}`,
      eventType,
      label: `挂起等待人工审批单 ${approvalId}（分派 ${role} · RiskLevel=${risk}）`,
      tone: "warn",
      meta: "挂起中",
    };
  }

  if (eventType === "RUN_FINISHED") {
    const status = asString(event.status);
    return {
      id: `live-${seq}`,
      eventType,
      label: `运行结束 · 最终状态 = ${status}`,
      tone: status === "pending_approval" || status === "human_takeover" ? "warn" : "done",
      meta: timeLabel,
    };
  }

  if (eventType === "RUN_ERROR") {
    const message = asString(event.message) || asString(event.code);
    return {
      id: `live-${seq}`,
      eventType,
      label: `运行异常：${message}`,
      tone: "warn",
      meta: "错误",
    };
  }

  return {
    id: `live-${seq}`,
    eventType,
    label: JSON.stringify(event),
    tone: "done",
    meta: timeLabel,
  };
}

export function hydrateStepsFromTraces(traces: AgentRunTraceDetail[]): AgUiDisplayStep[] {
  const steps: AgUiDisplayStep[] = [];
  for (const trace of traces) {
    steps.push({
      id: `${trace.id}-start`,
      eventType: "RUN_STARTED",
      label: `thread_id = ${trace.thread_id} (Turn ${trace.turn_no} · ${trace.model_provider}/${trace.model_id})`,
      tone: "done",
      meta: `${trace.total_ms}ms`,
    });

    const spans = trace.step_spans ?? [];
    spans.forEach((span, idx) => {
      const name = asString(span.name) || `step_${idx + 1}`;
      const status = asString(span.status);
      const startNs = typeof span.start_time_ns === "number" ? span.start_time_ns : 0;
      const endNs = typeof span.end_time_ns === "number" ? span.end_time_ns : 0;
      const durationMs =
        startNs > 0 && endNs >= startNs ? `${Math.round((endNs - startNs) / 1_000_000)}ms` : "-";

      if (name.startsWith("tool:")) {
        const toolName = name.slice(5);
        const summary = asString(span.summary);
        const evidenceCount = asString(span.evidence_count);
        const emptyReason = asString(span.empty_reason);
        steps.push({
          id: `${trace.id}-span-${idx}`,
          eventType: "TOOL_CALL_RESULT",
          label: `${toolName} → ${summary}${evidenceCount ? `（引证 ${evidenceCount} 条）` : ""}${emptyReason ? ` [empty: ${emptyReason}]` : ""}`,
          tone: emptyReason ? "warn" : "done",
          meta: durationMs,
        });
      } else {
        const extraDetail =
          asString(span.reason) ||
          asString(span.target_status) ||
          (Array.isArray(span.guardrail_reasons)
            ? (span.guardrail_reasons as unknown[]).map(asString).join(", ")
            : "");
        steps.push({
          id: `${trace.id}-span-${idx}`,
          eventType: status === "error" ? "GUARDRAIL_WARN" : "STEP_STARTED",
          label: extraDetail ? `${name}：${extraDetail}` : name,
          tone: status === "error" ? "warn" : "done",
          meta: durationMs,
        });
      }
    });

    steps.push({
      id: `${trace.id}-finish`,
      eventType: trace.status === "interrupted" ? "INTERRUPT" : "RUN_FINISHED",
      label:
        trace.status === "interrupted"
          ? `Turn ${trace.turn_no} 已挂起等待人工审批单（费用 ¥${Number(trace.estimated_cost_cny).toFixed(4)}）`
          : `Turn ${trace.turn_no} 状态：${trace.status}（费用 ¥${Number(trace.estimated_cost_cny).toFixed(4)}）`,
      tone: trace.status === "completed" ? "done" : "warn",
      meta: `TTFT ${trace.ttft_ms}ms`,
    });
  }
  return steps;
}

export async function consumeAgUiRunStream(params: {
  entityType: EntityType;
  entityId: string;
  turnNo: number;
  threadId?: string | null;
  actorRole: ActorRole;
  accessToken?: string;
  signal?: AbortSignal;
  onStep: (step: AgUiDisplayStep, rawEvent: Record<string, unknown>) => void;
}): Promise<AgUiStreamOutcome> {
  const response = await fetch("/api/v1/ag-ui/runs", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...buildAuthHeaders(params.actorRole, params.accessToken),
    },
    body: JSON.stringify({
      entity_type: params.entityType,
      entity_id: params.entityId,
      turn_no: params.turnNo,
      thread_id: params.threadId ?? undefined,
    }),
    signal: params.signal,
  });

  if (response.status === 409) {
    return {
      finished: true,
      alreadyClaimed: true,
      errorMessage: null,
    };
  }

  if (!response.ok || !response.body) {
    let errText = `AG-UI stream HTTP ${response.status}`;
    try {
      const bodyText = await response.text();
      if (bodyText) {
        errText = `${errText}: ${bodyText}`;
      }
    } catch {
      // Ignore parse failure
    }
    return {
      finished: false,
      alreadyClaimed: false,
      errorMessage: errText,
    };
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let seq = 0;

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      const lines = frame.split(/\r?\n/);
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line || line.startsWith(":")) {
          // Ignore empty lines and `: keepalive` heartbeat comments
          continue;
        }
        if (line.startsWith("data:")) {
          const jsonPart = line.slice(5).trim();
          if (!jsonPart) {
            continue;
          }
          try {
            const parsed = JSON.parse(jsonPart) as Record<string, unknown>;
            seq += 1;
            const step = formatLiveAgUiEvent(parsed, seq);
            params.onStep(step, parsed);
          } catch {
            // Skip malformed partial frame
          }
        }
      }
    }
  }

  return {
    finished: true,
    alreadyClaimed: false,
    errorMessage: null,
  };
}
