---
status: accepted
---

# 选定结算异常核销单作为首个新增垂直 WorkItem 插件并深化平台插件接缝（演进 ADR-0008 与细化 ADR-0012）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 闭环、[ADR-0008](./0008-platform-core-and-vertical-workitem-plugins.md) 四层单向拓扑、[ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md) 纯只读 1 层并行子核查与串行多步审批续跑及 [ADR-0012](./0012-domain-ledger-controlled-write-tools-and-approval-governance.md) 首批 6 个受控台账写工具的基础上，正式选定**`结算异常核销单（SettlementReconciliation）`**作为首个新增垂直 `WorkItem` 插件，并同步实施全链路去硬编码与平台深模块接缝（Deep Module Seam）重构：

1. **首个新增垂直 `WorkItem` 与主子表强类型建模**：将`结算异常核销单（SettlementReconciliation）`与`核销异常项（ReconciliationItem）`沉淀至 `GLOSSARY.md`，并在 `verticals/settlement_reconciliations/models.py` 建立主单 `settlement_reconciliations` + 明细子表 `reconciliation_items`。主单强外键锚定单个 `settlement_batch_id`（同一`结算批次（SettlementBatch）`在任意时刻至多允许 1 张未终结核销单，由数据库部分唯一索引防重），子表强外键锚定 `worker_id`、`payout_item_id`、`shift_record_id`、异常分类（`payout_failed` / `hours_mismatch` / `deduction_dispute` / `amount_discrepancy`）、核销状态（`open` / `resolved` / `waived` / `escalated`）及落地后的 `ledger_adjustment_id` / `audit_event_id`。
2. **端到端处置契约与 `ADR-0011` / `ADR-0012` 协同规则**：
   - **接入与最小权限作用域**：由已认证`员工账号（StaffAccount）`发起并兼容 `IngestedEvent` 幂等建单入口（如 `POST /api/v1/events/settlement-reconciliations`）；自动研判流锁定在 `SUBJECT_SCOPED` 并按 `(settlement_batch_id, client_id)` 强绑定，防止备注污染引发跨批次/跨企业越权。
   - **工具边界与无外发交付策略**：新增 1 个确定性只读扫描工具 `scan_batch_reconciliation_anomalies`（对比批次下 `ShiftRecord`、`PayoutItem`、`LedgerAdjustment` 与 `Worker.bank_card_status` 产出结构化异常清单）；零新增破坏性写工具，100% 复用 `ADR-0012` 批次绑定子集（`correct_shift_record`、`adjust_payout_item`、`requeue_failed_payout` 及清零后按需 `decide_settlement_batch`）。交付策略声明为 `internal_ledger_only`，人工批准仅执行同事务受控台账写入、异常项状态推进与`审计事件（AuditEvent）`存证，**不自动发送`对外答复（OutboundMessage）`**。
   - **5 态状态机与多明细串行审批续跑（细化 `ADR-0012` 第 3 条）**：状态机为 `processing` → `pending_approval` → `partially_reconciled` → 终态 `reconciled` / `human_takeover`。`Ticket` 与 `ComplianceReview` 保持单轮至多 1 个 `ActionProposal`、`continue_reasoning_after_approval=False` 不变；`SettlementReconciliation` 每轮先按 `ADR-0011` 执行 1 层只读 `Send` 并行子核查（扇出 ≤ 8，局部失败 Fail-Closed），再在主图单步串行挂起审批（单轮串联上限 ≤ 3 步；每步批准即同事务落账并置对应 `ReconciliationItem=resolved`；若某步驳回按 `ADR-0011` 干净终结且不回滚前序已落账项，整单转 `partially_reconciled`；达 3 步上限后仍有 `open` 项亦平滑转入 `partially_reconciled`，由员工在 `WorkThread` 中通过对话指令发起下一轮续核或附必填原因显式豁免 `waived` 并留存 `AuditEvent`）。只要拟议任意台账写工具即 100% 强制人工审批（`assigned_role` 取单据基础风险岗位与工具 `PreflightEvaluator` 动态升档岗位的单调最大值）；仅当全量并行子核查 100% 成功无超时且确定性确认零异常、零改账需求时允许 `auto_closable=True` 自动以 `reconciled` 闭环。
3. **平台 `WorkItemPlugin` 深模块接缝（Deep Module Seam）与全链路去硬编码**：
   - **声明式描述符 `WorkItemDescriptor`**：每个插件声明不可变元数据（`work_item_type`、`aliases`、`display_name`、`thread_id_prefix`、`tool_tags`、`untrusted_delimiter`、`delivery_policy`、`supports_multistep_approval`、`terminal_statuses`、`intake_kind`）。移除数据库 `work_threads.category` 的二元 `CHECK` 约束，将 `platform/workspace/schemas.py`、`ag_ui_service.py`、`action_service.py`、`projection.py`、`view_state.py`、`hitl/service.py`、`agent_runtime/maintenance.py`、`prompts.py` 与 `builtin_tools.py` 中的 `Ticket` / `ComplianceReview` 字面量与闭集 `Literal` 全部替换为基于 `WorkItemRegistry` 描述符驱动。
   - **下沉 `WorkThreadAssembler` 与收窄插件接口**：将此前散落在各 800+ 行垂直插件中的公共平台表查询（`DispositionPlan`、`ApprovalRequest`、`AuditEventRecord`、`OutboundMessageRecord`、`WorkThreadMessage`）、生命周期归并、角色可见性过滤与通用审批卡装配统一下沉至 `platform/workspace` 深模块，插件仅实现纯领域窄钩子（`descriptor`、`list_domain_records`、`load_domain_snapshot`、`load_for_update`、`claim_turn_for_run`、`execute_turn`、`search_domain_matches`）。
   - **提纯 `WorkItemHandle`、`SubjectScope` 与通用 ACID 审批骨架**：移除 `WorkItemHandle` 中的 `verdict` 垂直泄漏属性，改以通用回调 `apply_resolution(outcome: WorkItemResolutionOutcome)` 落盘垂直状态；`WorkItemCommandContext` 将平铺主体字段收口为强类型 `SubjectScope` 值对象直通 `CallerTrustScope`；`platform/hitl/service.py` 移除 `if entity_type == "ComplianceReview"` 与无类型 `reconcile_action` 魔术字典，统一按“① 依 `delivery_policy` 决定是否写 `OutboundMessage` → ② 若挂载强类型 `ActionProposal` 则同事务调用 `ToolPolicyGate.execute_approved` → ③ 调用 `handle.apply_resolution(outcome)` → ④ 写双维 `AuditEvent`”的通用 ACID 事务骨架执行。
