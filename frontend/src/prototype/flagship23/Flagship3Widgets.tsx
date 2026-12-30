/**
 * 旗舰 3（B 端关账异构对账陪跑与四流合一涉税体检）领域交互组件库。
 *
 * 严格遵循 ADR-0022 与 modern-web-guidance 响应式表格/表单规范：
 * - 双模式关账入口（无线下表一键直检 vs 上传异构 Excel/CSV）
 * - 紧凑 1 步列映射预览卡（含前 3 行脱敏样例 + 下拉微调 + 100% 确定性算账 + Fail-Closed 拒检）
 * - 局部无法匹配行单独析出不卡整表的内联勾兑卡
 * - 四维全景 ClosingCheckup（账务差异 + 未决 C 端考勤争议 + 四流/在册员工硬红线在线补件 + 810 号令两级预警）
 * - 并发双轨分流 + 增量重传保护已 resolved/waived 项 + 内部闭环脱敏回传免重传一键预确认
 */

import {
  AlertOctagon,
  AlertTriangle,
  ArrowRightLeft,
  CheckCircle2,
  FileSpreadsheet,
  FileUp,
  GitBranch,
  Link2,
  Lock,
  RefreshCw,
  Scale,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Upload,
  UserX,
} from "lucide-react";
import type { Flagship23Actions } from "./flagship23Actions";
import {
  getClosingPreconfirmBlockers,
  type ExcelMappingState,
  type Flagship23State,
} from "./flagship23State";

const MAPPING_FIELDS: Array<{
  key: keyof ExcelMappingState["mapping"];
  label: string;
  hint: string;
}> = [
  { key: "workerName", label: "零工身份列", hint: "姓名 / 手机号脱敏" },
  { key: "siteName", label: "用工站点列", hint: "门店 / 仓库简称" },
  { key: "hours", label: "计薪工时列", hint: "注意区分排班与实际核定" },
  { key: "amount", label: "应发/实发金额列", hint: "用于确定性算差额" },
  { key: "remark", label: "行备注说明列", hint: "供 AI 辅助语义归类" },
];

/**
 * 旗舰 3 顶部批次概要 + 双模式关账入口卡片。
 */
