import type { ActorRole, EntityType, RiskLevel } from "../api/client";

export function RiskBadge({ level }: { level: RiskLevel }) {
  if (level === "high") {
    return <span className="badge badge-high">高风险 high</span>;
  }
  if (level === "medium") {
    return <span className="badge badge-medium">中风险 medium</span>;
  }
  return <span className="badge badge-low">低风险 low</span>;
}

export function EntityTypeBadge({ entityType }: { entityType: EntityType }) {
  return (
    <span className={`badge ${entityType === "Ticket" ? "badge-ticket" : "badge-review"}`}>
      {entityType === "Ticket" ? "服务工单 Ticket" : "合规预审单 ComplianceReview"}
    </span>
  );
}

export function RoleBadge({ role }: { role: ActorRole }) {
  return (
    <span
      className={`badge ${role === "ComplianceReviewer" ? "badge-reviewer" : "badge-specialist"}`}
    >
      {role === "ComplianceReviewer" ? "风控审核员" : "处置专员"}
    </span>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const map: Record<string, [string, string]> = {
    processing: ["实时查证中 processing", "badge-ticket"],
    pending_approval: ["挂起待审 pending_approval", "badge-medium"],
    resolved: ["已闭环 resolved", "badge-low"],
    completed: ["已结案 completed", "badge-low"],
    human_takeover: ["人工接管 human_takeover", "badge-reviewer"],
  };
  const [label, cls] = map[status] ?? [status, "badge-neutral"];
  return <span className={`badge ${cls}`}>{label}</span>;
}
