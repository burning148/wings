---
status: accepted
---

# 确立三端演进期 domain_ledger 共享事实增量、跨场景联动边界与单一运营专员写治理（演进 ADR-0008 / 0012 / 0013）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 自包含闭环、[ADR-0008](./0008-platform-core-and-vertical-workitem-plugins.md) 四层单向依赖拓扑、[ADR-0013](./0013-settlement-reconciliation-vertical-and-deep-workitem-plugin-seam.md) 提纯 `domain_ledger`（迁出 `WorkItem` 实表且绝不新增第 4 类重型内部单据）以及 [ADR-0018](./0018-three-tier-identity-zero-trust-external-agents-and-cross-portal-handoff.md) 外向权威台账零直写与单一 `运营专员（Operator）` 收拢的前提下，围绕 3 个 B/C 端旗舰场景确立克制、精准的共享事实模型增量与跨场景事实一致性契约：

1. **共享事实层（`domain_ledger`）vs 垂直实表（`verticals/*`）严格分治（2 进 `domain_ledger` + 2 留 `verticals/*`）**：
   - **归入 `domain_ledger`（仅新增 2 张共享事实表）**：
     1. **`备案用工模板（DemandTemplate）`**（`demand_templates`）：承载 B 端零风险自助备案或 `合规预审单（ComplianceReview）` 审裁生效的轻量合规用工岗位规格基准，供旗舰 2 复发单确定性表单、非标拆解历史参考、法规更新轻量复核扫描及内部工作空间跨包复用。未通过合规校验的临时拆解草案停留在 `外部服务会话（ExternalThread）` 或 `合规预审单`，严禁写入 `domain_ledger`。明确**不新建独立的“单次用工需求单（`JobOrder`）”台账，亦不在 `班次记录（ShiftRecord）` 上强绑模板外键**，避免滑向已被淘汰的 ATS/派单系统。
     2. **`关账预确认（BatchPreconfirmation）`**（`batch_preconfirmations`）：承载 `用工企业（Client）` 在关账前针对特定版本 `结算批次（SettlementBatch）` 提交的“账目无异议”只追加确认事实，跨旗舰 3 B 端门户、`ComplianceReview`、`结算异常核销单（SettlementReconciliation）` 与 `decide_settlement_batch` 共享，且外部确认不直接改写 `SettlementBatch` 主行。
   - **严格内聚于 `verticals/*`（零污染 `domain_ledger`）**：
     3. **`站点核认项（SiteVerification）`** → 归属 `verticals/tickets/models.py`（作为 `服务工单（Ticket）` 的强类型协作子表，类比 `ADR-0013` 的 `reconciliation_items`），仅承载派发至 `用工站点（Site）` 的脱敏协查请求与 B 端只追加一次性回执，绝不直接改写 `ShiftRecord`。
     4. **B 端异构对账差异锚点** → 不新建共享表，直接扩展 `verticals/settlement_reconciliations/models.py` 中的 `reconciliation_items`，补齐外部来源标记与 `附件提取片段（AttachmentExtract）` 单元格定位锚点。
   - **既有 7 张 `domain_ledger` 核心表的极简增量**：除落盘 [ADR-0012](./0012-domain-ledger-controlled-write-tools-and-approval-governance.md) 的 `version`/`updated_at`（4 表）与不可变 `台账调整记录（LedgerAdjustment）` 外，仅在 `SettlementBatch` 上新增可空 `closing_due_at`（关账截止时间，缺失时确定性回退 `period_end + 平台默认关账宽限天数`），支撑关账前轻量体检提醒；其余核心表零冗余加列（四流合一、在册员工重叠、地方最低工资与按月汇总 810 号令涉税预警均由既有台账事实与 `LedgerAdjustment` 确定性推导）。
