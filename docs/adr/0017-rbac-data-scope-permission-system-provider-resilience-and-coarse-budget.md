---
status: accepted
---

# 确立完备 RBAC 与三级数据域权限系统、纯后端供应商熔断限流与粗粒度成本安全阀（演进 ADR-0002 / 0006 / 0007 / 0009 / 0012）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 自包含闭环，并保持 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md) 面向一线业务人员的纯净 AI 工作空间体验的前提下，确立 Wings 生产级权限治理、模型高可用、轻量化成本安全阀与阶段性质量范围边界的五项核心决策：

1. **完备的「功能权限点 + 岗位角色 + 三级数据域范围」三层权限体系**：
   - **三层解耦模型与三权分立**：将鉴权拆解为原子级`功能权限点（Permission）`、`权限角色（Role）`（支持内置角色与管理员自定义角色、支持单账号一人多角色）与账号级`数据域范围（DataScope）`。在既有`处置专员（CaseSpecialist）`与`风控审核员（ComplianceReviewer）`之上，新增第 3 个内置系统角色 **`系统管理员（SystemAdmin）`**；默认实行管理权与一线业务审批权分离（需兼任时显式授予多角色），内置角色受系统保护不可删除，且强制禁止停用或降级最后 1 名活跃`系统管理员`（防管理锁死）。
   - **底层统一升级为权限码鉴权**：将 `ToolPolicyGate`、API 接口鉴权与`人工审批单（ApprovalRequest）`审批路由从硬编码角色名升级为基于标准 `Permission` 权限码判定（覆盖常规工单审批、高危风控审批、大额调账/冲正审批、合规规则发布、附件原件查看、账号角色与数据域管理、安全审计检索等维度）；内置的`处置专员`、`风控审核员`与`系统管理员`映射为开箱即用的预置权限包，100% 兼容既有业务流，同时确保自定义角色真实生效。
   - **三级数据域范围硬隔离（全部 / `用工企业（Client）` / `用工站点（Site）`）**：每个`员工账号（StaffAccount）`可配置全局视野或树形勾选指定 `Client`（自动覆盖该企业下现有及未来新增 `Site`）与指定 `Site`。所有工作台列表、待办队列、AI 只读工具、[ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md) 并行子核查与 [ADR-0012](./0012-domain-ledger-controlled-write-tools-and-approval-governance.md) 受控写工具均在后端数据库查询与策略层强制注入数据域过滤，**严禁依赖 Prompt 提示词约束防越权**。跨企业/跨站点履约的`零工（Worker）`仅回显授权范围内的`班次记录`、`结算明细`与历史工单；待审批单要求审批人同时满足「功能权限点 AND 数据域覆盖」，若新接入企业/站点尚无专员覆盖则自动兜底暴露给全局视野账号并显式预警；`合规规则（ComplianceRule）`、`法规条文（RegulationClause）`与脱敏后的`历史判例（PrecedentCase）`属全组织共享知识库，不受数据域隔离限制。
   - **账号全生命周期、实时生效与独立管理中心**：普通业务员登录后所见仍为 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md) 纯净单栏 AI 工作空间（零管理菜单噪音）；仅对具备管理权限的账号在个人/导航菜单开放独立路由的**「权限与组织管理」**中心，包含 4 个标准模块：① 员工账号管理（新建、编辑、重置密码并强制首次登录改密、停用不物理删除）；② 角色与功能权限配置；③ 数据域树形授权与生效权限总览；④ 安全与权限审计台。为 `StaffAccount` 引入 `auth_version` 并在鉴权链路实时校验：停用账号秒级强制踢下线并吊销会话，角色或数据域收回立即按新边界生效。
2. **分层高敏只读与权限变更审计**：
   - 常规单条只读查证继续留痕于脱敏 `agent_run_traces`，避免海量普通查询淹没审计表；以下 4 类安全事件强制独立写入不可篡改的`审计事件（AuditEvent）`并输出标准结构化安全告警日志：① 全部账号/角色/功能权限/数据域变更（记录变更前后字段级 Diff）；② 批量明细查询（如批量扫描发薪明细或跨多零工明细查证）；③ 显式查看加密附件原件（延续 [ADR-0015](./0015-multimodal-attachment-parsing-encrypted-storage-and-guardrails.md)）；④ 越权拦截事件（员工或 AI 试图访问未授权企业/站点或无权工具被策略层拒绝）。
3. **取消细粒度费用熔断，改为可开关全局粗粒度安全阀（显式修订 `ADR-0002` 与 `ADR-0006`）**：
   - 正式取消一期按单轮（¥0.04）与按单张`服务工单（Ticket）`（¥0.08 / ¥0.10）的费用硬熔断拦截，避免在复杂规划、多步审批与批量`结算异常核销单`场景下中途掐断正常推理。
   - 成本治理收敛为三项非侵入式基础保护：① 沿用 [ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md) 显式步数、扇出数与串联审批上限防止死循环烧费；② 保留单一全公司级粗粒度日/月总预算安全阀（环境变量可配置，默认设高如日 ¥200 / 月 ¥3,000，且支持设为 `0` 关闭不限）；③ `ModelGateway` 继续后台统一记录 LLM 与 `Embedding` 的 Token 消耗与估算费用供事后账单观测（纯记账不拦截；视觉模型按 [ADR-0015](./0015-multimodal-attachment-parsing-encrypted-storage-and-guardrails.md) 仅预留配置槽位）。并行子核查默认直接继承父图模型档位，不再强制降档省钱。
