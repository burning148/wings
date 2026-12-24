import { apiClient, extractErrorDetail, notifyAuthErrorIfNeeded, type ApiResult } from "./client";
import type { components } from "./schema";
import {
  consumeSseStream,
  extractProgressMeta,
  type ProgressMeta,
  type SseEventEnvelope,
} from "./sse";

export type WorkThreadSummary = components["schemas"]["WorkThreadSummary"];
export type WorkThreadRunStatus = WorkThreadSummary["run_status"];
export type WorkThreadListResponse = components["schemas"]["WorkThreadListResponse"];
export type WorkThreadDetail = components["schemas"]["WorkThreadDetail"];
export type WorkThreadMessageView = components["schemas"]["WorkThreadMessageView"];
export type WorkThreadTrace = components["schemas"]["WorkThreadTrace"];
export type WorkThreadTraceStep = components["schemas"]["WorkThreadTraceStep"];
export type TraceFinishReason = WorkThreadTrace["finish_reason"];
export type WorkspaceEvidenceItem = components["schemas"]["WorkspaceEvidenceItem"];
export type WorkspaceDraftView = components["schemas"]["WorkspaceDraftView"];
export type WorkspaceFactCard = components["schemas"]["WorkspaceFactCard"];
export type WorkspaceFactPair = components["schemas"]["WorkspaceFactPair"];
export type WorkspaceActionConfirm = components["schemas"]["WorkspaceActionConfirm"];
export type WorkspaceDiffItem = components["schemas"]["WorkspaceDiffItem"];
export type UpdateThreadViewStateRequest = components["schemas"]["UpdateThreadViewStateRequest"];
export type ThreadViewStateResponse = components["schemas"]["ThreadViewStateResponse"];
export type ThreadListView = "active" | "archived";
type CopilotDraftPayload = components["schemas"]["CopilotDraftPayload"];

export const COPILOT_STARTERS: readonly string[] = [
  "查一下张伟近 7 天在深圳南山仓的考勤和扣款明细",
  "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元",
  "今天还有哪些高危争议或拦截事项需要优先拍板？",
];

export interface FetchWorkspaceThreadsOptions {
  cursor?: string | null;
  limit?: number;
}

