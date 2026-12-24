import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type ActorRole = components["schemas"]["ActorRole"];
export type RiskLevel = components["schemas"]["RiskLevel"];
export type EntityType = string;

export interface ApiResult<T> {
  ok: boolean;
  status: number;
  data: T | null;
  errorDetail: string | null;
}

export interface AuthEventHandlers {
  /** 任意非登录接口返回 401 时触发（如会话失效或账号被停用踢下线）。 */
  onUnauthorized?: () => void;
  /** 任意受保护接口返回 403 且错误码为 password_change_required 时触发。 */
  onPasswordChangeRequired?: () => void;
}

const LOGIN_PATHS = new Set(["/api/v1/auth/login"]);
const PASSWORD_CHANGE_EXEMPT_PATHS = new Set([
  "/api/v1/auth/login",
  "/api/v1/auth/change-password",
  "/api/v1/auth/logout",
  "/api/v1/auth/me",
]);

let authEventHandlers: AuthEventHandlers = {};

/** 注册全局认证失效与强制改密回调。 */
export function setAuthEventHandlers(handlers: AuthEventHandlers): void {
  authEventHandlers = handlers;
}

function normalizePathname(rawUrl: string): string {
  try {
    const base = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const pathname = new URL(rawUrl, base).pathname.replace(/\/+$/, "");
    return pathname || "/";
  } catch {
    return rawUrl;
  }
}

/** 统一检查 HTTP 错误响应中的 401 会话失效与 403 强制改密信号。 */
export function notifyAuthErrorIfNeeded(
  url: string,
  status: number,
  body?: unknown,
): void {
  const pathname = normalizePathname(url);
  if (status === 401 && !LOGIN_PATHS.has(pathname)) {
    authEventHandlers.onUnauthorized?.();
    return;
  }
  if (
    status === 403 &&
    !PASSWORD_CHANGE_EXEMPT_PATHS.has(pathname) &&
    body &&
    typeof body === "object" &&
    "code" in body &&
    (body as { code?: unknown }).code === "password_change_required"
  ) {
    authEventHandlers.onPasswordChangeRequired?.();
  }
}

export const apiClient = createClient<paths>({
  baseUrl: "",
  credentials: "include",
});

apiClient.use({
  async onResponse({ request, response }) {
    if (response.status === 401) {
      notifyAuthErrorIfNeeded(request.url, 401);
    } else if (response.status === 403) {
      try {
        const cloned: unknown = await response.clone().json();
        notifyAuthErrorIfNeeded(request.url, 403, cloned);
      } catch {
        // 非 JSON 403 响应无需触发强制改密
      }
    }
    return response;
  },
});

export function extractErrorDetail(error: unknown, status: number): string {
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
