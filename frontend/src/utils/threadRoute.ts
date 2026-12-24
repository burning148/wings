/** 浏览器 History API 轻量路由辅助：同步 /、/threads/<id> 与 /admin/<section>。 */

export type AdminSection = "staff" | "roles" | "data-scopes" | "audit";

export type AppRoute =
  | { kind: "workspace"; threadId: string | null }
  | { kind: "admin"; section: AdminSection };

const THREAD_PATH_PATTERN = /^\/threads\/([^/]+)\/?$/;
const ADMIN_PATH_PATTERN = /^\/admin(?:\/([^/]+))?\/?$/;

const ADMIN_SECTIONS = new Set<AdminSection>(["staff", "roles", "data-scopes", "audit"]);

export function parseAdminSectionFromPath(pathname: string): AdminSection | null {
  const match = ADMIN_PATH_PATTERN.exec(pathname);
  if (!match) {
    return null;
  }
  const raw = match[1]?.trim().toLowerCase();
  if (!raw) {
    return "staff";
  }
  if (ADMIN_SECTIONS.has(raw as AdminSection)) {
    return raw as AdminSection;
  }
  return "staff";
}

export function isAdminPath(pathname: string): boolean {
  return ADMIN_PATH_PATTERN.test(pathname);
}

export function parseAppRoute(pathname: string): AppRoute {
  const adminSection = parseAdminSectionFromPath(pathname);
  if (adminSection) {
    return { kind: "admin", section: adminSection };
  }
  return { kind: "workspace", threadId: parseThreadIdFromPath(pathname) };
}

export function buildAdminPath(section: AdminSection = "staff"): string {
  return `/admin/${section}`;
}

export function pushAdminUrl(section: AdminSection = "staff"): void {
  if (typeof window === "undefined") {
    return;
  }
  const target = buildAdminPath(section);
  if (window.location.pathname !== target) {
    window.history.pushState(null, "", target);
  }
}

export function replaceAdminUrl(section: AdminSection = "staff"): void {
  if (typeof window === "undefined") {
    return;
  }
  const target = buildAdminPath(section);
  if (window.location.pathname !== target) {
    window.history.replaceState(null, "", target);
  }
}

export function parseThreadIdFromPath(pathname: string): string | null {
  const match = THREAD_PATH_PATTERN.exec(pathname);
  if (!match) {
    return null;
  }
  const raw = match[1];
  if (!raw) {
    return null;
  }
  try {
    const decoded = decodeURIComponent(raw).trim();
    return decoded || null;
  } catch {
    return null;
  }
}

export function buildThreadPath(threadId: string | null): string {
  if (!threadId) {
    return "/";
  }
  return `/threads/${encodeURIComponent(threadId)}`;
}

export function pushThreadUrl(threadId: string | null): void {
  if (typeof window === "undefined") {
    return;
  }
  const target = buildThreadPath(threadId);
  if (window.location.pathname !== target) {
    window.history.pushState(null, "", target);
  }
}

export function replaceThreadUrl(threadId: string | null): void {
  if (typeof window === "undefined") {
    return;
  }
  const target = buildThreadPath(threadId);
  if (window.location.pathname !== target) {
    window.history.replaceState(null, "", target);
  }
}
