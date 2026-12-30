import { apiClient, extractErrorDetail, type ApiResult } from "./client";
import type { components } from "./schema";

export type StaffAccountSummary = components["schemas"]["StaffAccountSummary"];
export type StaffAccountListResponse = components["schemas"]["StaffAccountListResponse"];
export type CreateStaffAccountRequest = components["schemas"]["CreateStaffAccountRequest"];
export type UpdateStaffAccountRequest = components["schemas"]["UpdateStaffAccountRequest"];
export type ResetStaffPasswordRequest = components["schemas"]["ResetStaffPasswordRequest"];
export type SetStaffStatusRequest = components["schemas"]["SetStaffStatusRequest"];
export type PermissionItem = components["schemas"]["PermissionItem"];
export type PermissionListResponse = components["schemas"]["PermissionListResponse"];
export type RoleSummary = components["schemas"]["RoleSummary"];
export type RoleListResponse = components["schemas"]["RoleListResponse"];
export type CreateRoleRequest = components["schemas"]["CreateRoleRequest"];
export type UpdateRoleRequest = components["schemas"]["UpdateRoleRequest"];
export type OrgTreeResponse = components["schemas"]["OrgTreeResponse"];
export type OrgClientItem = components["schemas"]["OrgClientItem"];
export type OrgSiteItem = components["schemas"]["OrgSiteItem"];
export type DataScopePayload = components["schemas"]["DataScopePayload"];
export type UpdateStaffDataScopeRequest = components["schemas"]["UpdateStaffDataScopeRequest"];
export type StaffDataScopeResponse = components["schemas"]["StaffDataScopeResponse"];
export type StaffEffectiveAccessResponse = components["schemas"]["StaffEffectiveAccessResponse"];
export type AuditActorType = components["schemas"]["ActorType"];
export type SecurityAuditEventItem = components["schemas"]["SecurityAuditEventItem"];
export type SecurityAuditEventListResponse =
  components["schemas"]["SecurityAuditEventListResponse"];

export interface AdminStaffListParams {
  q?: string;
  is_active?: boolean | null;
  role_code?: string;
  limit?: number;
  offset?: number;
}

