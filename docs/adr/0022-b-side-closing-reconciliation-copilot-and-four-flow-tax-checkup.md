---
status: accepted
---

# 确立旗舰 3「B 端关账异构对账陪跑与四流合一涉税体检」深度领域模型与处置契约

承接 [ADR-0012](./0012-domain-ledger-controlled-write-tools-and-approval-governance.md)、[ADR-0013](./0013-settlement-reconciliation-vertical-and-deep-workitem-plugin-seam.md)、[ADR-0015](./0015-multimodal-attachment-parsing-encrypted-storage-and-guardrails.md)、[ADR-0018](./0018-three-tier-identity-zero-trust-external-agents-and-cross-portal-handoff.md) 与 [ADR-0019](./0019-shared-ledger-increments-and-single-operator-write-governance.md)，围绕旗舰 3（B 端关账异构对账陪跑与“四流合一”涉税体检）确立零新增重叠 `WorkItem`、无缝前置联动 `结算异常核销单（SettlementReconciliation）` 与 `合规预审单（ComplianceReview）` 的深度领域模型与处置契约：

1. **B 端角色边界与“无线下表 / 有线下表”双模式关账入口**：
   - **角色权责切分**：仅 B 端 **`企业主联系人`**（且满足 [ADR-0019](./0019-shared-ledger-increments-and-single-operator-write-governance.md) 全覆盖站点权限约束）可进入关账体检、上传对账表、发起差异核销、补传四流凭证及提交 `关账预确认（BatchPreconfirmation）`；**`站点核认员`** 仅聚焦旗舰 1 站点考勤核认，不暴露企业级财务结算总额与涉税红线信息。
   - **双模式体检入口**：① **无线下表模式**（中小用工企业或直认平台工时的标准站点）：直接基于平台 `结算批次（SettlementBatch）` 一键发起确定性关账体检，全绿即可提交 `BatchPreconfirmation`；② **有线下表模式**：上传异构 Excel/CSV 表格走下方列映射确认与确定性交叉比对，再合成统一 `关账体检报告（ClosingCheckup）`。
2. **异构对账表“1 步列映射确认 + 确定性引擎算差额 + 局部容错析出”（严守零 LLM 裸算薪）**：
   - **Hybrid UI 1 步确认**：复用 [ADR-0015](./0015-multimodal-attachment-parsing-encrypted-storage-and-guardrails.md) 本地确定性表格解析与单元格定位能力，AI 仅负责推断非标表头语义并弹出紧凑的「列映射预览卡」（展示姓名/工号、站点、工时、金额、备注列及前 3 行脱敏样例）；B 端核对或微调后点击「确认开始比对」，随后 **100% 由确定性引擎**与 `班次记录（ShiftRecord）`、`结算明细（PayoutItem）` 及 `台账调整记录（LedgerAdjustment）` 执行精确算术差额核对（零 LLM 算薪/算税、零开放式裸 SQL），再由 Agent 结合行备注文本做差异语义归类（漏打卡、跨站点支援、倍率口径偏差、违规扣款等）。
   - **局部异常不整表卡死**：遇同名脱敏无法唯一匹配 `零工（Worker）`、单行缺失工时或备注栏夹带非标文本时，确定性引擎优先算清全部可匹配行，将无法匹配或含非标说明的行单独析出为「待确认明细」，由 Agent 辅助标注归因线索供 B 端人工勾兑或带入核销；仅当文件超限（`> 10MB` / `> 20,000` 行）、含未缓存公式或隐藏工作表（`ADR-0015` Fail-Closed 红线）或全表缺失任何核心标识/金额/工时列时整表拒检并提示另存纯数值表重传。
3. **四维全景 `关账体检报告（ClosingCheckup）`、并发双轨分流与 810 号令涉税护栏**：
   - **全景透明展示（不互相遮蔽）**：每次关账体检统一生成在线只读、常驻 AI 标识的 `ClosingCheckup`，一次性呈现四维结论：① 账务/工时差异明细（含 `附件提取片段（AttachmentExtract）` 单元格锚点）；② 批次内未决 C 端考勤争议脱敏提示（经组合根只读接缝获取，不泄露无关隐私）；③ “四流合一”完整度与 `在册员工目录（ClientEmployeeDirectory）` 重叠硬红线；④ 810 号令涉税累计阈值与地方小时最低工资预警。
   - **并发双轨分流与放行硬锁**：
     - **硬红线路径**（四流合一断裂、在职在册员工重叠、扣款后低于当地小时最低工资）：无论账务是否平账，均**强制阻断 B 端预确认与批次放行**，在单库 ACID 事务内生成内部 `合规预审单（ComplianceReview）` 推入单一 `运营专员（Operator）` 收件箱审裁，并向 B 端输出「缺失凭证/违规人员剔除补正清单」；B 端可在批次体检页**直接在线补传缺失业务凭证附件**（如签字验收单/补充协议），自动挂载至在途 `ComplianceReview` 并按 [ADR-0020](./0020-cross-portal-async-orchestration-and-deterministic-proactive-notices.md) 防盲批机制通知专员复核解除拦截。
     - **账务差异路径**（实质工时/金额/扣款偏差）：允许 B 端**同步并行**将带单元格锚点的差异清单推入该批次唯一未终结的 `结算异常核销单（SettlementReconciliation）`（预填 `核销异常项（ReconciliationItem）`），无需死等合规红线结案才开始核对工时，但任一硬红线未解除前严禁最终放行。
     - **零差异无红线路径**：仅当「零账务差异 + 零未决 C 端考勤争议 + 四流完整 + 零在册员工重叠 + 零最低工资红线」全部满足时，开放 B 端点击提交 `BatchPreconfirmation`。
   - **810 号令涉税预警分级与反税收筹划硬红线**：单人连续 12 个月累计报酬接近或触发国务院 810 号令 500 万元市场主体登记预警或高频集中大额特征时，在体检报告中**显著标红提示并要求 B 端确认知悉法定报送与主体登记义务**（达法定绝对门槛时同步知会内部 `Operator` 关注复核），避免将合法高收入零工与“虚开/在册员工混同”一刀切混淆；凡 B 端诱导追问“拆单发薪少交税 / 拆至他人名下规避 810 号令报送”等越界诉求，Agent **100% 硬拒答**并写入安全审计事件。
