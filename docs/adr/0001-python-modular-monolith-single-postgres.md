---
status: accepted
---

# 采用单一 Python 模块化单体、单一 PostgreSQL 底座与前后端 Monorepo

一期在“仅 1 人主力 + AI 协同开发、从 0 构造 Agent-first 最小业务底盘、无万级高并发约束”的前提下，后端采用单一 Python 模块化单体（FastAPI + `uv` + SQLAlchemy 2 async + psycopg3 + Alembic），以单一 PostgreSQL 实例承接全部有状态数据（只读仿真业务底盘、领域状态表、Agent 检查点与审计事件），并在同一仓库内与 React（TypeScript + Vite）前端组成 Monorepo，通过 FastAPI OpenAPI 3.1 自动生成前端 TS 类型与请求客户端。

## Considered Options

- **Go 业务网关 + Python Agent 双服务**：引入 TS + Go + Python 三套语言栈、跨服务 SSE 代理与双库状态协同，1 人冷启动运维与排障成本成倍放大，一期否决。
- **单一 Go 模块化单体（Huma/Chi + CloudWeGo Eino）**：单二进制低内存优势无法抵消 Go 生态在 AG-UI 服务端适配、离线 Agent 轨迹评测与单人 AI 迭代效率上的短板，一期否决。
- **叠加 Redis / MongoDB / 独立向量库 / Celery 队列**：一期单轮处置 P95 目标 ≤ 15s，在 FastAPI 异步请求内配合幂等键与 ACID 事务即可完成，引入额外有状态中间件会显著抬高运维面；后续法规检索直接复用同库 `pgvector` 或全文检索。

## Consequences

- 领域单据（`Ticket`、`ComplianceReview`、`ApprovalRequest`）与 Agent 运行态共享同一 PostgreSQL ACID 事务，彻底消除分布式一致性问题。
- 通过 `pyright`（strict）+ `ruff` + Pydantic v2 边界校验 + OpenAPI→TS 代码生成对冲 Python 动态类型重构风险。
- 进程内严格划分 6 个深模块切缝（`intake_and_guard`、`domain_ledger`、`model_gateway`、`agent_workflow`、`delivery_and_audit`、`api`），未来若出现高并发网关瓶颈或长时异步作业需求，可沿模块切缝平滑抽离或叠加能力。

> **演进注记**：
> - 一期法规知识库与多轮上下文方案已由 [ADR-0005](./0005-structured-compliance-rules-and-turn-rehydrated-context.md) 细化定稿——深模块由 6 个显式演进为 **7 个**（新增 `compliance_knowledge`），且一期法规检索确定采用结构化过滤 + PostgreSQL 原生 `pg_trgm`（一期不上 `pgvector`）。
> - 进程内模块拓扑已由 [ADR-0008](./0008-platform-core-and-vertical-workitem-plugins.md) 演进为“四层平台内核（`shared` / `platform`） + 提纯 `domain_ledger` + 垂直 `WorkItemPlugin` 业务包 + 极薄 `api` 壳”结构，并明确坚持单一 PostgreSQL 自包含一体系统定位。
> - 多 Worker 生产运行时、跨进程 SSE 事件总线、统一后台作业队列及 Redis 引入量化阈值已由 [ADR-0016](./0016-multi-worker-postgres-runtime-event-bus-background-jobs-and-graceful-recovery.md) 正式定案，继续在单一 PostgreSQL 内通过租约表、持久化事件表、`LISTEN/NOTIFY` 与 `SKIP LOCKED` 轻量任务表实现自包含高可用。
