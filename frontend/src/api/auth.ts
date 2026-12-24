export interface DataScopeSummary {
  is_all: boolean;
  client_ids: string[];
  site_ids: string[];
}

export interface StaffAccountProfile {
  id: string;
  email: string;
  phone: string | null;
  display_name: string;
  role: string;
  roles: string[];
  permissions: string[];
  data_scope: DataScopeSummary;
  must_change_password: boolean;
}

export interface AuthResult {
  ok: boolean;
  status: number;
  profile: StaffAccountProfile | null;
  errorDetail: string | null;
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
