import type { ActorRole, EntityType } from "../api/client";

export function makeEntityKey(entityType: EntityType, entityId: string): string {
  return `${entityType}:${entityId}`;
}

export function formatShortTime(iso: string | null | undefined): string {
  if (!iso) {
    return "-";
  }
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) {
      return iso;
    }
    return dt.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  } catch {
    return iso;
  }
}

export function formatRoleDisplay(role: ActorRole): string {
  return role === "ComplianceReviewer"
    ? "风控审核员 (ComplianceReviewer)"
    : "处置专员 (CaseSpecialist)";
}
