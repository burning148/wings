/**
 * 方案 B（顶部吸顶进度丝带 + 底部审批停靠坞）：
 * 将「阅读对话叙事」与「追踪进度/执行拍板」彻底分层：
 * - 顶部单行吸顶丝带（折叠态高度 < 52px），点击展开 4 列横向并行子核查泳道矩阵；
 * - 中间保留极简干净的对话叙事流与轻量里程碑分割线；
 * - 底部输入框上方常驻步进式审批停靠坞（Decision Dock），支持切换回看历史已决步骤。
 */

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  GitBranch,
  Loader2,
  PencilLine,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import {
  buildDefaultStep3Message,
  calcLiAdjustment,
  deriveEvidences,
  derivePlanSteps,
  deriveProposals,
  deriveSubVerifiers,
  getDecisionLabel,
  getPhaseBadgeText,
  ZHANG_ADJUSTMENT,
  type PrototypeActions,
  type PrototypeState,
} from "./multistepHitlData";

interface VariantBProps {
  state: PrototypeState;
  actions: PrototypeActions;
  onOpenMobileSidebar: () => void;
}

export function VariantBPinnedDock({
  state,
  actions,
  onOpenMobileSidebar,
}: VariantBProps) {
  const [ribbonOpen, setRibbonOpen] = useState(false);
  const [dockStep, setDockStep] = useState<1 | 2 | 3>(1);
  const [dockEditing, setDockEditing] = useState(false);
  const [dockCollapsed, setDockCollapsed] = useState(false);
  const [liHoursDraft, setLiHoursDraft] = useState(String(state.step1Params.liHours));
  const [reason1Draft, setReason1Draft] = useState(
    "结合冷链仓交接记录，扣除 1 小时非计薪跨夜休整",
  );
  const [replyDraft, setReplyDraft] = useState(state.step3Params.replyMessage);
  const [rejecting, setRejecting] = useState(false);
  const [rejectReason, setRejectReason] = useState(
    "用工企业暂未确认补贴预算，先保留已补录工时，暂停调账",
  );

  const planSteps = derivePlanSteps(state);
  const subVerifiers = deriveSubVerifiers(state);
  const evidences = deriveEvidences(state);
  const proposals = deriveProposals(state);

  const pendingProposal = proposals.find((p) => p.decision === "pending") ?? null;
  const doneBranchCount = subVerifiers.filter((b) => b.status === "done").length;
  const timeoutBranchCount = subVerifiers.filter((b) => b.status === "timeout").length;
  const liSavedHours = state.step1Saved?.liHours ?? state.step1Params.liHours;

  // 当前待决步变更时自动聚焦到最新待决步
  useEffect(() => {
    if (pendingProposal) {
      setDockStep(pendingProposal.step);
      setDockEditing(false);
      setRejecting(false);
      setDockCollapsed(false);
    } else if (state.phase === "rejected_midway" || state.phase === "stale_conflict") {
      setDockStep(2);
      setDockEditing(false);
      setRejecting(false);
    } else if (state.phase === "completed") {
      setDockStep(3);
      setDockEditing(false);
      setRejecting(false);
    }
  }, [pendingProposal?.step, state.phase]);

  const focusedProposal = proposals.find((p) => p.step === dockStep) ?? proposals[0]!;
  const isResuming =
    state.phase === "resuming_after_1" || state.phase === "resuming_after_2";
  const parsedLiHours = Number.parseFloat(liHoursDraft);
  const previewLiHours = Number.isFinite(parsedLiHours)
    ? Math.max(8, Math.min(12, parsedLiHours))
    : state.step1Params.liHours;

  return (
    <main className="ws-main proto-main-b" data-testid="proto-variant-b">
      <div className="ws-mobile-bar">
        <button type="button" className="ws-ghost-pill" onClick={onOpenMobileSidebar}>
          工作会话列表 (2)
        </button>
        <span className="ws-mobile-title">青浦冷链仓夜班津贴与漏打卡补差处置</span>
      </div>

      {/* 顶部单行紧凑吸顶进度丝带（折叠态 < 52px） */}
      <div className="proto-b-ribbon-wrap">
        <button
          type="button"
          className={`proto-b-ribbon ${timeoutBranchCount > 0 ? "is-warn" : ""}`}
          aria-expanded={ribbonOpen}
          onClick={() => setRibbonOpen((prev) => !prev)}
        >
          <div className="proto-b-ribbon-left">
            {state.phase === "planning_running" ? (
              <Loader2 size={14} className="ws-trace-spinner" />
            ) : timeoutBranchCount > 0 ? (
              <AlertTriangle size={14} className="proto-ico-warn" />
            ) : (
              <CheckCircle2 size={14} className="proto-ico-ok" />
            )}
            <strong className="proto-b-ribbon-title">
              青浦冷链仓夜班补差
            </strong>
            <span className="proto-b-ribbon-sep">·</span>
            <span className="proto-b-ribbon-stat">
              计划 {planSteps.filter((p) => p.status === "done").length}/4
            </span>
            <span className="proto-b-ribbon-sep">·</span>
            <span className="proto-b-ribbon-stat">
              并行核查 {doneBranchCount}/4 成功
              {timeoutBranchCount > 0 ? `（${timeoutBranchCount} 超时已转人工）` : ""}
            </span>
            <span className="proto-b-ribbon-sep">·</span>
            <span className="proto-b-ribbon-stat">{evidences.length} 条去重引证</span>
          </div>
          <span className="proto-b-ribbon-right">
            <span>{ribbonOpen ? "收起泳道" : "展开泳道"}</span>
            {ribbonOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </span>
        </button>

        {ribbonOpen && (
          <div className="proto-b-lanes-drawer">
            <div className="proto-b-lanes-grid">
              {subVerifiers.map((branch) => (
                <div key={branch.id} className={`proto-b-lane is-${branch.status}`}>
                  <div className="proto-b-lane-top">
                    <strong>{branch.target}</strong>
                    <span className={`proto-mini-status is-${branch.status}`}>
                      {branch.status === "done"
                        ? "已完成"
                        : branch.status === "timeout"
                          ? "超时兜底"
                          : "运行中"}
                    </span>
                  </div>
                  <div className="proto-b-lane-scope">{branch.scopeLabel}</div>
                  <p>{branch.finding}</p>
                  {branch.errorNote && (
                    <div className="proto-branch-err">{branch.errorNote}</div>
                  )}
                  <div className="proto-b-lane-foot">
                    <span>{branch.durationSec.toFixed(1)}s</span>
                    <span>{branch.citationCount} 条引证</span>
                  </div>
                </div>
              ))}
            </div>
            {planSteps.some((p) => p.replannedNote) && (
              <div className="proto-b-replan-strip">
                <GitBranch size={13} />
                <span>
                  {planSteps.filter((p) => p.replannedNote).map((p) => p.replannedNote).join(" ｜ ")}
                </span>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 中间保持极简纯净对话流 */}
      <div className="ws-stream scroll-y proto-b-stream">
        <div className="ws-column">
          <div className="ws-msg-list">
            <div className="ws-msg is-user">
              <div className="ws-msg-author">
                <span>林知夏</span>
                <small>16:44</small>
              </div>
              <div className="ws-msg-body">
                张伟、李娜和王强反馈 11 月 18 日青浦冷链仓夜班缺失离仓签退，少算了夜班津贴和加班费。帮我核查这 3 人的班次记录和上海夜班合规规则，给出分步补差处置方案。
              </div>
            </div>

            <div className="ws-msg is-ai">
              <div className="ws-msg-author">
                <span>Wings 助手</span>
                <small>16:45</small>
              </div>
              <div className="ws-msg-body">
                {state.phase === "planning_running" ? (
                  "正在并行核查 3 名零工的班次记录与上海地方夜班合规规则，您可点击顶部丝带实时查看 4 路核查泳道进度。"
                ) : (
                  <>
                    已完成 4 路只读核查（详见顶部泳道矩阵），核心事实如下：
                    <br />• <strong>张伟</strong>：入仓 21:54，WMS 扫描尾迹 08:02，建议补录核定工时 <strong>10.0h</strong>。
                    <br />• <strong>李娜</strong>：入仓 21:50，温控尾迹 08:25，跨夜 02:30–03:30 有休整记录，建议复核 <strong>10.5h</strong>（可在下方审批坞直接改参）。
                    <br />• <strong>王强</strong>：
                    {state.simulatePartialTimeout
                      ? "用工站点门禁接口 8.0s 超时，已隔离异常并触发 Fail-Closed 禁止自动闭环，待风控审核员人工补核。"
                      : "当班 8.0h 打卡完整无误，无需补差。"}
                  </>
                )}
              </div>

              {state.phase !== "planning_running" && state.simulatePartialTimeout && (
                <div className="proto-fail-closed-banner">
                  <ShieldAlert size={15} />
                  <span>未核查范围：王强 11-18 签退轨迹未取得。其余 2 人可正常在下方停靠坞分步审批。</span>
                </div>
              )}
            </div>

            {/* 里程碑分割线 1 → 2 */}
            {state.decisions[1].decision !== "pending" && state.decisions[1].decision !== "upcoming" && (
              <>
                <div className="proto-b-milestone">
                  <span>
                    ✓ 第 1 步已{state.decisions[1].editedByHuman ? "改参批准" : "批准"} · 审计事件 {state.decisions[1].auditEventId}
                  </span>
                </div>
                <div className="ws-msg is-ai">
                  <div className="ws-msg-author">
                    <span>Wings 助手</span>
                    <small>16:46</small>
                  </div>
                  <div className="ws-msg-body">
                    已按实际落库工时完成续跑重算：张伟 <strong>10.0h → +¥186.00</strong>，李娜{" "}
                    <strong>{liSavedHours.toFixed(1)}h → +¥{calcLiAdjustment(liSavedHours).toFixed(2)}</strong>
                    {state.decisions[1].editedByHuman && "（已锚定您的改参值，未覆盖）"}。
                    请在底部审批坞审裁第 2 步结算差额调账。
                  </div>
                </div>
              </>
            )}

            {/* 中途驳回或冲突 */}
            {state.phase === "rejected_midway" && (
              <div className="proto-terminal-banner is-warn">
                <XCircle size={15} />
                <div>
                  <strong>第 2 步已被驳回终结</strong>
                  <p>第 1 步已批准落库的班次补录事实与审计事件原样保留、绝不自动回滚；原因：{state.rejectedReason}</p>
                </div>
              </div>
            )}

            {state.phase === "stale_conflict" && (
              <div className="proto-terminal-banner is-danger">
                <AlertTriangle size={15} />
                <div>
                  <strong>陈旧状态冲突拒执</strong>
                  <p>{proposals[1]!.staleConflictReason}</p>
                </div>
              </div>
            )}

            {/* 里程碑分割线 2 → 3 */}
            {["resuming_after_2", "awaiting_step_3", "completed"].includes(state.phase) && (
              <>
                <div className="proto-b-milestone">
                  <span>✓ 第 2 步调账已批准 · 审计事件 {state.decisions[2].auditEventId}</span>
                </div>
                <div className="ws-msg is-ai">
                  <div className="ws-msg-author">
                    <span>Wings 助手</span>
                    <small>16:47</small>
                  </div>
                  <div className="ws-msg-body">
                    {state.phase === "resuming_after_2"
                      ? "正在起草带 AI 显式来源标识的对外答复草稿…"
                      : "两笔差额调账已提交，正式对外答复草稿已在下方审批坞就绪，支持微调后发出并存证。"}
                  </div>
                </div>
              </>
            )}

            {state.phase === "completed" && (
              <div className="ws-sys-notice">
                <Check size={14} />
                <span>3 步审批链全部执行完毕，已生成正式对外答复并留存全部 3 条审计事件。</span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 底部停靠坞（Decision Dock） + 输入框 */}
      <div className="proto-b-bottom-stack">
        {state.phase !== "planning_running" && (
          <div className="proto-b-dock" data-testid="proto-b-dock">
            <div className="proto-b-dock-bar">
              <div className="proto-b-stepper" role="tablist" aria-label="多步审批链">
                {proposals.map((p) => (
                  <button
                    key={p.step}
                    type="button"
                    role="tab"
                    aria-selected={dockStep === p.step}
                    className={`proto-b-step-tab is-${p.decision} ${dockStep === p.step ? "is-selected" : ""}`}
                    onClick={() => {
                      setDockStep(p.step);
                      setDockEditing(false);
                      setRejecting(false);
                      setDockCollapsed(false);
                    }}
                  >
                    <span className="proto-b-step-num">
                      {p.decision === "approved" || p.decision === "edited_approved" ? (
                        <Check size={11} />
                      ) : p.decision === "rejected" || p.decision === "stale_rejected" ? (
                        <XCircle size={11} />
                      ) : (
                        p.step
                      )}
                    </span>
                    <span>{p.shortTitle}</span>
                    <small>{getDecisionLabel(p.decision)}</small>
                  </button>
                ))}
              </div>

              <button
                type="button"
                className="proto-btn-icon"
                aria-label={dockCollapsed ? "展开审批坞" : "收起审批坞"}
                onClick={() => setDockCollapsed((prev) => !prev)}
              >
                {dockCollapsed ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
              </button>
            </div>

            {!dockCollapsed && (
              <div className="proto-b-dock-body">
                {isResuming ? (
                  <div className="proto-resume-pulse" style={{ margin: 0 }}>
                    <Loader2 size={14} className="ws-trace-spinner" />
                    <span>{getPhaseBadgeText(state)}…</span>
                  </div>
                ) : focusedProposal.decision === "pending" ? (
                  <>
                    <div className="proto-b-dock-content">
                      <div className="proto-b-dock-title-row">
                        <strong>第 {focusedProposal.step} 步：{focusedProposal.title}</strong>
                        <span className={`ws-status-tag tone-${focusedProposal.riskLevel}`}>
                          {focusedProposal.riskLabel}
                        </span>
                        <span className="proto-muted" style={{ fontSize: 12, marginLeft: "auto" }}>
                          <Clock size={11} style={{ verticalAlign: "-1px", marginRight: 3 }} />
                          {focusedProposal.ttlLabel}
                        </span>
                      </div>

                      {focusedProposal.step === 1 && !dockEditing && (
                        <div className="proto-b-kv-row">
                          <div><span>张伟</span><strong>10.0h</strong></div>
                          <div><span>李娜</span><strong>{state.step1Params.liHours.toFixed(1)}h</strong></div>
                          <div><span>预计合计差额</span><strong>+¥{(ZHANG_ADJUSTMENT + calcLiAdjustment(state.step1Params.liHours)).toFixed(2)}</strong></div>
                        </div>
                      )}

                      {focusedProposal.step === 1 && dockEditing && (
                        <div className="proto-b-edit-row">
                          <label>
                            李娜工时（h）
                            <input
                              type="number"
                              step={0.5}
                              min={8}
                              max={12}
                              value={liHoursDraft}
                              onChange={(e) => setLiHoursDraft(e.target.value)}
                            />
                          </label>
                          <label className="proto-flex-1">
                            改参说明
                            <input
                              type="text"
                              value={reason1Draft}
                              onChange={(e) => setReason1Draft(e.target.value)}
                            />
                          </label>
                          <span className="proto-preview-delta">
                            李娜补差 +¥{calcLiAdjustment(previewLiHours).toFixed(2)}
                          </span>
                        </div>
                      )}

                      {focusedProposal.step === 2 && (
                        <div className="proto-b-kv-row">
                          <div><span>张伟补差</span><strong>+¥{ZHANG_ADJUSTMENT.toFixed(2)}</strong></div>
                          <div>
                            <span>李娜补差</span>
                            <strong>
                              +¥{calcLiAdjustment(liSavedHours).toFixed(2)}
                              {state.decisions[1].editedByHuman ? "（已锚定改参）" : ""}
                            </strong>
                          </div>
                          <div><span>批次版本校验</span><strong>SB-202611-W3 (v4)</strong></div>
                        </div>
                      )}

                      {focusedProposal.step === 3 && !dockEditing && (
                        <pre className="proto-outbound-preview is-compact">
                          {buildDefaultStep3Message(liSavedHours, state.simulatePartialTimeout)}
                        </pre>
                      )}

                      {focusedProposal.step === 3 && dockEditing && (
                        <textarea
                          className="proto-b-textarea"
                          rows={3}
                          value={replyDraft}
                          onChange={(e) => setReplyDraft(e.target.value)}
                        />
                      )}

                      {rejecting && (
                        <div className="proto-b-reject-inline">
                          <input
                            type="text"
                            value={rejectReason}
                            onChange={(e) => setRejectReason(e.target.value)}
                            placeholder="填写驳回原因"
                          />
                          <button
                            type="button"
                            className="proto-btn-danger"
                            onClick={() => {
                              setRejecting(false);
                              actions.rejectStep(focusedProposal.step, rejectReason);
                            }}
                          >
                            确认驳回
                          </button>
                        </div>
                      )}
                    </div>

                    <div className="proto-b-dock-actions">
                      {focusedProposal.step === 2 && (
                        <button
                          type="button"
                          className="proto-btn-ghost is-warn-text"
                          onClick={() => actions.triggerStaleConflict(2)}
                        >
                          模拟冲突拒执
                        </button>
                      )}
                      <button
                        type="button"
                        className="proto-btn-ghost"
                        onClick={() => setRejecting((prev) => !prev)}
                      >
                        驳回
                      </button>
                      {(focusedProposal.step === 1 || focusedProposal.step === 3) && !dockEditing && (
                        <button
                          type="button"
                          className="proto-btn-secondary"
                          onClick={() => {
                            if (focusedProposal.step === 1) {
                              setLiHoursDraft(String(state.step1Params.liHours));
                            } else {
                              setReplyDraft(buildDefaultStep3Message(liSavedHours, state.simulatePartialTimeout));
                            }
                            setDockEditing(true);
                          }}
                        >
                          <PencilLine size={13} />
                          改参
                        </button>
                      )}
                      <button
                        type="button"
                        className="proto-btn-primary"
                        onClick={() => {
                          if (focusedProposal.step === 1 && dockEditing) {
                            setDockEditing(false);
                            actions.approveStep(1, {
                              edited: true,
                              step1Params: {
                                zhangHours: 10.0,
                                liHours: previewLiHours,
                                editReason: reason1Draft,
                              },
                              note: reason1Draft,
                            });
                          } else if (focusedProposal.step === 3 && dockEditing) {
                            setDockEditing(false);
                            actions.approveStep(3, {
                              edited: true,
                              step3Params: {
                                replyMessage: replyDraft,
                                editReason: "审批坞微调答复措辞",
                              },
                              note: "审批坞微调答复措辞",
                            });
                          } else {
                            actions.approveStep(focusedProposal.step);
                          }
                        }}
                      >
                        {dockEditing
                          ? "保存并继续"
                          : focusedProposal.continueReasoning
                            ? "批准并续跑"
                            : "确认发送"}
                      </button>
                    </div>
                  </>
                ) : (
                  <div className="proto-b-readonly-view">
                    <div className="proto-receipt-grid">
                      {focusedProposal.diffLines.map((row) => (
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
                    <div className="proto-receipt-meta">
                      <span>{getDecisionLabel(focusedProposal.decision)}</span>
                      {focusedProposal.decidedBy && <span>{focusedProposal.decidedBy}</span>}
                      {focusedProposal.auditEventId && <span>审计事件：{focusedProposal.auditEventId}</span>}
                      {focusedProposal.decisionNote && <span>备注：{focusedProposal.decisionNote}</span>}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        <div className="ws-composer-wrap proto-composer-clear-switcher" style={{ paddingTop: 8 }}>
          <div className="ws-composer-pill">
            <textarea
              className="ws-composer-input"
              rows={1}
              readOnly
              placeholder="输入追问或补充说明（原型演示，不发送后端请求）…"
            />
            <button type="button" className="ws-send-circle" disabled aria-label="发送指令">
              <ArrowUp size={16} />
            </button>
          </div>
        </div>
      </div>
    </main>
  );
}
