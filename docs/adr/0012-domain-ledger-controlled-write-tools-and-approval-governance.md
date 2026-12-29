---
status: accepted
---

# 确立 domain_ledger 首批受控写工具目录、全量强审批策略与追加式冲正账本（细化 ADR-0009 与 ADR-0011）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 PostgreSQL ACID 事务闭环、[ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) 统一 `ToolRegistry` / `ToolPolicyGate` 与 [ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md) 单步串行多步审批续跑的前提下，正式确立第一批面向业务事实台账（`domain_ledger`）的受控写工具边界与确定性治理契约：

1. **首批 6 个单一职责写工具与作用域边界**：首批写能力严格收敛于 3 类核心履约/结算事实（`班次记录（ShiftRecord）`、`结算明细（PayoutItem）`、`结算批次（SettlementBatch）`）与 1 类轻量主体风险标注（`用工企业（Client）`），明确排除 `零工（Worker）` 强 PII 字段、`ClientEmployeeDirectory` 以及由规则版本治理专题统筹的`合规规则（ComplianceRule）`变更提案。采用**双域分层开放、严守主体强绑**：`SUBJECT_SCOPED` 流程仅允许在主体强绑子集上生成待审`拟议动作（ActionProposal）`（`服务工单（Ticket）` 绑定 `worker_id` 调用 `correct_shift_record`、`adjust_payout_item`、`requeue_failed_payout`；`合规预审单（ComplianceReview）` 绑定 `client_id` 调用 `decide_settlement_batch`）；`INTERNAL_STAFF` 拥有全部 6 个工具权限（另含 `update_client_compliance_profile` 与 `reverse_ledger_adjustment`）。
2. **全量强制人工审批（零 `AUTO_ALLOW`）与动态升档红线**：首批所有改写 `domain_ledger` 业务事实的写工具无论金额大小、无论调用方作用域，一律由确定性 `ToolPolicyGate` 判定为 `REQUIRE_APPROVAL`（零 `AUTO_ALLOW`）。各工具执行以下分级路由、改参白名单（`editable_fields`）与前置硬校验（违规直接 `DENY`）：
   - `correct_shift_record`：默认 `处置专员（CaseSpecialist）`；工时增幅 `> 4h`、更正后总工时 `> 16h` 或倒签 `> 7` 天自动升档 `风控审核员（ComplianceReviewer）`；所属 `SettlementBatch` 已 `settled` 时拒执；禁止修改 `hourly_rate_cny` 与主体 ID；`editable_fields` 限定为 `actual_clock_in_at`、`actual_clock_out_at`、`approved_hours`、`overtime_hours`、`attendance_status`、`reason`。
   - `adjust_payout_item`：默认 `CaseSpecialist`；`|delta_amount_cny| > 500` 元、针对已 `paid` 记录追加补差或新增扣款（负调账）自动升档 `ComplianceReviewer`；`|delta_amount_cny| > 5,000` 元直接 `DENY`（转人工接管）；未结清原地调账由后端公式确定性重算 `gross_amount_cny`/`net_amount_cny`（禁止 LLM 自由填净额），调账后 `net_amount_cny < 0` 拒执；`editable_fields` 限定为 `adjustment_type`、`delta_amount_cny`、`deduction_category`、`reason`。
   - `requeue_failed_payout`：固定 `CaseSpecialist`；仅当 `payout_status == 'failed'` 且 `Worker.bank_card_status == 'verified'` 时放行，严禁修改任何金额字段；`editable_fields` 仅 `reason`。
   - `decide_settlement_batch`：固定 `ComplianceReviewer`；已 `settled` 批次拒执；**放行（`approved`）强制核验“四流合一”完整（`contract_signed && fulfillment_records_complete && fund_flow_matched`）且 `ClientEmployeeDirectory` 零在册员工重叠**，缺一直接 `DENY`（人工改参将拦截改为放行同样强制复跑）；`editable_fields` 为 `decision`、`reason`。
   - `update_client_compliance_profile`（仅 `INTERNAL_STAFF`）：仅追加 `compliance_notes` 由 `CaseSpecialist` 审批，修改 `risk_tier`/`contract_status` 升档 `ComplianceReviewer`；禁止清空历史备注；`editable_fields` 为 `risk_tier`、`compliance_notes`、`reason`。
   - `reverse_ledger_adjustment`（仅 `INTERNAL_STAFF`）：固定 `ComplianceReviewer`；仅适用资金与工时事实变更（`LedgerAdjustment`、`PayoutItem`、`ShiftRecord`），要求目标原事件存在且尚未被冲正；`editable_fields` 仅 `reason`。
