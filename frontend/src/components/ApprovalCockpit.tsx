import { useEffect, useMemo, useState } from "react";
import type { AgUiDisplayStep } from "../api/agUiStream";
import { hydrateStepsFromTraces } from "../api/agUiStream";
import type {
  ActorRole,
  ApprovalActionRequest,
  CaseDetailResponse,
  ComplianceVerdict,
  RiskLevel,
} from "../api/client";
import { formatRoleDisplay, formatShortTime } from "../utils/format";
import {
  EntityTypeBadge,
  RiskBadge,
  RoleBadge,
  StatusBadge,
} from "./badges";
import type { DrawerTab } from "./SlideOverDrawer";

interface ViolationEntry {
  snippet: string;
  rule_ref: string;
  severity: string;
  reason: string;
  rewrite_suggestion: string;
}

interface ApprovalCockpitProps {
  detail: CaseDetailResponse | null;
  loading: boolean;
  actorRole: ActorRole;
  aguiExpanded: boolean;
  aguiLiveSteps: AgUiDisplayStep[];
  aguiStreaming: boolean;
  actionSubmitting: boolean;
  onToggleAgui: () => void;
  onOpenDrawer: (tab: DrawerTab) => void;
  onOpenPromptProvenance: (promptVersion: string) => void;
  onOpenRegressionExport: (entityType: CaseDetailResponse["entity_type"], entityId: string) => void;
  onSwitchRole: (role: ActorRole) => void;
  onExecuteApproval: (approvalId: string, payload: ApprovalActionRequest) => Promise<void>;
  onSubmitTakeoverReply: (content: string, decisionNote?: string) => Promise<void>;
  onReopenAmend: (
    reason: string,
    amendedReply: string,
    finalizeAfterAmend: boolean,
  ) => Promise<void>;
}

const DETERMINISTIC_REASON_PREFIXES = [
  "prescreen",
  "rule_",
  "RULE-",
  "NAT-",
  "SH-",
  "SZ-",
  "injection",
  "overlength",
  "concurrent_pending",
  "unlawful_deduction",
  "ledger_discrepancy",
  "citation_mismatch",
  "four_flow",
  "active_employee_overlap",
  "budget_circuit",
  "ticket_cost_cap",
  "risk_floor",
  "empty_tool_result",
  "unsupported_jurisdiction",
  "outbound_pii",
  "turn_limit",
];

function isDeterministicReason(reason: string): boolean {
  return DETERMINISTIC_REASON_PREFIXES.some((prefix) =>
    reason.toLowerCase().includes(prefix.toLowerCase()),
  );
}

function parseViolations(reconcileAction: Record<string, unknown> | null | undefined): ViolationEntry[] {
  if (!reconcileAction || !Array.isArray(reconcileAction.violations)) {
    return [];
  }
  const out: ViolationEntry[] = [];
  for (const item of reconcileAction.violations) {
    if (item && typeof item === "object") {
      const rec = item as Record<string, unknown>;
      out.push({
        snippet: String(rec.excerpt ?? rec.snippet ?? ""),
        rule_ref: String(rec.rule_ref ?? ""),
        severity: String(rec.severity ?? "medium"),
        reason: String(rec.reason ?? ""),
        rewrite_suggestion: String(rec.rewrite_suggestion ?? ""),
      });
    }
  }
  return out;
}

