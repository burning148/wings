/** 浏览器 History API 轻量路由辅助：同步 / 与 /threads/<id>。 */

const THREAD_PATH_PATTERN = /^\/threads\/([^/]+)\/?$/;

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
