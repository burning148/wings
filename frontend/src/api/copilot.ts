import { extractErrorDetail, notifyAuthErrorIfNeeded, type ApiResult } from "./client";
import type { components } from "./schema";
import { consumeSseStream, extractProgressMeta, type ProgressMeta } from "./sse";

export type CopilotDiffItem = components["schemas"]["CopilotDiffItem"];
export type CopilotDraftPayload = components["schemas"]["CopilotDraftPayload"];
export type CopilotMessageResponse = components["schemas"]["CopilotMessageResponse"];
type WorkThreadDetail = components["schemas"]["WorkThreadDetail"];

export interface CopilotStreamHandlers {
  onEventId?: (eventId: string) => void;
  onProgress?: (text: string, meta?: ProgressMeta) => void;
  onDelta?: (chunk: string) => void;
  onDone?: (thread: WorkThreadDetail, copilotDraft: CopilotDraftPayload | null) => void;
  onError?: (message: string) => void;
  onUnauthorized?: () => void;
  signal?: AbortSignal;
}

export async function streamCopilotMessage(
  threadId: string,
  content: string,
  handlers: CopilotStreamHandlers,
): Promise<boolean> {
  let receivedDone = false;
  await consumeSseStream({
    url: `/api/v1/workspace/copilot/${encodeURIComponent(threadId)}/messages/stream`,
    method: "POST",
    body: { content },
    signal: handlers.signal,
    onUnauthorized: handlers.onUnauthorized,
    onError: handlers.onError,
    onEvent: (evt, eventId) => {
      if (eventId) {
        handlers.onEventId?.(eventId);
      }
      if (evt.type === "progress" && typeof evt.text === "string") {
        handlers.onProgress?.(evt.text, extractProgressMeta(evt));
      } else if (evt.type === "delta" && typeof evt.text === "string") {
        handlers.onDelta?.(evt.text);
      } else if (evt.type === "done" && evt.thread && typeof evt.thread === "object") {
        receivedDone = true;
        const draft =
          evt.copilot_draft && typeof evt.copilot_draft === "object"
            ? (evt.copilot_draft as CopilotDraftPayload)
            : null;
        handlers.onDone?.(evt.thread as WorkThreadDetail, draft);
      } else if (evt.type === "error" && typeof evt.message === "string") {
        handlers.onError?.(evt.message);
      }
    },
  });
  return receivedDone;
}

export async function sendCopilotMessage(
  threadId: string,
  content: string,
): Promise<ApiResult<CopilotMessageResponse>> {
  const response = await fetch(
    `/api/v1/workspace/copilot/${encodeURIComponent(threadId)}/messages`,
    {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ content }),
    },
  );

  let parsed: unknown = null;
  try {
    parsed = await response.json();
  } catch {
    parsed = null;
  }

  if (!response.ok || !parsed || typeof parsed !== "object") {
    notifyAuthErrorIfNeeded(
      `/api/v1/workspace/copilot/${encodeURIComponent(threadId)}/messages`,
      response.status,
      parsed,
    );
    return {
      ok: false,
      status: response.status,
      data: null,
      errorDetail: extractErrorDetail(parsed, response.status),
    };
  }

  return {
    ok: true,
    status: response.status,
    data: parsed as CopilotMessageResponse,
    errorDetail: null,
  };
}