export function ApprovalCockpit({
  detail,
  loading,
  actorRole,
  aguiExpanded,
  aguiLiveSteps,
  aguiStreaming,
  actionSubmitting,
  onToggleAgui,
  onOpenDrawer,
  onOpenPromptProvenance,
  onOpenRegressionExport,
  onSwitchRole,
  onExecuteApproval,
  onSubmitTakeoverReply,
  onReopenAmend,
}: ApprovalCockpitProps) {
  const plan = detail?.latest_disposition_plan ?? null;
  const approval = detail?.current_approval ?? null;
  const isPending = approval?.status === "pending";
  const isRoleMismatch = Boolean(isPending && approval && approval.assigned_role !== actorRole);
  const canEdit = Boolean(isPending && !isRoleMismatch);

  const initialProposedVerdict = useMemo<ComplianceVerdict>(() => {
    const raw = plan?.reconcile_action?.proposed_verdict;
    if (raw === "pass" || raw === "pass_with_edits" || raw === "block") {
      return raw;
    }
    return "pass_with_edits";
  }, [plan]);

  const initialReconcileNote = useMemo(() => {
    if (!plan?.reconcile_action) {
      return "";
    }
    const note = plan.reconcile_action.note;
    return typeof note === "string" ? note : "";
  }, [plan]);

  const initialReconcileAmount = useMemo(() => {
    if (!plan?.reconcile_action) {
      return "";
    }
    const amt = plan.reconcile_action.estimated_amount_cny;
    return amt !== undefined && amt !== null ? String(amt) : "";
  }, [plan]);

  const initialViolations = useMemo(
    () => parseViolations(plan?.reconcile_action),
    [plan],
  );

  const [replyDraft, setReplyDraft] = useState("");
  const [riskDraft, setRiskDraft] = useState<RiskLevel>("medium");
  const [reconcileNote, setReconcileNote] = useState("");
  const [reconcileAmount, setReconcileAmount] = useState("");
  const [verdictDraft, setVerdictDraft] = useState<ComplianceVerdict>("pass_with_edits");
  const [rewriteDrafts, setRewriteDrafts] = useState<string[]>([]);
  const [decisionNote, setDecisionNote] = useState("");

  // Takeover modal state
  const [takeoverModalOpen, setTakeoverModalOpen] = useState(false);
  const [takeoverReplyText, setTakeoverReplyText] = useState("");
  const [takeoverReason, setTakeoverReason] = useState("");

  // Reopen & Amend modal state
  const [amendModalOpen, setAmendModalOpen] = useState(false);
  const [amendReason, setAmendReason] = useState("");
  const [amendReplyText, setAmendReplyText] = useState("");
  const [amendFinalize, setAmendFinalize] = useState(true);

  // Sync form state whenever selected case/plan changes
  useEffect(() => {
    setReplyDraft(plan?.proposed_reply ?? "");
    setRiskDraft(approval?.risk_level ?? plan?.risk_level ?? detail?.risk_level ?? "medium");
    setReconcileNote(initialReconcileNote);
    setReconcileAmount(initialReconcileAmount);
    setVerdictDraft(initialProposedVerdict);
    setRewriteDrafts(initialViolations.map((v) => v.rewrite_suggestion));
    setDecisionNote("");
    setTakeoverModalOpen(false);
    setTakeoverReplyText("");
    setTakeoverReason("");
    setAmendModalOpen(false);
    setAmendReason("");
    setAmendReplyText("");
    setAmendFinalize(true);
  }, [
    detail?.entity_id,
    detail?.risk_level,
    plan?.id,
    plan?.proposed_reply,
    plan?.risk_level,
    approval?.id,
    approval?.risk_level,
    initialReconcileNote,
    initialReconcileAmount,
    initialProposedVerdict,
    initialViolations,
  ]);

  const persistedSteps = useMemo(
    () => (detail ? hydrateStepsFromTraces(detail.traces) : []),
    [detail],
  );
  const aguiSteps = aguiLiveSteps.length > 0 ? aguiLiveSteps : persistedSteps;

  if (!detail && !loading) {
    return (
      <section className="va-main" data-testid="approval-cockpit-empty">
        <div className="empty-state">
          <div style={{ fontSize: 16, fontWeight: 700, color: "var(--text)" }}>
            请选择左侧待审批单据，或通过「事件仿真投递器」发起新演练
          </div>
          <div style={{ maxWidth: 480 }}>
            审批优先收件箱（方案 A）支持实时播放 AG-UI 查证过程流、同屏审阅脱敏对话、风险护栏明细、可编辑
            DispositionPlan 与 EvidenceCitation 核验抽屉。
          </div>
        </div>
      </section>
    );
  }

  if (!detail) {
    return (
      <section className="va-main">
        <div className="empty-state">正在加载单据详情...</div>
      </section>
    );
  }

  const originalReply = plan?.proposed_reply ?? "";
  const originalRisk = approval?.risk_level ?? plan?.risk_level ?? detail.risk_level;
  const isEdited =
    Boolean(plan) &&
    (replyDraft.trim() !== originalReply.trim() ||
      riskDraft !== originalRisk ||
      reconcileNote.trim() !== initialReconcileNote.trim() ||
      reconcileAmount.trim() !== initialReconcileAmount.trim() ||
      (detail.entity_type === "ComplianceReview" &&
        (verdictDraft !== initialProposedVerdict ||
          rewriteDrafts.some((r, idx) => r.trim() !== (initialViolations[idx]?.rewrite_suggestion ?? "").trim()))));

  const showAguiPanel = aguiExpanded || detail.status === "processing" || aguiStreaming;

  // Separate deterministic guardrail signals vs model/other reasons
  const citations = detail.evidence_citations ?? [];
  const guardrailReasons = detail.risk_breakdown.guardrail_reasons ?? [];
  const matchedRules = detail.risk_breakdown.prescreen_matched_rules ?? [];
  const deterministicReasons = guardrailReasons.filter(isDeterministicReason);
  const otherReasons = guardrailReasons.filter((r) => !isDeterministicReason(r));

  // Identify latest worker message index for pending new-message highlight
  let latestWorkerMsgIndex = -1;
  detail.timeline.forEach((msg, idx) => {
    if (msg.role === "worker") {
      latestWorkerMsgIndex = idx;
    }
  });

  const handleApprove = async () => {
    if (!approval) {
      return;
    }
    await onExecuteApproval(approval.id, {
      action: "approve",
      decision_note: decisionNote.trim() || undefined,
      finalize_takeover: false,
    });
  };

  const handleEditAndApprove = async () => {
    if (!approval) {
      return;
    }
    const nextReconcile: Record<string, unknown> | undefined =
      detail.entity_type === "Ticket" && (reconcileNote.trim() || reconcileAmount.trim())
        ? {
            ...(plan?.reconcile_action ?? {}),
            note: reconcileNote.trim(),
            estimated_amount_cny: reconcileAmount.trim() || undefined,
          }
        : undefined;

    await onExecuteApproval(approval.id, {
      action: "edit_and_approve",
      proposed_reply: replyDraft.trim() || originalReply,
      risk_level: riskDraft,
      reconcile_action: nextReconcile,
      verdict: detail.entity_type === "ComplianceReview" ? verdictDraft : undefined,
      rewrite_suggestions:
        detail.entity_type === "ComplianceReview" && rewriteDrafts.length > 0
          ? rewriteDrafts
          : undefined,
      decision_note: decisionNote.trim() || undefined,
      finalize_takeover: false,
    });
  };

  const handleEscalate = async () => {
    if (!approval) {
      return;
    }
    await onExecuteApproval(approval.id, {
      action: "escalate",
      risk_level: "high",
      decision_note: decisionNote.trim() || "由处置专员升级转交风控审核员审裁",
      finalize_takeover: false,
    });
  };

  const handleTakeoverConfirm = async () => {
    if (!takeoverReplyText.trim()) {
      return;
    }
    if (isPending && approval) {
      await onExecuteApproval(approval.id, {
        action: "reject_and_takeover",
        proposed_reply: takeoverReplyText.trim(),
        finalize_takeover: true,
        verdict: detail.entity_type === "ComplianceReview" ? verdictDraft : undefined,
        decision_note: takeoverReason.trim() || "驳回 AI 拟议方案并由人工专员接管回复",
      });
    } else if (detail.status === "human_takeover") {
      await onSubmitTakeoverReply(takeoverReplyText.trim(), takeoverReason.trim() || undefined);
    }
    setTakeoverModalOpen(false);
  };

  const handleAmendConfirm = async () => {
    if (!amendReason.trim() || !amendReplyText.trim()) {
      return;
    }
    await onReopenAmend(amendReason.trim(), amendReplyText.trim(), amendFinalize);
    setAmendModalOpen(false);
  };

  const canEscalate = Boolean(
    isPending &&
      approval &&
      approval.assigned_role === "CaseSpecialist" &&
      actorRole === "CaseSpecialist",
  );
  const canReopenAmend = detail.status === "resolved" || detail.status === "completed";

  return (
    <section
      className="va-main"
      data-testid="approval-cockpit"
      data-entity-id={detail.entity_id}
      data-entity-type={detail.entity_type}
      data-entity-status={detail.status}
    >
      {/* Case Header */}
      <div className="va-case-header">
        <div>
          <div className="flex items-center gap-6 wrap">
            <EntityTypeBadge entityType={detail.entity_type} />
            <strong className="mono" data-testid="cockpit-entity-id">
              {detail.entity_id}
            </strong>
            <RiskBadge level={detail.risk_level} />
            <StatusBadge status={detail.status} />
            {detail.prompt_version ? (
              <button
                type="button"
                className="badge badge-clickable mono"
                data-testid="prompt-version-badge"
                title="点击只读溯源当轮 Git Prompt 文本与 SHA-256 指纹"
                onClick={() => onOpenPromptProvenance(detail.prompt_version!)}
              >
                Prompt: {detail.prompt_version} ↗
              </button>
            ) : null}
            {detail.is_high_signal ? (
              <span className="badge badge-signal" data-testid="cockpit-high-signal-badge">
                ★ 高信号待回流
              </span>
            ) : null}
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
            {detail.entity_type === "Ticket" ? "零工 Worker" : "用工企业 Client"}：
            <strong>{detail.subject.masked_name}</strong> ({detail.subject.subject_code})
            {detail.subject.masked_phone ? ` · ${detail.subject.masked_phone}` : ""}
            {detail.subject.site_name ? ` · 用工站点 ${detail.subject.site_name}` : ""}
            {detail.city_code ? ` · ${detail.city_code}` : ""}
          </div>
        </div>

        <div className="flex items-center gap-6 wrap">
          {detail.is_high_signal ? (
            <button
              type="button"
              className="btn-primary btn-sm"
              data-testid="cockpit-export-jsonl-btn"
              onClick={() => onOpenRegressionExport(detail.entity_type, detail.entity_id)}
            >
              导出回归 JSONL
            </button>
          ) : null}
          <button
            type="button"
            className="btn-sm"
            data-testid="toggle-agui-btn"
            onClick={onToggleAgui}
          >
            {showAguiPanel ? "收起" : "展开"} AG-UI 过程流 ({aguiSteps.length})
          </button>
          <button
            type="button"
            className="btn-sm"
            data-testid="open-evidence-drawer-btn"
            onClick={() => onOpenDrawer("evidence")}
          >
            证据引证抽屉 ({citations.length})
          </button>
          <button
            type="button"
            className="btn-sm"
            data-testid="open-trace-drawer-btn"
            onClick={() => onOpenDrawer("trace")}
          >
            审计事件 &amp; Trace · ¥{Number(detail.cumulative_cost_cny).toFixed(4)}
          </button>
        </div>
      </div>

      {/* Alert Banners (Overdue / New Pending Message / Strict Role Gate) */}
      {(approval?.overdue || detail.has_new_pending_message || isRoleMismatch) ? (
        <div
          style={{ padding: "8px 14px 0", display: "flex", flexDirection: "column", gap: 6, flexShrink: 0 }}
        >
          {isPending && approval?.overdue ? (
            <div className="alert-banner alert-danger" data-testid="banner-overdue">
              <strong>SLA 已超时 {approval.overdue_minutes} 分钟（overdue）</strong>
              <span>严禁超时自动放行或自动关闭，请尽快完成人工审裁。</span>
            </div>
          ) : null}

          {detail.has_new_pending_message ? (
            <div className="alert-banner alert-danger" data-testid="banner-new-pending-message">
              <strong>挂起期间收到并发新消息（已标新）</strong>
              <span>
                确定性前置快筛已自动复核（零 LLM 重跑、未作废原审批单），请重点核阅下方标红的新消息。
              </span>
            </div>
          ) : null}

          {isRoleMismatch && approval ? (
            <div className="alert-banner alert-info" data-testid="role-gate-banner">
              <strong>角色权限门禁（只读模式）</strong>
              <span>
                此人工审批单（{approval.id}）归属{" "}
                <code>{formatRoleDisplay(approval.assigned_role)}</code>，当前视角{" "}
                <code>{formatRoleDisplay(actorRole)}</code> 仅可只读查看上下文，审裁动作按钮已置灰（与后端 403 门禁一致）。
              </span>
              <button
                type="button"
                className="btn-xs btn-reviewer"
                style={{ marginLeft: "auto" }}
                data-testid="role-gate-switch-btn"
                onClick={() => onSwitchRole(approval.assigned_role)}
              >
                切换至 {approval.assigned_role}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Collapsible AG-UI Live Process Stream */}
      {showAguiPanel ? (
        <div className="card agui-panel" data-testid="agui-stream-panel">
          <div className="card-header">
            <span>
              AG-UI 实时查证过程流 · {detail.entity_id}
              {aguiStreaming || detail.status === "processing"
                ? "（实时流式执行中 · 已自动展开）"
                : "（已从 agent_run_traces 无损恢复）"}
            </span>
            <button type="button" className="btn-xs" onClick={onToggleAgui}>
              收起
            </button>
          </div>
          <div
            className="card-body scroll-y"
            style={{ maxHeight: 165 }}
            data-testid="agui-stream-steps"
          >
            {aguiSteps.length === 0 ? (
              <div className="muted">等待 AG-UI 事件帧到达...</div>
            ) : (
              aguiSteps.map((step) => (
                <div
                  key={step.id}
                  className={`agui-step ${step.tone}`}
                  data-testid="agui-step-item"
                  data-event-type={step.eventType}
                >
                  <span className="badge badge-neutral mono" style={{ fontSize: 10.5 }}>
                    {step.eventType}
                  </span>
                  <div className="flex-1">{step.label}</div>
                  <span className="mono faint" style={{ fontSize: 11 }}>
                    {step.meta}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      ) : null}

      {/* 2-Column 4-Piece Approval Cockpit */}
      <div className="va-split">
        {/* Left Column: Piece 1 (Timeline) + Piece 2 (Risk & Guardrail Breakdown) */}
        <div className="flex-col gap-12">
          <div className="card" data-testid="cockpit-timeline-card">
            <div className="card-header">
              <span>① 脱敏对话流与对外答复记录</span>
              <span className="muted">
                {detail.entity_type === "Ticket" ? `Turn ${detail.turn_no}/3` : "不可变预审单"}
              </span>
            </div>
            <div className="card-body">
              {detail.timeline.length === 0 ? (
                <div className="muted">暂无脱敏消息记录</div>
              ) : (
                detail.timeline.map((msg, idx) => {
                  const isPendingHighlight =
                    detail.has_new_pending_message &&
                    msg.role === "worker" &&
                    idx === latestWorkerMsgIndex;
                  const isOutboundLike = msg.role === "assistant" || msg.role === "operator";
                  return (
                    <div
                      key={msg.id}
                      data-testid={isPendingHighlight ? "timeline-new-pending-msg" : "timeline-msg"}
                      className={`msg-bubble ${
                        isOutboundLike
                          ? "msg-outbound"
                          : `msg-worker ${isPendingHighlight ? "msg-new" : ""}`
                      }`}
                    >
                      <div
                        className="flex justify-between items-center"
                        style={{ marginBottom: 4, fontSize: 11 }}
                      >
                        <div className="flex items-center gap-6">
                          <strong>
                            {msg.role === "worker"
                              ? "零工输入（不可逆脱敏）"
                              : msg.role === "client"
                                ? "用工企业送审载荷（脱敏）"
                                : msg.role === "operator"
                                  ? "人工审核/接管答复"
                                  : "智能助手答复"}
                          </strong>
                          {isPendingHighlight ? (
                            <span className="badge badge-new">新消息</span>
                          ) : null}
                        </div>
                        <span className="muted mono">{formatShortTime(msg.occurred_at)}</span>
                      </div>
                      <div style={{ whiteSpace: "pre-wrap" }}>{msg.content_redacted}</div>
                    </div>
                  );
                })
              )}

              {detail.outbound_messages.length > 0 ? (
                <div style={{ marginTop: 10 }}>
                  <div
                    className="muted"
                    style={{ fontSize: 11.5, fontWeight: 700, marginBottom: 6 }}
                  >
                    已正式发出 OutboundMessage（Append-Only 不可篡改存证）
                  </div>
                  {detail.outbound_messages.map((out) => (
                    <div
                      key={out.id}
                      data-testid="outbound-message-card"
                      data-outbound-origin={out.origin}
                      className={`msg-bubble ${
                        out.origin === "human_amend" ? "msg-amend" : "msg-outbound"
                      }`}
                    >
                      <div
                        className="flex justify-between items-center"
                        style={{ marginBottom: 4, fontSize: 11 }}
                      >
                        <div className="flex items-center gap-6 wrap">
                          <strong>
                            {out.origin === "human_amend"
                              ? "更正追加 OutboundMessage"
                              : "正式 OutboundMessage"}{" "}
                            ({out.origin})
                          </strong>
                          {out.amended_from_message_id ? (
                            <span
                              className="badge badge-medium mono"
                              data-testid="outbound-amended-link"
                            >
                              更正自 {out.amended_from_message_id}
                            </span>
                          ) : null}
                        </div>
                        <span className="muted mono">{formatShortTime(out.created_at)}</span>
                      </div>
                      <div style={{ whiteSpace: "pre-wrap" }}>{out.content}</div>
                      <div className="ai-tag" data-testid="outbound-ai-label">
                        {out.ai_label}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </div>

          <div className="card" data-testid="cockpit-risk-card">
            <div className="card-header">
              <span>② 风险分级与护栏来源明细</span>
              <RiskBadge level={detail.risk_breakdown.effective_risk_level} />
            </div>
            <div className="card-body flex-col gap-8">
              <div>
                <div style={{ fontSize: 11.5, fontWeight: 700, marginBottom: 4 }}>
                  确定性规则与护栏硬命中（风险只升不降 · 前置基线：
                  {detail.risk_breakdown.prescreen_risk_level}）
                </div>
                {matchedRules.length > 0 ? (
                  matchedRules.map((rule, idx) => (
                    <div
                      key={idx}
                      style={{
                        fontSize: 12,
                        padding: "5px 8px",
                        background: "var(--danger-soft)",
                        border: "1px solid var(--danger-border)",
                        borderRadius: 6,
                        marginBottom: 4,
                      }}
                    >
                      <span className="mono" style={{ fontWeight: 700, color: "#b91c1c" }}>
                        {String(rule.rule_ref ?? "ComplianceRule")}
                      </span>
                      ：{String(rule.title ?? "")}
                      {Array.isArray(rule.matched_triggers) && rule.matched_triggers.length > 0
                        ? `（命中触发词：${rule.matched_triggers.join("、")}）`
                        : ""}
                    </div>
                  ))
                ) : null}

                {deterministicReasons.length > 0 ? (
                  <div className="flex gap-4 wrap" style={{ marginTop: 4 }}>
                    {deterministicReasons.map((reason) => (
                      <span key={reason} className="badge badge-high mono">
                        {reason}
                      </span>
                    ))}
                  </div>
                ) : matchedRules.length === 0 ? (
                  <div className="muted" style={{ fontSize: 12 }}>
                    无确定性红线硬命中
                  </div>
                ) : null}

                <div className="flex gap-6 wrap" style={{ marginTop: 6 }}>
                  {detail.risk_breakdown.injection_suspected ? (
                    <span className="badge badge-high">疑似提示词注入 injection_suspected</span>
                  ) : null}
                  {detail.risk_breakdown.is_overlength ? (
                    <span className="badge badge-medium">超长截断直转人工</span>
                  ) : null}
                  {detail.risk_breakdown.claims_missing_record ? (
                    <span className="badge badge-medium">诉求缺失记录 Fail-Closed</span>
                  ) : null}
                </div>
              </div>

              <div>
                <div style={{ fontSize: 11.5, fontWeight: 700, marginBottom: 4 }}>
                  模型研判摘要与辅助原因
                </div>
                <div
                  style={{
                    fontSize: 12,
                    color: "var(--text-muted)",
                    background: "var(--surface-subtle)",
                    padding: "6px 8px",
                    borderRadius: 6,
                    border: "1px solid var(--border)",
                  }}
                >
                  {plan ? (
                    <>
                      <div>
                        <strong>意图/类别：</strong>
                        <span className="mono">{plan.intent}</span>
                      </div>
                      <div style={{ marginTop: 3 }}>{plan.summary}</div>
                    </>
                  ) : (
                    "无模型拟议摘要（确定性直转或等待执行）"
                  )}
                  {otherReasons.length > 0 ? (
                    <div className="flex gap-4 wrap" style={{ marginTop: 5 }}>
                      {otherReasons.map((r) => (
                        <span key={r} className="badge badge-neutral mono">
                          {r}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Right Column: Piece 3 (Editable DispositionPlan) + Piece 4 (EvidenceCitation Chips) */}
        <div className="flex-col gap-12">
          <div className="card" data-testid="cockpit-disposition-card">
            <div className="card-header">
              <span>③ 可编辑拟议处置方案（DispositionPlan）</span>
              <div className="flex items-center gap-6">
                {isEdited ? (
                  <span className="badge badge-medium" data-testid="plan-edited-badge">
                    已编辑 · Edit &amp; Approve 将记录 Diff
                  </span>
                ) : null}
                <button
                  type="button"
                  className="btn-xs"
                  onClick={() => onOpenDrawer("evidence")}
                >
                  核验 {citations.length} 条引证 ↗
                </button>
              </div>
            </div>

            <div className="card-body">
              {!plan ? (
                <div className="muted">
                  当前单据尚未生成结构化 DispositionPlan（若处于处理中请等待 AG-UI 流结束）。
                </div>
              ) : (
                <>
                  <div
                    className="flex items-center justify-between gap-8 wrap"
                    style={{ marginBottom: 10 }}
                  >
                    <div className="flex items-center gap-6">
                      <label htmlFor="risk-level-select" className="muted" style={{ fontSize: 11.5 }}>
                        裁决 RiskLevel：
                      </label>
                      <select
                        id="risk-level-select"
                        data-testid="disposition-risk-select"
                        value={riskDraft}
                        disabled={!canEdit}
                        onChange={(e) => setRiskDraft(e.target.value as RiskLevel)}
                        style={{ width: "auto", padding: "3px 8px", fontSize: 12 }}
                      >
                        <option value="low">low（低风险）</option>
                        <option value="medium">medium（中风险）</option>
                        <option value="high">high（高风险）</option>
                      </select>
                    </div>

                    {detail.entity_type === "ComplianceReview" ? (
                      <div className="flex items-center gap-6">
                        <label htmlFor="verdict-select" className="muted" style={{ fontSize: 11.5 }}>
                          合规裁决 Verdict：
                        </label>
                        <select
                          id="verdict-select"
                          data-testid="disposition-verdict-select"
                          value={verdictDraft}
                          disabled={!canEdit}
                          onChange={(e) => setVerdictDraft(e.target.value as ComplianceVerdict)}
                          style={{ width: "auto", padding: "3px 8px", fontSize: 12 }}
                        >
                          <option value="pass">pass（通过）</option>
                          <option value="pass_with_edits">pass_with_edits（修改后通过）</option>
                          <option value="block">block（高危拦截）</option>
                        </select>
                      </div>
                    ) : null}
                  </div>

                  {detail.entity_type === "ComplianceReview" && initialViolations.length > 0 ? (
                    <div className="field">
                      <label>合规违规片段与可编辑改写建议</label>
                      {initialViolations.map((v, idx) => (
                        <div key={idx} className="viol-quote">
                          <div className="flex items-center gap-6 wrap">
                            <span className="viol-mark">{v.snippet}</span>
                            <span className="badge badge-high mono">{v.rule_ref}</span>
                          </div>
                          <div className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>
                            原因：{v.reason}
                          </div>
                          <input
                            type="text"
                            style={{ marginTop: 5 }}
                            disabled={!canEdit}
                            value={rewriteDrafts[idx] ?? ""}
                            onChange={(e) => {
                              const next = [...rewriteDrafts];
                              next[idx] = e.target.value;
                              setRewriteDrafts(next);
                            }}
                          />
                        </div>
                      ))}
                    </div>
                  ) : null}

                  {detail.entity_type === "Ticket" ? (
                    <div
                      className="field"
                      style={{ display: "grid", gridTemplateColumns: "1fr 130px", gap: 8 }}
                    >
                      <div>
                        <label htmlFor="reconcile-note-input">
                          结构化账务/核查建议（只读记录，严禁自动写账）
                        </label>
                        <input
                          id="reconcile-note-input"
                          type="text"
                          data-testid="disposition-reconcile-note"
                          disabled={!canEdit}
                          value={reconcileNote}
                          placeholder="无额外账务纠偏建议"
                          onChange={(e) => setReconcileNote(e.target.value)}
                        />
                      </div>
                      <div>
                        <label htmlFor="reconcile-amount-input">参考金额 (¥)</label>
                        <input
                          id="reconcile-amount-input"
                          type="text"
                          className="mono"
                          data-testid="disposition-reconcile-amount"
                          disabled={!canEdit}
                          value={reconcileAmount}
                          placeholder="0.00"
                          onChange={(e) => setReconcileAmount(e.target.value)}
                        />
                      </div>
                    </div>
                  ) : null}

                  <div className="field">
                    <label htmlFor="proposed-reply-textarea">
                      拟议对外答复文案（OutboundMessage 草稿 · 放行时由代码层强制追加 AI 标识）
                    </label>
                    <textarea
                      id="proposed-reply-textarea"
                      rows={5}
                      data-testid="disposition-reply-textarea"
                      disabled={!canEdit}
                      value={replyDraft}
                      onChange={(e) => setReplyDraft(e.target.value)}
                    />
                  </div>

                  {canEdit ? (
                    <div className="field" style={{ marginBottom: 4 }}>
                      <label htmlFor="decision-note-input">审裁备注（可选，记入 AuditEvent）</label>
                      <input
                        id="decision-note-input"
                        type="text"
                        data-testid="decision-note-input"
                        value={decisionNote}
                        placeholder="填写审核说明、微调原因或升级转交理由"
                        onChange={(e) => setDecisionNote(e.target.value)}
                      />
                    </div>
                  ) : null}

                  {isEdited ? (
                    <div className="diff-box" data-testid="disposition-diff-preview">
                      <strong>实时 Diff 预览（Edit &amp; Approve 将同步落盘至 AuditEvent）：</strong>
                      <div style={{ marginTop: 4 }}>
                        <span className="diff-del">原始 AI 草稿（{originalReply.length} 字）</span>{" "}
                        →{" "}
                        <span className="diff-add">人工编辑终稿（{replyDraft.length} 字）</span> ·
                        放行标识：<code>【由 AI 辅助生成并经人工审核】</code>
                      </div>
                    </div>
                  ) : null}
                </>
              )}
            </div>
          </div>

          <div className="card" data-testid="cockpit-citations-card">
            <div className="card-header">
              <span>④ EvidenceCitation 证据引证快捷核验</span>
              <span className="muted">{citations.length} 条</span>
            </div>
            <div className="card-body flex gap-6 wrap">
              {citations.length === 0 ? (
                <span className="muted">暂无证据引证记录</span>
              ) : (
                citations.map((cit, idx) => {
                  const verified = cit.verification_status === "verified";
                  return (
                    <button
                      key={`${cit.source_type}-${cit.record_id}-${idx}`}
                      type="button"
                      className="btn-sm"
                      data-testid="citation-chip-btn"
                      style={{
                        borderColor: verified ? "var(--ok-border)" : "var(--danger-border)",
                        background: verified ? "var(--ok-soft)" : "var(--danger-soft)",
                        color: verified ? "#065f46" : "#991b1b",
                      }}
                      onClick={() => onOpenDrawer("evidence")}
                    >
                      {verified ? "✓" : "✗"} {cit.source_type}{" "}
                      <span className="mono">{cit.record_id}</span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Sticky Bottom 4-Action Bar */}
      <footer className="action-bar" data-testid="sticky-action-bar">
        {isPending && approval ? (
          <>
            <div className="flex items-center gap-6 wrap">
              <span className="muted" style={{ fontSize: 12 }}>
                人工审批单 <code className="mono">{approval.id}</code>
              </span>
              <RoleBadge role={approval.assigned_role} />
              {isRoleMismatch ? (
                <span className="badge badge-reviewer">
                  仅限 {approval.assigned_role} 操作
                </span>
              ) : null}
            </div>

            <div className="flex items-center gap-6 wrap">
              {canEscalate ? (
                <button
                  type="button"
                  className="btn-reviewer btn-sm"
                  data-testid="action-escalate-btn"
                  disabled={actionSubmitting}
                  onClick={() => void handleEscalate()}
                >
                  Escalate（升级风控）
                </button>
              ) : null}

              <button
                type="button"
                className="btn-danger btn-sm"
                data-testid="action-reject-takeover-btn"
                disabled={actionSubmitting || isRoleMismatch}
                onClick={() => setTakeoverModalOpen(true)}
              >
                Reject &amp; Takeover
              </button>

              <button
                type="button"
                className="btn-warn btn-sm"
                data-testid="action-edit-approve-btn"
                disabled={actionSubmitting || isRoleMismatch || !replyDraft.trim()}
                onClick={() => void handleEditAndApprove()}
              >
                Edit &amp; Approve
              </button>

              <button
                type="button"
                className="btn-ok btn-sm"
                data-testid="action-approve-btn"
                disabled={actionSubmitting || isRoleMismatch || isEdited}
                title={isEdited ? "草稿已修改，请点击 Edit & Approve 提交并记录 Diff" : "原样批准放行"}
                onClick={() => void handleApprove()}
              >
                Approve（原样放行）
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="flex items-center gap-8 wrap">
              <StatusBadge status={detail.status} />
              <span className="muted" style={{ fontSize: 12 }}>
                对外答复与审计事件采用 PostgreSQL Append-Only 不可变存证
              </span>
            </div>
            <div className="flex items-center gap-8">
              {detail.status === "human_takeover" ? (
                <button
                  type="button"
                  className="btn-primary btn-sm"
                  data-testid="action-submit-takeover-reply-btn"
                  disabled={actionSubmitting}
                  onClick={() => setTakeoverModalOpen(true)}
                >
                  提交人工接管对外答复
                </button>
              ) : null}
              {canReopenAmend ? (
                <button
                  type="button"
                  className="btn-warn btn-sm"
                  data-testid="action-reopen-amend-btn"
                  disabled={actionSubmitting}
                  onClick={() => setAmendModalOpen(true)}
                >
                  Reopen &amp; Amend（重开纠偏）
                </button>
              ) : null}
            </div>
          </>
        )}
      </footer>

      {/* Reject & Takeover Modal */}
      {takeoverModalOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Reject & Takeover 人工接管答复"
          data-testid="takeover-modal"
        >
          <div className="modal-box modal-box-sm">
            <div className="card-header">
              <span>Reject &amp; Takeover · 人工独立撰写对外答复</span>
              <button
                type="button"
                className="btn-xs"
                onClick={() => setTakeoverModalOpen(false)}
              >
                关闭
              </button>
            </div>
            <div className="card-body">
              <div className="alert-banner alert-warn" style={{ marginBottom: 10 }}>
                驳回 AI 拟议处置方案后将由人工专员独立撰写对外答复，自动附加{" "}
                <code>【由人工专员回复】</code> 标识并标记高信号回流样本。
              </div>
              <div className="field">
                <label htmlFor="takeover-reason-input">驳回/接管原因</label>
                <input
                  id="takeover-reason-input"
                  type="text"
                  data-testid="takeover-reason-input"
                  value={takeoverReason}
                  placeholder="例如：AI 拟议口径不够严谨，由人工直接安抚核查"
                  onChange={(e) => setTakeoverReason(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="takeover-reply-textarea">人工正式对外答复内容（必填）</label>
                <textarea
                  id="takeover-reply-textarea"
                  rows={4}
                  data-testid="takeover-reply-textarea"
                  value={takeoverReplyText}
                  placeholder="请输入由人工专员正式发出的对外答复..."
                  onChange={(e) => setTakeoverReplyText(e.target.value)}
                />
              </div>
              <div className="flex justify-between items-center" style={{ marginTop: 12 }}>
                <button
                  type="button"
                  onClick={() => setTakeoverModalOpen(false)}
                >
                  取消
                </button>
                <button
                  type="button"
                  className="btn-danger"
                  data-testid="confirm-takeover-btn"
                  disabled={actionSubmitting || !takeoverReplyText.trim()}
                  onClick={() => void handleTakeoverConfirm()}
                >
                  确认驳回并发送人工答复
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {/* Reopen & Amend Modal */}
      {amendModalOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Reopen & Amend 追加更正答复"
          data-testid="amend-modal"
        >
          <div className="modal-box modal-box-sm">
            <div className="card-header">
              <span>Reopen &amp; Amend · Append-Only 追加更正答复</span>
              <button
                type="button"
                className="btn-xs"
                onClick={() => setAmendModalOpen(false)}
              >
                关闭
              </button>
            </div>
            <div className="card-body">
              <div className="alert-banner alert-info" style={{ marginBottom: 10 }}>
                原 OutboundMessage 保持不可篡改，本次纠偏将以 <code>origin=human_amend</code> 追加新记录。
              </div>
              <div className="field">
                <label htmlFor="amend-reason-input">纠偏原因（必填）</label>
                <input
                  id="amend-reason-input"
                  type="text"
                  data-testid="amend-reason-input"
                  value={amendReason}
                  placeholder="例如：补充最新线下财务核退确认结论"
                  onChange={(e) => setAmendReason(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="amend-reply-textarea">更正对外答复内容（必填）</label>
                <textarea
                  id="amend-reply-textarea"
                  rows={4}
                  data-testid="amend-reply-textarea"
                  value={amendReplyText}
                  placeholder="请输入追加更正说明..."
                  onChange={(e) => setAmendReplyText(e.target.value)}
                />
              </div>
              <label
                className="flex items-center gap-6"
                style={{ fontSize: 12, marginBottom: 8, cursor: "pointer" }}
              >
                <input
                  type="checkbox"
                  data-testid="amend-finalize-checkbox"
                  checked={amendFinalize}
                  onChange={(e) => setAmendFinalize(e.target.checked)}
                />
                <span>
                  追加更正答复后立即结案（取消勾选则保持 <code>human_takeover</code> 人工接管状态）
                </span>
              </label>
              <div className="flex justify-between items-center" style={{ marginTop: 12 }}>
                <button type="button" onClick={() => setAmendModalOpen(false)}>
                  取消
                </button>
                <button
                  type="button"
                  className="btn-warn"
                  data-testid="confirm-amend-btn"
                  disabled={actionSubmitting || !amendReason.trim() || !amendReplyText.trim()}
                  onClick={() => void handleAmendConfirm()}
                >
                  确认追加更正答复
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