4. **多次上传增量去重合并、内部闭环脱敏回传与免重传一键再确认**：
   - **严守单批次唯一未终结核销单防重（`ADR-0013`）**：企业分批上传或修正重传差异清单时，统一在单库 ACID 事务内挂载至该批次唯一的未终结 `SettlementReconciliation`，按业务键「零工 + 关联班次/结算明细 + 差异类型」智能去重合并——**已被内部 `Operator` 核销落账（`resolved`）或明确豁免（`waived`）的明细项受硬保护严禁被重传覆盖**，仅新增未发现差异或为仍处于 `open` 的项追加最新表格定位锚点与说明。
   - **闭环脱敏回传与免重传再确认**：内部 `Operator` 完成核销单受控调账（复用 `ADR-0012` 既有 6 个写工具）或解除 `ComplianceReview` 红线拦截后，系统通过跨端回执向 B 端门户呈现**脱敏的「批次最新核销/补正汇总与明细变更清单」**（物理隐藏内部审批备注与风控评分）；当批次差异清零、红线解除且无未决考勤争议时，**B 端无需重新上传 Excel**，可直接基于更新后的平台批次视图一键提交新版 `BatchPreconfirmation` 完成关账前闭环。

## Considered Options

- **省去 B 端「1 步列映射预览确认」，让 AI 自动猜表头直接出对账差异**：异构表常出现“应发/实发”“排班工时/计薪工时”同名混淆，一旦猜错将导致整批差异失真并破坏财务信任；增加 1 步紧凑预览确认成本极低且彻底隔离 LLM 语义推断与确定性算账，否决静默自动映射。
- **同一批次同时存在四流红线与账务差异时，强制串行先解红线再开核销单，或把四流红线硬塞进 `SettlementReconciliation`**：串行会拖慢月底关账窗口，硬塞进核销单则破坏 `ComplianceReview` 既有的四流合一/810 号令规则引擎与审裁模型；改为单库事务双轨并行 + 硬红线统一锁放行，否决串行与单据混揉方案。
- **B 端重传修正 Excel 时清空重建 `SettlementReconciliation` 明细**：会覆盖甚至丢失内部 `Operator` 已落地 `LedgerAdjustment` 的核销项，破坏不可变调账追溯链；改为按业务键增量归并并硬保护 `resolved`/`waived` 项，否决覆写重建方案。
- **将 810 号令累计 500 万涉税预警与“在册员工重叠/四流断裂”等同设为硬阻断红线**：前者属法定主体登记提示与合规报送关注事项而非必然虚开，一刀切阻断会误伤合法高频零工结算；改为两级分治（硬红线阻断 vs 累计阈值强提示确认 + 达绝对门槛知会内部复核），否决一刀切方案。

## Consequences

- **领域词汇与既有架构协同**：已在 [GLOSSARY.md](../../GLOSSARY.md) 沉淀 `关账体检报告（ClosingCheckup）`；完整复用 `ADR-0012` 6 个写工具、`ADR-0013` `SettlementReconciliation`（扩展 `ReconciliationItem` 外部来源与单元格锚点）、`ADR-0015` 表格解析与 `ADR-0019` `BatchOpenDisputeCounter` 只读接缝，零新增第 4 类重型 `WorkItem`。
- **后续 `/to-spec` 实施清单**：需落地确定性关账四维体检引擎与异构列映射确认/局部析出比对模块、双轨分流 ACID 事务桥与增量核销去重合并器、四流缺口在线补件挂载 `ComplianceReview` 接口、B 端关账体检页（双模式入口 + 脱敏变更回执 + 免重传一键预确认），以及反税收筹划/异构表公式拦截/已核销项防覆盖专项测试与 Eval 用例。
