import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { AlertCircle, ChevronDown, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import {
  fetchAdminAuditEvents,
  fetchAdminStaffList,
  type AuditActorType,
  type SecurityAuditEventItem,
  type StaffAccountSummary,
} from "../../api/admin";
import { hasPermission, type StaffAccountProfile } from "../../api/auth";
import {
  AUDIT_CATEGORY_OPTIONS,
  formatAuditEventType,
  formatDateTime,
  formatDiffValue,
  getAuditCategoryMeta,
  localInputToIso,
} from "./adminConstants";

interface SecurityAuditPanelProps {
  currentStaff: StaffAccountProfile;
}

const PAGE_SIZE = 20;

const ACTOR_TYPE_LABELS: Record<AuditActorType, string> = {
  internal_staff: "内部员工",
  system_pipeline: "系统流水线",
  external_worker: "外部零工",
  external_client: "外部用工企业",
};

export function SecurityAuditPanel({ currentStaff }: SecurityAuditPanelProps) {
  const canListStaff = hasPermission(currentStaff, "admin:staff:manage");

  const [category, setCategory] = useState("");
  const [actorType, setActorType] = useState<AuditActorType | "">("");
  const [actorId, setActorId] = useState("");
  const [sinceInput, setSinceInput] = useState("");
  const [untilInput, setUntilInput] = useState("");
  const [offset, setOffset] = useState(0);

  const [items, setItems] = useState<SecurityAuditEventItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const eventsReqSeqRef = useRef(0);

  const [staffOptions, setStaffOptions] = useState<StaffAccountSummary[]>([]);

  const loadStaffOptions = useCallback(async () => {
    if (!canListStaff) return;
    const res = await fetchAdminStaffList({ limit: 200, offset: 0 });
    if (res.ok && res.data) {
      setStaffOptions(res.data.items);
    }
  }, [canListStaff]);

  const loadEvents = useCallback(
    async (opts?: {
      nextOffset?: number;
      nextCategory?: string;
      nextActor?: string;
      nextActorType?: AuditActorType | "";
      nextSince?: string;
      nextUntil?: string;
    }) => {
      const targetOffset = opts?.nextOffset ?? offset;
      const targetCategory = opts?.nextCategory ?? category;
      const targetActor = opts?.nextActor ?? actorId;
      const targetActorType = opts?.nextActorType ?? actorType;
      const targetSince = opts?.nextSince ?? sinceInput;
      const targetUntil = opts?.nextUntil ?? untilInput;
      const seq = ++eventsReqSeqRef.current;

      setLoading(true);
      setErrorText(null);
      try {
        const res = await fetchAdminAuditEvents({
          category: targetCategory || undefined,
          actor_type: targetActorType || undefined,
          actor_id: targetActor.trim() || undefined,
          since: localInputToIso(targetSince),
          until: localInputToIso(targetUntil),
          limit: PAGE_SIZE,
          offset: targetOffset,
        });
        if (seq !== eventsReqSeqRef.current) {
          return;
        }
        if (!res.ok || !res.data) {
          setErrorText(res.errorDetail ?? "加载安全审计事件失败");
          return;
        }
        setItems(res.data.items);
        setTotal(res.data.total);
        setOffset(targetOffset);
      } finally {
        if (seq === eventsReqSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [actorId, actorType, category, offset, sinceInput, untilInput],
  );

  useEffect(() => {
    void loadStaffOptions();
    void loadEvents({ nextOffset: 0 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const staffNameById = new Map<string, string>();
  for (const s of staffOptions) {
    staffNameById.set(s.id, `${s.display_name}（${s.email}）`);
  }

  const handleFilterSubmit = (e: FormEvent) => {
    e.preventDefault();
    void loadEvents({ nextOffset: 0 });
  };

  const handleReset = () => {
    setCategory("");
    setActorId("");
    setActorType("");
    setSinceInput("");
    setUntilInput("");
    void loadEvents({
      nextOffset: 0,
      nextCategory: "",
      nextActor: "",
      nextActorType: "",
      nextSince: "",
      nextUntil: "",
    });
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  return (
    <div className="adm-panel" data-testid="admin-audit-panel">
      <div className="adm-panel-head">
        <div>
          <h2 className="adm-panel-title">安全与权限审计台</h2>
          <p className="adm-panel-desc">
            独立检索 4 类高敏不可变审计事件（权限与账号治理变更、批量明细查询、查看加密附件原件、越权拦截），点击单条记录展开结构化字段级 Diff。
          </p>
        </div>
        <button
          type="button"
          data-testid="admin-audit-refresh-btn"
          disabled={loading}
          onClick={() => void loadEvents()}
        >
          <RefreshCw size={14} aria-hidden="true" />
          <span>刷新</span>
        </button>
      </div>

      <form className="adm-toolbar adm-audit-toolbar" onSubmit={handleFilterSubmit}>
        <select
          className="adm-select"
          data-testid="admin-audit-category-filter"
          value={category}
          onChange={(e) => {
            const next = e.target.value;
            setCategory(next);
            void loadEvents({ nextOffset: 0, nextCategory: next });
          }}
          aria-label="按高敏事件分类筛选"
        >
          {AUDIT_CATEGORY_OPTIONS.map((opt) => (
            <option key={opt.value || "all"} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>

        <select
          className="adm-select"
          data-testid="admin-audit-actor-type-filter"
          value={actorType}
          onChange={(e) => {
            const next = e.target.value as AuditActorType | "";
            setActorType(next);
            setActorId("");
            void loadEvents({ nextOffset: 0, nextActorType: next, nextActor: "" });
          }}
          aria-label="按主体类型筛选"
        >
          <option value="">全部主体类型</option>
          {Object.entries(ACTOR_TYPE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>

        {actorType === "internal_staff" && canListStaff && staffOptions.length > 0 ? (
          <select
            className="adm-select"
            data-testid="admin-audit-actor-filter"
            value={actorId}
            onChange={(e) => {
              const next = e.target.value;
              setActorId(next);
              void loadEvents({ nextOffset: 0, nextActor: next });
            }}
            aria-label="按操作者筛选"
          >
            <option value="">全部操作者</option>
            {staffOptions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.display_name}（{s.email}）
              </option>
            ))}
          </select>
        ) : (
          <input
            type="text"
            className="adm-input"
            data-testid="admin-audit-actor-filter"
            value={actorId}
            onChange={(e) => setActorId(e.target.value)}
            placeholder="主体 ID"
            aria-label="按主体 ID 筛选"
          />
        )}

        <input
          type="datetime-local"
          className="adm-input"
          data-testid="admin-audit-since-filter"
          value={sinceInput}
          onChange={(e) => setSinceInput(e.target.value)}
          aria-label="起始时间"
        />
        <span className="adm-cell-muted">至</span>
        <input
          type="datetime-local"
          className="adm-input"
          data-testid="admin-audit-until-filter"
          value={untilInput}
          onChange={(e) => setUntilInput(e.target.value)}
          aria-label="结束时间"
        />

        <button type="submit" data-testid="admin-audit-search-btn">
          检索
        </button>
        <button type="button" data-testid="admin-audit-reset-btn" onClick={handleReset}>
          重置
        </button>
        <span className="adm-total-pill">共 {total} 条</span>
      </form>

      {errorText && (
        <div className="alert-banner alert-danger" role="alert" data-testid="admin-audit-error">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{errorText}</span>
        </div>
      )}

      <div className="adm-table-wrap scroll-x">
        <table className="adm-table" data-testid="admin-audit-table">
          <thead>
            <tr>
              <th style={{ width: 32 }}></th>
              <th>发生时间</th>
              <th>高敏事件分类</th>
              <th>事件类型</th>
              <th>操作者</th>
              <th>目标实体</th>
              <th>Diff</th>
            </tr>
          </thead>
          <tbody>
            {loading && items.length === 0 ? (
              <tr>
                <td colSpan={7} className="adm-table-empty">
                  正在加载安全审计事件...
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={7} className="adm-table-empty">
                  暂无符合筛选条件的高敏安全审计记录
                </td>
              </tr>
            ) : (
              items.map((item) => {
                const isExpanded = expandedId === item.id;
                const meta = getAuditCategoryMeta(item.security_category);
                const diffEntries = item.field_diff ? Object.entries(item.field_diff) : [];
                const actorName = item.actor_type === "internal_staff" && item.actor_id
                  ? staffNameById.get(item.actor_id)
                  : undefined;

                return (
                  <Fragment key={item.id}>
                    <tr
                      className={`adm-audit-row ${isExpanded ? "is-expanded" : ""}`}
                      data-testid={`admin-audit-row-${item.id}`}
                      onClick={() => setExpandedId((prev) => (prev === item.id ? null : item.id))}
                    >
                      <td>
                        <button
                          type="button"
                          className="adm-tree-expand-btn"
                          data-testid={`admin-audit-expand-${item.id}`}
                          aria-expanded={isExpanded}
                          aria-label={isExpanded ? "收起审计详情" : "展开审计详情"}
                          onClick={(e) => {
                            e.stopPropagation();
                            setExpandedId((prev) => (prev === item.id ? null : item.id));
                          }}
                        >
                          {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                        </button>
                      </td>
                      <td className="adm-cell-muted">{formatDateTime(item.created_at)}</td>
                      <td>
                        <span className={`adm-badge tone-${meta.tone}`}>{meta.label}</span>
                      </td>
                      <td>{formatAuditEventType(item.event_type)}</td>
                      <td className="adm-cell-sub-strong">
                        <div>{ACTOR_TYPE_LABELS[item.actor_type]}</div>
                        {item.actor_id && (
                          <div className="adm-cell-muted">
                            {actorName && `${actorName} · `}{item.actor_id}
                          </div>
                        )}
                      </td>
                      <td>
                        <code className="adm-code-pill">
                          {item.entity_type}:{item.entity_id}
                        </code>
                      </td>
                      <td>
                        {diffEntries.length > 0 ? (
                          <span className="adm-badge tone-primary">{diffEntries.length} 个字段</span>
                        ) : (
                          <span className="adm-cell-muted">—</span>
                        )}
                      </td>
                    </tr>
                    {isExpanded && (
                      <tr className="adm-audit-detail-row">
                        <td colSpan={7}>
                          <div
                            className="adm-audit-detail-box"
                            data-testid={`admin-audit-detail-${item.id}`}
                          >
                            {diffEntries.length > 0 ? (
                              <div className="adm-diff-table-wrap">
                                <div className="adm-overview-label">变更前后字段级 Diff</div>
                                <table
                                  className="adm-diff-table"
                                  data-testid={`admin-audit-diff-table-${item.id}`}
                                >
                                  <thead>
                                    <tr>
                                      <th>字段</th>
                                      <th>变更前（before）</th>
                                      <th>变更后（after）</th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {diffEntries.map(([field, change]) => (
                                      <tr key={field}>
                                        <td>
                                          <code>{field}</code>
                                        </td>
                                        <td className="adm-diff-before">
                                          <pre>{formatDiffValue(change.before)}</pre>
                                        </td>
                                        <td className="adm-diff-after">
                                          <pre>{formatDiffValue(change.after)}</pre>
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            ) : (
                              <div className="adm-cell-muted" style={{ marginBottom: 8 }}>
                                该事件未产生字段级变更 Diff，以下为脱敏审计载荷摘要：
                              </div>
                            )}
                            <div className="adm-overview-label" style={{ marginTop: 10 }}>
                              脱敏审计载荷（已执行 PII 脱敏）
                            </div>
                            <pre className="adm-json-pre">
                              {JSON.stringify(item.payload, null, 2)}
                            </pre>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <div className="adm-pagination">
        <span className="adm-cell-muted">
          第 {currentPage} / {totalPages} 页
        </span>
        <div className="adm-pagination-btns">
          <button
            type="button"
            disabled={loading || offset === 0}
            onClick={() => void loadEvents({ nextOffset: Math.max(0, offset - PAGE_SIZE) })}
          >
            <ChevronLeft size={14} aria-hidden="true" />
            <span>上一页</span>
          </button>
          <button
            type="button"
            disabled={loading || offset + PAGE_SIZE >= total}
            onClick={() => void loadEvents({ nextOffset: offset + PAGE_SIZE })}
          >
            <span>下一页</span>
            <ChevronRight size={14} aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
}
