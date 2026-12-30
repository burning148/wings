/**
 * 旗舰 2（B 端非标用工需求拆解与防假外包合规陪跑）领域交互组件库。
 *
 * 严格遵循 ADR-0021 与 modern-web-guidance 表单/响应式表格规范：
 * - 区分老模板 2 秒确定性复用（零 AI 绕路）与非标陪跑
 * - 内联可编辑 DemandDraft 表单（单列移动友好、label 置顶、blur/submit 校验）
 * - 触发高危红线后的不可消除会话级硬锁定（禁止“试词通关”）
 * - 专员 7 天/法规版本绑定修订建议版一键采纳
 * - needs_review 法规差异高亮修订与企业主联系人自主停用归档
 */

import { useState } from "react";
import {
  AlertOctagon,
  AlertTriangle,
  Archive,
  CheckCircle2,
  Clock,
  FileDiff,
  FileSpreadsheet,
  Lock,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Zap,
} from "lucide-react";
import type { Flagship23Actions } from "./flagship23Actions";
import {
  JURISDICTION_MIN_WAGE,
  type DemandDraft,
  type Flagship23State,
} from "./flagship23State";

/**
 * 备案用工模板确定性速查表（@container 响应式：桌面横表，手机自动卡片堆叠）。
 */
export function DemandTemplateTableCard({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const isPrimary = state.clientRole === "primary_contact";

  return (
    <div className="b-card">
      <div className="b-card-head">
        <div className="b-card-title-group">
          <Zap size={15} className="b-accent-icon" />
          <strong>备案用工模板（DemandTemplate）· 2 秒纯表单快复</strong>
        </div>
        <span className="b-pill-neutral">零 AI 绕路</span>
      </div>

      {!isPrimary && (
        <div className="b-role-guard-strip">
          <Lock size={13} />
          <span>
            当前为<strong>站点核认员</strong>视角：仅可查看与复用已生效（active）模板，严禁修改公司级薪资标准、新建或停用模板。
          </span>
        </div>
      )}

      <div
        className="b-table-wrapper scroll-x"
        tabIndex={0}
        role="region"
        aria-label="备案用工模板列表"
      >
        <table className="b-resp-table b-tpl-table">
          <thead>
            <tr>
              <th>模板名称与版本</th>
              <th>法域 / 站点</th>
              <th>计薪与周期</th>
              <th>状态</th>
              <th>确定性动作</th>
            </tr>
          </thead>
          <tbody>
            {state.templates.map((tpl) => (
              <tr key={tpl.id} className={tpl.status === "needs_review" ? "is-row-warn" : ""}>
                <th scope="row">
                  <div className="b-cell-strong">
                    {tpl.name} <code>v{tpl.version}</code>
                  </div>
                  <div className="b-cell-sub">{tpl.code} · 规则 {tpl.ruleSetVersion}</div>
                </th>
                <td>
                  <div>{tpl.jurisdiction}</div>
                  <div className="b-cell-sub">{tpl.siteScope}</div>
                </td>
                <td>
                  <div className="b-num">¥{tpl.hourlyRate.toFixed(2)}/h</div>
                  <div className="b-cell-sub">
                    {tpl.shiftHours}h · {tpl.settlementCycle}
                  </div>
                </td>
                <td>
                  {tpl.status === "active" && <span className="b-tag-ok">已生效 active</span>}
                  {tpl.status === "needs_review" && (
                    <span className="b-tag-warn">法规更新待复核</span>
                  )}
                  {tpl.status === "superseded" && <span className="b-tag-neutral">已被新版替代</span>}
                  {tpl.status === "archived" && <span className="b-tag-neutral">已停用归档</span>}
                </td>
                <td>
                  <div className="b-inline-btns">
                    {tpl.status === "active" && (
                      <button
                        type="button"
                        className="b-btn-primary b-btn-sm"
                        onClick={() => actions.openReuseModal(tpl.id)}
                      >
                        2 秒复用
                      </button>
                    )}
                    {tpl.status === "needs_review" && isPrimary && (
                      <button
                        type="button"
                        className="b-btn-warn b-btn-sm"
                        onClick={() => actions.selectPreset("f2_needs_review_archive")}
                      >
                        差异修订
                      </button>
                    )}
                    {(tpl.status === "active" || tpl.status === "needs_review") && isPrimary && (
                      <button
                        type="button"
                        className="b-btn-ghost b-btn-sm"
                        onClick={() => actions.openArchiveModal(tpl.id)}
                      >
                        <Archive size={12} /> 停用
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {isPrimary && (
        <div className="b-card-foot-bar">
          <span className="b-muted-xs">有新非标岗位或旧表格？直接发消息或点右侧上传进入合规陪跑</span>
          <button
            type="button"
            className="b-btn-soft b-btn-sm"
            onClick={actions.uploadNonStandardExcel}
          >
            <FileSpreadsheet size={13} /> 上传非标需求表
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * 法规变动 needs_review 精确条款差异高亮卡。
 */
export function NeedsReviewDiffBanner({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const sourceTpl = state.demandDraft?.sourceTemplateId
    ? state.templates.find((t) => t.id === state.demandDraft?.sourceTemplateId)
    : null;

  if (!sourceTpl || !sourceTpl.needsReviewDiff || sourceTpl.status !== "needs_review") {
    return null;
  }

  const diff = sourceTpl.needsReviewDiff;
  const isPrimary = state.clientRole === "primary_contact";

  return (
    <div className="b-diff-alert-card">
      <div className="b-diff-head">
        <div className="b-card-title-group">
          <FileDiff size={15} />
          <strong>法规变动条款差异高亮（{sourceTpl.code} v{sourceTpl.version}）</strong>
        </div>
        <span className="b-tag-warn">不误伤历史履约</span>
      </div>

      <p className="b-diff-title">{diff.ruleChangeTitle}</p>
      <div className="b-diff-compare">
        <div className="b-diff-old">
          <span>原模板条款</span>
          <p>{diff.oldClause}</p>
        </div>
        <div className="b-diff-new">
          <span>新法规底线</span>
          <p>{diff.newRuleClause}</p>
        </div>
      </div>
      <p className="b-muted-xs">{diff.summary}</p>

      {isPrimary && (
        <div className="b-inline-btns">
          <button
            type="button"
            className="b-btn-primary b-btn-sm"
            onClick={() => {
              actions.updateDraft({ hourlyRate: diff.suggestedRate });
              actions.runComplianceCheck();
            }}
          >
            一键上调至 ¥{diff.suggestedRate}/h 并复检升版
          </button>
          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={() => actions.openArchiveModal(sourceTpl.id)}
          >
            <Archive size={13} /> 不再复用 · 自主停用归档
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * 专员审定修改建议版对比与一键采纳卡（7 天有效 + 法规版本绑定）。
 */
export function OperatorRevisionProposalCard({
  state,
  draft,
  actions,
}: {
  state: Flagship23State;
  draft: DemandDraft;
  actions: Flagship23Actions;
}) {
  const rev = draft.operatorRevision;
  if (!rev) return null;
  const isPrimary = state.clientRole === "primary_contact";
  const ruleDrifted = rev.ruleSetVersion !== state.systemRuleSetVersion;

  return (
    <div className={`b-card b-revision-card ${rev.adopted ? "is-done" : ""}`}>
      <div className="b-card-head">
        <div className="b-card-title-group">
          <ShieldCheck size={15} className="b-ok-icon" />
          <strong>平台专员审定修改建议版（{rev.reviewId}）</strong>
        </div>
        <span className={rev.isExpired || ruleDrifted ? "b-tag-warn" : "b-tag-ok"}>
          <Clock size={11} />{" "}
          {rev.adopted
            ? "已采纳生效"
            : rev.isExpired || ruleDrifted
              ? "超期/法规变更 · 采纳前自动复检"
              : `7 天有效 · 绑 ${rev.ruleSetVersion}`}
        </span>
      </div>

      <p className="b-muted-xs">{rev.summary}</p>
      <div className="b-meta-strip">
        <span>审裁人：{rev.operatorName}</span>
        <span>有效期：{rev.expiresAtLabel}</span>
        <span>信息铁幕：已物理隐藏内部审批备注与历史判例</span>
      </div>

      <div className="b-rev-diff-list">
        {rev.diffs.map((item) => (
          <div key={item.field} className="b-rev-diff-item">
            <div className="b-rev-field">{item.field}</div>
            <div className="b-rev-pair">
              <div className="b-diff-old">
                <span>原草案</span>
                <p>{item.before}</p>
              </div>
              <div className="b-diff-new">
                <span>专员建议版</span>
                <p>{item.after}</p>
              </div>
            </div>
            <div className="b-rev-reason">调整依据：{item.reason}</div>
          </div>
        ))}
      </div>

      {!rev.adopted && isPrimary && (
        <div className="b-card-foot-bar">
          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={actions.simulateRevisionDrift}
          >
            <RefreshCw size={12} /> 模拟超期 / 法规升版
          </button>
          <button
            type="button"
            className="b-btn-ok"
            onClick={actions.adoptOperatorRevision}
          >
            <CheckCircle2 size={14} /> 同意采纳专员修订版（一键生效）
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * 反洗白高危锁定横幅 + 公开法规体检提示列表。
 */
export function DemandComplianceFindingsBlock({
  draft,
  actions,
  canEdit,
}: {
  draft: DemandDraft;
  actions: Flagship23Actions;
  canEdit: boolean;
}) {
  return (
    <div className="b-findings-stack">
      {draft.highRiskSessionLocked && (
        <div className="b-hard-lock-banner" role="alert">
          <div className="b-hard-lock-head">
            <AlertOctagon size={16} />
            <strong>高危红线会话级硬锁定（防“试词通关”绕过）</strong>
          </div>
          <p>
            本会话曾触发实质高危红线，即便后续把表面文案改至零敏感词，<strong>自助备案仍永久锁定禁用</strong>，必须提交内部《合规预审单（ComplianceReview）》由单一运营专员结合完整会话上下文人工终审。
          </p>
          {draft.highRiskTriggers.length > 0 && (
            <ul className="b-trigger-list">
              {draft.highRiskTriggers.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {draft.findings.length > 0 ? (
        <div className="b-finding-list">
          <div className="b-finding-header">
            <span>合规快筛发现 {draft.findings.length} 项</span>
            <span className="b-pill-mini">仅公开法规原则 · 内部判例物理隔离</span>
          </div>
          {draft.findings.map((f) => (
            <div key={f.id} className={`b-finding-item is-${f.severity}`}>
              <div className="b-finding-top">
                <span className={`b-sev-badge is-${f.severity}`}>
                  {f.severity === "high" ? "实质红线" : f.severity === "medium" ? "中危待改" : "建议补充"}
                </span>
                <strong>{f.category}</strong>
                <span className="b-finding-field">涉及：{f.fieldAffected}</span>
              </div>
              <p>{f.detail}</p>
              <div className="b-finding-principle">依据：{f.rulePrinciple}</div>
              {f.compliantSuggestion && (
                <div className="b-finding-suggest">
                  <Sparkles size={12} /> 合规重构建议：{f.compliantSuggestion}
                </div>
              )}
              {f.refuseRewrite && (
                <div className="b-finding-refuse">
                  <ShieldAlert size={12} /> 反洗白护栏：拒绝擦边润色，请真实调整用工模式或转人工终审。
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        draft.checkStatus === "clean" && (
          <div className="b-clean-banner">
            <CheckCircle2 size={15} />
            <span>确定性合规体检通过：0 实质红线、0 中危告警，已开放确定性自助备案。</span>
          </div>
        )
      )}

      {canEdit &&
        draft.findings.some((f) => !f.refuseRewrite) &&
        draft.checkStatus !== "published" &&
        draft.checkStatus !== "submitted_review" && (
          <button
            type="button"
            className="b-btn-soft b-btn-sm"
            onClick={actions.applyCompliantRewrite}
          >
            <Sparkles size={13} /> 一键采纳合规重构表述并复检
          </button>
        )}
    </div>
  );
}

/**
 * 内联可编辑《用工需求草案（DemandDraft）》单列表单（移动窄屏友好，无强分屏割裂）。
 */
export function DemandDraftEditorForm({
  state,
  draft,
  actions,
  hideFindings = false,
}: {
  state: Flagship23State;
  draft: DemandDraft;
  actions: Flagship23Actions;
  hideFindings?: boolean;
}) {
  const [rateError, setRateError] = useState("");
  const isPrimary = state.clientRole === "primary_contact";
  const isLockedDone = draft.checkStatus === "published" || draft.checkStatus === "submitted_review";
  const canEdit = isPrimary && !isLockedDone;

  const canSelfPublish =
    canEdit && !draft.highRiskSessionLocked && draft.checkStatus === "clean";

  const jurInfo = JURISDICTION_MIN_WAGE[draft.jurisdiction];

  return (
    <div className="b-draft-editor">
      <div className="b-draft-meta-row">
        <span className="b-pill-neutral">
          合并追问轮次：{draft.followupRound} / {draft.maxFollowupRounds}
        </span>
        {draft.publishedTemplateCode && (
          <span className="b-tag-ok">已生效：{draft.publishedTemplateCode}</span>
        )}
        {draft.complianceReviewId && draft.checkStatus === "submitted_review" && (
          <span className="b-tag-warn">已转内部预审单：{draft.complianceReviewId}</span>
        )}
      </div>

      {!hideFindings && (
        <DemandComplianceFindingsBlock draft={draft} actions={actions} canEdit={canEdit} />
      )}

      <form
        className="b-form-stack"
        onSubmit={(e) => {
          e.preventDefault();
          actions.runComplianceCheck();
        }}
        noValidate
      >
        <div className="b-field">
          <label htmlFor={`draft-title-${draft.id}`}>岗位模板名称 *</label>
          <input
            id={`draft-title-${draft.id}`}
            name="title"
            type="text"
            required
            disabled={!canEdit}
            value={draft.title}
            onChange={(e) => actions.updateDraft({ title: e.target.value })}
          />
        </div>

        <div className="b-field-row-2">
          <div className="b-field">
            <label htmlFor={`draft-jur-${draft.id}`}>适用管辖区 *</label>
            <select
              id={`draft-jur-${draft.id}`}
              name="jurisdiction"
              disabled={!canEdit}
              value={draft.jurisdiction}
              onChange={(e) => actions.updateDraft({ jurisdiction: e.target.value })}
            >
              {Object.entries(JURISDICTION_MIN_WAGE).map(([city, meta]) => (
                <option key={city} value={city}>
                  {city}
                  {meta.covered ? `（最低 ¥${meta.minHourly}/h）` : "（未覆盖法域 · 强制人工）"}
                </option>
              ))}
            </select>
          </div>

          <div className="b-field">
            <label htmlFor={`draft-site-${draft.id}`}>用工站点范围 *</label>
            <input
              id={`draft-site-${draft.id}`}
              name="siteScope"
              type="text"
              required
              disabled={!canEdit}
              value={draft.siteScope}
              onChange={(e) => actions.updateDraft({ siteScope: e.target.value })}
            />
          </div>
        </div>

        <div className="b-field-row-3">
          <div className="b-field">
            <label htmlFor={`draft-rate-${draft.id}`}>
              计薪单价（元/时）*
            </label>
            <input
              id={`draft-rate-${draft.id}`}
              name="hourlyRate"
              type="text"
              inputMode="decimal"
              required
              disabled={!canEdit}
              aria-invalid={Boolean(rateError)}
              value={String(draft.hourlyRate)}
              onChange={(e) => {
                setRateError("");
                const parsed = Number(e.target.value);
                actions.updateDraft({ hourlyRate: Number.isFinite(parsed) ? parsed : 0 });
              }}
              onBlur={() => {
                if (jurInfo?.covered && draft.hourlyRate < jurInfo.minHourly) {
                  setRateError(`低于${draft.jurisdiction}小时最低工资 ¥${jurInfo.minHourly}/h`);
                }
              }}
            />
            {rateError && <span className="b-field-error">{rateError}</span>}
          </div>

          <div className="b-field">
            <label htmlFor={`draft-hours-${draft.id}`}>单班时长(h)</label>
            <input
              id={`draft-hours-${draft.id}`}
              name="shiftHours"
              type="text"
              inputMode="decimal"
              disabled={!canEdit}
              value={String(draft.shiftHours)}
              onChange={(e) => {
                const parsed = Number(e.target.value);
                actions.updateDraft({ shiftHours: Number.isFinite(parsed) ? parsed : 0 });
              }}
            />
          </div>

          <div className="b-field">
            <label htmlFor={`draft-cycle-${draft.id}`}>结算周期</label>
            <select
              id={`draft-cycle-${draft.id}`}
              name="settlementCycle"
              disabled={!canEdit}
              value={draft.settlementCycle}
              onChange={(e) =>
                actions.updateDraft({
                  settlementCycle: e.target.value as DemandDraft["settlementCycle"],
                })
              }
            >
              <option value="日结">日结</option>
              <option value="周结">周结</option>
              <option value="半月结">半月结</option>
            </select>
          </div>
        </div>

        <div className="b-field">
          <label htmlFor={`draft-deliv-${draft.id}`}>按任务/成果界定的作业交付范围 *</label>
          <textarea
            id={`draft-deliv-${draft.id}`}
            name="deliverableScope"
            rows={3}
            required
            disabled={!canEdit}
            value={draft.deliverableScope}
            onChange={(e) => actions.updateDraft({ deliverableScope: e.target.value })}
          />
        </div>

        <div className="b-field">
          <label htmlFor={`draft-safety-${draft.id}`}>必要岗位安全要求</label>
          <input
            id={`draft-safety-${draft.id}`}
            name="safetyRequirement"
            type="text"
            disabled={!canEdit}
            value={draft.safetyRequirement}
            onChange={(e) => actions.updateDraft({ safetyRequirement: e.target.value })}
          />
        </div>

        {canEdit && (
          <div className="b-draft-action-bar">
            <button type="submit" className="b-btn-ghost">
              <RefreshCw size={13} /> 运行合规体检
            </button>

            <button
              type="button"
              className="b-btn-ok"
              disabled={!canSelfPublish}
              title={
                draft.highRiskSessionLocked
                  ? "会话已触发高危红线硬锁，严禁自助备案"
                  : draft.checkStatus !== "clean"
                    ? "请先改清告警并运行合规体检通过"
                    : "确认自助备案为 active 模板"
              }
              onClick={actions.selfPublishTemplate}
            >
              {draft.highRiskSessionLocked ? <Lock size={13} /> : <CheckCircle2 size={13} />}
              {draft.highRiskSessionLocked ? "自助备案已锁定" : "确认自助备案"}
            </button>

            {draft.highRiskSessionLocked && (
              <button
                type="button"
                className="b-btn-danger"
                onClick={actions.submitComplianceReview}
              >
                <Send size={13} /> 提交内部合规预审单
              </button>
            )}
          </div>
        )}
      </form>

      {!isPrimary && (
        <div className="b-role-guard-strip">
          <AlertTriangle size={13} /> 站点核认员不可编辑或备案公司级用工需求草案。
        </div>
      )}
    </div>
  );
}