2. **`备案用工模板（DemandTemplate）` 领域不变量与版本留史规则**：
   - **法域强绑 + 站点可选**：强制归属单一 `Client` 与单一城市/法域（`适用管辖区（ComplianceJurisdiction）`），`site_id` 可空（空表示该企业在同城各 `用工站点` 通用，指定则限定单店适用），确保最低工资与地方合规口径不跨法域错配。
   - **不可变版本链与法规变更「待复核」语义**：模板备案内容采用不可变快照留史（固化 `rule_set_version`、`content_sha256`、`source_compliance_review_id` 软引用与 `previous_template_id` 版本链），修订即生成新版本并标记旧版为 `superseded`，严禁原地覆盖历史备案条款；仅状态流转（`active` / `needs_review` / `superseded` / `archived`）受乐观锁 `version` 保护。
   - **法规更新不误伤历史履约（`ADR-0021` 细化企业自停与专员建议版采纳）**：当 `合规规则（ComplianceRule）` 更新经确定性粗筛命中存量 `active` 模板时，系统将其标记为 `needs_review`（待复核）并向 B 端推送轻量复核提醒——阻断未经复核的盲目复发单，但**绝不自动强行作废，亦不影响已排班或已履约的历史班次与结算**；命中严重违法红线时由内部 `运营专员（Operator）` 通过受控写工具 `archive_demand_template` 人工停用下架（`archived`）。同时按 [ADR-0021](./0021-b-side-nonstandard-demand-compliance-copilot-and-anti-greenwashing.md)，允许 B 端 `企业主联系人` 通过确定性按钮自主停用归档不再复用的本企业模板（不经 LLM 写工具、保留历史并自动消除待复核提醒）；若内部 `合规预审单` 需修改企业薪资/岗位条款方可放行，专员产出绑定 7 天有效期与法规版本的修改建议版退回 B 端一键采纳生效，不单方面静默改写企业条款。
3. **`关账预确认（BatchPreconfirmation）` 权限、有效期与跨场景争议联动契约**：
   - **全覆盖权限签署边界**：多站点 `SettlementBatch` 的关账预确认仅允许 `企业主联系人` 或站点授权覆盖该批次全部涉及站点的 `企业联系人账号（ClientContactAccount）` 提交；单店 `站点核认员` 不可越权确认跨站点结算批次。
   - **只追加留痕、自动失效与放行前撤回**：每条 `BatchPreconfirmation` 只追加不可篡改，锚定提交时刻的 `settlement_batch_version`、`total_amount_cny` 与四流核验快照摘要。若在内部正式放行前发生考勤更正或调账导致批次版本变更或新增 `LedgerAdjustment`，原预确认自动判定为 `stale`（失效留痕不删除）；在批次正式放行或结清前，允许 B 端通过发起新差异清单（转入 `SettlementReconciliation`）主动覆盖作废旧预确认；一旦内部正式放行或置为 `settled`，则锁定不可由 B 端单方撤回，后续纠偏统一走事后 `LedgerAdjustment`。
   - **对内部 `decide_settlement_batch` 为软信号强警示，不设硬 `DENY`**：`get_settlement_batch_audit` 与 `PreflightEvaluator` 明确透出 `client_preconfirmation_status`（`none | fresh | stale`）及变更警示，但硬 `DENY` 红线继续严格守在「四流合一完整 + `在册员工目录（ClientEmployeeDirectory）` 零在册员工重叠 + 非 `settled`」，保障内部直审、紧急特批与既有 Phase 1/2 离线 Eval 100% 兼容。
   - **跨场景未决考勤争议联动（零破坏 DAG 守卫）**：B 端关账体检与预确认校验必须感知当前 `SettlementBatch` 覆盖范围内尚在处置中的 `服务工单（Ticket）` / `站点核认项（SiteVerification）` 脱敏计数——存在未决争议时，**阻断 B 端提交“零差异无异议预确认”**（引导先完成站点核认或转入核销），但不阻塞内部 `运营专员` 在明确知情下人工放行（后续争议结案自动走事后 `LedgerAdjustment` 补差）。架构上严禁 `domain_ledger` 或 `verticals/settlement_reconciliations` 反向/横向导入 `verticals/tickets`，统一通过 `platform` 只读查询接口（如 `BatchOpenDisputeCounter` Protocol）在 `api` 组合根注入适配器实现。