4. **彻底提纯 `domain_ledger` 并强化架构静态守卫**：允许大范围整体重构，将既有 `Ticket`、`TicketMessage`、`ComplianceReview` ORM 实表从 `domain_ledger/models.py` 彻底迁回 `verticals/tickets/models.py` 与 `verticals/compliance_reviews/models.py`，使 `domain_ledger` 100% 回归灵活用工共享事实主数据层；同步增强 `tests/test_architecture_dag.py`，静态守护 `platform/` 零具体 `WorkItem` 字面量硬编码、`domain_ledger/` 零 `WorkItem` 实表、`verticals/*` 零横向互导。
5. **后端通用投影与前端零垂直硬编码原语补齐**：在后端投影契约中补齐 2 个完全领域无关的通用卡片原语（对齐原型验证定案的方案 A 单栏内联交互）：① 以统一审裁卡片 `WorkspaceProposalView`（`mode: "outbound_reply" | "ledger_action" | "hybrid"`）取代旧 `DraftKind` 业务枚举，无外发文本框即可按 `ADR-0012` `editable_fields` 渲染纯台账动作改参审裁卡；② 新增通用结构化清单卡片 `WorkspaceTableCard`（列定义 + 行数据 + 通用语义状态徽章），供核销单展示批次内全部 `ReconciliationItem` 实时进度及未来多条目垂直场景复用，确保前端持续保持零垂直 `entity_type` 条件分支。

## Considered Options

- **选定“用工协议/合同合规审查单”作为首个新增垂直 `WorkItem`**：形态上与既有 B 端 `ComplianceReview`（单次文本提交 + 违规条目 + 改写 Diff + `verdict`）高度同构，容易退化为 `ComplianceReviewType` 新枚举而非真正压测插件契约；且强依赖尚未定案的多模态文档解析与混合检索工单，否决。
- **选定“站点考勤批量补录申诉单”**：与 `Ticket` 考勤异议边界重叠，且对跨班次/结算明细/批次闭环的压测纵深不如 `SettlementReconciliation` 完整，否决。
- **仅打最小去硬编码补丁，保留现有 9 方法插件接口且不迁出 `domain_ledger/models.py` 中的旧 `WorkItem` ORM**：虽短期改动量更小，但会导致每新增一个垂直插件继续复制 800+ 行平台样板查询、`domain_ledger` 职责持续混杂，背离 `ADR-0008` 与深模块设计原则，否决。
- **核销单采用单表 + `anomalies_json` JSONB 或赋予工作流全局 `INTERNAL_STAFF` 信任域**：前者丧失明细级外键与防重约束且不利于跨轮次多步审批追踪；后者扩大批次备注注入引发跨企业越权改账的爆炸半径，均否决。
- **核销单沿用每轮至多 1 个 `ActionProposal` 且不补前端通用表格/台账审裁原语**：多异常批次需反复人工重跑，且迫使无外发需求的核销单塞入回复文本框与平铺键值对，损害审裁体验，否决。

## Consequences

- **明确平台重构与首个新插件落地蓝图**：后续 `/to-spec` 需包含 Alembic 迁移（新建 `settlement_reconciliations`、`reconciliation_items` 及批次部分唯一防重索引，移除 `work_threads.category` 二元 `CHECK`）、`Ticket`/`ComplianceReview` ORM 迁回各自 `verticals/` 包、`WorkItemDescriptor` + `WorkThreadAssembler` + `SubjectScope` + 通用 HITL ACID 骨架重构、`tests/test_architecture_dag.py` 守卫增强、以及 `WorkspaceProposalView` / `WorkspaceTableCard` 前后端契约与 OpenAPI 同步生成。
- **平台具备真实第 N 插件零硬编码扩展能力**：完成本轮重构后，引入任意新垂直 `WorkItem`（无论是否面向外部发消息、是否单步或多步审裁、是否多明细清单）均只需新建自治 `verticals/<domain>/` 包并在组合根注册一次。

> **演进注记**：[ADR-0019](./0019-shared-ledger-increments-and-single-operator-write-governance.md) 延续本文提纯 `domain_ledger` 与零新增第 4 类重型 `WorkItem` 原则，明确将 `站点核认项（SiteVerification）` 内聚于 `verticals/tickets`，并直接在 `verticals/settlement_reconciliations` 的 `reconciliation_items` 扩展外部来源标记与 `附件提取片段（AttachmentExtract）` 单元格锚点；跨场景未决考勤争议统一通过 `platform` 只读接口（`BatchOpenDisputeCounter`）由 `api` 组合根注入，保持 `verticals/*` 零横向互导。[ADR-0022](./0022-b-side-closing-reconciliation-copilot-and-four-flow-tax-checkup.md) 进一步确立 B 端关账多次上传差异清单统一按业务键增量去重合并至该批次唯一未终结核销单，并硬保护已 `resolved`/`waived` 明细项。
