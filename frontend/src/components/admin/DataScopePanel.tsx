import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { AlertCircle, CheckCircle2, Globe, RefreshCw, Save, Search, Shield } from "lucide-react";
import {
  fetchAdminOrgTree,
  fetchAdminStaffEffectiveAccess,
  fetchAdminStaffList,
  updateAdminStaffDataScope,
  type DataScopePayload,
  type OrgClientItem,
  type StaffAccountSummary,
  type StaffEffectiveAccessResponse,
} from "../../api/admin";
import { hasPermission, type StaffAccountProfile } from "../../api/auth";
import { formatDataScopeBrief } from "./adminConstants";
import { DataScopeTreeEditor } from "./DataScopeTreeEditor";

interface DataScopePanelProps {
  currentStaff: StaffAccountProfile;
  initialStaffId?: string | null;
  onNotify: (text: string, tone?: "ok" | "warn" | "danger") => void;
}

export function DataScopePanel({
  currentStaff,
  initialStaffId = null,
  onNotify,
}: DataScopePanelProps) {
  const canListStaff = hasPermission(currentStaff, "admin:staff:manage");

  const [staffList, setStaffList] = useState<StaffAccountSummary[]>([]);
  const [orgClients, setOrgClients] = useState<OrgClientItem[]>([]);
  const [staffSearch, setStaffSearch] = useState("");
  const [selectedStaffId, setSelectedStaffId] = useState<string | null>(initialStaffId);

  const [draftScope, setDraftScope] = useState<DataScopePayload>({
    is_all: false,
    client_ids: [],
    site_ids: [],
  });
  const [draftStaffId, setDraftStaffId] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [effectiveAccess, setEffectiveAccess] = useState<StaffEffectiveAccessResponse | null>(
    null,
  );

  const [loadingBase, setLoadingBase] = useState(false);
  const [loadingAccess, setLoadingAccess] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const accessRequestIdRef = useRef(0);
  const selectedStaffIdRef = useRef(selectedStaffId);

  const selectStaff = useCallback((staffId: string | null) => {
    selectedStaffIdRef.current = staffId;
    setSelectedStaffId(staffId);
  }, []);

  const loadEffectiveAccess = useCallback(async (staffId: string) => {
    const requestId = ++accessRequestIdRef.current;
    setLoadingAccess(true);
    setErrorText(null);
    setEffectiveAccess(null);
    setDraftScope({ is_all: false, client_ids: [], site_ids: [] });
    setDraftStaffId(null);
    try {
      const res = await fetchAdminStaffEffectiveAccess(staffId);
      if (requestId !== accessRequestIdRef.current || selectedStaffIdRef.current !== staffId) {
        return;
      }
      if (!res.ok || !res.data) {
        setErrorText(res.errorDetail ?? "加载生效权限总览失败");
        return;
      }
      setEffectiveAccess(res.data);
      setDraftScope({
        is_all: res.data.data_scope.is_all,
        client_ids: [...(res.data.data_scope.client_ids ?? [])],
        site_ids: [...(res.data.data_scope.site_ids ?? [])],
      });
      setDraftStaffId(staffId);
    } finally {
      if (requestId === accessRequestIdRef.current) {
        setLoadingAccess(false);
      }
    }
  }, []);

  const loadBaseData = useCallback(async () => {
    setLoadingBase(true);
    setErrorText(null);
    try {
      const orgRes = await fetchAdminOrgTree();
      if (!orgRes.ok || !orgRes.data) {
        setErrorText(orgRes.errorDetail ?? "加载用工企业/站点组织树失败");
        return;
      }
      setOrgClients(orgRes.data.clients);

      if (canListStaff) {
        const staffRes = await fetchAdminStaffList({ limit: 200, offset: 0 });
        if (staffRes.ok && staffRes.data) {
          setStaffList(staffRes.data.items);
          const currentSelectedStaffId = selectedStaffIdRef.current;
          const pickId =
            initialStaffId && staffRes.data.items.some((s) => s.id === initialStaffId)
              ? initialStaffId
              : (currentSelectedStaffId &&
                  staffRes.data.items.some((s) => s.id === currentSelectedStaffId)
                  ? currentSelectedStaffId
                  : (staffRes.data.items[0]?.id ?? null));
          if (pickId) {
            selectStaff(pickId);
            await loadEffectiveAccess(pickId);
          }
        }
      } else if (initialStaffId) {
        selectStaff(initialStaffId);
        await loadEffectiveAccess(initialStaffId);
      }
    } finally {
      setLoadingBase(false);
    }
  }, [canListStaff, initialStaffId, loadEffectiveAccess, selectStaff]);

  useEffect(() => {
    void loadBaseData();
  }, [loadBaseData]);

  const filteredStaff = useMemo(() => {
    const q = staffSearch.trim().toLowerCase();
    if (!q) return staffList;
    return staffList.filter(
      (s) =>
        s.display_name.toLowerCase().includes(q) ||
        s.email.toLowerCase().includes(q) ||
        s.id.toLowerCase().includes(q),
    );
  }, [staffList, staffSearch]);

  const handleSelectStaff = (staffId: string) => {
    if (saving) return;
    selectStaff(staffId);
    setReason("");
    void loadEffectiveAccess(staffId);
  };

  const handleSaveScope = async (e: FormEvent) => {
    e.preventDefault();
    if (
      !selectedStaffId ||
      loadingAccess ||
      saving ||
      draftStaffId !== selectedStaffId
    ) {
      return;
    }
    const targetStaffId = selectedStaffId;
    setSaving(true);
    setErrorText(null);
    try {
      const res = await updateAdminStaffDataScope(targetStaffId, {
        is_all: draftScope.is_all,
        client_ids: draftScope.is_all ? [] : (draftScope.client_ids ?? []),
        site_ids: draftScope.is_all ? [] : (draftScope.site_ids ?? []),
        reason: reason.trim() || null,
      });
      if (!res.ok || !res.data) {
        setErrorText(res.errorDetail ?? "保存数据域授权失败");
        return;
      }
      setReason("");
      onNotify("已保存数据域授权，下次请求即时生效", "ok");
      if (selectedStaffIdRef.current === targetStaffId) {
        await loadEffectiveAccess(targetStaffId);
      }
      if (canListStaff) {
        const staffRes = await fetchAdminStaffList({ limit: 200, offset: 0 });
        if (staffRes.ok && staffRes.data) {
          setStaffList(staffRes.data.items);
        }
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="adm-panel" data-testid="admin-data-scope-panel">
      <div className="adm-panel-head">
        <div>
          <h2 className="adm-panel-title">数据域树形授权与生效权限总览</h2>
          <p className="adm-panel-desc">
            配置员工在工作空间、待审批队列与 AI 只读工具中的数据可见边界。选择{" "}
            <code>用工企业（Client）</code> 自动覆盖其下属现有及未来新增的{" "}
            <code>用工站点（Site）</code>。
          </p>
        </div>
        {selectedStaffId && (
          <button
            type="button"
            data-testid="admin-scope-refresh-btn"
            disabled={loadingAccess}
            onClick={() => void loadEffectiveAccess(selectedStaffId)}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>刷新总览</span>
          </button>
        )}
      </div>

      {errorText && (
        <div className="alert-banner alert-danger" role="alert" data-testid="admin-scope-error">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{errorText}</span>
        </div>
      )}

      <div className="adm-split-layout">
        {/* 左侧员工列表 */}
        <aside className="adm-list-pane scroll-y" data-testid="admin-scope-staff-list">
          <div className="adm-list-search">
            <Search size={14} aria-hidden="true" />
            <input
              type="text"
              data-testid="admin-scope-staff-search"
              value={staffSearch}
              onChange={(e) => setStaffSearch(e.target.value)}
              placeholder="筛选员工姓名或邮箱"
              aria-label="筛选员工"
            />
          </div>
          {loadingBase && staffList.length === 0 ? (
            <div className="adm-empty-inline">正在加载员工...</div>
          ) : !canListStaff ? (
            <div className="adm-empty-inline">
              当前账号无 <code>admin:staff:manage</code> 权限，请从 URL 或员工详情指定员工 ID。
            </div>
          ) : filteredStaff.length === 0 ? (
            <div className="adm-empty-inline">无匹配员工</div>
          ) : (
            filteredStaff.map((staff) => {
              const active = staff.id === selectedStaffId;
              return (
                <button
                  key={staff.id}
                  type="button"
                  className={`adm-staff-select-item ${active ? "is-active" : ""}`}
                  data-testid={`admin-scope-select-${staff.id}`}
                  disabled={saving}
                  onClick={() => handleSelectStaff(staff.id)}
                >
                  <div className="adm-staff-select-top">
                    <strong>{staff.display_name}</strong>
                    <span
                      className={`adm-badge ${staff.data_scope.is_all ? "tone-primary" : "tone-neutral"}`}
                    >
                      {formatDataScopeBrief(staff.data_scope)}
                    </span>
                  </div>
                  <div className="adm-staff-select-sub">{staff.email}</div>
                </button>
              );
            })
          )}
        </aside>

        {/* 右侧：数据域树形授权 + 生效权限总览 */}
        <section className="adm-detail-pane scroll-y">
          {!selectedStaffId ? (
            <div className="adm-empty-inline">请从左侧选择一名员工查看或配置数据域</div>
          ) : loadingAccess && !effectiveAccess ? (
            <div className="adm-empty-inline">正在加载员工授权详情...</div>
          ) : (
            <div className="adm-scope-stack">
              <form className="adm-card" onSubmit={(e) => void handleSaveScope(e)}>
                <div className="adm-card-head">
                  <div>
                    <h3>
                      数据域授权：
                      {effectiveAccess?.display_name ?? selectedStaffId}
                    </h3>
                    {effectiveAccess && (
                      <p className="adm-card-sub">
                        {effectiveAccess.email} · {effectiveAccess.is_active ? "活跃" : "已停用"}
                      </p>
                    )}
                  </div>
                  <button
                    type="submit"
                    className="btn-primary adm-primary-btn"
                    data-testid="admin-scope-save-btn"
                    disabled={saving || loadingAccess || draftStaffId !== selectedStaffId}
                  >
                    <Save size={14} aria-hidden="true" />
                    <span>{saving ? "正在保存..." : "保存数据域授权"}</span>
                  </button>
                </div>

                <DataScopeTreeEditor
                  clients={orgClients}
                  value={draftScope}
                  disabled={saving || loadingAccess}
                  testIdPrefix="admin-scope-tree"
                  onChange={setDraftScope}
                />

                <div className="field" style={{ marginTop: 14 }}>
                  <label htmlFor="scope-reason-input">授权变更原因（写入审计）</label>
                  <input
                    id="scope-reason-input"
                    data-testid="admin-scope-reason-input"
                    type="text"
                    value={reason}
                    disabled={saving || loadingAccess}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="可选，如：负责华南区域客户工单"
                  />
                </div>
              </form>

              {effectiveAccess && (
                <section
                  className="adm-card"
                  data-testid="admin-effective-access-overview"
                >
                  <div className="adm-card-head">
                    <h3>
                      <Shield size={16} aria-hidden="true" />
                      <span>生效权限总览（实时聚合）</span>
                    </h3>
                    <span className="adm-badge tone-ok">
                      <CheckCircle2 size={12} aria-hidden="true" />
                      <span>{effectiveAccess.effective_permissions.length} 项合并权限</span>
                    </span>
                  </div>

                  <div className="adm-overview-block">
                    <div className="adm-overview-label">生效角色</div>
                    <div className="adm-overview-roles">
                      {effectiveAccess.roles.map((role) => (
                        <div key={role.id} className="adm-overview-role-chip">
                          <div className="adm-overview-role-head">
                            <strong>{role.name}</strong>
                            <code>{role.code}</code>
                            <span className={`adm-badge ${role.is_builtin ? "tone-primary" : "tone-neutral"}`}>
                              {role.is_builtin ? "系统内置" : "自定义"}
                            </span>
                          </div>
                          <div className="adm-overview-role-perms">
                            {role.permission_codes.length > 0
                              ? role.permission_codes.join("、")
                              : "暂无权限码"}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="adm-overview-block">
                    <div className="adm-overview-label">合并后生效功能权限码</div>
                    <div className="adm-tag-list" data-testid="admin-effective-permissions">
                      {effectiveAccess.effective_permissions.length === 0 ? (
                        <span className="adm-cell-muted">无生效权限码</span>
                      ) : (
                        effectiveAccess.effective_permissions.map((perm) => (
                          <code key={perm} className="adm-perm-pill">
                            {perm}
                          </code>
                        ))
                      )}
                    </div>
                  </div>

                  <div className="adm-overview-block">
                    <div className="adm-overview-label">生效数据域范围</div>
                    <div data-testid="admin-effective-scope-summary">
                      {effectiveAccess.data_scope.is_all ? (
                        <div className="adm-effective-all">
                          <Globe size={15} aria-hidden="true" />
                          <span>全局视野（覆盖全平台全部用工企业与用工站点）</span>
                        </div>
                      ) : effectiveAccess.effective_clients.length === 0 &&
                        effectiveAccess.effective_sites.length === 0 ? (
                        <span className="adm-cell-muted">未授权任何用工企业或用工站点</span>
                      ) : (
                        <div className="adm-effective-scope-grid">
                          <div>
                            <div className="adm-overview-sublabel">
                              企业级覆盖（含未来新增站点，{effectiveAccess.effective_clients.length}）
                            </div>
                            <div className="adm-tag-list">
                              {effectiveAccess.effective_clients.length === 0 ? (
                                <span className="adm-cell-muted">无</span>
                              ) : (
                                effectiveAccess.effective_clients.map((c) => (
                                  <span key={c.id} className="adm-badge tone-primary">
                                    {c.name}（{c.client_code}）
                                  </span>
                                ))
                              )}
                            </div>
                          </div>
                          <div>
                            <div className="adm-overview-sublabel">
                              生效覆盖站点（{effectiveAccess.effective_sites.length}）
                            </div>
                            <div className="adm-tag-list">
                              {effectiveAccess.effective_sites.length === 0 ? (
                                <span className="adm-cell-muted">无</span>
                              ) : (
                                effectiveAccess.effective_sites.map((s) => (
                                  <span key={s.id} className="adm-badge tone-neutral">
                                    {s.name}（{s.site_code}）
                                  </span>
                                ))
                              )}
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </section>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
