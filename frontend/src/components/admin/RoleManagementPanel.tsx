import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { AlertCircle, Lock, Plus, Save, Trash2, X } from "lucide-react";
import {
  createAdminRole,
  deleteAdminRole,
  fetchAdminPermissions,
  fetchAdminRoles,
  updateAdminRole,
  type PermissionItem,
  type RoleSummary,
} from "../../api/admin";
import {
  formatPermissionCategory,
  PERMISSION_CATEGORY_ORDER,
} from "./adminConstants";

interface RoleManagementPanelProps {
  onNotify: (text: string, tone?: "ok" | "warn" | "danger") => void;
}

export function RoleManagementPanel({ onNotify }: RoleManagementPanelProps) {
  const [roles, setRoles] = useState<RoleSummary[]>([]);
  const [permissions, setPermissions] = useState<PermissionItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);

  const [selectedRoleId, setSelectedRoleId] = useState<string | null>(null);
  const [isCreating, setIsCreating] = useState(false);

  const [formCode, setFormCode] = useState("");
  const [formName, setFormName] = useState("");
  const [formDescription, setFormDescription] = useState("");
  const [formPermCodes, setFormPermCodes] = useState<string[]>([]);
  const [formReason, setFormReason] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [deleteTarget, setDeleteTarget] = useState<RoleSummary | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const loadData = useCallback(async (preferredRoleId?: string | null) => {
    setLoading(true);
    setErrorText(null);
    try {
      const [rolesRes, permsRes] = await Promise.all([
        fetchAdminRoles(),
        fetchAdminPermissions(),
      ]);
      if (!rolesRes.ok || !rolesRes.data) {
        setErrorText(rolesRes.errorDetail ?? "加载角色列表失败");
        return;
      }
      if (!permsRes.ok || !permsRes.data) {
        setErrorText(permsRes.errorDetail ?? "加载权限点字典失败");
        return;
      }
      setRoles(rolesRes.data.items);
      setPermissions(permsRes.data.items);

      const targetId = preferredRoleId ?? selectedRoleId;
      const found = targetId
        ? rolesRes.data.items.find((r) => r.id === targetId)
        : rolesRes.data.items[0];
      if (found) {
        setIsCreating(false);
        setSelectedRoleId(found.id);
        setFormCode(found.code);
        setFormName(found.name);
        setFormDescription(found.description);
        setFormPermCodes([...found.permission_codes]);
        setFormReason("");
        setFormError(null);
      }
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const groupedPermissions = useMemo(() => {
    const groups = new Map<string, PermissionItem[]>();
    for (const perm of permissions) {
      const bucket = groups.get(perm.category) ?? [];
      bucket.push(perm);
      groups.set(perm.category, bucket);
    }
    const orderedKeys = Array.from(groups.keys()).sort((a, b) => {
      const ia = PERMISSION_CATEGORY_ORDER.indexOf(a);
      const ib = PERMISSION_CATEGORY_ORDER.indexOf(b);
      if (ia >= 0 && ib >= 0) return ia - ib;
      if (ia >= 0) return -1;
      if (ib >= 0) return 1;
      return a.localeCompare(b);
    });
    return orderedKeys.map((category) => ({
      category,
      label: formatPermissionCategory(category),
      items: groups.get(category) ?? [],
    }));
  }, [permissions]);

  const selectedRole = !isCreating
    ? (roles.find((r) => r.id === selectedRoleId) ?? null)
    : null;

  const selectRole = (role: RoleSummary) => {
    setIsCreating(false);
    setSelectedRoleId(role.id);
    setFormCode(role.code);
    setFormName(role.name);
    setFormDescription(role.description);
    setFormPermCodes([...role.permission_codes]);
    setFormReason("");
    setFormError(null);
  };

  const startCreateRole = () => {
    setIsCreating(true);
    setSelectedRoleId(null);
    setFormCode("");
    setFormName("");
    setFormDescription("");
    setFormPermCodes(["workspace:use"]);
    setFormReason("");
    setFormError(null);
  };

  const togglePermission = (code: string) => {
    setFormPermCodes((prev) =>
      prev.includes(code) ? prev.filter((item) => item !== code) : [...prev, code],
    );
  };

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (!formName.trim()) {
      setFormError("请输入角色名称");
      return;
    }
    if (isCreating && !formCode.trim()) {
      setFormError("请输入唯一角色编码");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      if (isCreating) {
        const res = await createAdminRole({
          code: formCode.trim(),
          name: formName.trim(),
          description: formDescription.trim(),
          permission_codes: formPermCodes,
          reason: formReason.trim() || null,
        });
        if (!res.ok || !res.data) {
          setFormError(res.errorDetail ?? "创建自定义角色失败");
          return;
        }
        onNotify(`已创建自定义角色「${res.data.name}」`, "ok");
        await loadData(res.data.id);
        return;
      }

      if (!selectedRole) return;
      const res = await updateAdminRole(selectedRole.id, {
        code: selectedRole.is_builtin ? undefined : formCode.trim() || undefined,
        name: formName.trim(),
        description: formDescription.trim(),
        permission_codes: formPermCodes,
        reason: formReason.trim() || null,
      });
      if (!res.ok || !res.data) {
        setFormError(res.errorDetail ?? "更新角色配置失败");
        return;
      }
      onNotify(`已保存角色「${res.data.name}」的权限配置`, "ok");
      await loadData(res.data.id);
    } finally {
      setSaving(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      const res = await deleteAdminRole(deleteTarget.id, "管理中心删除自定义角色");
      if (!res.ok) {
        setDeleteError(res.errorDetail ?? "删除角色失败");
        return;
      }
      onNotify(`已删除自定义角色「${deleteTarget.name}」`, "warn");
      setDeleteTarget(null);
      setSelectedRoleId(null);
      await loadData(null);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="adm-panel" data-testid="admin-roles-panel">
      <div className="adm-panel-head">
        <div>
          <h2 className="adm-panel-title">角色与功能权限配置</h2>
          <p className="adm-panel-desc">
            管理内置与自定义权限角色（Role）。系统内置角色受保护不可删除，且核心治理权限不可从{" "}
            <code>SystemAdmin</code> 移除。
          </p>
        </div>
        <button
          type="button"
          className="btn-primary adm-primary-btn"
          data-testid="admin-create-role-btn"
          onClick={startCreateRole}
        >
          <Plus size={15} aria-hidden="true" />
          <span>新建自定义角色</span>
        </button>
      </div>

      {errorText && (
        <div className="alert-banner alert-danger" role="alert" data-testid="admin-roles-error">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{errorText}</span>
        </div>
      )}

      <div className="adm-split-layout">
        {/* 左侧角色列表 */}
        <aside className="adm-list-pane scroll-y" data-testid="admin-roles-list">
          {loading && roles.length === 0 ? (
            <div className="adm-empty-inline">正在加载角色...</div>
          ) : (
            roles.map((role) => {
              const active = !isCreating && selectedRoleId === role.id;
              return (
                <div
                  key={role.id}
                  className={`adm-role-item ${active ? "is-active" : ""}`}
                  data-testid={`admin-role-item-${role.code}`}
                >
                  <button
                    type="button"
                    className="adm-role-item-main"
                    data-testid={`admin-role-select-${role.code}`}
                    onClick={() => selectRole(role)}
                  >
                    <div className="adm-role-item-top">
                      <strong>{role.name}</strong>
                      {role.is_builtin ? (
                        <span
                          className="adm-badge tone-primary"
                          data-testid={`admin-role-builtin-badge-${role.code}`}
                        >
                          <Lock size={10} aria-hidden="true" />
                          <span>系统内置</span>
                        </span>
                      ) : (
                        <span className="adm-badge tone-neutral">自定义</span>
                      )}
                    </div>
                    <div className="adm-role-item-meta">
                      <code>{role.code}</code>
                      <span>{role.permission_codes.length} 项权限</span>
                      <span>{role.staff_count} 人绑定</span>
                    </div>
                  </button>
                  <button
                    type="button"
                    className="adm-btn-ghost is-danger adm-role-del-btn"
                    data-testid={`admin-role-delete-${role.code}`}
                    disabled={role.is_builtin}
                    title={role.is_builtin ? "系统内置角色禁止删除" : "删除该自定义角色"}
                    aria-label={role.is_builtin ? `${role.name} 为系统内置角色，禁止删除` : `删除角色 ${role.name}`}
                    onClick={() => {
                      setDeleteTarget(role);
                      setDeleteError(null);
                    }}
                  >
                    <Trash2 size={13} aria-hidden="true" />
                    <span>删除</span>
                  </button>
                </div>
              );
            })
          )}
        </aside>

        {/* 右侧角色详情与权限勾选 */}
        <section className="adm-detail-pane scroll-y">
          {!isCreating && !selectedRole ? (
            <div className="adm-empty-inline">请从左侧选择角色，或点击「新建自定义角色」</div>
          ) : (
            <form className="adm-role-form" onSubmit={(e) => void handleSave(e)}>
              <div className="adm-detail-head">
                <div>
                  <h3>
                    {isCreating ? "新建自定义角色" : `编辑角色：${selectedRole?.name ?? ""}`}
                  </h3>
                  {!isCreating && selectedRole?.is_builtin && (
                    <span className="adm-badge tone-primary">系统内置角色（编码受保护且禁删）</span>
                  )}
                </div>
                <button
                  type="submit"
                  className="btn-primary adm-primary-btn"
                  data-testid="admin-role-save-btn"
                  disabled={saving}
                >
                  <Save size={14} aria-hidden="true" />
                  <span>{saving ? "正在保存..." : isCreating ? "创建角色" : "保存配置"}</span>
                </button>
              </div>

              <div className="adm-form-grid">
                <div className="field">
                  <label htmlFor="role-code-input">角色编码 *</label>
                  <input
                    id="role-code-input"
                    data-testid="admin-role-code-input"
                    type="text"
                    value={formCode}
                    onChange={(e) => setFormCode(e.target.value)}
                    placeholder="如：SiteSupervisor"
                    disabled={!isCreating && Boolean(selectedRole?.is_builtin)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="role-name-input">角色名称 *</label>
                  <input
                    id="role-name-input"
                    data-testid="admin-role-name-input"
                    type="text"
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    placeholder="如：站点主管"
                    required
                  />
                </div>
              </div>

              <div className="field">
                <label htmlFor="role-desc-input">职责说明</label>
                <input
                  id="role-desc-input"
                  data-testid="admin-role-desc-input"
                  type="text"
                  value={formDescription}
                  onChange={(e) => setFormDescription(e.target.value)}
                  placeholder="描述该角色适用的岗位与权限边界"
                />
              </div>

              <div className="field">
                <label htmlFor="role-reason-input">变更原因（写入审计）</label>
                <input
                  id="role-reason-input"
                  data-testid="admin-role-reason-input"
                  type="text"
                  value={formReason}
                  onChange={(e) => setFormReason(e.target.value)}
                  placeholder="可选，如：按区域拆分审批职责"
                />
              </div>

              {formError && (
                <div className="alert-banner alert-danger" role="alert" data-testid="admin-role-form-error">
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{formError}</span>
                </div>
              )}

              <div className="adm-perm-groups" data-testid="admin-role-permission-groups">
                <div className="adm-form-section-title">
                  功能权限点（已勾选 {formPermCodes.length} / {permissions.length}）
                </div>
                {groupedPermissions.map((group) => (
                  <div
                    key={group.category}
                    className="adm-perm-group"
                    data-testid={`admin-perm-group-${group.category}`}
                  >
                    <div className="adm-perm-group-title">{group.label}</div>
                    <div className="adm-perm-group-grid">
                      {group.items.map((perm) => {
                        const checked = formPermCodes.includes(perm.code);
                        return (
                          <label
                            key={perm.code}
                            className={`adm-perm-card ${checked ? "is-checked" : ""}`}
                          >
                            <input
                              type="checkbox"
                              data-testid={`admin-perm-check-${perm.code}`}
                              checked={checked}
                              disabled={!isCreating && selectedRole?.code === "Operator"}
                              onChange={() => togglePermission(perm.code)}
                            />
                            <div className="adm-perm-copy">
                              <div className="adm-perm-name">{perm.name}</div>
                              <code className="adm-perm-code">{perm.code}</code>
                              <div className="adm-perm-desc">{perm.description}</div>
                            </div>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            </form>
          )}
        </section>
      </div>

      {/* 删除自定义角色确认弹窗 */}
      {deleteTarget && (
        <div
          className="adm-modal-backdrop"
          role="dialog"
          aria-modal="true"
          data-testid="admin-delete-role-modal"
          onClick={() => !deleting && setDeleteTarget(null)}
        >
          <div className="adm-modal" onClick={(e) => e.stopPropagation()}>
            <div className="adm-modal-head">
              <h3>确认删除自定义角色</h3>
              <button
                type="button"
                className="ws-icon-btn"
                aria-label="关闭弹窗"
                onClick={() => !deleting && setDeleteTarget(null)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="adm-modal-body">
              <p className="adm-modal-note">
                确认删除自定义角色 <strong>{deleteTarget.name}</strong>（<code>{deleteTarget.code}</code>
                ）？若仍有员工绑定该角色，后端将拒绝删除以防止误伤。
              </p>
              {deleteError && (
                <div
                  className="alert-banner alert-danger"
                  role="alert"
                  data-testid="admin-delete-role-error"
                >
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{deleteError}</span>
                </div>
              )}
              <div className="adm-modal-footer">
                <button type="button" disabled={deleting} onClick={() => setDeleteTarget(null)}>
                  取消
                </button>
                <button
                  type="button"
                  className="adm-danger-btn"
                  data-testid="admin-delete-role-confirm"
                  disabled={deleting}
                  onClick={() => void handleConfirmDelete()}
                >
                  {deleting ? "正在删除..." : "确认删除"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