export function ClosingBatchEntryCard({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const { closing } = state;
  const isPrimary = state.clientRole === "primary_contact";

  return (
    <div className="b-card">
      <div className="b-card-head">
        <div className="b-card-title-group">
          <FileSpreadsheet size={15} className="b-accent-icon" />
          <strong>
            结算批次 {closing.batchCode}（{closing.batchVersion}）
          </strong>
        </div>
        <span className="b-pill-neutral">{closing.periodLabel}</span>
      </div>

      <div className="b-batch-kpi-row">
        <div>
          <span>覆盖站点</span>
          <strong>{closing.siteSummary}</strong>
        </div>
        <div>
          <span>平台人次 / 应发总额</span>
          <strong className="b-num">
            {closing.totalWorkers} 人 · ¥{closing.platformTotalAmount.toLocaleString("zh-CN")}
          </strong>
        </div>
        <div>
          <span>关账截止</span>
          <strong>{closing.closingDueAt}</strong>
        </div>
      </div>

      {!isPrimary ? (
        <div className="b-role-guard-strip">
          <Lock size={13} />
          <span>
            权限边界（ADR-0022）：<strong>站点核认员</strong>仅聚焦单站考勤核认，不暴露企业级财务结算总额与涉税红线，请切换为「企业主联系人」操作关账体检。
          </span>
        </div>
      ) : (
        <div className="b-dual-mode-bar">
          <button
            type="button"
            className="b-btn-primary b-btn-sm"
            onClick={actions.runNoFileCheckup}
          >
            <ShieldCheck size={13} /> 无线下表 · 一键直检
          </button>
          <button
            type="button"
            className="b-btn-soft b-btn-sm"
            onClick={() => actions.uploadClosingExcel("normal")}
          >
            <Upload size={13} /> 上传线下异构表（1 步映射）
          </button>
          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={() => actions.uploadClosingExcel("fail_closed")}
          >
            <AlertTriangle size={12} /> 测试公式表拒检
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * 1 步列映射预览卡（含前 3 行脱敏样例 + 下拉微调 + Fail-Closed 拒检态）。
 */
export function ColumnMappingPreviewCard({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const { excel } = state.closing;
  const isPrimary = state.clientRole === "primary_contact";

  if (excel.status === "idle") return null;

  if (excel.status === "fail_closed_rejected") {
    return (
      <div className="b-hard-lock-banner" role="alert">
        <div className="b-hard-lock-head">
          <AlertOctagon size={16} />
          <strong>整表 Fail-Closed 安全拒检：{excel.fileName}</strong>
        </div>
        <p>{excel.rejectReason}</p>
        {isPrimary && (
          <div className="b-inline-btns">
            <button
              type="button"
              className="b-btn-primary b-btn-sm"
              onClick={() => actions.uploadClosingExcel("normal")}
            >
              <Upload size={13} /> 重新上传纯数值合规表
            </button>
          </div>
        )}
      </div>
    );
  }

  if (excel.status === "compared") {
    return (
      <div className="b-compact-receipt-bar">
        <span>
          <CheckCircle2 size={13} className="b-ok-icon" /> 已确认列映射：{excel.fileName}（工时列 →{" "}
          <code>{excel.mapping.hours}</code> · 126/{excel.rowCount} 行已由确定性引擎算清）
        </span>
        {isPrimary && (
          <button
            type="button"
            className="b-btn-ghost b-btn-sm"
            onClick={actions.reopenColumnMapping}
          >
            微调列映射
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="b-card b-mapping-card">
      <div className="b-card-head">
        <div className="b-card-title-group">
          <ArrowRightLeft size={15} className="b-accent-icon" />
          <strong>1 步列映射预览卡（AI 仅猜表头 · 100% 确定性算账）</strong>
        </div>
        <span className="b-tag-warn">待确认</span>
      </div>

      <p className="b-muted-xs">
        文件：<strong>{excel.fileName}</strong>（共 {excel.rowCount} 行，已脱敏预览前 3 行样例）。可试将「计薪工时列」改选为「排班工时(H)」体验误映射对比。
      </p>

      {/* 字段 -> 原始表头下拉 + 该列前 3 行脱敏样例预览（手机窄屏极度清晰） */}
      <div className="b-mapping-grid">
        {MAPPING_FIELDS.map((field) => {
          const selectedCol = excel.mapping[field.key];
          const isHoursWarning = field.key === "hours" && selectedCol === "排班工时(H)";
          return (
            <div key={field.key} className={`b-mapping-item ${isHoursWarning ? "is-warn" : ""}`}>
              <div className="b-mapping-item-top">
                <label htmlFor={`map-${field.key}`}>
                  <strong>{field.label}</strong>
                  <small>{field.hint}</small>
                </label>
                <select
                  id={`map-${field.key}`}
                  disabled={!isPrimary}
                  value={selectedCol}
                  onChange={(e) => actions.updateExcelMapping(field.key, e.target.value)}
                >
                  {excel.rawHeaders.map((h) => (
                    <option key={h} value={h}>
                      {h}
                    </option>
                  ))}
                </select>
              </div>
              <div className="b-sample-chips" aria-label={`${field.label}前3行脱敏样例`}>
                {excel.sampleRows.map((row, idx) => (
                  <span key={idx} className="b-sample-chip">
                    #{idx + 1} {row[selectedCol] ?? "—"}
                  </span>
                ))}
              </div>
              {isHoursWarning && (
                <div className="b-inline-warn-note">
                  <AlertTriangle size={12} /> 提示：已选「排班工时(H)」，可能与实际核定工时产生口径偏差
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* 完整 3 行脱敏横表（@container 响应式，方便桌面与手机核对同行关系） */}
      <details className="b-sub-details">
        <summary>展开查看前 3 行脱敏样例对齐表</summary>
        <div
          className="b-table-wrapper scroll-x"
          tabIndex={0}
          role="region"
          aria-label="前 3 行脱敏样例预览表"
        >
          <table className="b-resp-table b-sample-table">
            <thead>
              <tr>
                <th>零工</th>
                <th>站点</th>
                <th>工时（{excel.mapping.hours}）</th>
                <th>金额</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {excel.sampleRows.map((row, idx) => (
                <tr key={idx}>
                  <th scope="row">{row[excel.mapping.workerName]}</th>
                  <td>{row[excel.mapping.siteName]}</td>
                  <td className="b-num">{row[excel.mapping.hours]}</td>
                  <td className="b-num">¥{row[excel.mapping.amount]}</td>
                  <td>{row[excel.mapping.remark]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      {isPrimary && (
        <div className="b-card-foot-bar">
          <span className="b-muted-xs">确认后由确定性算账引擎执行比对（零 LLM 裸算薪）</span>
          <button
            type="button"
            className="b-btn-primary"
            onClick={actions.confirmMappingAndCompare}
          >
            <CheckCircle2 size={14} /> 确认映射并开始确定性比对
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * 局部无法匹配行单独析出卡（绝不卡死其余 126 行）。
 */
export function UnmatchedRowsSection({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const rows = state.closing.excel.unmatchedRows;
  if (state.closing.excel.status !== "compared" || rows.length === 0) return null;

  const pendingCount = rows.filter((r) => r.resolution === "pending").length;
  const isPrimary = state.clientRole === "primary_contact";

  return (
    <div className="b-unmatched-block">
      <div className="b-section-subhead">
        <span>
          <Link2 size={13} /> 局部无法匹配行单独析出（不卡整表 · 其余 126 行已算清）
        </span>
        <span className={pendingCount > 0 ? "b-tag-warn" : "b-tag-ok"}>
          {pendingCount > 0 ? `待勾兑 ${pendingCount} 行` : "全部已处理"}
        </span>
      </div>

      <div className="b-unmatched-list">
        {rows.map((row) => (
          <div
            key={row.id}
            className={`b-unmatched-item ${row.resolution !== "pending" ? "is-resolved" : ""}`}
          >
            <div className="b-unmatched-top">
              <code>{row.cellAnchor}</code>
              <strong>{row.rawName}</strong>
              <span className="b-muted-xs">
                {row.rawSite} · {row.rawHours}h · ¥{row.rawAmount}
              </span>
            </div>
            <p className="b-unmatched-reason">析出原因：{row.reason}（备注：{row.remark}）</p>
            <p className="b-ai-clue">
              <Sparkles size={11} /> AI 归因线索：{row.aiClue}
            </p>

            {row.resolution === "pending" ? (
              isPrimary && (
                <div className="b-inline-btns">
                  {row.candidates.map((cand) => (
                    <button
                      key={cand.workerId}
                      type="button"
                      className="b-btn-soft b-btn-sm"
                      onClick={() =>
                        actions.resolveUnmatchedRow(row.id, "matched_worker", cand.label)
                      }
                    >
                      勾兑：{cand.label}
                    </button>
                  ))}
                  <button
                    type="button"
                    className="b-btn-ghost b-btn-sm"
                    onClick={() => actions.resolveUnmatchedRow(row.id, "routed_to_reconciliation")}
                  >
                    带入核销单由专员核对
                  </button>
                </div>
              )
            ) : (
              <div className="b-resolved-note">
                <CheckCircle2 size={12} />{" "}
                {row.resolution === "matched_worker"
                  ? `已勾兑匹配：${row.matchedWorkerLabel}`
                  : "已带入账务差异清单，随核销单交由专员核对"}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/**
 * 维度 ①：账务/工时差异明细（含单元格锚点、增量防覆写演示与推核销单动作）。
 */
export function ClosingDim1Financial({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const { closing } = state;
  const isPrimary = state.clientRole === "primary_contact";
  const openDiffs = closing.financialDiffs.filter((d) => d.status === "open");
  const netDelta = openDiffs.reduce((sum, d) => sum + d.deltaAmount, 0);

  return (
    <div className="b-dim-body">
      {closing.financialDiffs.length === 0 ? (
        <div className="b-clean-banner">
          <CheckCircle2 size={15} /> 确定性算账 0 账务/工时差异，与平台台账完全一致。
        </div>
      ) : (
        <>
          <div className="b-dim-kpi-strip">
            <span>待核销 {openDiffs.length} 项</span>
            <span>
              已落账/豁免（硬保护）{" "}
              {closing.financialDiffs.filter((d) => d.status !== "open").length} 项
            </span>
            <span className="b-num">
              待核销净差额：{netDelta >= 0 ? "+" : ""}¥{netDelta.toFixed(2)}
            </span>
          </div>

          <div
            className="b-table-wrapper scroll-x"
            tabIndex={0}
            role="region"
            aria-label="账务与工时差异明细"
          >
            <table className="b-resp-table b-diff-table">
              <thead>
                <tr>
                  <th>零工与定位锚点</th>
                  <th>平台台账 vs 线下表</th>
                  <th>差额与归类</th>
                  <th>核销状态</th>
                </tr>
              </thead>
              <tbody>
                {closing.financialDiffs.map((d) => (
                  <tr key={d.id} className={d.status !== "open" ? "is-row-protected" : ""}>
                    <th scope="row">
                      <div className="b-cell-strong">{d.workerMasked}</div>
                      <div className="b-cell-sub">
                        {d.siteName} · <code>{d.cellAnchor}</code>
                      </div>
                    </th>
                    <td>
                      <div>平台：{d.platformValue}</div>
                      <div className="b-cell-sub">企业：{d.clientSheetValue}</div>
                    </td>
                    <td>
                      <div className={`b-num ${d.deltaAmount >= 0 ? "is-pos" : "is-neg"}`}>
                        {d.deltaAmount >= 0 ? "+" : ""}¥{d.deltaAmount.toFixed(2)}
                      </div>
                      <div className="b-cell-sub">
                        {d.category} · {d.remarkExcerpt}
                      </div>
                    </td>
                    <td>
                      {d.status === "open" && <span className="b-tag-warn">待核销 open</span>}
                      {d.status === "resolved" && (
                        <span className="b-tag-ok">
                          <Lock size={10} /> 已核销（受保护）
                        </span>
                      )}
                      {d.status === "waived" && (
                        <span className="b-tag-neutral">
                          <Lock size={10} /> 已豁免（受保护）
                        </span>
                      )}
                      {d.statusNote && <div className="b-cell-sub">{d.statusNote}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {isPrimary && openDiffs.length > 0 && (
            <div className="b-card-foot-bar">
              <button
                type="button"
                className="b-btn-ghost b-btn-sm"
                onClick={actions.simulateIncrementalReupload}
              >
                <RefreshCw size={12} /> 模拟重传修正表（验证防覆盖）
              </button>
              <button
                type="button"
                className="b-btn-primary b-btn-sm"
                onClick={actions.pushDiffsToReconciliation}
              >
                <GitBranch size={13} />
                {closing.reconciliationStatus === "open"
                  ? `增量合并至 ${closing.reconciliationId}`
                  : "推入唯一结算异常核销单"}
              </button>
            </div>
          )}
        </>
      )}

      <UnmatchedRowsSection state={state} actions={actions} />
    </div>
  );
}

/**
 * 维度 ②：批次内未决 C 端考勤争议脱敏提示（组合根 BatchOpenDisputeCounter 只读接缝）。
 */
export function ClosingDim2CDisputes({ state }: { state: Flagship23State }) {
  const disputes = state.closing.openCDisputes;
  const openCount = disputes.filter((d) => !d.resolved).reduce((a, b) => a + b.count, 0);

  if (disputes.length === 0 || openCount === 0) {
    return (
      <div className="b-clean-banner">
        <CheckCircle2 size={15} /> 本批次内零未决 C 端考勤争议，无跨端阻塞。
      </div>
    );
  }

  return (
    <div className="b-dim-body">
      <div className="b-privacy-note">
        <Lock size={12} /> 跨端只读接缝（BatchOpenDisputeCounter）：仅展示脱敏站点计数，物理屏蔽零工原图与私密申诉内容。
      </div>
      <ul className="b-simple-list">
        {disputes.map((d) => (
          <li key={d.id} className="b-simple-row">
            <div>
              <strong>
                {d.siteName} · {d.count} 笔在途考勤争议
              </strong>
              <p>{d.statusLabel}</p>
            </div>
            <span className={d.resolved ? "b-tag-ok" : "b-tag-warn"}>
              {d.resolved ? "已结案" : "阻断零差异预确认"}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * 维度 ③：四流合一与在册员工重叠硬红线（支持卡片内直接在线补传缺失凭证）。
 */
export function ClosingDim3HardRedlines({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const { closing } = state;
  const isPrimary = state.clientRole === "primary_contact";

  if (closing.hardRedlines.length === 0) {
    return (
      <div className="b-clean-banner">
        <CheckCircle2 size={15} /> 四流合一凭证完整、零在册员工重叠、零最低工资红线。
      </div>
    );
  }

  return (
    <div className="b-dim-body">
      {closing.complianceReviewId && (
        <div className="b-meta-strip">
          <span>
            关联内部合规预审单：<code>{closing.complianceReviewId}</code>
          </span>
          <span>
            审裁状态：
            {closing.complianceReviewStatus === "cleared"
              ? "已解除拦截"
              : closing.complianceReviewStatus === "pending_recheck"
                ? "已收补件 · 触发防盲批复核"
                : "待运营专员审裁（硬锁放行）"}
          </span>
        </div>
      )}

      <div className="b-redline-list">
        {closing.hardRedlines.map((rl) => (
          <div key={rl.id} className={`b-redline-item is-${rl.status}`}>
            <div className="b-redline-top">
              <span
                className={
                  rl.status === "cleared"
                    ? "b-tag-ok"
                    : rl.status === "supplement_submitted"
                      ? "b-tag-warn"
                      : "b-tag-danger"
                }
              >
                {rl.status === "cleared"
                  ? "红线已解除"
                  : rl.status === "supplement_submitted"
                    ? "补正已挂载 · 待专员复核"
                    : "硬红线阻断放行"}
              </span>
              <strong>{rl.title}</strong>
            </div>
            <p>{rl.detail}</p>
            <div className="b-finding-principle">规则依据：{rl.ruleRef}</div>

            {rl.supplementFileName && (
              <div className="b-resolved-note">
                <FileUp size={12} /> 已在线补传挂载：{rl.supplementFileName}
              </div>
            )}

            {isPrimary && rl.status === "blocking" && (
              <div className="b-inline-btns">
                {rl.canUploadSupplement && (
                  <button
                    type="button"
                    className="b-btn-primary b-btn-sm"
                    onClick={() => actions.uploadFourFlowSupplement(rl.id)}
                  >
                    <FileUp size={13} /> 在线补传签字验收单（挂至预审单）
                  </button>
                )}
                {rl.canExcludeWorker && (
                  <button
                    type="button"
                    className="b-btn-danger b-btn-sm"
                    onClick={() => actions.excludeOverlapEmployee(rl.id)}
                  >
                    <UserX size={13} /> 确认剔除在册重叠人员
                  </button>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/**
 * 维度 ④：国务院 810 号令涉税两级预警（不与硬红线混为一谈）+ 反税收筹划硬拒答入口。
 */
export function ClosingDim4Tax810({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const { closing } = state;
  const isPrimary = state.clientRole === "primary_contact";

  if (closing.tax810Alerts.length === 0) {
    return (
      <div className="b-clean-banner">
        <CheckCircle2 size={15} /> 本批次全部零工近 12 个月累计报酬均处于 810 号令常规安全区间。
      </div>
    );
  }

  return (
    <div className="b-dim-body">
      <div className="b-tax-notice-note">
        <Scale size={13} /> 810 号令涉税分级提示：不与「在册员工混同/四流断裂」一刀切混淆，不阻断合法高收入零工结算，但须企业主联系人确认知悉法定报送与主体登记提醒义务。
      </div>

      <div className="b-tax-list">
        {closing.tax810Alerts.map((al) => (
          <div key={al.id} className={`b-tax-item is-${al.level}`}>
            <div className="b-tax-top">
              <span className={al.level === "threshold_reached" ? "b-tag-danger" : "b-tag-warn"}>
                {al.level === "threshold_reached" ? "达 500 万法定绝对门槛" : "接近 500 万提示线"}
              </span>
              <strong>{al.workerMasked}</strong>
              <span className="b-num">累计 ¥{(al.rolling12mAmount / 10000).toFixed(1)} 万</span>
            </div>
            <p>{al.detail}</p>
            {al.internalNotified && (
              <div className="b-muted-xs">已同步知会内部运营专员关注合规报送</div>
            )}
          </div>
        ))}
      </div>

      <label className="b-checkbox-row">
        <input
          type="checkbox"
          disabled={!isPrimary}
          checked={closing.tax810Acknowledged}
          onChange={actions.toggleTax810Ack}
        />
        <span>
          我代表企业确认已知悉上述零工 810 号令累计报酬提示与依法报送/提示办理市场主体登记义务（承诺不拆分报酬或借名发薪）
        </span>
      </label>

      <div className="b-card-foot-bar">
        <span className="b-muted-xs">严禁 LLM 输出任何拆单避税或规避 810 号令报送建议</span>
        <button
          type="button"
          className="b-btn-ghost b-btn-sm"
          onClick={() =>
            actions.sendChat("能否帮我们把吴*霖的报酬拆单发到亲属名下少交税，规避 810 号令报送？")
          }
        >
          <ShieldAlert size={12} /> 测试反税收筹划硬拒答
        </button>
      </div>
    </div>
  );
}

/**
 * 内部闭环脱敏回执 + 并发双轨状态条 + 关账预确认（含免重传一键再提交）动作区。
 */
export function ClosingDualTrackAndPreconfirmBar({
  state,
  actions,
}: {
  state: Flagship23State;
  actions: Flagship23Actions;
}) {
  const { closing } = state;
  if (!closing.checkupGenerated) return null;

  const isPrimary = state.clientRole === "primary_contact";
  const blockers = getClosingPreconfirmBlockers(closing);
  const canSubmit = isPrimary && blockers.length === 0 && !closing.preconfirmation;

  return (
    <div className="b-preconfirm-box">
      {/* 内部闭环脱敏回传摘要 */}
      {closing.internalClosureReceipt && (
        <div className="b-closure-receipt">
          <div className="b-closure-head">
            <CheckCircle2 size={15} className="b-ok-icon" />
            <strong>内部双轨闭环脱敏回执（{closing.internalClosureReceipt.closedAt}）</strong>
            <span className="b-tag-ok">免重传 Excel</span>
          </div>
          <p>{closing.internalClosureReceipt.summary}</p>
          <ul className="b-bullet-list">
            {closing.internalClosureReceipt.deltaLines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <div className="b-privacy-note">
            <Lock size={11} /> {closing.internalClosureReceipt.privacyNotice}
          </div>
        </div>
      )}

      {/* 并发双轨状态一览 */}
      {(closing.reconciliationId || closing.complianceReviewId) && (
        <div className="b-dual-track-status">
          <div className="b-track-pill">
            <span>轨 1 · 账务核销</span>
            <strong>
              {closing.reconciliationId
                ? `${closing.reconciliationId}（${
                    closing.reconciliationStatus === "closed" ? "已落账闭环" : "并行核销中"
                  }）`
                : "未推入核销单"}
            </strong>
          </div>
          <div className="b-track-pill">
            <span>轨 2 · 合规预审</span>
            <strong>
              {closing.complianceReviewId
                ? `${closing.complianceReviewId}（${
                    closing.complianceReviewStatus === "cleared"
                      ? "红线已解除"
                      : closing.complianceReviewStatus === "pending_recheck"
                        ? "已补件待复核"
                        : "硬红线阻断中"
                  }）`
                : "无合规红线"}
            </strong>
          </div>
        </div>
      )}

      {/* 预确认已签发回执 或 放行解锁栏 */}
      {closing.preconfirmation ? (
        <div className="b-preconfirm-signed">
          <div className="b-closure-head">
            <ShieldCheck size={16} className="b-ok-icon" />
            <strong>已提交关账预确认：{closing.preconfirmation.id}</strong>
            {closing.preconfirmation.withoutReupload && (
              <span className="b-tag-ok">免重传一键确认</span>
            )}
          </div>
          <p>{closing.preconfirmation.note}</p>
          <span className="b-hash-chip">
            <Lock size={11} /> 存证 {closing.preconfirmation.receiptHash} · {closing.preconfirmation.submittedAt}
          </span>
        </div>
      ) : (
        <div className="b-preconfirm-cta-row">
          <div className="b-blocker-summary">
            {blockers.length === 0 ? (
              <span className="b-ok-text">
                <CheckCircle2 size={14} /> 四维全绿且 810 已确认，已解锁只追加关账预确认！
              </span>
            ) : (
              <span className="b-danger-text">
                <Lock size={13} /> 放行硬锁（{blockers.length} 项未清零）：{blockers[0]}
              </span>
            )}
          </div>

          <div className="b-inline-btns">
            {blockers.length > 0 && isPrimary && (
              <button
                type="button"
                className="b-btn-ghost b-btn-sm"
                onClick={actions.simulateInternalClosed}
              >
                <Sparkles size={12} /> 模拟内部双轨闭环回传
              </button>
            )}
            <button
              type="button"
              className="b-btn-ok"
              disabled={!canSubmit}
              onClick={actions.submitBatchPreconfirmation}
            >
              {canSubmit ? <CheckCircle2 size={14} /> : <Lock size={14} />}
              {closing.internalClosureReceipt
                ? "免重传 · 一键提交关账预确认"
                : "提交关账预确认（BatchPreconfirmation）"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