4. **纯后端自动档位路由、供应商健康熔断与单库轻量限流**：
   - 前端**不增设**手动切换模型或档位按钮，坚持纯净对话交互与后端按能力档位自动路由（同步覆盖无人值守后台工单与前台对话）。
   - 在应用内 `ModelGateway` 补齐供应商健康熔断器（`Closed → Open → Half-Open`）：主模型厂商连续超时/失败/429 达阈值即跳闸冷却（如 60s），冷却期内直接路由至备选厂商避免全员阻塞干等，冷却后放行单次探测恢复；严格遵守 [ADR-0014](./0014-hybrid-compliance-knowledge-rule-governance-precedents-and-dreaming-memory.md) 红线——`EmbeddingGateway` 故障绝不切跨厂商，熔断后直接降级为纯关键词检索 `lexical_degraded`。
   - 坚持单库 PostgreSQL 不引入 Redis，在 [ADR-0016](./0016-multi-worker-postgres-runtime-event-bus-background-jobs-and-graceful-recovery.md) 单员工并发运行上限（3）与每 Worker SSE 连接上限（64）基础上，基于 PG 补齐三道可配置轻量频次限流：登录防密码爆破、外部事件/建单推送接口防风暴、单员工每分钟发消息与上传附件宽松频次保护（超限返回标准 `HTTP 429` 与 `Retry-After`）。
5. **新能力离线 Eval 扩充、自动化安全红队与线上失败自动聚类划出本轮演进范围**：
   - 将「多步规划/写工具/混合检索 L2 离线 Eval 扩充」「自动化防注入与越权安全红队题库」「高信号线上失败自动聚类与回归晋升流水线」明确划出本轮路线图（移入 `Out of scope` 待后续专项阶段建设）。
   - 既有一期 `evals/` 代码与用例原样保留不删除；本轮所有新增业务、权限隔离、供应商熔断与限流逻辑均通过常规后端单元测试与集成测试（`pytest`）保证确定性正确。

## Considered Options

- **仅通过数据库表 + 管理员 CLI 维护员工企业数据域、不开发图形化权限管理界面**：虽短期开发量更小，但随着员工入离职、岗位调整与客户增减会迅速沦为高频运维瓶颈，且缺乏角色/权限点抽象与审计查询台，否决。
- **数据域仅支持「用工企业（Client）」两级而不含「用工站点（Site）」**：后续驻场督导或门店级分工诉求出现时需重改表结构与过滤逻辑；在建设完备权限系统时一次落位 `all | client | site` 三级树形模型更稳健，否决。
- **保留单轮 ¥0.04 / 单张工单 ¥0.08 细粒度预算硬拦截并按任务分档设微调上限**：当前阶段过度精细化卡预算会反复误伤复杂多步核查与批量核销体验、放大运维调参负担，否决并显式修订 `ADR-0002` / `ADR-0006`。
- **在工作台前台提供类似通用聊天产品的显式切换模型按钮**：增加一线业务人员认知负担且无法覆盖后台无人值守工单与厂商宕机兜底，暂划入 `Out of scope`，改为后端自动路由 + 故障无感熔断切备。
- **本轮同步投入建设全套新能力 L2 真模型 Eval、自动化红队攻击集与线上失败自动聚类晋升流**：投入重且非当前核心业务上线前置阻塞，划出本轮演进范围留待后续阶段专项落地。

## Consequences

- **数据库与后端架构演进**：后续实施需新增权限体系 Alembic 迁移（`roles`、`permissions`、`role_permissions`、`staff_roles`、`staff_data_scopes` 及 `staff_accounts.auth_version` / `must_change_password`）、升级 `StaffPrincipal` 与 `ToolPolicyGate` 为权限码 + 数据域双重校验、在所有 `domain_ledger` / `verticals` 查询与 `ADR-0011` 子核查注入统一 `DataScope` 过滤、在 `model_gateway` 实现供应商健康熔断器并移除细粒度单轮/单单硬熔断、补充 PG 轻量限流器，以及开发前端「权限与组织管理」独立模块并同步更新 OpenAPI 契约。
- **既有 ADR 显式修订与领域术语同步**：同步在 `ADR-0002`、`ADR-0006`、`ADR-0007`、`ADR-0011`、`ADR-0012` 补充演进注记，并在 `GLOSSARY.md` 沉淀 `系统管理员（SystemAdmin）`、`权限角色（Role）` 与 `数据域范围（DataScope）`。

> **演进注记**：[ADR-0018](./0018-three-tier-identity-zero-trust-external-agents-and-cross-portal-handoff.md) 进一步演进本文三项边界：① 面向外部 C/B 端新增与 `staff_accounts` 物理隔离的 `worker_accounts`（`零工账号`）与 `client_contact_accounts`（`企业联系人账号`，内置 `企业主联系人`/`站点核认员` 两档职能），统一纳管至 `系统管理员` 专属的 `/admin` 外部账号管理模块；② 将原内置双一线角色 `CaseSpecialist` 与 `ComplianceReviewer` 迁移合并下线为单一受保护内置角色 `运营专员（Operator）` 并取消二级升级路由（完整保留底层 12 个细粒度原子 `PermissionCode` 与自定义角色拆岗能力）；③ 将 `BudgetGuard` 全局单桶安全阀升级为 `internal_staff`、`external_portal`、`proactive_system` 三池独立预算安全阀，并基于单库 PG 增设外部单账号并发上限（1）、消息/上传频次限流、日度对话轮次配额与独立外部 SSE 连接配额池。