3. **单工具单表职责与跨表串联策略**：`correct_shift_record` 仅原子写 `ShiftRecord` 并返回确定性计算的 `suggested_payout_delta_cny` 参考值，绝不隐式跨表篡改 `PayoutItem`；仅在 `INTERNAL_STAFF` 的 `工作会话（WorkThread）` 中对 `correct_shift_record` 开启 `continue_reasoning_after_approval=True` 以串联发起第 2 步 `adjust_payout_item` 审批，其余 5 个工具及全部 `SUBJECT_SCOPED` 流程均保持 `continue_reasoning_after_approval=False`。在 `Ticket`/`ComplianceReview` 中，每轮至多在 `拟议处置方案（DispositionPlan）` 上挂载 1 个强类型 `ActionProposal`（取代无类型 `reconcile_action` JSON），`人工审批单（ApprovalRequest）` 的 `assigned_role` 取单据风险岗位与工具 `required_role` 的单调最大值，批准时在单一 PG ACID 事务内原子提交台账写入、`对外答复（OutboundMessage）`、单据流转与`审计事件（AuditEvent）`。
4. **状态分界不可变账本与事后冲正**：对未结清态记录允许受控原地更正；对已结清/已发薪态（`payout_status == 'paid'` 或 `batch_status == 'settled'`）硬锁死禁止原地篡改，统一通过新增不可变**`台账调整记录（LedgerAdjustment）`**承载补差、扣款更正或红字冲正，并要求既有只读查询工具统一回显关联 `LedgerAdjustment` 与调整后净额、同步纳入 `EvidenceSourceType` 支持 `证据引证（EvidenceCitation）` 核验。冲正曾原地更正的 `ShiftRecord`/`PayoutItem` 时，若仍未结清且版本连续无叠改则还原 `before` 快照并递增 `version`，若事后已结清或被叠改则严禁覆写原行，自动转为追加等额反向红字 `LedgerAdjustment`；`SettlementBatch` 与 `Client` 变更统一走正向工具纠偏，不走红字冲正。
5. **`ToolPolicyGate` 异步前置校验、乐观锁与双维存证**：为 `ShiftRecord`、`PayoutItem`、`SettlementBatch`、`Client` 补齐整型 `version` 乐观锁与 `updated_at` 列；在 `ToolSpec` 引入异步只读 `PreflightEvaluator(ctx, session, validated_args)`，提案前返回 `{decision, required_role, denial_reason, precondition_snapshot}`，并在 `execute_approved` 的同一 PG 事务内 `SELECT ... FOR UPDATE` 行锁后复跑同一评估器（杜绝双套逻辑与陈旧写覆盖）。业务写操作幂等键改以稳定 `proposal_id` 为锚（避免改参破坏 `args_digest`），并在 `ledger_adjustments` 上通过数据库唯一约束封死重复冲正；同事务落盘的 `AuditEvent` 主外键锚定被修改台账实体，并在 `payload` 中标准化记录触发工单/会话、`staff_account_id`、`actor_role`、`edited_by_human`、脱敏字段级 `diff`（`{before, after}`）及 `reversal_of_audit_event_id`。

## Considered Options

