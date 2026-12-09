import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type ActorRole = components["schemas"]["ActorRole"];
export type ApprovalAction = components["schemas"]["ApprovalAction"];
export type ApprovalActionRequest = components["schemas"]["ApprovalActionRequest"];
export type ApprovalActionResponse = components["schemas"]["ApprovalActionResponse"];
export type ApprovalDetail = components["schemas"]["ApprovalDetail"];
export type ApprovalQueueItem = components["schemas"]["ApprovalQueueItem"];
export type ApprovalQueueResponse = components["schemas"]["ApprovalQueueResponse"];
export type ApprovalStatus = components["schemas"]["ApprovalStatus"];
export type AuditEventDetail = components["schemas"]["AuditEventDetail"];
export type AgentRunTraceDetail = components["schemas"]["AgentRunTraceDetail"];
export type BudgetStatusSummary = components["schemas"]["BudgetStatusSummary"];
export type CaseDetailResponse = components["schemas"]["CaseDetailResponse"];
export type CaseListItem = components["schemas"]["CaseListItem"];
export type CaseListResponse = components["schemas"]["CaseListResponse"];
export type ComplianceReviewEventRequest = components["schemas"]["ComplianceReviewEventRequest"];
export type ComplianceReviewEventResponse = components["schemas"]["ComplianceReviewEventResponse"];
export type ComplianceReviewType = components["schemas"]["ComplianceReviewType"];
export type ComplianceVerdict = components["schemas"]["ComplianceVerdict"];
export type DispositionPlanDetail = components["schemas"]["DispositionPlanDetail"];
export type EvidenceCitation = components["schemas"]["EvidenceCitation"];
export type HealthzResponse = components["schemas"]["HealthzResponse"];
export type OutboundMessageDetail = components["schemas"]["OutboundMessageDetail"];
export type ReadyzResponse = components["schemas"]["ReadyzResponse"];
export type ReopenAmendRequest = components["schemas"]["ReopenAmendRequest"];
export type ReopenAmendResponse = components["schemas"]["ReopenAmendResponse"];
export type RiskLevel = components["schemas"]["RiskLevel"];
export type SandboxResetResponse = components["schemas"]["SandboxResetResponse"];
export type SandboxScenarioItem = components["schemas"]["SandboxScenarioItem"];
export type SandboxScenariosResponse = components["schemas"]["SandboxScenariosResponse"];
export type SystemInfoResponse = components["schemas"]["SystemInfoResponse"];
export type TakeoverReplyRequest = components["schemas"]["TakeoverReplyRequest"];
export type TakeoverReplyResponse = components["schemas"]["TakeoverReplyResponse"];
export type TicketMessageEventRequest = components["schemas"]["TicketMessageEventRequest"];
export type TicketMessageEventResponse = components["schemas"]["TicketMessageEventResponse"];
export type TimelineMessageItem = components["schemas"]["TimelineMessageItem"];

export type EntityType = "Ticket" | "ComplianceReview";

export interface ApiResult<T> {
  ok: boolean;
  status: number;
  data: T | null;
  errorDetail: string | null;
}

export const apiClient = createClient<paths>({
  baseUrl: "",
});

const TOKEN_STORAGE_KEY = "wings.demo_access_token";

export function readStoredAccessToken(): string {
  try {
    const params = new URLSearchParams(window.location.search);
    const fromQuery = params.get("token");
    if (fromQuery && fromQuery.trim().length > 0) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, fromQuery.trim());
      return fromQuery.trim();
    }
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function storeAccessToken(token: string): void {
  try {
    if (token.trim().length > 0) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token.trim());
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage failures in restricted contexts
  }
}

export function buildAuthHeaders(
  actorRole: ActorRole,
  accessToken?: string,
): Record<string, string> {
  const headers: Record<string, string> = {
    "X-Wings-Actor-Role": actorRole,
  };
  const resolvedToken = (accessToken ?? readStoredAccessToken()).trim();
  if (resolvedToken.length > 0) {
    headers.Authorization = `Bearer ${resolvedToken}`;
  }
  return headers;
}

function extractErrorDetail(error: unknown, status: number): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (detail && typeof detail === "object" && "message" in detail) {
      const msg = (detail as { message?: unknown }).message;
      if (typeof msg === "string") {
        return msg;
      }
    }
    try {
      return JSON.stringify(detail);
    } catch {
      return `HTTP ${status}`;
    }
  }
  return `HTTP ${status}`;
}

