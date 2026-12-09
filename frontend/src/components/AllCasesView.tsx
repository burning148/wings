import { useCallback, useEffect, useState } from "react";
import type { AgUiDisplayStep } from "../api/agUiStream";
import {
  fetchCases,
  type ActorRole,
  type ApprovalActionRequest,
  type CaseDetailResponse,
  type CaseListItem,
  type EntityType,
  type FailureModeSummaryItem,
  type HighSignalCategory,
  type RiskLevel,
} from "../api/client";
import { formatShortTime, makeEntityKey } from "../utils/format";
import { ApprovalCockpit } from "./ApprovalCockpit";
import { EntityTypeBadge, RiskBadge, StatusBadge } from "./badges";
import type { RegressionExportTarget } from "./RegressionExportModal";
import type { DrawerTab } from "./SlideOverDrawer";

const HIGH_SIGNAL_LABELS: Record<HighSignalCategory, string> = {
  reject_and_takeover: "驳回接管",
  substantial_edit_approve: "实质编辑",
  reopen_and_amend: "重开纠偏",
  guardrail_or_circuit_failure: "护栏/熔断",
};

const ALL_HIGH_SIGNAL_CATEGORIES: HighSignalCategory[] = [
  "reject_and_takeover",
  "substantial_edit_approve",
  "reopen_and_amend",
  "guardrail_or_circuit_failure",
];

interface AllCasesViewProps {
  actorRole: ActorRole;
  accessToken: string;
  refreshNonce: number;
  selectedKey: string | null;
  selectedDetail: CaseDetailResponse | null;
  loadingDetail: boolean;
  aguiExpanded: boolean;
  aguiLiveSteps: AgUiDisplayStep[];
  aguiStreaming: boolean;
  actionSubmitting: boolean;
  onSelect: (entityType: EntityType, entityId: string) => void;
  onToggleAgui: () => void;
  onOpenDrawer: (tab: DrawerTab) => void;
  onOpenPromptProvenance: (promptVersion: string) => void;
  onOpenRegressionExport: (target: RegressionExportTarget) => void;
  onSwitchRole: (role: ActorRole) => void;
  onExecuteApproval: (approvalId: string, payload: ApprovalActionRequest) => Promise<void>;
  onSubmitTakeoverReply: (content: string, decisionNote?: string) => Promise<void>;
  onReopenAmend: (
    reason: string,
    amendedReply: string,
    finalizeAfterAmend: boolean,
  ) => Promise<void>;
}