- **首批将 `ComplianceRule` 规则变更提案一并纳入 `domain_ledger` 写工具**：当前规则以 Git 版本化 YAML 为权威源且规则版本治理单列在独立决策工单中，过早混入会制造双真相源冲突，否决。
- **仅向 `INTERNAL_STAFF` 开放全部台账写工具，禁止 `SUBJECT_SCOPED` 生成待审写提案**：会导致处置专员/风控审核员在审完 `Ticket`/`ComplianceReview` 后仍需离开审批单手动改库抄单，割裂处置闭环；改为双域分层开放、强制主体绑定与强制挂起审批，兼顾效率与隔离红线，否决纯单域方案。
- **允许防御性冻结 `SettlementBatch` 或低额考勤补录走 `AUTO_ALLOW` 自动直通**：首批业务事实写操作直接触及薪酬与合规放行台账，坚持“凡改业务事实必经人审”可避免误冻与误补，未来有充分生产观测数据后再审慎评估局部豁免，暂否决。
- **全量事件溯源（未结清记录亦不改原行）或全量允许原地覆写历史已发薪行**：前者推翻现有 9 个只读工具与聚合模型成本过高，后者违背财务与劳资存证不可篡改底线；采用“未结清受控原地更正 + 已结清硬锁死追加 `LedgerAdjustment`”取得最优平衡，否决两极端方案。
- **`correct_shift_record` 在同事务隐式改写关联 `PayoutItem`**：在关联明细已 `paid` 或多班次聚合场景下会造成隐式改账、破坏审批金额透明度与单一职责；改为返回确定性参考差额并复用 `ADR-0011` 串联多步审批，否决隐式联动。

## Consequences

- **明确平台与台账层后续改造清单**：落地本决策需补充 Alembic 迁移（4 张台账表补 `version`/`updated_at`、新建 `ledger_adjustments` 表及防重冲正唯一约束）、升级 `ToolPolicyGate` 支持异步 `PreflightEvaluator` 与稳定 `proposal_id` 幂等键、统一 `DispositionPlan` 强类型 `ActionProposal` 取代 `reconcile_action`，以及扩展 9 个只读工具与 `EvidenceSourceType` 覆盖 `LedgerAdjustment`。
- **解除下游决策工单阻塞**：本决策直接为后续新增垂直 `WorkItem` 插件选型与契约校准、以及生产级权限/安全红队/成本与 Eval 闭环提供确定性写工具基线。

> **演进注记**：[ADR-0017](./0017-rbac-data-scope-permission-system-provider-resilience-and-coarse-budget.md) 将 `ToolPolicyGate` 与写工具审批门槛从硬编码角色名升级为标准 `Permission` 权限码 + `数据域范围（DataScope）` 双重校验，内置 `CaseSpecialist` 与 `ComplianceReviewer` 映射为默认预置权限包，兼容自定义角色。[ADR-0018](./0018-three-tier-identity-zero-trust-external-agents-and-cross-portal-handoff.md) 进一步将上述双内置一线角色合并下线为单一默认内置角色`运营专员（Operator）`、彻底取消业务流中的“专员 → 风控审核员”二级升级路由并将审批统一收口至单一扁平收件箱（底层保留细粒度 `Permission` 与自定义角色能力，并维持大额 `> ¥5,000` 硬拒绝与“四流合一”前置硬拦截）。[ADR-0019](./0019-shared-ledger-increments-and-single-operator-write-governance.md) 进一步将受控台账写工具目录克制扩展为 8 个（新增 `publish_demand_template` 与 `archive_demand_template` 两项全量强审模板治理工具），并将本文原双岗升档阈值正式映射为“底层细粒度 `PermissionCode` 校验 + 审批卡 `high_impact_flags` 高影响警示 + 高影响项必填审批说明”，供默认 `Operator` 一岗一步闭环。[ADR-0023](./0023-c-side-self-service-pay-audit-multimodal-evidence-and-site-verification.md) 在保持单工具单表职责不变的前提下，进一步演进本文第 3 条：允许 `服务工单（Ticket）` 考勤补差类 `拟议处置方案（DispositionPlan）` 挂载至多 2 步有序 `拟议动作（ActionProposal）` 序列（限定 `[correct_shift_record, adjust_payout_item]`），由单一 `运营专员（Operator）` 一次审阅批准并在单一 PG ACID 事务内先后复跑 `PreflightEvaluator` 执行、独立落盘 `AuditEvent` 并同事务发送 `OutboundMessage` 一步闭环。