export async function fetchAdminStaffList(
  params: AdminStaffListParams = {},
): Promise<ApiResult<StaffAccountListResponse>> {
  const query: {
    q?: string | null;
    is_active?: boolean | null;
    role_code?: string | null;
    limit?: number;
    offset?: number;
  } = {};
  if (params.q?.trim()) {
    query.q = params.q.trim();
  }
  if (typeof params.is_active === "boolean") {
    query.is_active = params.is_active;
  }
  if (params.role_code?.trim()) {
    query.role_code = params.role_code.trim();
  }
  if (typeof params.limit === "number") {
    query.limit = params.limit;
  }
  if (typeof params.offset === "number") {
    query.offset = params.offset;
  }
  const { data, error, response } = await apiClient.GET("/api/v1/admin/staff", {
    credentials: "include",
    params: Object.keys(query).length > 0 ? { query } : {},
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchAdminStaffDetail(
  staffId: string,
): Promise<ApiResult<StaffAccountSummary>> {
  const { data, error, response } = await apiClient.GET("/api/v1/admin/staff/{staff_id}", {
    credentials: "include",
    params: { path: { staff_id: staffId } },
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function createAdminStaff(
  body: CreateStaffAccountRequest,
): Promise<ApiResult<StaffAccountSummary>> {
  const { data, error, response } = await apiClient.POST("/api/v1/admin/staff", {
    credentials: "include",
    body,
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function updateAdminStaff(
  staffId: string,
  body: UpdateStaffAccountRequest,
): Promise<ApiResult<StaffAccountSummary>> {
  const { data, error, response } = await apiClient.PATCH("/api/v1/admin/staff/{staff_id}", {
    credentials: "include",
    params: { path: { staff_id: staffId } },
    body,
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function resetAdminStaffPassword(
  staffId: string,
  body: ResetStaffPasswordRequest,
): Promise<ApiResult<StaffAccountSummary>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/admin/staff/{staff_id}/reset-password",
    {
      credentials: "include",
      params: { path: { staff_id: staffId } },
      body,
    },
  );
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function setAdminStaffStatus(
  staffId: string,
  body: SetStaffStatusRequest,
): Promise<ApiResult<StaffAccountSummary>> {
  const { data, error, response } = await apiClient.POST(
    "/api/v1/admin/staff/{staff_id}/status",
    {
      credentials: "include",
      params: { path: { staff_id: staffId } },
      body,
    },
  );
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchAdminPermissions(): Promise<ApiResult<PermissionListResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/admin/permissions", {
    credentials: "include",
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchAdminRoles(): Promise<ApiResult<RoleListResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/admin/roles", {
    credentials: "include",
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function createAdminRole(
  body: CreateRoleRequest,
): Promise<ApiResult<RoleSummary>> {
  const { data, error, response } = await apiClient.POST("/api/v1/admin/roles", {
    credentials: "include",
    body,
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function updateAdminRole(
  roleId: string,
  body: UpdateRoleRequest,
): Promise<ApiResult<RoleSummary>> {
  const { data, error, response } = await apiClient.PATCH("/api/v1/admin/roles/{role_id}", {
    credentials: "include",
    params: { path: { role_id: roleId } },
    body,
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function deleteAdminRole(
  roleId: string,
  reason?: string,
): Promise<ApiResult<null>> {
  const { error, response } = await apiClient.DELETE("/api/v1/admin/roles/{role_id}", {
    credentials: "include",
    params: {
      path: { role_id: roleId },
      ...(reason?.trim() ? { query: { reason: reason.trim() } } : {}),
    },
  });
  return {
    ok: response.ok,
    status: response.status,
    data: null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchAdminOrgTree(): Promise<ApiResult<OrgTreeResponse>> {
  const { data, error, response } = await apiClient.GET("/api/v1/admin/org-tree", {
    credentials: "include",
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function updateAdminStaffDataScope(
  staffId: string,
  body: UpdateStaffDataScopeRequest,
): Promise<ApiResult<StaffDataScopeResponse>> {
  const { data, error, response } = await apiClient.PUT(
    "/api/v1/admin/staff/{staff_id}/data-scope",
    {
      credentials: "include",
      params: { path: { staff_id: staffId } },
      body,
    },
  );
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export async function fetchAdminStaffEffectiveAccess(
  staffId: string,
): Promise<ApiResult<StaffEffectiveAccessResponse>> {
  const { data, error, response } = await apiClient.GET(
    "/api/v1/admin/staff/{staff_id}/effective-access",
    {
      credentials: "include",
      params: { path: { staff_id: staffId } },
    },
  );
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}

export interface AdminAuditQueryParams {
  category?: string;
  event_type?: string;
  actor_staff_id?: string;
  actor_type?: AuditActorType;
  actor_id?: string;
  target_type?: string;
  target_id?: string;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}

export async function fetchAdminAuditEvents(
  params: AdminAuditQueryParams = {},
): Promise<ApiResult<SecurityAuditEventListResponse>> {
  const query: {
    category?: string | null;
    event_type?: string | null;
    actor_staff_id?: string | null;
    actor_type?: AuditActorType;
    actor_id?: string;
    target_type?: string | null;
    target_id?: string | null;
    since?: string | null;
    until?: string | null;
    limit?: number;
    offset?: number;
  } = {};
  if (params.category?.trim()) query.category = params.category.trim();
  if (params.event_type?.trim()) query.event_type = params.event_type.trim();
  if (params.actor_staff_id?.trim()) query.actor_staff_id = params.actor_staff_id.trim();
  if (params.actor_type) query.actor_type = params.actor_type;
  if (params.actor_id?.trim()) query.actor_id = params.actor_id.trim();
  if (params.target_type?.trim()) query.target_type = params.target_type.trim();
  if (params.target_id?.trim()) query.target_id = params.target_id.trim();
  if (params.since?.trim()) query.since = params.since.trim();
  if (params.until?.trim()) query.until = params.until.trim();
  if (typeof params.limit === "number") query.limit = params.limit;
  if (typeof params.offset === "number") query.offset = params.offset;

  const { data, error, response } = await apiClient.GET("/api/v1/admin/audit-events", {
    credentials: "include",
    params: Object.keys(query).length > 0 ? { query } : {},
  });
  return {
    ok: response.ok && Boolean(data),
    status: response.status,
    data: data ?? null,
    errorDetail: response.ok ? null : extractErrorDetail(error, response.status),
  };
}
