import { extractErrorDetail, notifyAuthErrorIfNeeded } from "./client";

export type TraceStepStatus = "running" | "done";
export type TraceStepKind = "thinking" | "tool" | "writing";

export interface ProgressMeta {
  stepId?: string;
  status?: TraceStepStatus;
  kind?: TraceStepKind;
  detail?: string;
}

export interface AgentTraceStep {
  id: string;
  label: string;
  status: TraceStepStatus;
  kind: TraceStepKind;
  detail?: string;
}

export interface SseEventEnvelope {
  type?: string;
  text?: string;
  message?: string;
  step_id?: string;
  status?: TraceStepStatus;
  kind?: TraceStepKind;
  detail?: string;
  [key: string]: unknown;
}

export function extractProgressMeta(evt: SseEventEnvelope): ProgressMeta {
  return {
    stepId: typeof evt.step_id === "string" ? evt.step_id : undefined,
    status: evt.status === "running" || evt.status === "done" ? evt.status : undefined,
    kind:
      evt.kind === "thinking" || evt.kind === "tool" || evt.kind === "writing"
        ? evt.kind
        : undefined,
    detail: typeof evt.detail === "string" ? evt.detail : undefined,
  };
}

export interface ConsumeSseOptions {
  url: string;
  method: "GET" | "POST";
  body?: unknown;
  lastEventId?: string | null;
  signal?: AbortSignal;
  onUnauthorized?: () => void;
  onEvent: (event: SseEventEnvelope, eventId?: string) => void;
  onError?: (message: string, status?: number) => void;
}

export async function consumeSseStream(options: ConsumeSseOptions): Promise<boolean> {
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
  };
  if (options.lastEventId) {
    headers["Last-Event-ID"] = options.lastEventId;
  }
  let serializedBody: string | undefined;
  if (options.method === "POST") {
    headers["Content-Type"] = "application/json";
    serializedBody = JSON.stringify(options.body ?? {});
  }

  let response: Response;
  try {
    response = await fetch(options.url, {
      method: options.method,
      credentials: "include",
      headers,
      body: serializedBody,
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      return false;
    }
    options.onError?.("网络连接中断，请稍后重试");
    return false;
  }

  if (response.status === 401) {
    notifyAuthErrorIfNeeded(options.url, 401);
    options.onUnauthorized?.();
    return false;
  }

  if (!response.ok || !response.body) {
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    notifyAuthErrorIfNeeded(options.url, response.status, parsed);
    options.onError?.(extractErrorDetail(parsed, response.status), response.status);
    return false;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchFrame = (frameText: string) => {
    const lines = frameText.split(/\r?\n/);
    let frameId: string | undefined;
    const dataParts: string[] = [];
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || line.startsWith(":")) {
        continue;
      }
      if (line.startsWith("id:")) {
        const candidate = line.slice(3).trim();
        if (candidate && !candidate.includes("\0")) {
          frameId = candidate;
        }
        continue;
      }
      if (line.startsWith("data:")) {
        dataParts.push(line.slice(5).trim());
      }
    }
    if (dataParts.length === 0) {
      return;
    }
    const jsonText = dataParts.join("\n");
    if (!jsonText) {
      return;
    }
    let evt: SseEventEnvelope;
    try {
      evt = JSON.parse(jsonText) as SseEventEnvelope;
    } catch {
      // 忽略不完整的 SSE 数据片段
      return;
    }
    if (!evt || typeof evt !== "object") return;
    options.onEvent(evt, frameId);
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        dispatchFrame(frame);
      }
    }

    if (buffer.trim()) {
      dispatchFrame(buffer);
    }
    return true;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      return false;
    }
    options.onError?.("流式连接中断，请稍后重试");
    return false;
  }
}
