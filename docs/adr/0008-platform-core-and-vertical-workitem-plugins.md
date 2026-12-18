---
status: accepted
---

# 采用“平台内核 + 共享事实底座 + 垂直业务插件”四层单体拓扑与 WorkItem 插件契约

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md)“单一 Python 模块化单体 + 单一 PostgreSQL 自包含一体系统”的前提下，将后端源码组织由按技术层水平切分演进为四层严格单向依赖拓扑：`shared`（零业务依赖基础原语） ← `platform`（无具体业务主数据依赖的通用平台内核，涵盖 `model_gateway`、`agent_runtime`、`compliance_knowledge`、`delivery_and_audit`、`hitl`、`workspace`）与提纯后的 `domain_ledger`（仅承载灵活用工共享事实主数据 `Client`、`Site`、`Worker`、`ShiftRecord`、`PayoutItem`、`SettlementBatch` 及其共享读写能力） ← `verticals/*`（高内聚垂直业务场景包，如 `tickets`、`compliance_reviews`、`staff_copilot` 及未来新增业务包，彼此严禁横向互导） ← `api`（极薄 HTTP/SSE 传输壳，零 SQL 查询与业务状态机）。在领域与平台层确立 **处置事项（`WorkItem`）** 统一抽象，保留各业务单据独立强类型 PostgreSQL 实表，通过 `WorkItemPlugin` Protocol 与 `WorkItemRegistry` 取代全链路 `Literal["Ticket", "ComplianceReview"]` 二元硬编码；在线 HTTP 表面收缩为员工工作空间（`api/workspace`）与单据提交入口（`api/intake`），旧工作台/沙盒/Prompt/回归导出等工程与过渡路由统一收口至配置门控的 `api/ops`（生产默认关闭，逐步迁往 CLI）；前后端契约坚持后端驱动投影（通用 `WorkItem` 视图与通用 `拟议动作（ActionProposal）` 确认卡片），前端消除具体单据类型与动作枚举硬编码，默认零改动承接新垂直业务。

## Considered Options

- **维持原有 7 模块纯水平分层并继续堆积 `api/services/`**：每新增一种业务单据需横穿修改 5–8 个大文件并复制千行工作流；`domain_ledger` 混装事实底盘、垂直单据与平台会话/审批表，职责边界持续腐化，否决。
- **提前按六边形架构抽象 `ports/` 与 `adapters/` 外部 ERP/IM 通道层**：Wings 定位为单一 PostgreSQL 内全链路闭环的自包含一体系统，当前并无外部 ERP/HRIS/IM 通道对接需求，提前引入空壳端口与透传适配器徒增样板代码与心智负担，且削弱单库单事务优势，否决。
- **将所有业务单据合并为通用 JSONB 宽表 `work_items(type, payload_jsonb)`**：牺牲 PostgreSQL 强类型外键约束、精准索引与劳资合规存证可读性，否决；采用“强类型垂直实表 + 轻量 `WorkItemPlugin` 注册表”兼得类型安全与平台多态扩展性。
- **拆分为多微服务（网关/审批/垂直业务/Agent 运行时独立部署）**：单库 ACID 事务优势尽失，运维与联调复杂度成倍放大，违背 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 底座约束，否决。

## Consequences

- **新增业务场景即插即用**：新增第 N 种 `WorkItem`（如考勤补录申诉、用工合同预审）收敛为新建 `verticals/<domain>/` 并在组合根注册一次，平台审批、会话投影、审计留痕与前端确认卡零改动复用。
- **机械化架构防退化守护**：在 `pytest` / CI 中落地静态导入边界测试（守卫四层单向依赖、垂直包零横向互导、`api/` 零直连 SQL/ORM 与状态机），防止架构在高频迭代中回流为大文件泥球。
- **渐进式绞杀者迁移**：重构分阶段推进，过渡期通过 `api/ops` 配置开关保持现有前端 `/api/v1/auth/*`、`/api/v1/workspace/*` 契约与 L1 离线 Eval/测试门禁持续绿灯。
