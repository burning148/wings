import type { ActorRole, ApprovalQueueItem, EntityType } from "../api/client";
import { makeEntityKey } from "../utils/format";
import { RiskBadge, RoleBadge } from "./badges";

interface ApprovalQueueSidebarProps {
  items: ApprovalQueueItem[];
  overdueCount: number;
  selectedKey: string | null;
  actorRole: ActorRole;
  onlyMyRole: boolean;
  loading: boolean;
  onToggleOnlyMyRole: (checked: boolean) => void;
  onSelect: (entityType: EntityType, entityId: string) => void;
  onRefresh: () => void;
}

export function ApprovalQueueSidebar({
  items,
  overdueCount,
  selectedKey,
  actorRole,
  onlyMyRole,
  loading,
  onToggleOnlyMyRole,
  onSelect,
  onRefresh,
}: ApprovalQueueSidebarProps) {
  const visibleItems = onlyMyRole
    ? items.filter((item) => item.assigned_role === actorRole)
    : items;

  return (
    <aside className="va-sidebar" data-testid="approval-queue-sidebar">
      <div className="va-sidebar-head">
        <div className="flex items-center gap-6">
          <strong style={{ fontSize: 12 }}>待审批队列</strong>
          {overdueCount > 0 ? (
            <span className="badge badge-overdue" data-testid="queue-overdue-total">
              超时 {overdueCount}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-6">
          <label
            className="flex items-center gap-4"
            style={{ fontSize: 11.5, cursor: "pointer" }}
          >
            <input
              type="checkbox"
              checked={onlyMyRole}
              data-testid="only-my-role-checkbox"
              onChange={(e) => onToggleOnlyMyRole(e.target.checked)}
            />
            仅看指派给我
          </label>
          <button
            type="button"
            className="btn-xs"
            disabled={loading}
            onClick={onRefresh}
            title="刷新待审批队列"
          >
            刷新
          </button>
        </div>
      </div>

      <div className="flex-1 scroll-y" data-testid="approval-queue-list">
        {visibleItems.length === 0 ? (
          <div style={{ padding: "28px 14px", textAlign: "center" }} className="muted">
            <div style={{ marginBottom: 6 }}>当前角色视角下暂无指派给我的待审批单据</div>
            {onlyMyRole && items.length > 0 ? (
              <div style={{ fontSize: 11.5 }}>
                其他角色有 {items.length} 条待审批单据，可取消勾选「仅看指派给我」以只读检视全部角色队列
              </div>
            ) : (
              <div style={{ fontSize: 11.5 }}>
                可点击右上角「事件仿真投递器」投递 10 个预置高信号剧本
              </div>
            )}
          </div>
        ) : (
          visibleItems.map((item) => {
            const key = makeEntityKey(item.entity_type, item.entity_id);
            const isSelected = key === selectedKey;
            const isCrossRole = item.assigned_role !== actorRole;

            return (
              <button
                key={item.approval_id}
                type="button"
                data-testid={`queue-item-${item.entity_id}`}
                data-entity-id={item.entity_id}
                data-approval-id={item.approval_id}
                data-assigned-role={item.assigned_role}
                data-risk-level={item.risk_level}
                className={`queue-item ${isSelected ? "selected" : ""} ${
                  item.overdue ? "overdue" : ""
                } ${isCrossRole ? "other-role" : ""}`}
                onClick={() => onSelect(item.entity_type, item.entity_id)}
              >
                <div className="flex items-center justify-between gap-4">
                  <div className="flex items-center gap-4 wrap">
                    <span
                      className={`badge ${
                        item.entity_type === "Ticket" ? "badge-ticket" : "badge-review"
                      }`}
                    >
                      {item.entity_type}
                    </span>
                    <span className="mono" style={{ fontSize: 11, fontWeight: 600 }}>
                      {item.entity_id}
                    </span>
                  </div>
                  <RiskBadge level={item.risk_level} />
                </div>

                <div className="queue-title">{item.summary}</div>

                <div
                  className="muted"
                  style={{ fontSize: 11, marginBottom: 4, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}
                >
                  {item.subject_label}
                </div>

                <div className="flex items-center justify-between gap-4 wrap" style={{ fontSize: 11 }}>
                  <span className="muted">
                    {item.entity_type === "Ticket" ? `第 ${item.turn_no} 轮` : item.intent}
                  </span>
                  <div className="flex items-center gap-4 wrap">
                    {item.overdue ? (
                      <span className="badge badge-overdue" data-testid="badge-overdue">
                        overdue 超时 {item.overdue_minutes}m
                      </span>
                    ) : (
                      <span className="badge badge-neutral">SLA {item.sla_remaining_minutes}m</span>
                    )}
                    {item.has_new_pending_message ? (
                      <span className="badge badge-new" data-testid="badge-new-message">
                        新消息
                      </span>
                    ) : null}
                    <RoleBadge role={item.assigned_role} />
                    {isCrossRole ? (
                      <span className="badge badge-neutral">跨角色只读</span>
                    ) : null}
                  </div>
                </div>
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}
