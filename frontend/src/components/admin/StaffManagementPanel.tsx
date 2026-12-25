import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertCircle,
  KeyRound,
  Pencil,
  Plus,
  Search,
  Shield,
  UserCheck,
  UserPlus,
  UserX,
  X,
} from "lucide-react";
import {
  createAdminStaff,
  fetchAdminOrgTree,
  fetchAdminRoles,
  fetchAdminStaffList,
  resetAdminStaffPassword,
  setAdminStaffStatus,
  updateAdminStaff,
  type DataScopePayload,
  type OrgClientItem,
  type RoleSummary,
  type StaffAccountSummary,
} from "../../api/admin";
import { hasPermission, type StaffAccountProfile } from "../../api/auth";
import { formatRoleTitle } from "../../utils/format";
import { formatDataScopeBrief, formatDateTime } from "./adminConstants";
import { DataScopeTreeEditor } from "./DataScopeTreeEditor";

interface StaffManagementPanelProps {
  currentStaff: StaffAccountProfile;
  onNotify: (text: string, tone?: "ok" | "warn" | "danger") => void;
  onJumpToDataScope?: (staffId: string) => void;
}

const DEFAULT_SCOPE: DataScopePayload = { is_all: false, client_ids: [], site_ids: [] };

export function StaffManagementPanel({
  currentStaff,
  onNotify,
  onJumpToDataScope,
}: StaffManagementPanelProps) {
  const canManageRoles = hasPermission(currentStaff, "admin:role:manage");
  const canManageDataScope = hasPermission(currentStaff, "admin:data_scope:manage");

  const [items, setItems] = useState<StaffAccountSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const listReqSeqRef = useRef(0);

  const [keyword, setKeyword] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "inactive">("all");
  const [roleFilter, setRoleFilter] = useState("");

  const [roles, setRoles] = useState<RoleSummary[]>([]);
  const [orgClients, setOrgClients] = useState<OrgClientItem[]>([]);

  // 新建员工弹窗状态
  const [createOpen, setCreateOpen] = useState(false);
  const [createEmail, setCreateEmail] = useState("");
  const [createName, setCreateName] = useState("");
  const [createPhone, setCreatePhone] = useState("");
  const [createPassword, setCreatePassword] = useState("");
  const [createReason, setCreateReason] = useState("");
  const [createRoleCodes, setCreateRoleCodes] = useState<string[]>(["CaseSpecialist"]);
  const [createScope, setCreateScope] = useState<DataScopePayload>(DEFAULT_SCOPE);
  const [createError, setCreateError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  // 编辑资料与多角色弹窗状态
  const [editingStaff, setEditingStaff] = useState<StaffAccountSummary | null>(null);
  const [editName, setEditName] = useState("");
  const [editPhone, setEditPhone] = useState("");
  const [editRoleCodes, setEditRoleCodes] = useState<string[]>([]);
  const [editReason, setEditReason] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);

  // 重置密码弹窗状态
  const [resetTarget, setResetTarget] = useState<StaffAccountSummary | null>(null);
  const [resetPassword, setResetPassword] = useState("");
  const [resetReason, setResetReason] = useState("");
  const [resetError, setResetError] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);

  // 停启用确认弹窗状态
  const [statusTarget, setStatusTarget] = useState<StaffAccountSummary | null>(null);
  const [statusReason, setStatusReason] = useState("");
  const [statusError, setStatusError] = useState<string | null>(null);
  const [updatingStatus, setUpdatingStatus] = useState(false);

  const loadMetadata = useCallback(async () => {
    const tasks: Promise<void>[] = [];
    if (canManageRoles) {
      tasks.push(
        fetchAdminRoles().then((res) => {
          if (res.ok && res.data) {
            setRoles(res.data.items);
          }
        }),
      );
    }
    if (canManageDataScope) {
      tasks.push(
        fetchAdminOrgTree().then((res) => {
          if (res.ok && res.data) {
            setOrgClients(res.data.clients);
          }
        }),
      );
    }
    await Promise.all(tasks);
  }, [canManageDataScope, canManageRoles]);

  const loadStaffList = useCallback(
    async (opts?: { q?: string; status?: "all" | "active" | "inactive"; role?: string }) => {
      const qVal = opts?.q ?? keyword;
      const stVal = opts?.status ?? statusFilter;
      const roleVal = opts?.role ?? roleFilter;
      const seq = ++listReqSeqRef.current;
      setLoading(true);
      setErrorText(null);
      try {
        const res = await fetchAdminStaffList({
          q: qVal,
          is_active: stVal === "all" ? null : stVal === "active",
          role_code: roleVal || undefined,
          limit: 100,
          offset: 0,
        });
        if (seq !== listReqSeqRef.current) {
          return;
        }
        if (!res.ok || !res.data) {
          setErrorText(res.errorDetail ?? "加载员工列表失败");
          return;
        }
        setItems(res.data.items);
        setTotal(res.data.total);
      } finally {
        if (seq === listReqSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [keyword, roleFilter, statusFilter],
  );

  useEffect(() => {
    void loadMetadata();
    void loadStaffList();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const roleNameByCode = new Map<string, string>();
  for (const r of roles) {
    roleNameByCode.set(r.code, r.name);
  }
  const formatRoleLabel = (code: string) => roleNameByCode.get(code) ?? formatRoleTitle(code);

  const availableRoleOptions: Array<{ code: string; name: string }> =
    roles.length > 0
      ? roles.map((r) => ({ code: r.code, name: r.name }))
      : [
          { code: "CaseSpecialist", name: "处置专员" },
          { code: "ComplianceReviewer", name: "风控审核员" },
          { code: "SystemAdmin", name: "系统管理员" },
        ];

  const toggleRoleInList = (list: string[], code: string): string[] => {
    if (list.includes(code)) {
      return list.filter((item) => item !== code);
    }
    return [...list, code];
  };

  const openCreateModal = () => {
    setCreateEmail("");
    setCreateName("");
    setCreatePhone("");
    setCreatePassword("");
    setCreateReason("");
    setCreateRoleCodes(["CaseSpecialist"]);
    setCreateScope({ is_all: false, client_ids: [], site_ids: [] });
    setCreateError(null);
    setCreateOpen(true);
    void loadMetadata();
  };

  const handleCreateSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!createEmail.trim() || !createName.trim() || !createPassword) {
      setCreateError("请填写工作邮箱、显示姓名和初始密码");
      return;
    }
    if (createPassword.length < 8) {
      setCreateError("初始密码长度至少为 8 位");
      return;
    }
    if (createRoleCodes.length === 0) {
      setCreateError("请至少分配 1 个权限角色");
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const res = await createAdminStaff({
        email: createEmail.trim(),
        display_name: createName.trim(),
        phone: createPhone.trim() || null,
        initial_password: createPassword,
        role_codes: createRoleCodes,
        data_scope: createScope,
        reason: createReason.trim() || null,
      });
      if (!res.ok || !res.data) {
        setCreateError(res.errorDetail ?? "创建员工账号失败");
        return;
      }
      setCreateOpen(false);
      onNotify(`已新建员工账号「${res.data.display_name}」，首次登录须修改密码`, "ok");
      await loadStaffList();
    } finally {
      setCreating(false);
    }
  };

  const openEditModal = (staff: StaffAccountSummary) => {
    setEditingStaff(staff);
    setEditName(staff.display_name);
    setEditPhone(staff.phone ?? "");
    setEditRoleCodes([...staff.roles]);
    setEditReason("");
    setEditError(null);
    void loadMetadata();
  };

  const handleEditSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!editingStaff) return;
    if (!editName.trim()) {
      setEditError("显示姓名不能为空");
      return;
    }
    if (editRoleCodes.length === 0) {
      setEditError("请至少保留 1 个权限角色");
      return;
    }
    setSavingEdit(true);
    setEditError(null);
    try {
      const res = await updateAdminStaff(editingStaff.id, {
        display_name: editName.trim(),
        phone: editPhone.trim() || null,
        update_phone: true,
        role_codes: editRoleCodes,
        reason: editReason.trim() || null,
      });
      if (!res.ok || !res.data) {
        setEditError(res.errorDetail ?? "保存员工资料失败");
        return;
      }
      setEditingStaff(null);
      onNotify(`已更新员工「${res.data.display_name}」的资料与角色`, "ok");
      await loadStaffList();
    } finally {
      setSavingEdit(false);
    }
  };

  const openResetModal = (staff: StaffAccountSummary) => {
    setResetTarget(staff);
    setResetPassword("");
    setResetReason("");
    setResetError(null);
  };

  const handleResetSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!resetTarget) return;
    if (resetPassword.length < 8) {
      setResetError("新临时密码长度至少为 8 位");
      return;
    }
    setResetting(true);
    setResetError(null);
    try {
      const res = await resetAdminStaffPassword(resetTarget.id, {
        new_password: resetPassword,
        reason: resetReason.trim() || null,
      });
      if (!res.ok || !res.data) {
        setResetError(res.errorDetail ?? "重置密码失败");
        return;
      }
      setResetTarget(null);
      onNotify(`已重置「${res.data.display_name}」密码并使旧会话立即失效`, "ok");
      await loadStaffList();
    } finally {
      setResetting(false);
    }
  };

  const openStatusModal = (staff: StaffAccountSummary) => {
    setStatusTarget(staff);
    setStatusReason("");
    setStatusError(null);
  };

  const handleConfirmStatus = async (e: FormEvent) => {
    e.preventDefault();
    if (!statusTarget) return;
    const nextActive = !statusTarget.is_active;
    setUpdatingStatus(true);
    setStatusError(null);
    try {
      const res = await setAdminStaffStatus(statusTarget.id, {
        is_active: nextActive,
        reason: statusReason.trim() || null,
      });
      if (!res.ok || !res.data) {
        setStatusError(res.errorDetail ?? (nextActive ? "启用账号失败" : "停用账号失败"));
        return;
      }
      setStatusTarget(null);
      onNotify(
        nextActive
          ? `已启用员工「${res.data.display_name}」`
          : `已停用员工「${res.data.display_name}」，其现有会话已秒级失效`,
        nextActive ? "ok" : "warn",
      );
      await loadStaffList();
    } finally {
      setUpdatingStatus(false);
    }
  };

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    void loadStaffList();
  };

  return (
    <div className="adm-panel" data-testid="admin-staff-panel">
      <div className="adm-panel-head">
        <div>
          <h2 className="adm-panel-title">员工账号管理</h2>
          <p className="adm-panel-desc">
            维护内部员工生命周期、多角色分配、密码重置与停用（不物理删除，停用或改密通过{" "}
            <code>auth_version</code> 秒级踢下线）。
          </p>
        </div>
        <button
          type="button"
          className="btn-primary adm-primary-btn"
          data-testid="admin-create-staff-btn"
          onClick={openCreateModal}
        >
          <UserPlus size={15} aria-hidden="true" />
          <span>新建员工</span>
        </button>
      </div>

      <form className="adm-toolbar" onSubmit={handleSearchSubmit}>
        <div className="adm-search-field">
          <Search size={14} aria-hidden="true" />
          <input
            type="text"
            data-testid="admin-staff-search-input"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="搜索姓名、工作邮箱或手机号"
            aria-label="搜索员工账号"
          />
        </div>
        <select
          className="adm-select"
          data-testid="admin-staff-status-filter"
          value={statusFilter}
          onChange={(e) => {
            const next = e.target.value as "all" | "active" | "inactive";
            setStatusFilter(next);
            void loadStaffList({ status: next });
          }}
          aria-label="按账号状态筛选"
        >
          <option value="all">全部状态</option>
          <option value="active">活跃账号</option>
          <option value="inactive">已停用</option>
        </select>
        <select
          className="adm-select"
          data-testid="admin-staff-role-filter"
          value={roleFilter}
          onChange={(e) => {
            const next = e.target.value;
            setRoleFilter(next);
            void loadStaffList({ role: next });
          }}
          aria-label="按权限角色筛选"
        >
          <option value="">全部角色</option>
          {availableRoleOptions.map((r) => (
            <option key={r.code} value={r.code}>
              {r.name}
            </option>
          ))}
        </select>
        <button type="submit" data-testid="admin-staff-search-btn">
          筛选
        </button>
        <span className="adm-total-pill">共 {total} 人</span>
      </form>

      {errorText && (
        <div className="alert-banner alert-danger" role="alert" data-testid="admin-staff-error">
          <span>{errorText}</span>
        </div>
      )}

      <div className="adm-table-wrap scroll-x">
        <table className="adm-table" data-testid="admin-staff-table">
          <thead>
            <tr>
              <th>员工</th>
              <th>状态</th>
              <th>权限角色</th>
              <th>数据域</th>
              <th>更新时间</th>
              <th className="adm-col-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            {loading && items.length === 0 ? (
              <tr>
                <td colSpan={6} className="adm-table-empty">
                  正在加载员工账号...
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={6} className="adm-table-empty">
                  未找到符合条件的员工账号
                </td>
              </tr>
            ) : (
              items.map((staff) => (
                <tr key={staff.id} data-testid={`admin-staff-row-${staff.id}`}>
                  <td>
                    <div className="adm-cell-primary">
                      <strong>{staff.display_name}</strong>
                      <span className="adm-cell-sub">{staff.email}</span>
                      {staff.phone && <span className="adm-cell-sub">{staff.phone}</span>}
                    </div>
                  </td>
                  <td>
                    <div className="adm-badge-stack">
                      <span
                        className={`adm-badge ${staff.is_active ? "tone-ok" : "tone-danger"}`}
                        data-testid={`admin-staff-status-badge-${staff.id}`}
                      >
                        {staff.is_active ? "活跃" : "已停用"}
                      </span>
                      {staff.must_change_password && (
                        <span className="adm-badge tone-warn">待首登改密</span>
                      )}
                    </div>
                  </td>
                  <td>
                    <div className="adm-tag-list">
                      {staff.roles.map((code) => (
                        <span key={code} className="adm-tag">
                          {formatRoleLabel(code)}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td>
                    <span
                      className={`adm-badge ${staff.data_scope.is_all ? "tone-primary" : "tone-neutral"}`}
                    >
                      {formatDataScopeBrief(staff.data_scope)}
                    </span>
                  </td>
                  <td className="adm-cell-muted">{formatDateTime(staff.updated_at)}</td>
                  <td className="adm-col-actions">
                    <div className="adm-row-actions">
                      <button
                        type="button"
                        className="adm-btn-ghost"
                        data-testid={`admin-staff-edit-${staff.id}`}
                        onClick={() => openEditModal(staff)}
                      >
                        <Pencil size={13} aria-hidden="true" />
                        <span>编辑</span>
                      </button>
                      {canManageDataScope && onJumpToDataScope && (
                        <button
                          type="button"
                          className="adm-btn-ghost"
                          data-testid={`admin-staff-scope-${staff.id}`}
                          onClick={() => onJumpToDataScope(staff.id)}
                        >
                          <Shield size={13} aria-hidden="true" />
                          <span>数据域</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="adm-btn-ghost"
                        data-testid={`admin-staff-reset-pwd-${staff.id}`}
                        onClick={() => openResetModal(staff)}
                      >
                        <KeyRound size={13} aria-hidden="true" />
                        <span>重置密码</span>
                      </button>
                      <button
                        type="button"
                        className={`adm-btn-ghost ${staff.is_active ? "is-danger" : "is-ok"}`}
                        data-testid={`admin-staff-toggle-status-${staff.id}`}
                        onClick={() => openStatusModal(staff)}
                      >
                        {staff.is_active ? (
                          <>
                            <UserX size={13} aria-hidden="true" />
                            <span>停用</span>
                          </>
                        ) : (
                          <>
                            <UserCheck size={13} aria-hidden="true" />
                            <span>启用</span>
                          </>
                        )}
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* 新建员工弹窗 */}
      {createOpen && (
        <div
          className="adm-modal-backdrop"
          role="dialog"
          aria-modal="true"
          data-testid="admin-create-staff-modal"
          onClick={() => !creating && setCreateOpen(false)}
        >
          <div className="adm-modal adm-modal-lg" onClick={(e) => e.stopPropagation()}>
            <div className="adm-modal-head">
              <h3>
                <Plus size={16} aria-hidden="true" />
                <span>新建员工账号</span>
              </h3>
              <button
                type="button"
                className="ws-icon-btn"
                aria-label="关闭弹窗"
                onClick={() => !creating && setCreateOpen(false)}
              >
                <X size={16} />
              </button>
            </div>
            <form className="adm-modal-body scroll-y" onSubmit={(e) => void handleCreateSubmit(e)}>
              <div className="adm-form-grid">
                <div className="field">
                  <label htmlFor="create-staff-email">工作邮箱 *</label>
                  <input
                    id="create-staff-email"
                    data-testid="create-staff-email"
                    type="email"
                    value={createEmail}
                    onChange={(e) => setCreateEmail(e.target.value)}
                    placeholder="name@wings-hr.cn"
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="create-staff-name">显示姓名 *</label>
                  <input
                    id="create-staff-name"
                    data-testid="create-staff-name"
                    type="text"
                    value={createName}
                    onChange={(e) => setCreateName(e.target.value)}
                    placeholder="如：张明"
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="create-staff-phone">手机号（可选）</label>
                  <input
                    id="create-staff-phone"
                    data-testid="create-staff-phone"
                    type="tel"
                    value={createPhone}
                    onChange={(e) => setCreatePhone(e.target.value)}
                    placeholder="13900001234"
                  />
                </div>
                <div className="field">
                  <label htmlFor="create-staff-password">初始密码（至少 8 位）*</label>
                  <input
                    id="create-staff-password"
                    data-testid="create-staff-password"
                    type="password"
                    value={createPassword}
                    onChange={(e) => setCreatePassword(e.target.value)}
                    placeholder="首次登录将强制要求修改"
                    required
                  />
                </div>
              </div>

              <div className="adm-form-section">
                <div className="adm-form-section-title">分配权限角色（支持多角色）*</div>
                <div className="adm-checkbox-grid">
                  {availableRoleOptions.map((role) => {
                    const checked = createRoleCodes.includes(role.code);
                    return (
                      <label key={role.code} className={`adm-check-card ${checked ? "is-checked" : ""}`}>
                        <input
                          type="checkbox"
                          data-testid={`create-staff-role-${role.code}`}
                          checked={checked}
                          onChange={() =>
                            setCreateRoleCodes((prev) => toggleRoleInList(prev, role.code))
                          }
                        />
                        <span>
                          <strong>{role.name}</strong>
                          <small>{role.code}</small>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="adm-form-section">
                <div className="adm-form-section-title">初始数据域范围（DataScope）</div>
                <DataScopeTreeEditor
                  clients={orgClients}
                  value={createScope}
                  disabled={creating}
                  testIdPrefix="create-staff-scope"
                  onChange={setCreateScope}
                />
              </div>

              <div className="field">
                <label htmlFor="create-staff-reason">变更原因（写入审计）</label>
                <input
                  id="create-staff-reason"
                  data-testid="create-staff-reason"
                  type="text"
                  value={createReason}
                  onChange={(e) => setCreateReason(e.target.value)}
                  placeholder="可选，如：新员工入职开通账号"
                />
              </div>

              {createError && (
                <div className="alert-banner alert-danger" role="alert" data-testid="create-staff-error">
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{createError}</span>
                </div>
              )}

              <div className="adm-modal-footer">
                <button type="button" disabled={creating} onClick={() => setCreateOpen(false)}>
                  取消
                </button>
                <button
                  type="submit"
                  className="btn-primary adm-primary-btn"
                  data-testid="create-staff-submit"
                  disabled={creating}
                >
                  {creating ? "正在创建..." : "确认创建"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 编辑员工资料与多角色弹窗 */}
      {editingStaff && (
        <div
          className="adm-modal-backdrop"
          role="dialog"
          aria-modal="true"
          data-testid="admin-edit-staff-modal"
          onClick={() => !savingEdit && setEditingStaff(null)}
        >
          <div className="adm-modal" onClick={(e) => e.stopPropagation()}>
            <div className="adm-modal-head">
              <h3>编辑员工资料与角色</h3>
              <button
                type="button"
                className="ws-icon-btn"
                aria-label="关闭弹窗"
                onClick={() => !savingEdit && setEditingStaff(null)}
              >
                <X size={16} />
              </button>
            </div>
            <form className="adm-modal-body scroll-y" onSubmit={(e) => void handleEditSubmit(e)}>
              <div className="adm-form-meta">
                账号邮箱：<code>{editingStaff.email}</code>
              </div>
              <div className="adm-form-grid">
                <div className="field">
                  <label htmlFor="edit-staff-name">显示姓名 *</label>
                  <input
                    id="edit-staff-name"
                    data-testid="edit-staff-name"
                    type="text"
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="edit-staff-phone">手机号（可选）</label>
                  <input
                    id="edit-staff-phone"
                    data-testid="edit-staff-phone"
                    type="tel"
                    value={editPhone}
                    onChange={(e) => setEditPhone(e.target.value)}
                  />
                </div>
              </div>
              <div className="adm-form-section">
                <div className="adm-form-section-title">权限角色（支持多角色）*</div>
                <div className="adm-checkbox-grid">
                  {availableRoleOptions.map((role) => {
                    const checked = editRoleCodes.includes(role.code);
                    return (
                      <label key={role.code} className={`adm-check-card ${checked ? "is-checked" : ""}`}>
                        <input
                          type="checkbox"
                          data-testid={`edit-staff-role-${role.code}`}
                          checked={checked}
                          onChange={() =>
                            setEditRoleCodes((prev) => toggleRoleInList(prev, role.code))
                          }
                        />
                        <span>
                          <strong>{role.name}</strong>
                          <small>{role.code}</small>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
              <div className="field">
                <label htmlFor="edit-staff-reason">变更原因（写入审计）</label>
                <input
                  id="edit-staff-reason"
                  data-testid="edit-staff-reason"
                  type="text"
                  value={editReason}
                  onChange={(e) => setEditReason(e.target.value)}
                  placeholder="可选，如：岗位调整"
                />
              </div>
              {editError && (
                <div className="alert-banner alert-danger" role="alert" data-testid="edit-staff-error">
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{editError}</span>
                </div>
              )}
              <div className="adm-modal-footer">
                <button type="button" disabled={savingEdit} onClick={() => setEditingStaff(null)}>
                  取消
                </button>
                <button
                  type="submit"
                  className="btn-primary adm-primary-btn"
                  data-testid="edit-staff-submit"
                  disabled={savingEdit}
                >
                  {savingEdit ? "正在保存..." : "保存变更"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 重置密码弹窗 */}
      {resetTarget && (
        <div
          className="adm-modal-backdrop"
          role="dialog"
          aria-modal="true"
          data-testid="admin-reset-pwd-modal"
          onClick={() => !resetting && setResetTarget(null)}
        >
          <div className="adm-modal" onClick={(e) => e.stopPropagation()}>
            <div className="adm-modal-head">
              <h3>重置员工密码</h3>
              <button
                type="button"
                className="ws-icon-btn"
                aria-label="关闭弹窗"
                onClick={() => !resetting && setResetTarget(null)}
              >
                <X size={16} />
              </button>
            </div>
            <form className="adm-modal-body" onSubmit={(e) => void handleResetSubmit(e)}>
              <div className="alert-banner alert-warn">
                <span>
                  重置 <strong>{resetTarget.display_name}</strong>（{resetTarget.email}
                  ）的密码后，其现有会话将通过 <code>auth_version</code> 立即失效，下次登录须强制改密。
                </span>
              </div>
              <div className="field">
                <label htmlFor="reset-pwd-input">新临时密码（至少 8 位）*</label>
                <input
                  id="reset-pwd-input"
                  data-testid="reset-pwd-input"
                  type="password"
                  value={resetPassword}
                  onChange={(e) => setResetPassword(e.target.value)}
                  placeholder="请输入新临时密码"
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="reset-pwd-reason">重置原因（写入审计）</label>
                <input
                  id="reset-pwd-reason"
                  data-testid="reset-pwd-reason"
                  type="text"
                  value={resetReason}
                  onChange={(e) => setResetReason(e.target.value)}
                  placeholder="可选，如：员工忘记密码"
                />
              </div>
              {resetError && (
                <div className="alert-banner alert-danger" role="alert" data-testid="reset-pwd-error">
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{resetError}</span>
                </div>
              )}
              <div className="adm-modal-footer">
                <button type="button" disabled={resetting} onClick={() => setResetTarget(null)}>
                  取消
                </button>
                <button
                  type="submit"
                  className="btn-primary adm-primary-btn"
                  data-testid="reset-pwd-submit"
                  disabled={resetting}
                >
                  {resetting ? "正在重置..." : "确认重置密码"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 停用 / 启用确认弹窗 */}
      {statusTarget && (
        <div
          className="adm-modal-backdrop"
          role="dialog"
          aria-modal="true"
          data-testid="admin-status-staff-modal"
          onClick={() => !updatingStatus && setStatusTarget(null)}
        >
          <div className="adm-modal" onClick={(e) => e.stopPropagation()}>
            <div className="adm-modal-head">
              <h3>{statusTarget.is_active ? "停用员工账号" : "启用员工账号"}</h3>
              <button
                type="button"
                className="ws-icon-btn"
                aria-label="关闭弹窗"
                onClick={() => !updatingStatus && setStatusTarget(null)}
              >
                <X size={16} />
              </button>
            </div>
            <form className="adm-modal-body" onSubmit={(e) => void handleConfirmStatus(e)}>
              <p className="adm-modal-note">
                {statusTarget.is_active ? (
                  <>
                    确认停用 <strong>{statusTarget.display_name}</strong>（{statusTarget.email}
                    ）？账号历史审计归属将完整保留，其所有活跃会话将在下次请求时立即返回{" "}
                    <code>401</code> 下线。
                  </>
                ) : (
                  <>
                    确认重新启用 <strong>{statusTarget.display_name}</strong>（{statusTarget.email}
                    ）？启用后该员工可使用原角色与数据域重新登录。
                  </>
                )}
              </p>
              <div className="field">
                <label htmlFor="status-staff-reason">操作原因（写入审计）</label>
                <input
                  id="status-staff-reason"
                  data-testid="status-staff-reason"
                  type="text"
                  value={statusReason}
                  onChange={(e) => setStatusReason(e.target.value)}
                  placeholder="可选，如：离职交接停用"
                />
              </div>
              {statusError && (
                <div
                  className="alert-banner alert-danger"
                  role="alert"
                  data-testid="status-staff-error"
                >
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{statusError}</span>
                </div>
              )}
              <div className="adm-modal-footer">
                <button
                  type="button"
                  disabled={updatingStatus}
                  onClick={() => setStatusTarget(null)}
                >
                  取消
                </button>
                <button
                  type="submit"
                  className={statusTarget.is_active ? "adm-danger-btn" : "btn-primary adm-primary-btn"}
                  data-testid="status-staff-submit"
                  disabled={updatingStatus}
                >
                  {updatingStatus
                    ? "正在提交..."
                    : statusTarget.is_active
                      ? "确认停用"
                      : "确认启用"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
