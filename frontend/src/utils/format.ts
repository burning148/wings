import type { ActorRole } from "../api/client";

export function formatRoleTitle(role: ActorRole): string {
  return role === "ComplianceReviewer" ? "风控审核员" : "处置专员";
}