export function AllCasesView({
  actorRole,
  accessToken,
  refreshNonce,
  selectedKey,
  selectedDetail,
  loadingDetail,
  aguiExpanded,
  aguiLiveSteps,
  aguiStreaming,
  actionSubmitting,
  onSelect,
  onToggleAgui,
  onOpenDrawer,
  onOpenPromptProvenance,
  onOpenRegressionExport,
  onSwitchRole,
  onExecuteApproval,
  onSubmitTakeoverReply,
  onReopenAmend,
}: AllCasesViewProps) {
  const [entityTypeFilter, setEntityTypeFilter] = useState<"" | EntityType>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [riskFilter, setRiskFilter] = useState<"" | RiskLevel>("");
  const [highSignalOnly, setHighSignalOnly] = useState(false);
  const [highSignalCategory, setHighSignalCategory] = useState<"" | HighSignalCategory>("");

  const [loading, setLoading] = useState(false);
  const [items, setItems] = useState<CaseListItem[]>([]);
  const [highSignalTotal, setHighSignalTotal] = useState(0);
  const [categoryCounts, setCategoryCounts] = useState<Record<string, number>>({});
  const [failureModeSummary, setFailureModeSummary] = useState<FailureModeSummaryItem[]>([]);

  const loadFilteredCases = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchCases(actorRole, {
        entityType: entityTypeFilter || undefined,
        status: statusFilter || undefined,
        riskLevel: riskFilter || undefined,
        highSignalOnly,
        highSignalCategory: highSignalCategory || undefined,
        accessToken,
      });
      if (res.ok && res.data) {
        setItems(res.data.items);
        setHighSignalTotal(res.data.high_signal_total);
        setCategoryCounts(res.data.high_signal_category_counts ?? {});
        setFailureModeSummary(res.data.failure_mode_summary ?? []);
      }
    } finally {
      setLoading(false);
    }
  }, [
    accessToken,
    actorRole,
    entityTypeFilter,
    highSignalCategory,
    highSignalOnly,
    riskFilter,
    statusFilter,
  ]);

  useEffect(() => {
    void loadFilteredCases();
  }, [loadFilteredCases, refreshNonce]);

  const handleToggleHighSignalPill = () => {
    if (highSignalOnly && !highSignalCategory) {
      setHighSignalOnly(false);
    } else {
      setHighSignalOnly(true);
      setHighSignalCategory("");
    }
  };

  const handleSelectCategory = (cat: HighSignalCategory) => {
    if (highSignalOnly && highSignalCategory === cat) {
      setHighSignalCategory("");
    } else {
      setHighSignalOnly(true);
      setHighSignalCategory(cat);
    }
  };

  return (
    <main className="all-cases-shell" data-testid="all-cases-view">
      {/* Top Filter & High-Signal Feedback Funnel Bar */}
      <div className="all-cases-toolbar" data-testid="all-cases-toolbar">
        <div className="flex items-center gap-8 wrap">
          <div className="filter-group" role="group" aria-label="单据类型筛选">
            <button
              type="button"
              className={`btn-xs ${entityTypeFilter === "" ? "btn-primary" : ""}`}
              data-testid="filter-entity-all"
              onClick={() => setEntityTypeFilter("")}
            >
              全部类型
            </button>
            <button
              type="button"
              className={`btn-xs ${entityTypeFilter === "Ticket" ? "btn-primary" : ""}`}
              data-testid="filter-entity-Ticket"
              onClick={() => setEntityTypeFilter("Ticket")}
            >
              服务工单 Ticket
            </button>
            <button
              type="button"
              className={`btn-xs ${entityTypeFilter === "ComplianceReview" ? "btn-primary" : ""}`}
              data-testid="filter-entity-ComplianceReview"
              onClick={() => setEntityTypeFilter("ComplianceReview")}
            >
              合规预审单 ComplianceReview
            </button>
          </div>

          <select
            aria-label="状态筛选"
            data-testid="filter-status-select"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="toolbar-select"
          >
            <option value="">全部状态</option>
            <option value="processing">processing（处理中）</option>
            <option value="pending_approval">pending_approval（待审批）</option>
            <option value="resolved">resolved（已解决）</option>
            <option value="completed">completed（已完成）</option>
            <option value="human_takeover">human_takeover（人工接管）</option>
          </select>

          <select
            aria-label="风险等级筛选"
            data-testid="filter-risk-select"
            value={riskFilter}
            onChange={(e) => setRiskFilter(e.target.value as "" | RiskLevel)}
            className="toolbar-select"
          >
            <option value="">全部风险</option>
            <option value="high">高风险 High</option>
            <option value="medium">中风险 Medium</option>
            <option value="low">低风险 Low</option>
          </select>

          <button
            type="button"
            className="btn-xs"
            data-testid="all-cases-refresh-btn"
            disabled={loading}
            onClick={() => void loadFilteredCases()}
          >
            {loading ? "加载中..." : "刷新"}
          </button>
        </div>

        {/* High-Signal Feedback Filter Pill & 4-Category Breakdown */}
        <div className="high-signal-bar" data-testid="high-signal-bar">
          <div className="flex items-center gap-6 wrap">
            <button
              type="button"
              className={`hs-pill ${highSignalOnly ? "active" : ""}`}
              data-testid="high-signal-filter-pill"
              aria-pressed={highSignalOnly}
              onClick={handleToggleHighSignalPill}
            >
              ★ 高信号待回流 ({highSignalTotal}) · {failureModeSummary.length} 种去重模式
            </button>

            {ALL_HIGH_SIGNAL_CATEGORIES.map((cat) => {
              const count = categoryCounts[cat] ?? 0;
              const isSelected = highSignalOnly && highSignalCategory === cat;
              return (
                <button
                  key={cat}
                  type="button"
                  className={`hs-sub-pill ${isSelected ? "active" : ""}`}
                  data-testid={`hs-cat-${cat}`}
                  onClick={() => handleSelectCategory(cat)}
                >
                  {HIGH_SIGNAL_LABELS[cat]} ({count})
                </button>
              );
            })}
          </div>

          <button
            type="button"
            className="btn-primary btn-xs"
            data-testid="bulk-export-jsonl-btn"
            disabled={highSignalTotal === 0}
            onClick={() =>
              onOpenRegressionExport({
                mode: "bulk",
                entityType: entityTypeFilter || undefined,
                highSignalCategory: highSignalCategory || undefined,
                deduplicateByFailureMode: true,
              })
            }
          >
            导出去重高信号 JSONL ({failureModeSummary.length})
          </button>
        </div>

        {highSignalOnly && failureModeSummary.length > 0 ? (
          <div className="flex items-center gap-6 wrap" data-testid="failure-mode-dedup-strip">
            <span className="muted" style={{ fontSize: 11.5 }}>
              失败模式去重池：
            </span>
            {failureModeSummary.map((bucket) => (
              <span
                key={bucket.failure_mode_key}
                className="badge badge-signal mono"
                data-testid="failure-mode-bucket"
              >
                {bucket.failure_mode_key} ×{bucket.count}
              </span>
            ))}
          </div>
        ) : null}
      </div>

      {/* 2-Pane Split: Left Filtered Cases List + Right Full Cockpit */}
      <div className="va-body">
        <aside className="va-sidebar all-cases-sidebar" data-testid="all-cases-list">
          <div className="va-sidebar-head">
            <strong style={{ fontSize: 12.5 }}>单据清单 ({items.length})</strong>
            {highSignalOnly ? (
              <span className="badge badge-signal">仅高信号</span>
            ) : (
              <span className="muted" style={{ fontSize: 11.5 }}>
                点击行检视/纠偏
              </span>
            )}
          </div>

          <div className="flex-1 scroll-y">
            {items.length === 0 ? (
              <div style={{ padding: 24, textAlign: "center" }} className="muted">
                {loading ? "正在加载单据..." : "当前筛选条件下无匹配单据"}
              </div>
            ) : (
              items.map((item) => {
                const key = makeEntityKey(item.entity_type, item.entity_id);
                const isSelected = selectedKey === key;
                return (
                  <div
                    key={key}
                    data-testid={`all-case-row-${item.entity_id}`}
                    data-entity-type={item.entity_type}
                    data-entity-status={item.status}
                    data-risk-level={item.risk_level}
                    data-high-signal={item.is_high_signal ? "true" : "false"}
                    className={`queue-item ${isSelected ? "selected" : ""}`}
                    onClick={() => onSelect(item.entity_type, item.entity_id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelect(item.entity_type, item.entity_id);
                      }
                    }}
                  >
                    <div className="flex items-center justify-between gap-4">
                      <div className="flex items-center gap-4 wrap">
                        <EntityTypeBadge entityType={item.entity_type} />
                        <strong className="mono" style={{ fontSize: 12 }}>
                          {item.entity_id}
                        </strong>
                      </div>
                      <RiskBadge level={item.risk_level} />
                    </div>

                    <div className="queue-title">
                      {item.latest_summary || `${item.subject_masked_name} (${item.subject_code})`}
                    </div>

                    <div className="flex items-center justify-between gap-4 wrap">
                      <div className="flex items-center gap-4 wrap">
                        <StatusBadge status={item.status} />
                        <span className="muted" style={{ fontSize: 11 }}>
                          {item.subject_masked_name} ({item.subject_code})
                        </span>
                      </div>
                      <span className="faint mono" style={{ fontSize: 10.5 }}>
                        {formatShortTime(item.updated_at)}
                      </span>
                    </div>

                    {item.is_high_signal || item.latest_prompt_version ? (
                      <div
                        className="flex items-center justify-between gap-4 wrap"
                        style={{ marginTop: 6 }}
                      >
                        <div className="flex items-center gap-4 wrap">
                          {item.is_high_signal ? (
                            <span className="badge badge-signal" data-testid="row-high-signal-badge">
                              ★ {(item.high_signal_categories ?? []).join(" / ") || "high_signal"}
                            </span>
                          ) : null}
                          {item.latest_prompt_version ? (
                            <button
                              type="button"
                              className="badge badge-clickable mono"
                              style={{ fontSize: 10.5 }}
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenPromptProvenance(item.latest_prompt_version!);
                              }}
                            >
                              {item.latest_prompt_version}
                            </button>
                          ) : null}
                        </div>

                        {item.is_high_signal ? (
                          <button
                            type="button"
                            className="btn-xs btn-primary"
                            data-testid={`export-jsonl-btn-${item.entity_id}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenRegressionExport({
                                mode: "single",
                                entityType: item.entity_type,
                                entityId: item.entity_id,
                              });
                            }}
                          >
                            导出 JSONL
                          </button>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                );
              })
            )}
          </div>
        </aside>

        <ApprovalCockpit
          detail={selectedDetail}
          loading={loadingDetail}
          actorRole={actorRole}
          aguiExpanded={aguiExpanded}
          aguiLiveSteps={aguiLiveSteps}
          aguiStreaming={aguiStreaming}
          actionSubmitting={actionSubmitting}
          onToggleAgui={onToggleAgui}
          onOpenDrawer={onOpenDrawer}
          onOpenPromptProvenance={onOpenPromptProvenance}
          onOpenRegressionExport={(entityType, entityId) =>
            onOpenRegressionExport({ mode: "single", entityType, entityId })
          }
          onSwitchRole={onSwitchRole}
          onExecuteApproval={onExecuteApproval}
          onSubmitTakeoverReply={onSubmitTakeoverReply}
          onReopenAmend={onReopenAmend}
        />
      </div>
    </main>
  );
}
