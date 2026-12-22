/**
 * 方案 A（内联叙事流 + 静默折叠胶囊）：
 * 最严守 ADR-0007 纯净单栏对话画布（max-width: 740px），零吸顶栏、零侧抽屉。
 * 多步调查计划与并行子核查作为消息流顶部的可折叠胶囊；
 * 每步拟议动作内联出现，裁决后自动收敛为单行不可变回执，无缝衔接续跑正文。
 */

import { useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock,
  GitBranch,
  Loader2,
  PencilLine,
  ShieldAlert,
  Sparkles,
  XCircle,
} from "lucide-react";
import {
  buildDefaultStep3Message,
  calcLiAdjustment,
  DEFAULT_STEP1_PARAMS,
  deriveEvidences,
  derivePlanSteps,
  deriveProposals,
  deriveSubVerifiers,
  getDecisionLabel,
  getPhaseBadgeText,
  ZHANG_ADJUSTMENT,
  type ProposalItem,
  type PrototypeActions,
  type PrototypeState,
} from "./multistepHitlData";

interface VariantAProps {
  state: PrototypeState;
  actions: PrototypeActions;
  onOpenMobileSidebar: () => void;
}

export function VariantAInlineNarrative({
  state,
  actions,
  onOpenMobileSidebar,
}: VariantAProps) {
  const [editingStep, setEditingStep] = useState<1 | 3 | null>(null);
  const [liHoursDraft, setLiHoursDraft] = useState<string>(
    String(state.step1Params.liHours),
  );
  const [reason1Draft, setReason1Draft] = useState(
    state.step1Params.editReason || "结合冷链仓交接记录，扣除 1 小时非计薪跨夜休整",
  );
  const [replyDraft, setReplyDraft] = useState<string>(state.step3Params.replyMessage);
  const [reason3Draft, setReason3Draft] = useState<string>("");
  const [rejectDraft, setRejectDraft] = useState<string>(
    "用工企业暂未确认补贴预算，先保留已补录工时，暂停调账",
  );
  const [showRejectFor, setShowRejectFor] = useState<1 | 2 | 3 | null>(null);

  const planSteps = derivePlanSteps(state);
  const subVerifiers = deriveSubVerifiers(state);
  const evidences = deriveEvidences(state);
  const proposals = deriveProposals(state);

  const isPlanning = state.phase === "planning_running";
  const doneBranchCount = subVerifiers.filter((b) => b.status === "done").length;
  const timeoutBranchCount = subVerifiers.filter((b) => b.status === "timeout").length;
  const liSavedHours = state.step1Saved?.liHours ?? state.step1Params.liHours;

  const openStep1Editor = () => {
    setLiHoursDraft(String(state.step1Params.liHours));
    setEditingStep(1);
    setShowRejectFor(null);
  };

  const openStep3Editor = () => {
    setReplyDraft(buildDefaultStep3Message(liSavedHours, state.simulatePartialTimeout));
    setEditingStep(3);
    setShowRejectFor(null);
  };

  const renderSettledReceipt = (proposal: ProposalItem) => {
    const isRejected =
      proposal.decision === "rejected" || proposal.decision === "stale_rejected";
    const isEdited = proposal.decision === "edited_approved";
    const summaryText =
      proposal.step === 1 && isEdited
        ? `（李娜 ${DEFAULT_STEP1_PARAMS.liHours.toFixed(1)}h → ${liSavedHours.toFixed(1)}h）`
        : proposal.step === 2 && proposal.decision === "approved"
          ? `（合计 +¥${(ZHANG_ADJUSTMENT + calcLiAdjustment(liSavedHours)).toFixed(2)}）`
          : "";

    return (
      <details
        key={`receipt-${proposal.step}`}
        className={`proto-a-receipt ${isRejected ? "is-danger" : isEdited ? "is-edited" : "is-ok"}`}
      >
        <summary className="proto-a-receipt-summary">
          <ChevronRight size={14} className="proto-disclosure-chevron" aria-hidden="true" />
          <span className="proto-a-receipt-icon" aria-hidden="true">
            {isRejected ? <XCircle size={14} /> : <CheckCircle2 size={14} />}
          </span>
          <span className="proto-a-receipt-text">
            <strong>第 {proposal.step} 步 · {proposal.shortTitle}</strong>
            <span> · {getDecisionLabel(proposal.decision)}{summaryText}</span>
          </span>
          <span className="proto-a-receipt-time">{proposal.decidedAt}</span>
        </summary>
        <div className="proto-a-receipt-body">
          <div className="proto-receipt-grid">
            {proposal.diffLines.map((row) => (
              <div key={row.field} className="proto-receipt-row">
                <span className="proto-muted">{row.field}</span>
                <span className="proto-receipt-val">
                  {row.original !== row.actual ? (
                    <>
                      <del>{row.original}</del>
                      <span> → </span>
                      <strong>{row.actual}</strong>
                    </>
                  ) : (
                    <strong>{row.actual}</strong>
                  )}
                </span>
              </div>
            ))}
          </div>
          {proposal.decisionNote && (
            <p className="proto-receipt-note">裁决说明：{proposal.decisionNote}</p>
          )}
          <div className="proto-receipt-meta">
            <span>{proposal.decidedBy}</span>
            <span>审计事件：{proposal.auditEventId}</span>
            {proposal.editedByHuman && (
              <span className="proto-tag is-cobalt">已强锚定人工改定值</span>
            )}
          </div>
        </div>
      </details>
    );
  };

  const renderPendingCard = (proposal: ProposalItem) => {
    const isEditing = editingStep === proposal.step;
    const isRejecting = showRejectFor === proposal.step;
    const parsedLiHours = Number.parseFloat(liHoursDraft);
    const previewLiHours = Number.isFinite(parsedLiHours)
      ? Math.max(8, Math.min(12, parsedLiHours))
      : state.step1Params.liHours;

    return (
      <section
        key={`pending-${proposal.step}`}
        className={`proto-a-pending-card ${proposal.riskLevel === "high" ? "is-high" : "is-medium"}`}
        data-testid={`proto-pending-step-${proposal.step}`}
      >
        <div className="proto-card-top">
          <div className="proto-card-title-group">
            <span className="proto-step-chip">待你确认 · 第 {proposal.step}/3 步</span>
            <h3 className="proto-card-title">{proposal.title}</h3>
          </div>
          <span className={`ws-status-tag tone-${proposal.riskLevel}`}>
            {proposal.riskLabel}
          </span>
        </div>

        <div className="proto-card-params">
          {proposal.step === 1 && !isEditing && (
            <>
              <div className="proto-param-row">
                <span>零工 · 张伟</span>
                <strong>补录核定工时 10.0h（入仓 21:54 → 扫描 08:02）</strong>
              </div>
              <div className="proto-param-row">
                <span>零工 · 李娜</span>
                <strong>
                  补录核定工时 {state.step1Params.liHours.toFixed(1)}h
                  <span className="proto-muted">（含 02:30–03:30 休整时段，建议复核）</span>
                </strong>
              </div>
            </>
          )}

          {proposal.step === 1 && isEditing && (
            <div className="proto-inline-editor">
              <div className="proto-field-row">
                <label htmlFor="proto-a-li-hours">李娜核定工时（小时）</label>
                <div className="proto-hours-control">
                  <input
                    id="proto-a-li-hours"
                    type="number"
                    step={0.5}
                    min={8}
                    max={12}
                    value={liHoursDraft}
                    onChange={(e) => setLiHoursDraft(e.target.value)}
                  />
                  <span className="proto-preview-delta">
                    预计联动补差：+¥{calcLiAdjustment(previewLiHours).toFixed(2)}
                  </span>
                </div>
              </div>
              <div className="proto-field-row">
                <label htmlFor="proto-a-reason-1">改参原因（写入审计事件）</label>
                <input
                  id="proto-a-reason-1"
                  type="text"
                  value={reason1Draft}
                  onChange={(e) => setReason1Draft(e.target.value)}
                />
              </div>
            </div>
          )}

          {proposal.step === 2 && (
            <>
              {proposal.diffLines.map((row) => (
                <div key={row.field} className="proto-param-row">
                  <span>{row.field}</span>
                  <strong>{row.actual}</strong>
                </div>
              ))}
              {state.decisions[1].editedByHuman && (
                <div className="proto-anchor-notice">
                  <Sparkles size={13} />
                  <span>
                    已锚定第 1 步人工改定工时（李娜 {liSavedHours.toFixed(1)}h），本次自动续跑未覆盖该字段。
                  </span>
                </div>
              )}
            </>
          )}

          {proposal.step === 3 && !isEditing && (
            <pre className="proto-outbound-preview">
              {buildDefaultStep3Message(liSavedHours, state.simulatePartialTimeout)}
            </pre>
          )}

          {proposal.step === 3 && isEditing && (
            <div className="proto-inline-editor">
              <div className="proto-field-row">
                <label htmlFor="proto-a-reply">对外答复正文（须保留来源标识）</label>
                <textarea
                  id="proto-a-reply"
                  rows={5}
                  value={replyDraft}
                  onChange={(e) => setReplyDraft(e.target.value)}
                />
              </div>
              <div className="proto-field-row">
                <label htmlFor="proto-a-reason-3">微调说明</label>
                <input
                  id="proto-a-reason-3"
                  type="text"
                  placeholder="例如：补充预计到账时间说明"
                  value={reason3Draft}
                  onChange={(e) => setReason3Draft(e.target.value)}
                />
              </div>
            </div>
          )}
        </div>

        {isRejecting && (
          <div className="proto-reject-box">
            <label htmlFor={`proto-a-reject-${proposal.step}`}>
              驳回原因（立即终结挂起；前序已批准事实保留不回滚）
            </label>
            <input
              id={`proto-a-reject-${proposal.step}`}
              type="text"
              value={rejectDraft}
              onChange={(e) => setRejectDraft(e.target.value)}
            />
            <div className="proto-reject-actions">
              <button
                type="button"
                className="proto-btn-ghost"
                onClick={() => setShowRejectFor(null)}
              >
                取消
              </button>
              <button
                type="button"
                className="proto-btn-danger"
                onClick={() => {
                  setShowRejectFor(null);
                  actions.rejectStep(proposal.step, rejectDraft);
                }}
              >
                确认驳回并终结
              </button>
            </div>
          </div>
        )}

        <div className="proto-card-foot">
          <div className="proto-card-meta">
            <Clock size={12} />
            <span>{proposal.ttlLabel}</span>
            <span>· 权限：{proposal.requiredRole}</span>
            {proposal.continueReasoning && <span>· 批准后自动续跑下一步</span>}
          </div>

          <div className="proto-card-actions">
            {proposal.step === 2 && (
              <button
                type="button"
                className="proto-btn-ghost is-warn-text"
                onClick={() => actions.triggerStaleConflict(2)}
              >
                模拟财务锁账冲突
              </button>
            )}
            <button
              type="button"
              className="proto-btn-ghost"
              onClick={() => {
                setEditingStep(null);
                setShowRejectFor((curr) => (curr === proposal.step ? null : proposal.step));
              }}
            >
              驳回
            </button>

            {proposal.step === 1 && !isEditing && (
              <button
                type="button"
                className="proto-btn-secondary"
                onClick={openStep1Editor}
              >
                <PencilLine size={13} />
                改参批准
              </button>
            )}
            {proposal.step === 3 && !isEditing && (
              <button
                type="button"
                className="proto-btn-secondary"
                onClick={openStep3Editor}
              >
                <PencilLine size={13} />
                微调文案
              </button>
            )}

            <button
              type="button"
              className="proto-btn-primary"
              onClick={() => {
                if (proposal.step === 1 && isEditing) {
                  setEditingStep(null);
                  actions.approveStep(1, {
                    edited: true,
                    step1Params: {
                      zhangHours: 10.0,
                      liHours: previewLiHours,
                      editReason: reason1Draft,
                    },
                    note: reason1Draft,
                  });
                } else if (proposal.step === 3 && isEditing) {
                  setEditingStep(null);
                  actions.approveStep(3, {
                    edited: true,
                    step3Params: {
                      replyMessage: replyDraft,
                      editReason: reason3Draft || "人工润色对外答复措辞",
                    },
                    note: reason3Draft || "人工润色对外答复措辞",
                  });
                } else {
                  actions.approveStep(proposal.step);
                }
              }}
            >
              {proposal.step === 1 && isEditing
                ? "保存改参并续跑"
                : proposal.step === 3 && isEditing
                  ? "按修改后文案发出"
                  : proposal.continueReasoning
                    ? "批准并自动续跑"
                    : "确认发送"}
            </button>
          </div>
        </div>
      </section>
    );
  };

  return (
    <main className="ws-main proto-main-a" data-testid="proto-variant-a">
      <div className="ws-mobile-bar">
        <button
          type="button"
          className="ws-ghost-pill"
          onClick={onOpenMobileSidebar}
        >
          工作会话列表 (2)
        </button>
        <span className="ws-mobile-title">青浦冷链仓夜班津贴与漏打卡补差处置</span>
      </div>

      <div className="ws-stream scroll-y">
        <div className="ws-column">
          <header className="ws-thread-head">
            <div className="ws-thread-meta">
              <span className={`ws-status-tag tone-${state.phase === "completed" ? "low" : state.phase === "rejected_midway" || state.phase === "stale_conflict" ? "medium" : "high"}`}>
                {getPhaseBadgeText(state)}
              </span>
              <span>青浦冷链仓 · 服务工单 TK-20261119-084</span>
            </div>
            <h1>青浦冷链仓 3 名零工夜班津贴与漏打卡补差处置</h1>
          </header>

          <div className="ws-msg-list">
            {/* 发起提问 */}
            <div className="ws-msg is-user">
              <div className="ws-msg-author">
                <span>林知夏</span>
                <small>16:44</small>
              </div>
              <div className="ws-msg-body">
                张伟、李娜和王强反馈 11 月 18 日青浦冷链仓夜班缺失离仓签退，少算了夜班津贴和加班费。帮我核查这 3 人的班次记录和上海夜班合规规则，给出分步补差处置方案。
              </div>
            </div>

            {/* AI 主推理回复 + 嵌套计划与并行子核查折叠胶囊 */}
            <div className="ws-msg is-ai">
              <div className="ws-msg-author">
                <span>Wings 助手</span>
                <small>16:45</small>
              </div>

              <details
                className={`proto-a-trace ${isPlanning ? "is-running" : timeoutBranchCount > 0 ? "is-warn" : "is-done"}`}
                open={isPlanning}
              >
                <summary className="proto-a-trace-summary">
                  <ChevronRight size={14} className="proto-disclosure-chevron" aria-hidden="true" />
                  {isPlanning ? (
                    <Loader2 size={13} className="ws-trace-spinner" aria-hidden="true" />
                  ) : timeoutBranchCount > 0 ? (
                    <AlertTriangle size={13} className="proto-ico-warn" aria-hidden="true" />
                  ) : (
                    <Sparkles size={13} className="proto-ico-cobalt" aria-hidden="true" />
                  )}
                  <span className="proto-a-trace-title">
                    {isPlanning
                      ? `正在执行 4 路并行子核查（已完成 ${doneBranchCount + timeoutBranchCount}/4）…`
                      : `已执行调查计划（${planSteps.filter((p) => p.status === "done").length}/4 步）· 并行子核查 ${doneBranchCount}/4 成功${timeoutBranchCount > 0 ? `，${timeoutBranchCount} 路超时已转人工` : ""}`}
                  </span>
                  <span className="proto-trace-dur">{state.elapsedSeconds.toFixed(1)}s</span>
                </summary>

                <div className="proto-a-trace-body">
                  <div className="proto-a-plan-list">
                    {planSteps.map((step) => (
                      <div key={step.id} className={`proto-a-plan-row is-${step.status}`}>
                        <span className="proto-plan-dot" aria-hidden="true">
                          {step.status === "done" ? (
                            <Check size={11} />
                          ) : step.status === "running" ? (
                            <Loader2 size={11} className="ws-trace-spinner" />
                          ) : (
                            step.order
                          )}
                        </span>
                        <div className="proto-a-plan-copy">
                          <span>{step.title}</span>
                          {step.replannedNote && (
                            <div className="proto-replan-line">
                              <GitBranch size={11} />
                              <span>{step.replannedNote}</span>
                            </div>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="proto-a-branches">
                    <div className="proto-section-kicker">1 层纯只读并行子核查（已继承权限边界并按目标收窄）</div>
                    {subVerifiers.map((branch) => (
                      <div key={branch.id} className={`proto-a-branch-row is-${branch.status}`}>
                        <span className="proto-branch-badge">
                          {branch.status === "done"
                            ? "完成"
                            : branch.status === "timeout"
                              ? "超时"
                              : "核查中"}
                        </span>
                        <div className="proto-branch-main">
                          <strong>{branch.target}</strong>
                          <span className="proto-muted"> · {branch.toolsSummary}</span>
                          <p>{branch.finding}</p>
                          {branch.errorNote && (
                            <p className="proto-branch-err">{branch.errorNote}</p>
                          )}
                        </div>
                        <div className="proto-branch-stat">
                          <span>{branch.durationSec.toFixed(1)}s</span>
                          <span>{branch.citationCount} 条引证</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </details>

              {isPlanning ? (
                <div className="proto-streaming-note">
                  正在汇总各路子核查产出的去重证据引证，完成后将为您拟定分步处置方案…
                </div>
              ) : (
                <>
                  <div className="ws-msg-body">
                    {state.simulatePartialTimeout ? (
                      <>
                        已完成 4 路并行核查，其中 <strong>3 路成功</strong>、<strong>1 路超时</strong>。
                        张伟与李娜的 11-18 夜班轨迹与上海地方规则均已核实；
                        由于<strong>零工王强</strong>所在门禁接口拉取超时，已触发合规兜底（禁止自动放行），本次仅推进张伟与李娜的分步处置，请逐项拍板：
                      </>
                    ) : (
                      <>
                        已完成 <strong>4/4 路并行核查</strong>并去重汇总 {evidences.length} 条证据引证。
                        王强当班打卡完整无缺漏；张伟与李娜缺失签退导致少计加班与夜班补贴，需按「补录工时 → 结算调账 → 对外答复」3 步串行人工审批执行。
                      </>
                    )}
                  </div>

                  {state.simulatePartialTimeout && (
                    <div className="proto-fail-closed-banner">
                      <ShieldAlert size={15} />
                      <span>
                        <strong>未核查覆盖范围：</strong>零工王强 11-18 签退轨迹未完成拉取，已转为人工审批单兜底，绝不自动闭环。
                      </span>
                    </div>
                  )}

                  {/* 第 1 步 */}
                  {proposals[0]!.decision === "pending"
                    ? renderPendingCard(proposals[0]!)
                    : proposals[0]!.decision !== "upcoming"
                      ? renderSettledReceipt(proposals[0]!)
                      : null}

                  {/* 第 1 步后自动续跑说明 */}
                  {state.phase === "resuming_after_1" && (
                    <div className="proto-resume-pulse">
                      <Loader2 size={14} className="ws-trace-spinner" />
                      <span>
                        第 1 步工时已落库，正在基于最新核定工时（李娜 {liSavedHours.toFixed(1)}h）自动续跑重算结算明细差额…
                      </span>
                    </div>
                  )}

                  {["awaiting_step_2", "resuming_after_2", "awaiting_step_3", "completed", "rejected_midway", "stale_conflict"].includes(state.phase) && (
                    <div className="proto-a-followup-copy">
                      已按第 1 步实际落库工时重算差额（张伟 10.0h → +¥186.00，李娜 {liSavedHours.toFixed(1)}h → +¥{calcLiAdjustment(liSavedHours).toFixed(2)}）。现进入第 2 步结算调账审批：
                    </div>
                  )}

                  {/* 第 2 步 */}
                  {proposals[1]!.decision === "pending"
                    ? renderPendingCard(proposals[1]!)
                    : proposals[1]!.decision !== "upcoming"
                      ? renderSettledReceipt(proposals[1]!)
                      : null}

                  {state.phase === "rejected_midway" && (
                    <div className="proto-terminal-banner is-warn">
                      <XCircle size={15} />
                      <div>
                        <strong>审批链已在第 2 步干净终结</strong>
                        <p>
                          前序第 1 步已批准落库的班次补录记录与审计事件（{state.decisions[1].auditEventId}）原样保留，绝不自动回滚；后续第 3 步未触发。
                        </p>
                      </div>
                    </div>
                  )}

                  {state.phase === "stale_conflict" && (
                    <div className="proto-terminal-banner is-danger">
                      <AlertTriangle size={15} />
                      <div>
                        <strong>同事务前置版本校验冲突 · 已确定性拒执</strong>
                        <p>{proposals[1]!.staleConflictReason}</p>
                      </div>
                    </div>
                  )}

                  {state.phase === "resuming_after_2" && (
                    <div className="proto-resume-pulse">
                      <Loader2 size={14} className="ws-trace-spinner" />
                      <span>第 2 步调账单已提交，正在起草附 AI 来源显式标识的对外答复…</span>
                    </div>
                  )}

                  {["awaiting_step_3", "completed"].includes(state.phase) && (
                    <div className="proto-a-followup-copy">
                      差额调账单已入库，现为您生成最后一步正式对外答复，确认后立即发送并留存存证：
                    </div>
                  )}

                  {/* 第 3 步 */}
                  {proposals[2]!.decision === "pending"
                    ? renderPendingCard(proposals[2]!)
                    : proposals[2]!.decision !== "upcoming"
                      ? renderSettledReceipt(proposals[2]!)
                      : null}

                  {state.phase === "completed" && (
                    <div className="ws-sys-notice" style={{ marginTop: 6 }}>
                      <Check size={14} />
                      <span>
                        3 步串行审批已全部执行留痕，正式对外答复已发出并归档 3 条审计事件。
                      </span>
                    </div>
                  )}

                  {/* 去重证据引证折叠 */}
                  <details className="proto-a-evidence">
                    <summary className="proto-a-evidence-summary">
                      <ChevronRight size={13} className="proto-disclosure-chevron" aria-hidden="true" />
                      <span>查看本次核查的 {evidences.length} 条去重证据引证</span>
                    </summary>
                    <div className="ws-evidence-drawer">
                      {evidences.map((ev) => (
                        <div key={ev.id} className="ws-evidence-item">
                          <span className="ws-evidence-kicker">
                            {ev.sourceType} · {ev.refId}（来自：{ev.fromBranch}）
                          </span>
                          <strong>{ev.title}</strong>
                          <p>{ev.detail}</p>
                        </div>
                      ))}
                    </div>
                  </details>
                </>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* 底部输入栏 */}
      <div className="ws-composer-wrap proto-composer-clear-switcher">
        <div className="ws-composer-pill">
          <textarea
            className="ws-composer-input"
            rows={1}
            readOnly
            placeholder="针对以上处置继续追问，或对未完成项发起新指令（原型演示，不发送后端请求）…"
          />
          <button type="button" className="ws-send-circle" disabled aria-label="发送指令">
            <ArrowUp size={16} />
          </button>
        </div>
      </div>
    </main>
  );
}
