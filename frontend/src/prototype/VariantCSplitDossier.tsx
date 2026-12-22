/**
 * 方案 C（对话主栏 + 按需展开右侧处置卷宗）：
 * 左侧保持极其清爽的对话主叙事流（含可点击定位到右侧卷宗的轻胶囊）；
 * 右侧 390px 处置卷宗默认可一键收起（证明简单单主体会话无需右栏），
 * 内部设 3 个页签：计划与并行核查（2×2 卡片矩阵）、多步审批链（全链路一屏纵览）、去重证据引证。
 */

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  ArrowUpRight,
  Check,
  CheckCircle2,
  Clock,
  FileSearch,
  GitBranch,
  Loader2,
  PanelRightClose,
  PanelRightOpen,
  PencilLine,
  ShieldAlert,
  Sparkles,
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
  type PrototypeActions,
  type PrototypeState,
} from "./multistepHitlData";

interface VariantCProps {
  state: PrototypeState;
  actions: PrototypeActions;
  onOpenMobileSidebar: () => void;
}

type DossierTab = "plan" | "approvals" | "evidence";

export function VariantCSplitDossier({
  state,
  actions,
  onOpenMobileSidebar,
}: VariantCProps) {
  const [dossierOpen, setDossierOpen] = useState(true);
  const [activeTab, setActiveTab] = useState<DossierTab>("approvals");
  const [editingStep, setEditingStep] = useState<1 | 3 | null>(null);
  const [liHoursDraft, setLiHoursDraft] = useState(String(state.step1Params.liHours));
  const [reason1Draft, setReason1Draft] = useState(
    "结合冷链仓交接记录，扣除 1 小时非计薪跨夜休整",
  );
  const [replyDraft, setReplyDraft] = useState(state.step3Params.replyMessage);
  const [rejectStepTarget, setRejectStepTarget] = useState<1 | 2 | 3 | null>(null);
  const [rejectReason, setRejectReason] = useState(
    "用工企业暂未确认补贴预算，先保留已补录工时，暂停调账",
  );

  const planSteps = derivePlanSteps(state);
  const subVerifiers = deriveSubVerifiers(state);
  const evidences = deriveEvidences(state);
  const proposals = deriveProposals(state);

  const doneBranchCount = subVerifiers.filter((b) => b.status === "done").length;
  const timeoutBranchCount = subVerifiers.filter((b) => b.status === "timeout").length;
  const liSavedHours = state.step1Saved?.liHours ?? state.step1Params.liHours;

  useEffect(() => {
    if (state.phase === "planning_running") {
      setActiveTab("plan");
    } else {
      setActiveTab("approvals");
    }
    setEditingStep(null);
    setRejectStepTarget(null);
  }, [state.phase]);

  const jumpToDossier = (tab: DossierTab) => {
    setActiveTab(tab);
    setDossierOpen(true);
  };

  const parsedLiHours = Number.parseFloat(liHoursDraft);
  const previewLiHours = Number.isFinite(parsedLiHours)
    ? Math.max(8, Math.min(12, parsedLiHours))
    : state.step1Params.liHours;

  return (
    <main className="ws-main proto-main-c" data-testid="proto-variant-c">
      <div className="ws-mobile-bar">
        <button type="button" className="ws-ghost-pill" onClick={onOpenMobileSidebar}>
          工作会话列表 (2)
        </button>
        <span className="ws-mobile-title">青浦冷链仓夜班补差</span>
        <button
          type="button"
          className="ws-ghost-pill"
          style={{ marginLeft: "auto" }}
          onClick={() => setDossierOpen((prev) => !prev)}
        >
          {dossierOpen ? "隐藏卷宗" : "处置卷宗"}
        </button>
      </div>

      <div className={`proto-c-split ${dossierOpen ? "has-dossier" : ""}`}>
        {/* 左侧纯净对话主栏 */}
        <div className="proto-c-chat-pane">
          <div className="proto-c-chat-topbar">
            <div className="proto-c-topbar-left">
              <span className={`ws-status-tag tone-${state.phase === "completed" ? "low" : state.phase === "rejected_midway" || state.phase === "stale_conflict" ? "medium" : "high"}`}>
                {getPhaseBadgeText(state)}
              </span>
              <span className="proto-muted" style={{ fontSize: 12.5 }}>
                TK-20261119-084
              </span>
            </div>
            <button
              type="button"
              className="proto-btn-ghost"
              onClick={() => setDossierOpen((prev) => !prev)}
            >
              {dossierOpen ? (
                <>
                  <PanelRightClose size={14} />
                  收起处置卷宗
                </>
              ) : (
                <>
                  <PanelRightOpen size={14} />
                  展开处置卷宗（{evidences.length} 引证）
                </>
              )}
            </button>
          </div>

          <div className="ws-stream scroll-y" style={{ paddingTop: 24 }}>
            <div className="ws-column">
              <header className="ws-thread-head">
                <h1>青浦冷链仓 3 名零工夜班津贴与漏打卡补差处置</h1>
              </header>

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

                  {/* 精炼可点击定位胶囊 */}
                  <div className="proto-c-jump-chips">
                    <button
                      type="button"
                      className={`proto-c-jump-chip ${timeoutBranchCount > 0 ? "is-warn" : ""}`}
                      onClick={() => jumpToDossier("plan")}
                    >
                      {state.phase === "planning_running" ? (
                        <Loader2 size={12} className="ws-trace-spinner" />
                      ) : timeoutBranchCount > 0 ? (
                        <AlertTriangle size={12} />
                      ) : (
                        <CheckCircle2 size={12} />
                      )}
                      <span>
                        4 路并行核查（{doneBranchCount} 成功{timeoutBranchCount > 0 ? `，${timeoutBranchCount} 超时` : ""}）
                      </span>
                      <ArrowUpRight size={12} />
                    </button>
                    <button
                      type="button"
                      className="proto-c-jump-chip"
                      onClick={() => jumpToDossier("evidence")}
                    >
                      <FileSearch size={12} />
                      <span>{evidences.length} 条去重证据引证</span>
                      <ArrowUpRight size={12} />
                    </button>
                  </div>

                  <div className="ws-msg-body">
                    {state.phase === "planning_running"
                      ? "正在右侧卷宗实时更新 4 路只读子核查进度，请稍候…"
                      : state.simulatePartialTimeout
                        ? "已查明张伟、李娜存在漏签退并给出工时补录建议。因王强的用工站点门禁接口拉取超时，已按 Fail-Closed 兜底转为人工复核。请在右侧「多步审批链」逐项审裁，对话区将同步记录每轮续跑依据。"
                        : "4 路核查全部完成，王强无异常；张伟与李娜需按「补录工时 → 结算调账 → 对外答复」在右侧逐项审裁。"}
                  </div>
                </div>

                {state.decisions[1].decision !== "pending" && state.decisions[1].decision !== "upcoming" && (
                  <div className="ws-msg is-ai">
                    <div className="ws-msg-author">
                      <span>Wings 助手 · 自动续跑</span>
                      <small>16:46</small>
                    </div>
                    <div className="ws-msg-body">
                      已收到第 1 步审批结论（{getDecisionLabel(state.decisions[1].decision)}），
                      {state.decisions[1].editedByHuman && (
                        <>已强锚定人工改定工时 <strong>李娜 {liSavedHours.toFixed(1)}h</strong>。</>
                      )}
                      重算结果：张伟 +¥186.00，李娜 +¥{calcLiAdjustment(liSavedHours).toFixed(2)}，已推送至右侧审批链第 2 步。
                    </div>
                  </div>
                )}

                {state.phase === "rejected_midway" && (
                  <div className="proto-terminal-banner is-warn">
                    <XCircle size={15} />
                    <div>
                      <strong>第 2 步已驳回终结</strong>
                      <p>前序第 1 步已落库工时与审计事件完整保留，未执行任何自动回滚。</p>
                    </div>
                  </div>
                )}

                {state.phase === "stale_conflict" && (
                  <div className="proto-terminal-banner is-danger">
                    <AlertTriangle size={15} />
                    <div>
                      <strong>第 2 步检测到陈旧状态冲突，已确定性拒执</strong>
                      <p>{proposals[1]!.staleConflictReason}</p>
                    </div>
                  </div>
                )}

                {["awaiting_step_3", "completed"].includes(state.phase) && (
                  <div className="ws-msg is-ai">
                    <div className="ws-msg-author">
                      <span>Wings 助手 · 自动续跑</span>
                      <small>16:47</small>
                    </div>
                    <div className="ws-msg-body">
                      结算差额调账已提交，正式对外答复草稿已就绪，请在右侧完成最后一步审裁并存证发出。
                    </div>
                  </div>
                )}

                {state.phase === "completed" && (
                  <div className="ws-sys-notice">
                    <Check size={14} />
                    <span>3 步串行审批链已全部闭环，审计事件均已归档。</span>
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="ws-composer-wrap proto-composer-clear-switcher">
            <div className="ws-composer-pill">
              <textarea
                className="ws-composer-input"
                rows={1}
                readOnly
                placeholder="结合右侧卷宗继续追问或下达新指令（原型演示）…"
              />
              <button type="button" className="ws-send-circle" disabled aria-label="发送指令">
                <ArrowUp size={16} />
              </button>
            </div>
          </div>
        </div>

        {/* 右侧处置卷宗面板（390px，按需展开） */}
        {dossierOpen && (
          <aside className="proto-c-dossier" aria-label="处置卷宗">
            <div className="proto-c-tabs" role="tablist" aria-label="卷宗页签">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "plan"}
                className={activeTab === "plan" ? "is-active" : ""}
                onClick={() => setActiveTab("plan")}
              >
                核查进度
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "approvals"}
                className={activeTab === "approvals" ? "is-active" : ""}
                onClick={() => setActiveTab("approvals")}
              >
                审批链 (3)
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "evidence"}
                className={activeTab === "evidence" ? "is-active" : ""}
                onClick={() => setActiveTab("evidence")}
              >
                引证 ({evidences.length})
              </button>
            </div>

            <div className="proto-c-dossier-body scroll-y">
              {/* 页签 1：计划与 2×2 并行子核查矩阵 */}
              {activeTab === "plan" && (
                <div className="proto-c-tab-panel">
                  <div className="proto-section-kicker">显式调查计划（支持动态 Replan）</div>
                  <div className="proto-c-plan-list">
                    {planSteps.map((step) => (
                      <div key={step.id} className={`proto-a-plan-row is-${step.status}`}>
                        <span className="proto-plan-dot">
                          {step.status === "done" ? <Check size={11} /> : step.order}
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

                  <div className="proto-section-kicker" style={{ marginTop: 16 }}>
                    1 层纯只读并行子核查（2×2 矩阵）
                  </div>
                  <div className="proto-c-matrix">
                    {subVerifiers.map((branch) => (
                      <div key={branch.id} className={`proto-c-matrix-card is-${branch.status}`}>
                        <div className="proto-b-lane-top">
                          <strong>{branch.target}</strong>
                          <span className={`proto-mini-status is-${branch.status}`}>
                            {branch.status === "done"
                              ? "完成"
                              : branch.status === "timeout"
                                ? "超时"
                                : "运行中"}
                          </span>
                        </div>
                        <p>{branch.finding}</p>
                        {branch.errorNote && (
                          <div className="proto-branch-err">{branch.errorNote}</div>
                        )}
                        <div className="proto-b-lane-foot">
                          <span>{branch.durationSec.toFixed(1)}s</span>
                          <span>{branch.citationCount} 引证</span>
                        </div>
                      </div>
                    ))}
                  </div>

                  {state.simulatePartialTimeout && (
                    <div className="proto-fail-closed-banner" style={{ marginTop: 12 }}>
                      <ShieldAlert size={14} />
                      <span>王强分支超时，已标注未核查范围并禁止自动放行。</span>
                    </div>
                  )}
                </div>
              )}

              {/* 页签 2：多步审批链全链路一屏纵览 */}
              {activeTab === "approvals" && (
                <div className="proto-c-tab-panel">
                  <div className="proto-c-chain">
                    {proposals.map((p) => {
                      const isPending = p.decision === "pending";
                      const isUpcoming = p.decision === "upcoming";
                      const isEditing = editingStep === p.step;

                      return (
                        <div
                          key={p.step}
                          className={`proto-c-chain-card is-${p.decision}`}
                        >
                          <div className="proto-c-chain-head">
                            <span className="proto-c-chain-step">第 {p.step} 步</span>
                            <strong>{p.title}</strong>
                            <span className={`proto-mini-status is-dec-${p.decision}`}>
                              {getDecisionLabel(p.decision)}
                            </span>
                          </div>

                          {isUpcoming ? (
                            <p className="proto-muted" style={{ margin: "6px 0 0", fontSize: 12.5 }}>
                              待前序步骤批准并自动续跑后生成最终参数。
                            </p>
                          ) : (
                            <>
                              <div className="proto-c-chain-diffs">
                                {p.diffLines.map((row) => (
                                  <div key={row.field} className="proto-receipt-row">
                                    <span className="proto-muted">{row.field}</span>
                                    <span className="proto-receipt-val">
                                      {row.original !== row.actual ? (
                                        <>
                                          <del>{row.original}</del> → <strong>{row.actual}</strong>
                                        </>
                                      ) : (
                                        <strong>{row.actual}</strong>
                                      )}
                                    </span>
                                  </div>
                                ))}
                              </div>

                              {isPending && p.step === 1 && isEditing && (
                                <div className="proto-inline-editor" style={{ marginTop: 8 }}>
                                  <div className="proto-field-row">
                                    <label>李娜工时（h）</label>
                                    <input
                                      type="number"
                                      step={0.5}
                                      min={8}
                                      max={12}
                                      value={liHoursDraft}
                                      onChange={(e) => setLiHoursDraft(e.target.value)}
                                    />
                                  </div>
                                  <span className="proto-preview-delta">
                                    联动差额：+¥{calcLiAdjustment(previewLiHours).toFixed(2)}
                                  </span>
                                  <div className="proto-field-row">
                                    <label>改参说明</label>
                                    <input
                                      type="text"
                                      value={reason1Draft}
                                      onChange={(e) => setReason1Draft(e.target.value)}
                                    />
                                  </div>
                                </div>
                              )}

                              {isPending && p.step === 3 && !isEditing && (
                                <pre className="proto-outbound-preview is-compact" style={{ marginTop: 8 }}>
                                  {buildDefaultStep3Message(liSavedHours, state.simulatePartialTimeout)}
                                </pre>
                              )}

                              {isPending && p.step === 3 && isEditing && (
                                <textarea
                                  className="proto-b-textarea"
                                  style={{ marginTop: 8 }}
                                  rows={4}
                                  value={replyDraft}
                                  onChange={(e) => setReplyDraft(e.target.value)}
                                />
                              )}

                              {isPending && rejectStepTarget === p.step && (
                                <div className="proto-reject-box" style={{ marginTop: 8 }}>
                                  <input
                                    type="text"
                                    value={rejectReason}
                                    onChange={(e) => setRejectReason(e.target.value)}
                                  />
                                  <div className="proto-reject-actions">
                                    <button type="button" className="proto-btn-ghost" onClick={() => setRejectStepTarget(null)}>
                                      取消
                                    </button>
                                    <button
                                      type="button"
                                      className="proto-btn-danger"
                                      onClick={() => {
                                        setRejectStepTarget(null);
                                        actions.rejectStep(p.step, rejectReason);
                                      }}
                                    >
                                      确认驳回
                                    </button>
                                  </div>
                                </div>
                              )}

                              {isPending ? (
                                <div className="proto-c-chain-foot">
                                  <span className="proto-muted" style={{ fontSize: 11.5 }}>
                                    <Clock size={11} style={{ verticalAlign: "-1px", marginRight: 3 }} />
                                    {p.ttlLabel}
                                  </span>
                                  <div className="proto-card-actions">
                                    {p.step === 2 && (
                                      <button
                                        type="button"
                                        className="proto-btn-ghost is-warn-text"
                                        onClick={() => actions.triggerStaleConflict(2)}
                                      >
                                        冲突
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      className="proto-btn-ghost"
                                      onClick={() => setRejectStepTarget(p.step)}
                                    >
                                      驳回
                                    </button>
                                    {(p.step === 1 || p.step === 3) && !isEditing && (
                                      <button
                                        type="button"
                                        className="proto-btn-secondary"
                                        onClick={() => {
                                          if (p.step === 1) {
                                            setLiHoursDraft(String(state.step1Params.liHours));
                                            setEditingStep(1);
                                          } else if (p.step === 3) {
                                            setReplyDraft(buildDefaultStep3Message(liSavedHours, state.simulatePartialTimeout));
                                            setEditingStep(3);
                                          }
                                        }}
                                      >
                                        <PencilLine size={12} />
                                        改参
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      className="proto-btn-primary"
                                      onClick={() => {
                                        if (p.step === 1 && isEditing) {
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
                                        } else if (p.step === 3 && isEditing) {
                                          setEditingStep(null);
                                          actions.approveStep(3, {
                                            edited: true,
                                            step3Params: {
                                              replyMessage: replyDraft,
                                              editReason: "卷宗微调文案",
                                            },
                                            note: "卷宗微调文案",
                                          });
                                        } else {
                                          actions.approveStep(p.step);
                                        }
                                      }}
                                    >
                                      {isEditing ? "保存批准" : p.continueReasoning ? "批准续跑" : "发送"}
                                    </button>
                                  </div>
                                </div>
                              ) : (
                                <div className="proto-receipt-meta" style={{ marginTop: 8 }}>
                                  {p.decidedAt && <span>{p.decidedAt}</span>}
                                  {p.auditEventId && <span>{p.auditEventId}</span>}
                                  {p.editedByHuman && (
                                    <span className="proto-tag is-cobalt">
                                      <Sparkles size={10} /> 已锚定
                                    </span>
                                  )}
                                </div>
                              )}
                            </>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* 页签 3：去重证据引证 */}
              {activeTab === "evidence" && (
                <div className="proto-c-tab-panel">
                  <div className="proto-section-kicker">
                    按 (来源类型, 记录编号) 去重 · 共 {evidences.length} 条
                  </div>
                  <div className="proto-c-evidence-list">
                    {evidences.map((ev) => (
                      <div key={ev.id} className="proto-c-ev-card">
                        <span className="ws-evidence-kicker">
                          {ev.sourceType} · {ev.refId}
                        </span>
                        <strong>{ev.title}</strong>
                        <p>{ev.detail}</p>
                        <small className="proto-muted">来源分支：{ev.fromBranch}</small>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </aside>
        )}
      </div>
    </main>
  );
}
