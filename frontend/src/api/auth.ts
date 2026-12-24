import type { components } from "./schema";
import { extractErrorDetail, notifyAuthErrorIfNeeded } from "./client";

export type DataScopeSummary = components["schemas"]["DataScopeSummaryResponse"];
export type StaffAccountProfile = components["schemas"]["StaffProfileResponse"];

export const ADMIN_PERMISSION_PREFIX = "admin:";
export const WORKSPACE_USE_PERMISSION = "workspace:use";

export interface AuthResult {
  ok: boolean;
  status: number;
  profile: StaffAccountProfile | null;
  errorDetail: string | null;
}

/** 判断员工账号是否持有至少 1 项管理治理权限码（admin:*）。 */
export function hasAdminPermission(profile: StaffAccountProfile | null | undefined): boolean {
  if (!profile) {
    return false;
  }
  return profile.permissions.some((code) => code.startsWith(ADMIN_PERMISSION_PREFIX));
}

/** 判断员工账号是否持有指定权限码。 */
export function hasPermission(
  profile: StaffAccountProfile | null | undefined,
  permissionCode: string,
): boolean {
  if (!profile) {
    return false;
  }
  return profile.permissions.includes(permissionCode);
}

/** 判断员工账号是否具备进入日常工作空间的权限。 */
export function hasWorkspacePermission(profile: StaffAccountProfile | null | undefined): boolean {
  if (!profile) {
    return false;
  }
  return profile.permissions.includes(WORKSPACE_USE_PERMISSION);
}

export async function fetchCurrentStaff(): Promise<StaffAccountProfile | null> {
  try {
    const res = await fetch("/api/v1/auth/me", {
      method: "GET",
      credentials: "include",
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as StaffAccountProfile;
  } catch {
    return null;
  }
}

export async function loginStaff(account: string, password: string): Promise<AuthResult> {
  try {
    const res = await fetch("/api/v1/auth/login", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ account, password }),
    });
    if (!res.ok) {
      let detail = "账号或密码错误";
      try {
        const body = (await res.json()) as { detail?: unknown };
        if (typeof body.detail === "string" && body.detail.trim().length > 0) {
          detail = body.detail;
        }
      } catch {
        // 保留兜底错误提示详情
      }
      return {
        ok: false,
        status: res.status,
        profile: null,
        errorDetail: detail,
      };
    }
    const profile = (await res.json()) as StaffAccountProfile;
    return {
      ok: true,
      status: res.status,
      profile,
      errorDetail: null,
    };
  } catch {
    return {
      ok: false,
      status: 0,
      profile: null,
      errorDetail: "网络异常，请稍后重试",
    };
  }
}

/** 已认证员工自主修改密码，成功后服务端会清零 must_change_password 并重签会话 Cookie。 */
export async function changeStaffPassword(
  currentPassword: string,
  newPassword: string,
): Promise<AuthResult> {
  try {
    const res = await fetch("/api/v1/auth/change-password", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    });
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    if (!res.ok) {
      notifyAuthErrorIfNeeded("/api/v1/auth/change-password", res.status, body);
      return {
        ok: false,
        status: res.status,
        profile: null,
        errorDetail: extractErrorDetail(body, res.status),
      };
    }
    return {
      ok: true,
      status: res.status,
      profile: body as StaffAccountProfile,
      errorDetail: null,
    };
  } catch {
    return {
      ok: false,
      status: 0,
      profile: null,
      errorDetail: "网络异常，请稍后重试",
    };
  }
}

export async function logoutStaff(): Promise<void> {
  try {
    await fetch("/api/v1/auth/logout", {
      method: "POST",
      credentials: "include",
    });
  } catch {
    // 忽略登出时的网络异常
  }
}
