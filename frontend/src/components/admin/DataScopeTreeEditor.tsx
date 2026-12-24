import { useState } from "react";
import { Building2, ChevronDown, ChevronRight, Globe, MapPin } from "lucide-react";
import type { DataScopePayload, OrgClientItem } from "../../api/admin";

interface DataScopeTreeEditorProps {
  clients: OrgClientItem[];
  value: DataScopePayload;
  disabled?: boolean;
  testIdPrefix?: string;
  onChange: (next: DataScopePayload) => void;
}

/** 可复用的三级数据域（全局 / 用工企业 / 用工站点）树形勾选联动编辑器。 */
export function DataScopeTreeEditor({
  clients,
  value,
  disabled = false,
  testIdPrefix = "scope-tree",
  onChange,
}: DataScopeTreeEditorProps) {
  const [expandedClientIds, setExpandedClientIds] = useState<Set<string>>(
    () => new Set(clients.map((c) => c.id)),
  );

  const clientIdSet = new Set(value.client_ids ?? []);
  const siteIdSet = new Set(value.site_ids ?? []);

  const toggleExpand = (clientId: string) => {
    setExpandedClientIds((prev) => {
      const next = new Set(prev);
      if (next.has(clientId)) {
        next.delete(clientId);
      } else {
        next.add(clientId);
      }
      return next;
    });
  };

  const handleToggleAll = (checked: boolean) => {
    if (checked) {
      onChange({ is_all: true, client_ids: [], site_ids: [] });
    } else {
      onChange({ is_all: false, client_ids: [], site_ids: [] });
    }
  };

  const handleToggleClient = (client: OrgClientItem, checked: boolean) => {
    const nextClients = new Set(value.client_ids ?? []);
    const nextSites = new Set(value.site_ids ?? []);
    // 选中企业级后自动涵盖下属现有与未来站点，移除冗余的单独站点授权
    for (const site of client.sites) {
      nextSites.delete(site.id);
    }
    if (checked) {
      nextClients.add(client.id);
    } else {
      nextClients.delete(client.id);
    }
    onChange({
      is_all: false,
      client_ids: Array.from(nextClients).sort(),
      site_ids: Array.from(nextSites).sort(),
    });
  };

  const handleToggleSite = (client: OrgClientItem, siteId: string, checked: boolean) => {
    const nextClients = new Set(value.client_ids ?? []);
    const nextSites = new Set(value.site_ids ?? []);

    if (nextClients.has(client.id)) {
      // 若当前原本为企业级全选，取消单站点时展开为其余兄弟站点
      if (!checked) {
        nextClients.delete(client.id);
        for (const sibling of client.sites) {
          if (sibling.id !== siteId) {
            nextSites.add(sibling.id);
          }
        }
      }
    } else if (checked) {
      nextSites.add(siteId);
    } else {
      nextSites.delete(siteId);
    }

    onChange({
      is_all: false,
      client_ids: Array.from(nextClients).sort(),
      site_ids: Array.from(nextSites).sort(),
    });
  };

  return (
    <div className="adm-scope-editor" data-testid={testIdPrefix}>
      <label className={`adm-scope-all-toggle ${value.is_all ? "is-checked" : ""}`}>
        <input
          type="checkbox"
          data-testid={`${testIdPrefix}-all-toggle`}
          checked={value.is_all}
          disabled={disabled}
          onChange={(e) => handleToggleAll(e.target.checked)}
        />
        <Globe size={15} className="adm-muted-icon" aria-hidden="true" />
        <div className="adm-scope-all-copy">
          <strong>全局视野（all）</strong>
          <small>覆盖全部现有及未来新增的用工企业与用工站点</small>
        </div>
      </label>

      {value.is_all ? (
        <div className="adm-scope-all-hint" data-testid={`${testIdPrefix}-all-hint`}>
          已启用全局视野，下级用工企业与用工站点自动全部放行。如需按客户隔离，请先关闭「全局视野」。
        </div>
      ) : clients.length === 0 ? (
        <div className="adm-empty-inline">暂无可选用工企业目录</div>
      ) : (
        <div className="adm-scope-tree-list">
          {clients.map((client) => {
            const clientChecked = clientIdSet.has(client.id);
            const selectedChildCount = client.sites.filter((s) => siteIdSet.has(s.id)).length;
            const isExpanded = expandedClientIds.has(client.id) || selectedChildCount > 0;
            const isIndeterminate = !clientChecked && selectedChildCount > 0;

            return (
              <div
                key={client.id}
                className="adm-scope-client-card"
                data-testid={`${testIdPrefix}-client-${client.id}`}
              >
                <div className="adm-scope-client-row">
                  <button
                    type="button"
                    className="adm-tree-expand-btn"
                    aria-label={isExpanded ? `收起 ${client.name}` : `展开 ${client.name}`}
                    onClick={() => toggleExpand(client.id)}
                  >
                    {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  </button>
                  <label className="adm-scope-check-label">
                    <input
                      type="checkbox"
                      data-testid={`${testIdPrefix}-client-check-${client.id}`}
                      checked={clientChecked}
                      ref={(el) => {
                        if (el) el.indeterminate = isIndeterminate;
                      }}
                      disabled={disabled}
                      onChange={(e) => handleToggleClient(client, e.target.checked)}
                    />
                    <Building2 size={14} className="adm-muted-icon" aria-hidden="true" />
                    <span className="adm-scope-node-title">{client.name}</span>
                    <span className="adm-code-pill">{client.client_code}</span>
                    <span className="adm-scope-node-meta">{client.city_name}</span>
                  </label>
                  {clientChecked ? (
                    <span className="adm-badge tone-primary">已覆盖全部站点（含未来新增）</span>
                  ) : selectedChildCount > 0 ? (
                    <span className="adm-badge tone-neutral">
                      已选 {selectedChildCount}/{client.sites.length} 站点
                    </span>
                  ) : null}
                </div>

                {isExpanded && client.sites.length > 0 && (
                  <div className="adm-scope-sites">
                    {client.sites.map((site) => {
                      const siteChecked = clientChecked || siteIdSet.has(site.id);
                      return (
                        <label
                          key={site.id}
                          className={`adm-scope-site-row ${clientChecked ? "is-inherited" : ""}`}
                        >
                          <input
                            type="checkbox"
                            data-testid={`${testIdPrefix}-site-check-${site.id}`}
                            checked={siteChecked}
                            disabled={disabled}
                            onChange={(e) =>
                              handleToggleSite(client, site.id, e.target.checked)
                            }
                          />
                          <MapPin size={13} className="adm-muted-icon" aria-hidden="true" />
                          <span className="adm-scope-site-name">{site.name}</span>
                          <span className="adm-code-pill">{site.site_code}</span>
                          {clientChecked && (
                            <span className="adm-scope-inherited-tag">企业级继承</span>
                          )}
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
