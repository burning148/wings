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
