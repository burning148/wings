export function formatRoleTitle(role: string): string {
  if (role === "Operator") {
    return "运营专员";
  }
  if (role === "SystemAdmin") {
    return "系统管理员";
  }
  return role || "内部员工";
}