4. **受控写工具克制扩编（6 → 8）与单一 `运营专员（Operator）` 治理映射（细化 `ADR-0012` 与 `ADR-0018`）**：
   - **仅新增 2 个单一职责模板治理写工具（全量 `REQUIRE_APPROVAL`、零 `AUTO_ALLOW`）**：
     - `publish_demand_template`：开放给 `INTERNAL_STAFF` 与绑定 `ComplianceReview` 的 `SYSTEM_PIPELINE`（审裁通过时挂载 `ActionProposal` 与 `ComplianceReview` 同事务原子落盘/升版，前置 `PreflightEvaluator` 校验 `ComplianceJurisdiction` 覆盖、地方最低工资与零硬拦截红线；注：B 端零红线零告警自助备案继续走 `ADR-0018` 确定性 HTTP 接口，不经 LLM 写工具）；
     - `archive_demand_template`：仅开放给 `INTERNAL_STAFF`，用于内部专员人工停用违规或过期存量模板。
     - 旗舰 1 与旗舰 3 的内部台账改写 100% 复用 `ADR-0012` 既有 6 个受控写工具，零新增其他台账写工具。
   - **单一 `Operator` 一步闭环审批门槛映射**：原 `ADR-0012` 中用于触发“专员 → 风控审核员”二级路由的高影响阈值（`correct_shift_record` 增幅 `> 4h` / 总工时 `> 16h` / 倒签 `> 7` 天、`adjust_payout_item` `|delta| > ¥500` / 已 `paid` 补差 / 新增扣款、`decide_settlement_batch`、`reverse_ledger_adjustment`、修改 `risk_tier`）彻底取消岗位转交，统一映射为 **「底层细粒度 `PermissionCode` 校验 + 审批卡 `high_impact_flags` 高影响警示标识 + 高影响项必填审批说明（`decision_note`）」**：默认内置 `运营专员（Operator）` 持有全部业务权限码可在统一扁平收件箱内一岗一步闭环；同时保留底层 `PermissionCode` 卡口供大型组织借 `ADR-0017` 自定义角色零代码拆岗；所有硬 `DENY` 红线（`|delta| > ¥5,000`、`net_amount_cny < 0`、已 `settled` 改写、四流合一断裂与在册员工重叠）100% 维持不变。
   - **证据引证与只读工具对齐**：在 `EvidenceSourceType` 中补齐 `DEMAND_TEMPLATE`、`BATCH_PRECONFIRMATION` 与 `SITE_VERIFICATION`（与 `ADR-0012` 的 `LEDGER_ADJUSTMENT`、`ADR-0015` 的 `ATTACHMENT_EXTRACT` 协同），新增只读查询工具统一沿用 `ScopedLedgerQuery` 与不可逆脱敏封套。

## Considered Options

- **将 `站点核认项（SiteVerification）` 放入 `domain_ledger` 以便 `SettlementReconciliation` 直接查表**：虽省去一次组合根只读接口注入，但会使 `domain_ledger` 反向耦合 `Ticket` 状态机与跨端协作流程子单，破坏 `ADR-0008` 与 `ADR-0013` 提纯后的清晰分层，否决。
- **为旗舰 2 新增独立的“单次用工需求单（`JobOrder`）”台账并绑定 `ShiftRecord`**：派单匹配、抢单与排班已被明确划出范围，`ShiftRecord` 已自带固化时薪与倍率；增建 `JobOrder` 会将轻量合规陪跑拉向重型 ATS/派单系统，否决。
- **将 `BatchPreconfirmation` 设为 `decide_settlement_batch` 放行的硬 `DENY` 前置条件**：会阻断内部直审与紧急特批场景，且破坏既有 Phase 1/2 离线 Eval 兼容性；改为软信号 + 过期强警示，硬 `DENY` 严守法定红线，否决硬阻塞。
- **法规更新命中存量 `DemandTemplate` 时自动强制停用，或原地覆写模板内容**：自动一刀切停用易因轻微口径修订或粗筛误报中断企业正常经营，原地覆写则毁灭劳资争议溯源证据；改为不可变版本链 + 标 `needs_review` 阻断盲目复发但不影响历史履约，否决。
- **在 B 端关账体检中完全忽略批次内未决的 C 端考勤争议**：会导致 B 端一边存在未核认考勤纠纷一边提交“零差异无异议预确认”，制造账实错配与对账返工，否决。

## Consequences

- **领域词汇表与既有 ADR 同步对齐**：已在根目录 [GLOSSARY.md](../../GLOSSARY.md) 正式沉淀 `备案用工模板（DemandTemplate）`、`站点核认项（SiteVerification）`、`关账预确认（BatchPreconfirmation）` 并补齐 `在册员工目录（ClientEmployeeDirectory）`；同步在 `ADR-0012` 与 `ADR-0013` 补充演进注记。
- **数据库与平台接缝后续实施清单**：后续 `/to-spec` 需包含 Alembic 迁移（`demand_templates`、`batch_preconfirmations`、`settlement_batches.closing_due_at`、`verticals/tickets` 的 `site_verifications` 及 `reconciliation_items` 来源/单元格锚点列）、`publish_demand_template` / `archive_demand_template` 工具与 `PreflightEvaluator`、审批卡 `high_impact_flags` + 必填 `decision_note`、以及组合根注入的 `BatchOpenDisputeCounter` 只读接缝（同步补充 `test_architecture_dag.py` 守护）。
- **解除下游旗舰建模阻塞**：本决策直接解除旗舰 2（B 端非标需求拆解与防假外包合规陪跑）与旗舰 3（B 端关账异构对账陪跑与四流合一涉税体检）的依赖阻塞，并与跨端异步编排工单共同支撑旗舰 1 深度建模。