export async function fetchWorkspaceThreads(
  query?: string,
  view: ThreadListView = "active",
  options?: FetchWorkspaceThreadsOptions,
): Promise<ApiResult<WorkThreadListResponse>> {
  const trimmed = query?.trim();
  const queryParams: {
    q?: string;
    view?: ThreadListView;
    cursor?: string;
    limit?: number;
  } = {};
  if (trimmed) {
    queryParams.q = trimmed;
  }
  if (view !== "active") {
    queryParams.view = view;
  }
  if (options?.cursor) {
    queryParams.cursor = options.cursor;
  }
  if (typeof options?.limit === "number") {
    queryParams.limit = options.limit;
  }
  const { data, error, response } = await apiClient.GET("/api/v1/workspace/threads", {
    credentials: "include",
    params: Object.keys(queryParams).length > 0 ? { query: queryParams } : {},
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function updateThreadViewState(
  threadId: string,
  payload: UpdateThreadViewStateRequest,
): Promise<ApiResult<ThreadViewStateResponse>> {
  const { data, error, response } = await apiClient.PATCH(
    "/api/v1/workspace/threads/{thread_id}/view-state",
    {
      credentials: "include",
      params: { path: { thread_id: threadId } },
      body: payload,
    },
  );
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
    notifyAuthErrorIfNeeded(
      `/api/v1/workspace/threads/${encodeURIComponent(threadId)}/confirm`,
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
  onEventId?: (eventId: string) => void;
  onProgress?: (text: string, meta?: ProgressMeta) => void;
  onDelta?: (chunk: string) => void;
  onDone?: (thread: WorkThreadDetail) => void;
  onError?: (message: string) => void;
  onUnauthorized?: () => void;
  signal?: AbortSignal;
}

interface WorkspaceSseDispatchHandlers {
  onProgress?: (text: string, meta?: ProgressMeta) => void;
  onDelta?: (chunk: string) => void;
  onDone?: (
    thread: WorkThreadDetail,
    copilotDraft: CopilotDraftPayload | null,
    stopped: boolean,
    finishReason?: TraceFinishReason,
  ) => void;
  onError?: (message: string) => void;
}

function normalizeTraceFinishReason(raw: unknown, stoppedFlag: unknown): TraceFinishReason | undefined {
  if (
    raw === "completed" ||
    raw === "stopped" ||
    raw === "interrupted_by_restart" ||
    raw === "worker_crashed"
  ) {
    return raw;
  }
  if (stoppedFlag) {
    return "stopped";
  }
  return undefined;
}

function dispatchWorkspaceSseEvent(
  evt: SseEventEnvelope,
  handlers: WorkspaceSseDispatchHandlers,
): boolean {
  if (evt.type === "progress" && typeof evt.text === "string") {
    handlers.onProgress?.(evt.text, extractProgressMeta(evt));
    return false;
  }
  if (evt.type === "delta" && typeof evt.text === "string") {
    handlers.onDelta?.(evt.text);
    return false;
  }
  if (evt.type === "done" && evt.thread && typeof evt.thread === "object") {
    const draft =
      evt.copilot_draft && typeof evt.copilot_draft === "object"
        ? (evt.copilot_draft as CopilotDraftPayload)
        : null;
    const finishReason = normalizeTraceFinishReason(evt.finish_reason, evt.stopped);
    const isStopped = Boolean(evt.stopped) || finishReason === "stopped";
    handlers.onDone?.(evt.thread as WorkThreadDetail, draft, isStopped, finishReason);
    return true;
  }
  if (evt.type === "error" && typeof evt.message === "string") {
    handlers.onError?.(evt.message);
  }
  return false;
}

export async function streamThreadMessage(
  threadId: string,
  content: string,
  handlers: ThreadStreamHandlers,
): Promise<boolean> {
  let receivedDone = false;
  await consumeSseStream({
    url: `/api/v1/workspace/threads/${encodeURIComponent(threadId)}/messages/stream`,
    method: "POST",
    body: { content },
    signal: handlers.signal,
    onUnauthorized: handlers.onUnauthorized,
    onError: handlers.onError,
    onEvent: (evt, eventId) => {
      if (eventId) {
        handlers.onEventId?.(eventId);
      }
      if (
        dispatchWorkspaceSseEvent(evt, {
          onProgress: handlers.onProgress,
          onDelta: handlers.onDelta,
          onDone: (thread) => handlers.onDone?.(thread),
          onError: handlers.onError,
        })
      ) {
        receivedDone = true;
      }
    },
  });
  return receivedDone;
}

export interface NewThreadStreamHandlers {
  onEventId?: (eventId: string) => void;
  onThreadCreated?: (info: { threadId: string; title: string }) => void;
  onProgress?: (text: string, meta?: ProgressMeta) => void;
  onDelta?: (chunk: string) => void;
  onDone?: (thread: WorkThreadDetail, copilotDraft: CopilotDraftPayload | null) => void;
  onError?: (message: string) => void;
  onUnauthorized?: () => void;
  signal?: AbortSignal;
}

export async function streamNewThreadMessage(
  content: string,
  handlers: NewThreadStreamHandlers,
): Promise<boolean> {
  let receivedDone = false;
  await consumeSseStream({
    url: "/api/v1/workspace/threads/messages/stream",
    method: "POST",
    body: { content },
    signal: handlers.signal,
    onUnauthorized: handlers.onUnauthorized,
    onError: handlers.onError,
    onEvent: (evt, eventId) => {
      if (eventId) {
        handlers.onEventId?.(eventId);
      }
      if (
        evt.type === "thread_created" &&
        typeof evt.thread_id === "string" &&
        typeof evt.title === "string"
      ) {
        handlers.onThreadCreated?.({
          threadId: evt.thread_id,
          title: evt.title,
        });
        return;
      }
      if (
        dispatchWorkspaceSseEvent(evt, {
          onProgress: handlers.onProgress,
          onDelta: handlers.onDelta,
          onDone: (thread, draft) => handlers.onDone?.(thread, draft),
          onError: handlers.onError,
        })
      ) {
        receivedDone = true;
      }
    },
  });
  return receivedDone;
}

export async function consumeThreadProgress(
  threadId: string,
  handlers: ThreadStreamHandlers,
): Promise<void> {
  await consumeSseStream({
    url: `/api/v1/workspace/threads/${encodeURIComponent(threadId)}/stream`,
    method: "GET",
    signal: handlers.signal,
    onUnauthorized: handlers.onUnauthorized,
    onError: handlers.onError,
    onEvent: (evt) => {
      dispatchWorkspaceSseEvent(evt, {
        onProgress: handlers.onProgress,
        onDelta: handlers.onDelta,
        onDone: (thread) => handlers.onDone?.(thread),
        onError: handlers.onError,
      });
    },
  });
}

export interface ReconnectRunStreamHandlers {
  lastEventId?: string | null;
  onEventId?: (eventId: string) => void;
  onProgress?: (text: string, meta?: ProgressMeta) => void;
  onDelta?: (chunk: string) => void;
  onDone?: (
    thread: WorkThreadDetail,
    copilotDraft: CopilotDraftPayload | null,
    stopped: boolean,
    finishReason?: TraceFinishReason,
  ) => void;
  onError?: (message: string, status?: number) => void;
  onUnauthorized?: () => void;
  signal?: AbortSignal;
}

export async function reconnectThreadRunStream(
  threadId: string,
  handlers: ReconnectRunStreamHandlers,
): Promise<boolean> {
  let receivedDone = false;
  await consumeSseStream({
    url: `/api/v1/workspace/threads/${encodeURIComponent(threadId)}/run/stream`,
    method: "GET",
    lastEventId: handlers.lastEventId,
    signal: handlers.signal,
    onUnauthorized: handlers.onUnauthorized,
    onError: (msg, status) => handlers.onError?.(msg, status),
    onEvent: (evt, eventId) => {
      if (eventId) {
        handlers.onEventId?.(eventId);
      }
      if (dispatchWorkspaceSseEvent(evt, handlers)) {
        receivedDone = true;
      }
    },
  });
  return receivedDone;
}

export async function stopThreadRun(threadId: string): Promise<ApiResult<WorkThreadDetail>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/workspace/threads/{thread_id}/run/stop",
    {
      credentials: "include",
      params: { path: { thread_id: threadId } },
    },
  );
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}
