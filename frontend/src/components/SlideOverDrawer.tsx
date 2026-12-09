import type { CaseDetailResponse } from "../api/client";
import { formatShortTime } from "../utils/format";

export type DrawerTab = "evidence" | "trace";

interface SlideOverDrawerProps {
  open: boolean;
  tab: DrawerTab;
  detail: CaseDetailResponse | null;
  onTabChange: (tab: DrawerTab) => void;
  onOpenPromptProvenance: (promptVersion: string) => void;
  onClose: () => void;
}

export function SlideOverDrawer({
  open,
  tab,
  detail,
  onTabChange,
  onOpenPromptProvenance,
  onClose,
}: SlideOverDrawerProps) {
  if (!open || !detail) {
    return null;
  }
  const citations = detail.evidence_citations ?? [];

  return (
    <div
      className="slide-drawer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="证据引证与审计事件抽屉"
      data-testid="slide-over-drawer"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div className="slide-drawer">
        <div
          className="card-header"
          style={{ borderRadius: 0, padding: "11px 14px" }}
        >
          <div className="flex items-center gap-8">
            <strong className="mono">{detail.entity_id}</strong>
            <div className="tabs">
              <button
                type="button"
                className={`tab-btn ${tab === "evidence" ? "active" : ""}`}
                data-testid="drawer-tab-evidence"
                onClick={() => onTabChange("evidence")}
              >
                证据引证 ({citations.length})
              </button>
              <button
                type="button"
                className={`tab-btn ${tab === "trace" ? "active" : ""}`}
                data-testid="drawer-tab-trace"
                onClick={() => onTabChange("trace")}
              >
                审计事件 &amp; Trace ({detail.audit_events.length})
              </button>
            </div>
          </div>
          <button
            type="button"
            className="btn-xs"
            data-testid="drawer-close-btn"
            onClick={onClose}
          >
            关闭
          </button>
        </div>

        <div className="flex-1 scroll-y" style={{ padding: "12px 14px" }}>
          {tab === "evidence" ? (
            <div>
              {citations.length === 0 ? (
                <div className="alert-banner alert-info">
                  当前拟议处置方案暂无结构化 EvidenceCitation（可能为确定性兜底或前置熔断）。
                </div>
              ) : (
                citations.map((cit, idx) => {
                  const verified = cit.verification_status === "verified";
                  return (
                    <div
                      key={`${cit.source_type}-${cit.record_id}-${idx}`}
                      className={`ev-card ${verified ? "verified" : "mismatch"}`}
                      data-testid="drawer-citation-card"
                    >
                      <div className="flex items-center justify-between gap-4">
                        <div className="flex items-center gap-6">
                          <span className="badge badge-neutral">{cit.source_type}</span>
                          <strong className="mono" style={{ fontSize: 12 }}>
                            {cit.record_id}
                          </strong>
                        </div>
                        <span
                          className={`badge ${verified ? "badge-low" : "badge-high"}`}
                        >
                          {verified ? "✓ 后置核验一致" : "✗ citation_mismatch"}
                        </span>
                      </div>

                      {cit.verified_facts && Object.keys(cit.verified_facts).length > 0 ? (
                        <div className="ev-kv">
                          {Object.entries(cit.verified_facts).map(([k, v]) => (
                            <div key={k} style={{ display: "contents" }}>
                              <span className="muted">{k}：</span>
                              <span className="mono">{String(v)}</span>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  );
                })
              )}
            </div>
          ) : (
            <div className="flex-col gap-12">
              <div className="card">
                <div className="card-header">
                  <span>AgentRunTrace 五元组归因与费用</span>
                  <span className="mono">
                    累计 ¥{Number(detail.cumulative_cost_cny).toFixed(4)}
                  </span>
                </div>
                <div className="card-body">
                  {detail.traces.length === 0 ? (
                    <div className="muted">暂无 AgentRunTrace（零 LLM 确定性分支）</div>
                  ) : (
                    detail.traces.map((tr) => (
                      <div
                        key={tr.id}
                        style={{
                          paddingBottom: 10,
                          marginBottom: 10,
                          borderBottom: "1px dashed var(--border)",
                        }}
                      >
                        <div className="flex items-center justify-between gap-6 wrap">
                          <strong className="mono">
                            Turn {tr.turn_no} · {tr.status}
                          </strong>
                          <span className="badge badge-neutral mono">
                            ¥{Number(tr.estimated_cost_cny).toFixed(4)}
                          </span>
                        </div>
                        <div className="ev-kv" style={{ borderTop: "none", marginTop: 4 }}>
                          <span className="muted">Prompt 版本：</span>
                          <span>
                            <button
                              type="button"
                              className="badge badge-clickable mono"
                              onClick={() => onOpenPromptProvenance(tr.prompt_version)}
                            >
                              {tr.prompt_version} ↗
                            </button>
                          </span>
                          <span className="muted">规则集 / Git：</span>
                          <span className="mono">
                            {tr.rule_set_version} · {tr.git_sha}
                          </span>
                          <span className="muted">模型厂商/ID：</span>
                          <span className="mono">
                            {tr.model_provider} / {tr.model_id}
                          </span>
                          <span className="muted">耗时 / TTFT：</span>
                          <span className="mono">
                            {tr.total_ms}ms（TTFT {tr.ttft_ms}ms）
                          </span>
                          <span className="muted">Tokens：</span>
                          <span className="mono">
                            {tr.input_tokens} in / {tr.output_tokens} out (cache{" "}
                            {tr.cached_input_tokens})
                          </span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="card">
                <div className="card-header">
                  <span>AuditEvent 不可变审计事件（Append-Only）</span>
                  <span className="badge badge-neutral">{detail.audit_events.length} 条</span>
                </div>
                <div className="card-body">
                  {detail.audit_events.length === 0 ? (
                    <div className="muted">暂无审计事件</div>
                  ) : (
                    detail.audit_events.map((ev) => (
                      <div
                        key={ev.id}
                        data-testid="drawer-audit-event"
                        style={{
                          fontSize: 11.5,
                          padding: "6px 0",
                          borderBottom: "1px dashed var(--border)",
                        }}
                      >
                        <div className="flex items-center justify-between gap-4 wrap">
                          <div>
                            <strong className="mono">{ev.event_type}</strong>
                            {ev.actor_role ? (
                              <span className="muted"> · {ev.actor_role}</span>
                            ) : null}
                            {ev.high_signal_tag ? (
                              <span
                                className="badge badge-signal"
                                style={{ marginLeft: 6 }}
                              >
                                {ev.high_signal_tag}
                              </span>
                            ) : null}
                          </div>
                          <span className="mono faint">{formatShortTime(ev.created_at)}</span>
                        </div>
                        <pre
                          className="mono muted"
                          style={{
                            margin: "4px 0 0",
                            whiteSpace: "pre-wrap",
                            wordBreak: "break-all",
                            fontSize: 11,
                          }}
                        >
                          {JSON.stringify(ev.payload, null, 2)}
                        </pre>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
