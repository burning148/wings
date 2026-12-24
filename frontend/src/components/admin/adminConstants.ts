/** 管理中心共用枚举、中文标签与格式化工具。 */

export const PERMISSION_CATEGORY_LABELS: Readonly<Record<string, string>> = {
  workspace: "工作空间与只读查证",
  approval: "业务审批与更正",
  governance: "合规规则治理",
  security: "高敏安全与附件",
  admin: "权限与组织管理",
};

export const PERMISSION_CATEGORY_ORDER: readonly string[] = [
  "workspace",
  "approval",
  "governance",
  "security",
  "admin",
];

export function formatPermissionCategory(category: string): string {
  return PERMISSION_CATEGORY_LABELS[category] ?? category;
}

export interface AuditCategoryOption {
  value: string;
  label: string;
  tone: "primary" | "warn" | "danger" | "neutral";
}

export const AUDIT_CATEGORY_OPTIONS: readonly AuditCategoryOption[] = [
  { value: "", label: "全部高敏事件", tone: "neutral" },
  { value: "permission_change", label: "权限与账号治理变更", tone: "primary" },
  { value: "bulk_data_query", label: "批量明细查询", tone: "warn" },
  { value: "attachment_original_view", label: "查看加密附件原件", tone: "warn" },
  { value: "access_denied", label: "越权拦截事件", tone: "danger" },
];

export function getAuditCategoryMeta(category: string): AuditCategoryOption {
  return (
    AUDIT_CATEGORY_OPTIONS.find((item) => item.value === category) ?? {
      value: category,
      label: category || "未知分类",
      tone: "neutral",
    }
  );
}

export const AUDIT_EVENT_TYPE_LABELS: Readonly<Record<string, string>> = {
  security_permission_changed: "权限与账号变更",
  security_bulk_query: "批量明细查询",
  security_attachment_original_viewed: "查看加密附件原件",
  security_access_denied: "越权拦截",
};

export function formatAuditEventType(eventType: string): string {
  return AUDIT_EVENT_TYPE_LABELS[eventType] ?? eventType;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function formatDiffValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "（空）";
  }
  if (typeof value === "boolean") {
    return value ? "是" : "否";
  }
  if (typeof value === "string") {
    return value === "" ? "（空字符串）" : value;
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function formatDataScopeBrief(scope: {
  is_all: boolean;
  client_ids?: string[];
  site_ids?: string[];
}): string {
  if (scope.is_all) {
    return "全局视野";
  }
  const clientCount = scope.client_ids?.length ?? 0;
  const siteCount = scope.site_ids?.length ?? 0;
  if (clientCount === 0 && siteCount === 0) {
    return "未授权业务域";
  }
  const parts: string[] = [];
  if (clientCount > 0) parts.push(`${clientCount} 个企业`);
  if (siteCount > 0) parts.push(`${siteCount} 个站点`);
  return parts.join(" · ");
}

/** 将 datetime-local 输入转换为带时区的 ISO 8601 字符串。 */
export function localInputToIso(value: string): string | undefined {
  const trimmed = value.trim();
  if (!trimmed) {
    return undefined;
  }
  const parsed = new Date(trimmed);
  if (Number.isNaN(parsed.getTime())) {
    return undefined;
  }
  return parsed.toISOString();
}
