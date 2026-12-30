import { apiClient, extractErrorDetail, notifyAuthErrorIfNeeded, type ApiResult } from "./client";
import type { components } from "./schema";
import {
  consumeSseStream,
  extractProgressMeta,
  type ProgressMeta,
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
export type ActionProposalPayload = components["schemas"]["ActionProposalPayload"];
export type ResolveThreadActionRequest = components["schemas"]["ResolveThreadActionRequest"];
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
  actionEdits?: components["schemas"]["ConfirmWorkThreadRequest"]["action_edits"],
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
        action_edits: actionEdits ?? {},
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
  payload?: ResolveThreadActionRequest,
): Promise<ApiResult<WorkThreadDetail>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/workspace/threads/{thread_id}/confirm-action/{confirm_id}",
    {
      credentials: "include",
      params: { path: { thread_id: threadId, confirm_id: confirmId } },
      body: payload,
    },
  );
  return {
    ok: response.ok && Boolean(data?.thread),
    status: response.status,
    data: data?.thread ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export type WorkThreadStreamSource =
  | { kind: "new" }
  | { kind: "copilot" | "command" | "resume" | "progress"; threadId: string };

export type WorkThreadStreamEvent =
  | { type: "created"; threadId: string; title: string }
  | { type: "progress"; text: string; meta: ProgressMeta }
  | { type: "delta"; text: string }
  | { type: "done"; thread: WorkThreadDetail; draft: CopilotDraftPayload | null; finishReason?: TraceFinishReason }
  | { type: "error"; message: string };

interface WorkThreadStreamOptions {
  content?: string;
  cursor?: string;
  signal: AbortSignal;
  onEvent: (event: WorkThreadStreamEvent, cursor?: string) => void;
  onError: (message: string, status?: number) => void;
}

export function openWorkThreadStream(source: WorkThreadStreamSource, options: WorkThreadStreamOptions) {
  const root = "/api/v1/workspace";
  const id = source.kind === "new" ? "" : encodeURIComponent(source.threadId);
  const thread = `${root}/threads/${id}`;
  const urls = {
    new: `${root}/threads/messages/stream`,
    copilot: `${root}/copilot/${id}/messages/stream`,
    command: `${thread}/messages/stream`,
    resume: `${thread}/run/stream`,
    progress: `${thread}/stream`,
  };
  return consumeSseStream({
    url: urls[source.kind],
    method: source.kind === "resume" || source.kind === "progress" ? "GET" : "POST",
    body: { content: options.content },
    lastEventId: options.cursor,
    signal: options.signal,
    onError: options.onError,
    onUnauthorized: () => options.onError("会话已失效，请重新登录", 401),
    onEvent: (event, cursor) => {
      if (event.type === "thread_created" && typeof event.thread_id === "string" && typeof event.title === "string") {
        options.onEvent({ type: "created", threadId: event.thread_id, title: event.title }, cursor);
      } else if (event.type === "progress" && typeof event.text === "string") {
        options.onEvent({ type: "progress", text: event.text, meta: extractProgressMeta(event) }, cursor);
      } else if (event.type === "delta" && typeof event.text === "string") {
        options.onEvent({ type: "delta", text: event.text }, cursor);
      } else if (event.type === "done" && event.thread && typeof event.thread === "object") {
        const reason = event.finish_reason;
        const finishReason =
          reason === "completed" || reason === "stopped" ||
          reason === "interrupted_by_restart" || reason === "worker_crashed"
            ? reason
            : event.stopped ? "stopped" : undefined;
        options.onEvent({
          type: "done",
          thread: event.thread as WorkThreadDetail,
          draft: event.copilot_draft && typeof event.copilot_draft === "object"
            ? event.copilot_draft as CopilotDraftPayload
            : null,
          finishReason,
        }, cursor);
      } else if (event.type === "error" && typeof event.message === "string") {
        options.onEvent({ type: "error", message: event.message }, cursor);
      }
    },
  });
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