export async function fetchSystemInfo(
  actorRole: ActorRole,
  accessToken?: string,
): Promise<ApiResult<SystemInfoResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/system/info", {
    headers: buildAuthHeaders(actorRole, accessToken),
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchApprovals(
  actorRole: ActorRole,
  options?: {
    assignedRole?: ActorRole;
    status?: ApprovalStatus | "all";
    overdueOnly?: boolean;
    entityType?: EntityType;
    accessToken?: string;
  },
): Promise<ApiResult<ApprovalQueueResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/approvals", {
    headers: buildAuthHeaders(actorRole, options?.accessToken),
    params: {
      query: {
        assigned_role: options?.assignedRole,
        status: options?.status ?? "pending",
        overdue_only: options?.overdueOnly,
        entity_type: options?.entityType,
      },
    },
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchCases(
  actorRole: ActorRole,
  options?: {
    entityType?: EntityType;
    highSignalOnly?: boolean;
    accessToken?: string;
  },
): Promise<ApiResult<CaseListResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/cases", {
    headers: buildAuthHeaders(actorRole, options?.accessToken),
    params: {
      query: {
        entity_type: options?.entityType,
        high_signal_only: options?.highSignalOnly,
      },
    },
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchCaseDetail(
  actorRole: ActorRole,
  entityType: EntityType,
  entityId: string,
  accessToken?: string,
): Promise<ApiResult<CaseDetailResponse>> {
  const { data, error, response } = await apiClient.GET(
    "/api/v1/cases/{entity_type}/{entity_id}",
    {
      headers: buildAuthHeaders(actorRole, accessToken),
      params: {
        path: {
          entity_type: entityType,
          entity_id: entityId,
        },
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

export async function fetchSandboxScenarios(
  actorRole: ActorRole,
  accessToken?: string,
): Promise<ApiResult<SandboxScenariosResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/sandbox/scenarios", {
    headers: buildAuthHeaders(actorRole, accessToken),
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function resetSandbox(
  actorRole: ActorRole,
  accessToken?: string,
): Promise<ApiResult<SandboxResetResponse>> {
  const { data, error, response } = await apiClient.POST("/api/v1/sandbox/reset", {
    headers: buildAuthHeaders(actorRole, accessToken),
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function ingestTicketMessageEvent(
  actorRole: ActorRole,
  payload: TicketMessageEventRequest,
  accessToken?: string,
): Promise<ApiResult<TicketMessageEventResponse>> {
  const { data, error, response } = await apiClient.POST("/api/v1/events/ticket-messages", {
    headers: buildAuthHeaders(actorRole, accessToken),
    body: payload,
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function ingestComplianceReviewEvent(
  actorRole: ActorRole,
  payload: ComplianceReviewEventRequest,
  accessToken?: string,
): Promise<ApiResult<ComplianceReviewEventResponse>> {
  const { data, error, response } = await apiClient.POST("/api/v1/events/compliance-reviews", {
    headers: buildAuthHeaders(actorRole, accessToken),
    body: payload,
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function executeApprovalAction(
  approvalId: string,
  actorRole: ActorRole,
  payload: ApprovalActionRequest,
  accessToken?: string,
): Promise<ApiResult<ApprovalActionResponse>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/approvals/{approval_id}/actions",
    {
      headers: buildAuthHeaders(actorRole, accessToken),
      params: {
        path: {
          approval_id: approvalId,
        },
        header: {
          "X-Wings-Actor-Role": actorRole,
        },
      },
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

export async function submitHumanTakeoverReply(
  entityType: EntityType,
  entityId: string,
  actorRole: ActorRole,
  payload: TakeoverReplyRequest,
  accessToken?: string,
): Promise<ApiResult<TakeoverReplyResponse>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/entities/{entity_type}/{entity_id}/takeover-reply",
    {
      headers: buildAuthHeaders(actorRole, accessToken),
      params: {
        path: {
          entity_type: entityType,
          entity_id: entityId,
        },
        header: {
          "X-Wings-Actor-Role": actorRole,
        },
      },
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

export async function reopenAndAmendEntity(
  entityType: EntityType,
  entityId: string,
  actorRole: ActorRole,
  payload: ReopenAmendRequest,
  accessToken?: string,
): Promise<ApiResult<ReopenAmendResponse>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/entities/{entity_type}/{entity_id}/reopen-amend",
    {
      headers: buildAuthHeaders(actorRole, accessToken),
      params: {
        path: {
          entity_type: entityType,
          entity_id: entityId,
        },
        header: {
          "X-Wings-Actor-Role": actorRole,
        },
      },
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
