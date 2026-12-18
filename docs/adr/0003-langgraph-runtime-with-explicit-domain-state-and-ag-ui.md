---
status: accepted
---

# 采用 LangChain v1 + LangGraph 运行时、PostgreSQL 业务真相源与 AG-UI 流式协议（一期主链路不启用 DeepAgents）

一期 Agent 运行时选用主流的 LangChain v1（`create_agent` + Middleware）+ LangGraph（`StateGraph` + 复用同库 `AsyncPostgresSaver`）+ 官方 `ag-ui-langgraph` 适配器，并按核心业务单元拆分为 `Ticket` 查证处置流与 `ComplianceReview` 合规预审流两条聚焦执行流。外层业务流转坚持确定性管道控制，PostgreSQL 领域实表（`Ticket`、`ComplianceReview`、`ApprovalRequest`、`DispositionPlan`）永远是业务与审计的唯一真相源；前端常规 CRUD 与审批操作走标准 REST，实时执行进度、工具查证状态与审批挂起流走开放标准 AG-UI Protocol。一期主链路明确不启用 `deepagents`。

## Considered Options

- **PydanticAI**：代码最轻薄、类型直观且 `DeferredToolRequests` 无节点重跑副作用，原生内置 `AGUIAdapter` 与 `pydantic-evals`；但考虑到团队偏好主流社区生态沉淀、LangChain v1 Middleware 开箱能力与官方 `ag-ui-langgraph` / `openevals` / `agentevals` 完备度，一期优先选定 LangChain v1 + LangGraph 生态。
- **在主链路引入 `deepagents` Harness**：`deepagents` 叠在 LangChain v1 + LangGraph 之上，提供 `write_todos` 任务规划、虚拟文件系统与子 Agent 派生，专为长程编码/深度研究设计；一期环节 4 主链路要求短平快查证（P95 ≤ 15s、单 `Ticket` 成本 ≤ ¥0.10），直接引入会显著增加额外推理轮次与 Token 消耗。因其底层同属 LangGraph，留待二期复杂长程尽调场景再按需局部启用。
- **Vercel AI UI Message Stream 或自研领域 SSE**：前者抽象偏向纯聊天消息数组，后者需手写事件帧解码与状态合并；AG-UI Protocol 原生契合“内部协作工作台 + 阶段进度 + 工具生命周期 + 共享状态同步”形态。

## Consequences

- **严守 LangGraph `interrupt()` 幂等铁律**：`AsyncPostgresSaver` 仅承载图执行恢复所需的短期检查点，不得取代领域实表作为查询或审计真相源；任何带副作用的写库动作（创建 `ApprovalRequest`、写入模拟外发记录）必须与 `interrupt()` 拆分在不同节点并配备业务幂等键，防止恢复时节点重跑产生重复副作用。
- 离线评测与在线可观测路线相应对齐 LangGraph 开源生态（`openevals` / `agentevals` + Langfuse / OTel），不绑定商业版 LangSmith Platform。

> **演进注记**：
> - 在线可观测性与离线评测体系已由 [ADR-0006](./0006-postgres-audit-otel-and-layered-eval-loop.md) 细化定稿——确立同库 PostgreSQL `agent_run_traces` / `audit_events` 为业务与审计唯一真相源，辅以可插拔 OTel Span 导出（默认零额外容器或单容器 Arize Phoenix，生产可切 Langfuse）。
> - 在一期落地过程中，LangGraph `StateGraph` + `AsyncPostgresSaver` 运行时在 `agent_workflow` 模块内直接实现了原生 AG-UI 协议帧封装与受限只读工具循环（未叠加外层 `create_agent` / `ag-ui-langgraph` 包装器），以便在不引入外部适配器阻抗的前提下严格保全 `model_gateway` 三层成本预算熔断、跨厂商推理思维签名剥离以及确定性前置/后置护栏边界。
> - 业务单据处置流与内部员工 `WorkThread` 对话副驾驶已由 [ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) 统一收口至全站单一 LangGraph `StateGraph` 执行模型，共用底层图原语并按需装配 Checkpointer。
