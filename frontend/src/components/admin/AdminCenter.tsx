import { useState } from "react";
import {
  ArrowLeft,
  FileSearch,
  KeyRound,
  LogOut,
  ShieldCheck,
  Sparkles,
  TreePine,
  Users,
} from "lucide-react";
import {
  hasPermission,
  hasWorkspacePermission,
  type StaffAccountProfile,
} from "../../api/auth";
import { formatRoleTitle } from "../../utils/format";
import type { AdminSection } from "../../utils/threadRoute";
import { ThemeToggleButton } from "../ThemeToggleButton";
import { DataScopePanel } from "./DataScopePanel";
import { RoleManagementPanel } from "./RoleManagementPanel";
import { SecurityAuditPanel } from "./SecurityAuditPanel";
import { StaffManagementPanel } from "./StaffManagementPanel";
import "./admin.css";

interface AdminCenterProps {
  staff: StaffAccountProfile;
  section: AdminSection;
  onChangeSection: (section: AdminSection) => void;
  onBackToWorkspace: () => void;
  onLogout: () => void;
  onNotify: (text: string, tone?: "ok" | "warn" | "danger") => void;
}

interface NavItem {
  id: AdminSection;
  label: string;
  description: string;
  icon: typeof Users;
  requiredPermission: string;
}

const NAV_ITEMS: readonly NavItem[] = [
  {
    id: "staff",
    label: "员工账号管理",
    description: "新建、编辑、改密与停启用",
    icon: Users,
    requiredPermission: "admin:staff:manage",
  },
  {
    id: "roles",
    label: "角色与功能权限",
    description: "内置保护与自定义角色",
    icon: KeyRound,
    requiredPermission: "admin:role:manage",
  },
  {
    id: "data-scopes",
    label: "数据域授权与总览",
    description: "企业/站点树形隔离",
    icon: TreePine,
    requiredPermission: "admin:data_scope:manage",
  },
  {
    id: "audit",
    label: "安全与权限审计台",
    description: "高敏事件与字段级 Diff",
    icon: FileSearch,
    requiredPermission: "admin:audit:read",
  },
];

export function AdminCenter({
  staff,
  section,
  onChangeSection,
  onBackToWorkspace,
  onLogout,
  onNotify,
}: AdminCenterProps) {
  const [scopeTargetStaffId, setScopeTargetStaffId] = useState<string | null>(null);
  const canReturnWorkspace = hasWorkspacePermission(staff);
  const avatarText = staff.display_name.trim().slice(0, 1) || "A";

  const activeNavItem = NAV_ITEMS.find((item) => item.id === section) ?? NAV_ITEMS[0];
  const hasCurrentSectionPerm = hasPermission(staff, activeNavItem.requiredPermission);

  return (
    <div className="adm-root" data-testid="admin-center">
      <aside className="adm-sidebar" data-testid="admin-sidebar">
        <div className="adm-brand">
          <span className="adm-brand-mark" aria-hidden="true">
            <ShieldCheck size={15} />
          </span>
          <div className="adm-brand-copy">
            <strong>权限与组织管理</strong>
            <small>Wings 治理中心</small>
          </div>
        </div>

        <nav className="adm-nav" aria-label="管理中心模块导航">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const allowed = hasPermission(staff, item.requiredPermission);
            if (!allowed) {
              return null;
            }
            const active = section === item.id;
            return (
              <button
                key={item.id}
                type="button"
                className={`adm-nav-item ${active ? "is-active" : ""}`}
                data-testid={`admin-nav-${item.id}`}
                aria-current={active ? "page" : undefined}
                onClick={() => onChangeSection(item.id)}
              >
                <Icon size={16} aria-hidden="true" />
                <span className="adm-nav-copy">
                  <strong>{item.label}</strong>
                  <small>{item.description}</small>
                </span>
              </button>
            );
          })}
        </nav>

        <div className="adm-sidebar-footer">
          {canReturnWorkspace && (
            <button
              type="button"
              className="adm-back-workspace-btn"
              data-testid="admin-back-workspace-btn"
              onClick={onBackToWorkspace}
            >
              <ArrowLeft size={14} aria-hidden="true" />
              <span>返回工作空间</span>
            </button>
          )}
          {!canReturnWorkspace && (
            <div className="adm-separation-note">
              <Sparkles size={12} aria-hidden="true" />
              <span>当前账号仅持治理权限（职责分离）</span>
            </div>
          )}

          <div className="adm-staff-row">
            <div className="ws-staff-chip">
              <span className="ws-avatar">{avatarText}</span>
              <span className="ws-staff-meta">
                <strong data-testid="admin-staff-display-name">{staff.display_name}</strong>
                <small data-testid="admin-staff-role-title">{formatRoleTitle(staff.role)}</small>
              </span>
            </div>
            <div className="ws-side-footer-actions">
              <ThemeToggleButton className="ws-icon-btn" iconSize={15} />
              <button
                type="button"
                className="ws-icon-btn"
                data-testid="admin-logout-btn"
                onClick={onLogout}
                title="退出登录"
                aria-label="退出登录"
              >
                <LogOut size={15} />
              </button>
            </div>
          </div>
        </div>
      </aside>

      <main className="adm-main scroll-y">
        {!hasCurrentSectionPerm ? (
          <div className="adm-no-perm" data-testid="admin-section-forbidden">
            <ShieldCheck size={24} aria-hidden="true" />
            <h2>无权访问「{activeNavItem.label}」</h2>
            <p>
              当前员工账号缺少所需权限码 <code>{activeNavItem.requiredPermission}</code>
              ，请联系系统管理员授权或切换至其他可用模块。
            </p>
          </div>
        ) : section === "staff" ? (
          <StaffManagementPanel
            currentStaff={staff}
            onNotify={onNotify}
            onJumpToDataScope={(staffId) => {
              setScopeTargetStaffId(staffId);
              onChangeSection("data-scopes");
            }}
          />
        ) : section === "roles" ? (
          <RoleManagementPanel onNotify={onNotify} />
        ) : section === "data-scopes" ? (
          <DataScopePanel
            currentStaff={staff}
            initialStaffId={scopeTargetStaffId}
            onNotify={onNotify}
          />
        ) : (
          <SecurityAuditPanel currentStaff={staff} />
        )}
      </main>
    </div>
  );
}
