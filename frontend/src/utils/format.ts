export function formatRoleTitle(role: string): string {
  if (role === "ComplianceReviewer") {
    return "风控审核员";
  }
  if (role === "CaseSpecialist") {
    return "处置专员";
  }
  if (role === "SystemAdmin") {
    return "系统管理员";
  }
  return role || "内部员工";
}
