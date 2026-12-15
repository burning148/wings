import { apiClient, extractErrorDetail, type ApiResult } from "./client";
import type { components } from "./schema";

export type WorkThreadSummary = components["schemas"]["WorkThreadSummary"];
export type WorkThreadListResponse = components["schemas"]["WorkThreadListResponse"];
export type WorkThreadDetail = components["schemas"]["WorkThreadDetail"];
export type WorkThreadMessageView = components["schemas"]["WorkThreadMessageView"];
export type WorkspaceEvidenceItem = components["schemas"]["WorkspaceEvidenceItem"];
export type WorkspaceDraftView = components["schemas"]["WorkspaceDraftView"];
export type WorkspaceFactCard = components["schemas"]["WorkspaceFactCard"];
export type WorkspaceFactPair = components["schemas"]["WorkspaceFactPair"];
export type WorkspaceActionConfirm = components["schemas"]["WorkspaceActionConfirm"];
export type WorkspaceDiffItem = components["schemas"]["WorkspaceDiffItem"];

export const COPILOT_STARTERS: readonly string[] = [
  "查一下张伟近 7 天在深圳南山仓的考勤和扣款明细",
  "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元",
  "今天还有哪些高危争议或拦截事项需要优先拍板？",
];

export async function fetchWorkspaceThreads(
  query?: string,
): Promise<ApiResult<WorkThreadListResponse>> {
  const trimmed = query?.trim();
  const { data, error, response } = await apiClient.GET("/api/v1/workspace/threads", {
    credentials: "include",
    params: trimmed
      ? {
          query: { q: trimmed },
        }
      : {},
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function createCopilotThread(
  title?: string,
): Promise<ApiResult<WorkThreadDetail>> {
  const { data, error, response } = await apiClient.POST("/api/v1/workspace/threads", {
    credentials: "include",
    body: title ? { title } : {},
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchWorkspaceThreadDetail(
  threadId: string,
): Promise<ApiResult<WorkThreadDetail>> {
  const { data, error, response } = await apiClient.GET(
    "/api/v1/workspace/threads/{thread_id}",
    {
      credentials: "include",
      params: {
        path: { thread_id: threadId },
      },
    },
  );
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function confirmWorkspaceThread(
  threadId: string,
  editedContent?: string | null,
  decisionNote?: string | null,
): Promise<ApiResult<WorkThreadDetail>> {
  const response = await fetch(
    `/api/v1/workspace/threads/${encodeURIComponent(threadId)}/confirm`,
    {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        edited_content: editedContent ?? null,
        decision_note: decisionNote ?? null,
      }),
    },
  );

  let parsed: unknown = null;
  try {
    parsed = await response.json();
  } catch {
    parsed = null;
  }

  if (!response.ok) {
    return {
      ok: false,
      status: response.status,
      data: null,
      errorDetail: extractErrorDetail(parsed, response.status),
    };
  }

  return {
    ok: Boolean(parsed),
    status: response.status,
    data: (parsed as WorkThreadDetail | null) ?? null,
    errorDetail: null,
  };
}

export async function sendThreadMessage(
  threadId: string,
  content: string,
): Promise<ApiResult<WorkThreadDetail>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/workspace/threads/{thread_id}/messages",
    {
      credentials: "include",
      params: { path: { thread_id: threadId } },
      body: { content },
    },
  );
  return {
    ok: response.ok && Boolean(data?.thread),
    status: response.status,
    data: data?.thread ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function confirmThreadAction(
  threadId: string,
  confirmId: string,
): Promise<ApiResult<WorkThreadDetail>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/workspace/threads/{thread_id}/confirm-action/{confirm_id}",
    {
      credentials: "include",
      params: { path: { thread_id: threadId, confirm_id: confirmId } },
    },
  );
  return {
    ok: response.ok && Boolean(data?.thread),
    status: response.status,
    data: data?.thread ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export interface ThreadStreamHandlers {
  onProgress?: (text: string) => void;
  onDone?: (thread: WorkThreadDetail) => void;
  onError?: (message: string) => void;
  signal?: AbortSignal;
}

export async function consumeThreadProgress(
  threadId: string,
  handlers: ThreadStreamHandlers,
): Promise<void> {
  const response = await fetch(
    `/api/v1/workspace/threads/${encodeURIComponent(threadId)}/stream`,
    {
      method: "GET",
      credentials: "include",
      headers: {
        Accept: "text/event-stream",
      },
      signal: handlers.signal,
    },
  );

  if (!response.ok || !response.body) {
    handlers.onError?.(`HTTP ${response.status}`);
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchFrame = (frameText: string) => {
    const lines = frameText.split(/\r?\n/);
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || line.startsWith(":") || !line.startsWith("data:")) {
        continue;
      }
      const jsonText = line.slice(5).trim();
      if (!jsonText) {
        continue;
      }
      try {
        const evt = JSON.parse(jsonText) as {
          type?: string;
          text?: string;
          thread?: WorkThreadDetail;
          message?: string;
        };
        if (evt.type === "progress" && typeof evt.text === "string") {
          handlers.onProgress?.(evt.text);
        } else if (evt.type === "done" && evt.thread) {
          handlers.onDone?.(evt.thread);
        } else if (evt.type === "error" && typeof evt.message === "string") {
          handlers.onError?.(evt.message);
        }
      } catch {
        // Ignore malformed SSE payload fragments
      }
    }
  };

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
}
