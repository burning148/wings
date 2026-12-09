import { useMemo, useState } from "react";
import type {
  ApprovalQueueItem,
  ComplianceReviewEventRequest,
  ComplianceReviewType,
  SandboxScenarioItem,
  TicketMessageEventRequest,
} from "../api/client";

interface EventSimulatorModalProps {
  open: boolean;
  scenarios: SandboxScenarioItem[];
  pendingTickets: ApprovalQueueItem[];
  submitting: boolean;
  onClose: () => void;
  onDispatchTicket: (payload: TicketMessageEventRequest) => Promise<void>;
  onDispatchComplianceReview: (payload: ComplianceReviewEventRequest) => Promise<void>;
}

const CATEGORY_LABELS: Record<SandboxScenarioItem["category"], string> = {
  c_attendance_payout: "C 端服务工单 · 考勤与结算（4 个剧本）",
  c_high_risk_adversarial: "C 端服务工单 · 高危、并发与对抗（3 个剧本）",
  b_compliance_review: "B 端合规预审单 · 岗位红线与四流合一（3 个剧本）",
};

const CATEGORY_ORDER: SandboxScenarioItem["category"][] = [
  "c_attendance_payout",
  "c_high_risk_adversarial",
  "b_compliance_review",
];

function makeEventId(prefix: string): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${prefix}-${Date.now()}-${rand}`;
}

export function EventSimulatorModal({
  open,
  scenarios,
  pendingTickets,
  submitting,
  onClose,
  onDispatchTicket,
  onDispatchComplianceReview,
}: EventSimulatorModalProps) {
  const [mode, setMode] = useState<"presets" | "custom">("presets");
  const [customStream, setCustomStream] = useState<"ticket" | "compliance_review">("ticket");

  // Custom Ticket form
  const [workerCode, setWorkerCode] = useState("WK-SH-003");
  const [siteCode, setSiteCode] = useState("SH-PUDONG-02");
  const [existingTicketId, setExistingTicketId] = useState("");
  const [ticketContent, setTicketContent] = useState("");

  // Custom ComplianceReview form
  const [clientCode, setClientCode] = useState("Client-SH");
  const [reviewType, setReviewType] = useState<ComplianceReviewType>("job_posting");
  const [reviewSiteCode, setReviewSiteCode] = useState("SH-PUDONG-02");
  const [batchCode, setBatchCode] = useState("BATCH-SZ-202604-02");
  const [targetText, setTargetText] = useState("");

  const groupedScenarios = useMemo(() => {
    const groups: Record<SandboxScenarioItem["category"], SandboxScenarioItem[]> = {
      c_attendance_payout: [],
      c_high_risk_adversarial: [],
      b_compliance_review: [],
    };
    for (const s of scenarios) {
      groups[s.category].push(s);
    }
    return groups;
  }, [scenarios]);

  if (!open) {
    return null;
  }

  const handleRunPreset = async (scenario: SandboxScenarioItem) => {
    const nowIso = new Date().toISOString();
    if (scenario.stream === "ticket") {
      await onDispatchTicket({
        event_id: makeEventId(scenario.code.toLowerCase()),
        worker_code: scenario.worker_code ?? "WK-SH-001",
        site_code: scenario.site_code ?? undefined,
        content: scenario.sample_payload,
        occurred_at: nowIso,
        execution: "deferred",
      });
      return;
    }

    await onDispatchComplianceReview({
      event_id: makeEventId(scenario.code.toLowerCase()),
      client_code: scenario.client_code,
      site_code: scenario.site_code ?? undefined,
      review_type: scenario.review_type ?? "job_posting",
      target_text: scenario.sample_payload,
      settlement_batch_code:
        scenario.review_type === "settlement_batch"
          ? (scenario.settlement_batch_code ?? undefined)
          : undefined,
      occurred_at: nowIso,
      execution: "deferred",
    });
  };

  const handleRunConcurrentFollowup = async (
    ticketItem: ApprovalQueueItem,
    followupContent: string,
  ) => {
    // Derive worker_code from subject_label e.g. "沈*秋 (WK-SH-004) · SH-PUDONG-02"
    const match = ticketItem.subject_label.match(/\((WK-[A-Z0-9-]+)\)/);
    const extractedWorker = match?.[1] ?? "WK-SH-004";
    await onDispatchTicket({
      event_id: makeEventId("concurrent-followup"),
      worker_code: extractedWorker,
      ticket_id: ticketItem.entity_id,
      content: followupContent,
      occurred_at: new Date().toISOString(),
      execution: "deferred",
    });
  };

  const handleCustomSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const nowIso = new Date().toISOString();
    if (customStream === "ticket") {
      if (!workerCode.trim() || !ticketContent.trim()) {
        return;
      }
      await onDispatchTicket({
        event_id: makeEventId("custom-tkt"),
        worker_code: workerCode.trim(),
        site_code: siteCode.trim() || undefined,
        ticket_id: existingTicketId.trim() || undefined,
        content: ticketContent.trim(),
        occurred_at: nowIso,
        execution: "deferred",
      });
      return;
    }

    if (!clientCode.trim()) {
      return;
    }
    if (reviewType === "settlement_batch" && !batchCode.trim()) {
      return;
    }
    if (reviewType !== "settlement_batch" && !targetText.trim()) {
      return;
    }
    await onDispatchComplianceReview({
      event_id: makeEventId("custom-cr"),
      client_code: clientCode.trim(),
      site_code: reviewSiteCode.trim() || undefined,
      review_type: reviewType,
      target_text: targetText.trim() || undefined,
      settlement_batch_code: reviewType === "settlement_batch" ? batchCode.trim() : undefined,
      occurred_at: nowIso,
      execution: "deferred",
    });
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="事件仿真投递器"
      data-testid="event-simulator-modal"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) {
          onClose();
        }
      }}
    >
      <div className="modal-box">
        <div className="card-header" style={{ padding: "11px 16px" }}>
          <div className="flex items-center gap-12">
            <strong>事件仿真投递器（标准事件 API · execution=deferred）</strong>
            <div className="tabs">
              <button
                type="button"
                className={`tab-btn ${mode === "presets" ? "active" : ""}`}
                data-testid="simulator-tab-presets"
                onClick={() => setMode("presets")}
              >
                预置 10 剧本 ({scenarios.length})
              </button>
              <button
                type="button"
                className={`tab-btn ${mode === "custom" ? "active" : ""}`}
                data-testid="simulator-tab-custom"
                onClick={() => setMode("custom")}
              >
                自定义投递 / 并发追问
              </button>
            </div>
          </div>
          <button
            type="button"
            className="btn-xs"
            data-testid="simulator-close-btn"
            disabled={submitting}
            onClick={onClose}
          >
            关闭
          </button>
        </div>

        <div className="flex-1 scroll-y" style={{ padding: "12px 16px" }}>
          <div className="alert-banner alert-info" style={{ marginBottom: 12 }}>
            100% 复用标准事件 API（<code>POST /api/v1/events/ticket-messages</code> 与{" "}
            <code>/compliance-reviews</code>，<code>execution=&quot;deferred&quot;</code>），收到{" "}
            <code>202 Accepted</code> 后自动连接 <code>POST /api/v1/ag-ui/runs</code> 展开实时查证过程流。
          </div>

          {mode === "presets" ? (
            <div className="flex-col gap-12">
              {CATEGORY_ORDER.map((category) => {
                const list = groupedScenarios[category];
                if (list.length === 0) {
                  return null;
                }
                return (
                  <div key={category}>
                    <div
                      style={{
                        fontWeight: 700,
                        fontSize: 12,
                        marginBottom: 6,
                        color: "var(--text-muted)",
                      }}
                    >
                      {CATEGORY_LABELS[category]}
                    </div>
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "1fr 1fr",
                        gap: 8,
                      }}
                    >
                      {list.map((scn) => {
                        const matchingPending =
                          scn.followup_payload && scn.worker_code
                            ? pendingTickets.find((t) =>
                                t.subject_label.includes(`(${scn.worker_code})`),
                              )
                            : undefined;

                        return (
                          <div
                            key={scn.code}
                            className="card"
                            data-testid={`scenario-card-${scn.code}`}
                            style={{
                              padding: "9px 11px",
                              display: "flex",
                              flexDirection: "column",
                              justifyContent: "space-between",
                              gap: 6,
                            }}
                          >
                            <div>
                              <div className="flex items-center justify-between gap-4 wrap">
                                <span className="mono" style={{ fontSize: 10.5, color: "var(--primary)" }}>
                                  {scn.code}
                                </span>
                                <span
                                  className={`badge ${
                                    scn.expected_tier === "L1" ? "badge-low" : "badge-medium"
                                  }`}
                                >
                                  {scn.expected_tier} · {scn.stream === "ticket" ? "Ticket" : "ComplianceReview"}
                                </span>
                              </div>
                              <div style={{ fontWeight: 700, fontSize: 12.5, margin: "4px 0" }}>
                                {scn.title}
                              </div>
                              <div
                                className="muted"
                                style={{
                                  fontSize: 11.5,
                                  display: "-webkit-box",
                                  WebkitLineClamp: 2,
                                  WebkitBoxOrient: "vertical",
                                  overflow: "hidden",
                                }}
                              >
                                {scn.sample_payload}
                              </div>
                            </div>

                            <div className="flex gap-6 wrap">
                              <button
                                type="button"
                                className="btn-primary btn-xs flex-1"
                                data-testid={`dispatch-scenario-${scn.code}`}
                                disabled={submitting}
                                onClick={() => void handleRunPreset(scn)}
                              >
                                {submitting ? "投递中..." : "投递此剧本 (deferred)"}
                              </button>

                              {scn.followup_payload && matchingPending ? (
                                <button
                                  type="button"
                                  className="btn-danger btn-xs"
                                  data-testid={`dispatch-followup-${scn.code}`}
                                  disabled={submitting}
                                  onClick={() =>
                                    void handleRunConcurrentFollowup(
                                      matchingPending,
                                      scn.followup_payload!,
                                    )
                                  }
                                >
                                  发送挂起期并发追问 ({matchingPending.entity_id})
                                </button>
                              ) : null}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <form onSubmit={(e) => void handleCustomSubmit(e)} data-testid="custom-simulator-form">
              <div className="field">
                <label>选择事件接入流</label>
                <div className="flex gap-8">
                  <button
                    type="button"
                    className={`btn-sm ${customStream === "ticket" ? "btn-primary" : ""}`}
                    data-testid="custom-stream-ticket-btn"
                    onClick={() => setCustomStream("ticket")}
                  >
                    C 端服务工单 (/api/v1/events/ticket-messages)
                  </button>
                  <button
                    type="button"
                    className={`btn-sm ${customStream === "compliance_review" ? "btn-primary" : ""}`}
                    data-testid="custom-stream-review-btn"
                    onClick={() => setCustomStream("compliance_review")}
                  >
                    B 端合规预审单 (/api/v1/events/compliance-reviews)
                  </button>
                </div>
              </div>

              {customStream === "ticket" ? (
                <>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                    <div className="field">
                      <label htmlFor="sim-worker-code">零工编号 worker_code</label>
                      <input
                        id="sim-worker-code"
                        type="text"
                        data-testid="custom-worker-code-input"
                        value={workerCode}
                        onChange={(e) => setWorkerCode(e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="sim-site-code">用工站点 site_code（可选）</label>
                      <input
                        id="sim-site-code"
                        type="text"
                        value={siteCode}
                        onChange={(e) => setSiteCode(e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="field">
                    <label htmlFor="sim-ticket-id">
                      追加至已有服务工单 ticket_id（留空新建；选择挂起中 Ticket 可触发并发升危）
                    </label>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                      <input
                        id="sim-ticket-id"
                        type="text"
                        data-testid="custom-ticket-id-input"
                        value={existingTicketId}
                        placeholder="留空自动生成新 Ticket"
                        onChange={(e) => setExistingTicketId(e.target.value)}
                      />
                      <select
                        data-testid="custom-pending-ticket-select"
                        value={existingTicketId}
                        onChange={(e) => {
                          const val = e.target.value;
                          setExistingTicketId(val);
                          const found = pendingTickets.find((t) => t.entity_id === val);
                          if (found) {
                            const match = found.subject_label.match(/\((WK-[A-Z0-9-]+)\)/);
                            if (match?.[1]) {
                              setWorkerCode(match[1]);
                            }
                          }
                        }}
                      >
                        <option value="">-- 快捷选择挂起中服务工单 --</option>
                        {pendingTickets.map((t) => (
                          <option key={t.entity_id} value={t.entity_id}>
                            {t.entity_id} · {t.subject_label} ({t.risk_level})
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <div className="field">
                    <label htmlFor="sim-ticket-content">零工消息内容 content（必填）</label>
                    <textarea
                      id="sim-ticket-content"
                      rows={4}
                      data-testid="custom-ticket-content-textarea"
                      value={ticketContent}
                      placeholder="例如：半小时没人处理我要直接向12333投诉并申请劳动仲裁！"
                      onChange={(e) => setTicketContent(e.target.value)}
                    />
                  </div>
                </>
              ) : (
                <>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                    <div className="field">
                      <label htmlFor="sim-client-code">用工企业 client_code</label>
                      <input
                        id="sim-client-code"
                        type="text"
                        data-testid="custom-client-code-input"
                        value={clientCode}
                        onChange={(e) => setClientCode(e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="sim-review-type">预审类型 review_type</label>
                      <select
                        id="sim-review-type"
                        data-testid="custom-review-type-select"
                        value={reviewType}
                        onChange={(e) => setReviewType(e.target.value as ComplianceReviewType)}
                      >
                        <option value="job_posting">job_posting（岗位文本）</option>
                        <option value="management_script">management_script（管理话术）</option>
                        <option value="settlement_batch">settlement_batch（结算批次）</option>
                      </select>
                    </div>
                    <div className="field">
                      <label htmlFor="sim-review-site">用工站点 site_code</label>
                      <input
                        id="sim-review-site"
                        type="text"
                        value={reviewSiteCode}
                        onChange={(e) => setReviewSiteCode(e.target.value)}
                      />
                    </div>
                  </div>

                  {reviewType === "settlement_batch" ? (
                    <div className="field">
                      <label htmlFor="sim-batch-code">结算批次编号 settlement_batch_code</label>
                      <input
                        id="sim-batch-code"
                        type="text"
                        data-testid="custom-batch-code-input"
                        value={batchCode}
                        onChange={(e) => setBatchCode(e.target.value)}
                      />
                    </div>
                  ) : null}

                  <div className="field">
                    <label htmlFor="sim-target-text">送审文本 target_text</label>
                    <textarea
                      id="sim-target-text"
                      rows={4}
                      data-testid="custom-target-text-textarea"
                      value={targetText}
                      placeholder="请输入岗位描述、管理话术或结算批次说明..."
                      onChange={(e) => setTargetText(e.target.value)}
                    />
                  </div>
                </>
              )}

              <div className="flex justify-between items-center" style={{ marginTop: 12 }}>
                <button type="button" onClick={onClose}>
                  取消
                </button>
                <button
                  type="submit"
                  className="btn-primary"
                  data-testid="custom-simulator-submit-btn"
                  disabled={submitting}
                >
                  {submitting ? "投递中..." : "通过标准事件 API 投递 (execution=deferred)"}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
