# LangGraph 生产级多步规划、Subgraph 并行、多步 `interrupt()` 与多 Worker 持久化调研报告

> **工单**：[#43 调研 LangGraph 生产级多步规划、Subgraph 并行与多步 `interrupt()` 持久化实践](https://github.com/burning148/wings/issues/43)  
> **父地图**：`#42`（`[Map] Wings 生产级强 Agent 系统演进路线图`）  
> **调研日期**：2026-12-22  
> **调研基线**：`langchain-ai/langgraph` `main`（commit `88bcebd3ffcc98d1ddc0ec80ce65283b8f43e99e`，2026-12-19）、tag `checkpointpostgres==3.2.1`；Wings 仓库 `backend/uv.lock` 锁定版本为 `langgraph==1.2.25`、`langgraph-checkpoint==4.3.2`、`langgraph-checkpoint-postgres==3.2.1`、`psycopg>=3.2.3,<4.0.0`、`psycopg-pool>=3.2.0`、`postgres:16-alpine`（`docker-compose.yml:3`）。  
> **关联决策**：`ADR-0001`、`ADR-0003`、`ADR-0009`、`ADR-0010`；领域术语严格对齐仓库根目录 `GLOSSARY.md`。

---

## 执行摘要

1. **多步规划与受控并行子核查（`Send` + Subgraph）**：生产级多主体并行核查（例如面向一个`结算批次（SettlementBatch）`或跨多个`用工站点（Site）`/多名`零工（Worker）`并发核验`班次记录（ShiftRecord）`与`结算明细（PayoutItem）`）推荐采用 **Orchestrator-Worker（条件边返回 `Send`）** 而非纯串行 Plan-and-Execute；每个 Worker 节点封装为隔离状态的 Subgraph（默认 `checkpointer=None`，即按次继承父图检查点、无跨轮命名空间冲突），并通过 `Annotated[..., reducer]` 归并结果与结构化错误列表。并行并发度通过顶层 `RunnableConfig["max_concurrency"]` 控制，死循环边界通过 `recursion_limit` 控制（注意 Python 端 `DEFAULT_RECURSION_LIMIT` 已默认为 `10007`，而非旧认知的 `25`，必须显式下调！）。
2. **多步审批续跑链（Multi-step HITL）**：单次图运行中串联多次 `interrupt()` 在 LangGraph 原生模型下完全受支持，但**必须严守“节点从头重放”语义**。并行分支同时触发多个 `interrupt()` 时，单值 `Command(resume=...)` 会失败，必须切换为 `{interrupt_id: resume_payload}` 映射。审计 Wings 现有 `backend/src/wings/platform/agent_runtime/loop.py` 发现一个关键隐患：**当单次 LLM `tool_calls` 批次中同时包含 `AUTO_ALLOW` 与 `REQUIRE_APPROVAL` 及后续未执行工具时，提前 `return` 会丢弃后续工具的 `tool_call_id` 响应，导致 `continue_reasoning_after_approval=True` 续跑时产生孤儿 `tool_call`（触发模型 API 400 错误）**。
3. **多 Worker 共享单一 PostgreSQL 运行时**：经核实 `checkpointpostgres==3.2.1` 与 `main` 源码，`AsyncPostgresSaver._cursor()` **已对 `AsyncConnectionPool` 绕开实例级 `asyncio.Lock`（使用 `nullcontext()`）**，而单连接 `AsyncConnection` 仍会被 `self.lock` 串行化。Wings 当前 `checkpointer.py:36-45` **每次调用都新建单连接 `AsyncConnection` 并重复执行无咨询锁保护的 `await saver.setup()`**，这是迈向 `APP_WORKERS > 1` 与并行 `Send` 的首要硬瓶颈。跨进程 SSE 桥接推荐采用 **「持久化事件表为真相源 + PostgreSQL `LISTEN/NOTIFY` 作为轻量唤醒门铃（仅传 ID/seq，受 8000 字节硬限制）」** 的混合模式，彻底规避 `NOTIFY` 丢包与进程重启失联。

---

## 主题 1：多步规划与受控并行子核查

### 1.1 Plan-and-Execute vs Orchestrator-Worker（`Send` API / Subgraph）

| 维度 | Plan-and-Execute（串行规划-执行-重规划） | Orchestrator-Worker（`Send` 动态扇出 + Subgraph） |
| :--- | :--- | :--- |
| **适用场景** | 步骤间存在强前后依赖（步骤 B 依赖步骤 A 的推理结果动态改写计划） | 待核查对象在规划后可枚举且彼此独立（如一个`结算批次`下 N 个`零工`或 M 个`用工站点`并发核验） |
| **延迟特征** | 串行 N 步，总耗时随步骤数线性放大（难以守住单次 P95 ≤ 15s 目标） | 单 super-step 内并行扇出，耗时由最慢分支决定 |
| **状态归并** | 单路径顺序覆盖即可 | 必须为并行写入的共享通道声明 Reducer（否则触发 `INVALID_CONCURRENT_GRAPH_UPDATE`） |
| **步数消耗** | 每步至少 1–2 个 super-step | 同批次所有 `Send` 分支计为 **1 个 super-step** |
| **成本可控性** | 易因反复 replan 造成 Token 失控 | 规划一次后确定性限制扇出上限（如 `max_workers`），预算更易预测 |
| **官方一手依据** | [Plan-and-Execute Tutorial](https://github.com/langchain-ai/langgraph/blob/main/docs/docs/tutorials/plan-and-execute/plan-and-execute.ipynb) | [LangGraph `Send` & Map-Reduce Docs](https://docs.langchain.com/oss/python/langgraph/graph-api-send-command) |

### 1.2 并行状态归并（Reducer）与 Subgraph 检查点语义

1. **Reducer 必备原则**：当多个并行 `Send` 分支同时更新同一个状态键（如 `evidence_items`、`worker_results`、`errors`、`tool_empty_reasons`）时，必须通过 `Annotated[list[T], operator.add]` 或自定义去重/累加 Reducer（例如按 `evidence_id` 去重合并、对成本 `Decimal` 求和）归并，否则 LangGraph 在 super-step 同步屏障处会拒绝并发覆写（[Graph API Docs](https://docs.langchain.com/oss/python/langgraph/graph-api)）。
2. **Subgraph `checkpointer` 三态对比**（一手来源：[Subgraphs Persistence Docs](https://docs.langchain.com/oss/python/langgraph/use-subgraphs)）：

| `compile(checkpointer=...)` | 持久范围 | 支持 `interrupt()` | 跨轮记忆 | 同节点多次调用同一 Subgraph | `get_state(subgraphs=True)` | 推荐用途 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **`None`（默认）** | Per-invocation（仅本次调用内继承父图 checkpointer） | ✅ | ❌ | ✅ | ⚠️ 仅中断期间可见 | **推荐作为 `Send` 子核查默认模式**（独立核查任务，无命名空间冲突） |
| **`True`** | Per-thread（独立命名空间跨轮累积） | ✅ | ✅ | ❌（冲突） | ✅ | 仅限单例、需跨轮保留内部对话记忆的子图 |
| **`False`** | Stateless（完全禁用检查点） | ❌ | ❌ | ✅ | ❌ | 纯确定性无中断批量拉数，可避免大载荷膨胀 `checkpoint_blobs` |

### 1.3 错误隔离、重试、超时与取消信号传播

- **Worker 级局部降级（首选）**：在并行 Worker 内部 `try/except` 捕获可预期业务/供应商异常，返回 `{"worker_results": [], "errors": [{"subject_id": ..., "code": ...}]}`，避免单个`用工站点`或`零工`查询失败炸毁整批核查（[Graph API / Map-Reduce](https://docs.langchain.com/oss/python/langgraph/graph-api-send-command)）。
- **节点级原生容错原语（`langgraph>=1.2`）**：
  - `RetryPolicy`（`libs/langgraph/langgraph/types.py:497-516`）：默认 `initial_interval=0.5`、`backoff_factor=2.0`、`max_interval=128.0`、`max_attempts=3`、`jitter=True`。注意：`max_attempts=3` **含首次执行**。
  - `TimeoutPolicy`（`libs/langgraph/langgraph/types.py:530-534`）：官方注释明确标注为 **协作式取消（Cooperative cancellation）**，超时触发 `NodeTimeoutError`，先走 `RetryPolicy` 再进 `error_handler`。
  - `error_handler`（[Fault Tolerance Docs](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)、[Graph API Nodes Docs](https://docs.langchain.com/oss/python/langgraph/graph-api-nodes)）：在重试耗尽后执行，签名 `(state, error: NodeError) -> Command`，可安全路由至补偿或人工升级节点。
- **取消与子图持久化约束**：`libs/langgraph/langgraph/pregel/_loop.py:717-727` 源码表明，对于 `checkpointer=False` 或 `durability="exit"` 的嵌套子图，若中途中断/取消，恢复时父节点重跑会**重复执行该子图全部步骤**。因此涉及写库或高成本多步 LLM 推理的子图应避免 `durability="exit"`。

### 1.4 并发限流与步数/预算控制

- **并发限流**：通过 `config` 的**顶层键** `{"max_concurrency": N}`（注意：**不是**放在 `configurable` 下！）限制单个 super-step 内同时运行的并行分支数（[Control Flow Docs](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)、`libs/langgraph/langgraph/pregel/main.py`）。对 Wings 而言，这同时保护上游模型网关配额与 PostgreSQL 连接池不被瞬时 fan-out 击穿。
- **步数上限（重要纠正）**：在 `langchain-ai/langgraph` 源码 `libs/langgraph/langgraph/_internal/_config.py` 中，Python 版 **`DEFAULT_RECURSION_LIMIT` 默认为环境变量 `LANGGRAPH_DEFAULT_RECURSION_LIMIT` 或 `"10007"`**（远高于早期文档或 JS SDK 中常见的 `25`）。生产调用必须显式传入较小的 `recursion_limit`（例如与 `max_steps * 3` 绑定），防止状态异常时烧光预算。
- **跨分支成本预算**：`Send` 并行分支各自持有快照时的 `metrics`，若仅靠节点内部读取 `metrics.estimated_cost_cny`，多个并发分支会各自突破单`处置事项（WorkItem）`费用上限。应配合 **共享线程级/批次级原子预算预占（或 `ModelGateway` 侧按 `entity_id` 累加的协程安全账本）+ Reducer 汇总实耗** 双重熔断。

---

## 主题 2：多步审批续跑链（Multi-step HITL）

### 2.1 `interrupt()` 与 `Command(resume=...)` 精确恢复语义

据 `libs/langgraph/langgraph/types.py:976-999` 源码 Docstring 与 [Interrupts 官方文档](https://docs.langchain.com/oss/python/langgraph/interrupts)：

1. **从头重放（Node Replay）**：首次调用 `interrupt(payload)` 抛出 `GraphInterrupt` 暂停图执行并将检查点落盘。使用 `Command(resume=value)` 恢复时，**LangGraph 从所在节点的第 1 行重新执行**，而非从 `interrupt()` 下一行续跑；当再次到达同一位置的 `interrupt()` 时，注入 `value` 作为返回值继续向下。
2. **严禁包裹 `try/except` 吞掉异常**：不可用宽泛 `except Exception` 拦截 `interrupt()`（除非显式重抛 `GraphInterrupt`），否则暂停机制失效。
3. **单节点内多步顺序 `interrupt()`**：LangGraph 严格按**执行顺序索引**匹配恢复值列表，且该列表仅作用域当前任务。**禁止**在暂停前后的代码修订中重排节点内 `interrupt()` 顺序或用非确定性条件改变其是否触发。
4. **推荐的多步审批拓扑（独立零副作用节点）**：对应 `ADR-0009` 的 `continue_reasoning_after_approval=True`，串联多次审批时应拆分为独立无副作用的 `await_approval` 节点，形成循环：
   ```text
   llm_reason → execute_or_gate_tools → await_approval (零写库, 仅 interrupt())
       → execute_approved_action (带幂等键 + 单库 ACID 事务)
       → [若 continue_reasoning_after_approval=True] llm_reason (可再次触发下一次审批)
   ```
   每次 `execute_approved_action` 完成后状态推进到新的 super-step 检查点，下一次 `interrupt()` 位于全新 task 上，**不会**重放上一次已提交的写操作。
5. **并行多中断必须用 ID 映射恢复**：若未来并行 `Send` 分支同时触发多个 `interrupt()`，单值 `Command(resume=payload)` 会报错；必须先收集每个挂起项的 `Interrupt.id`（可通过 `version="v2"` 返回的 `result.interrupts` 或 `aget_state()` 获取），再以 **`Command(resume={interrupt_id: resume_payload, ...})`** 一次性或分批映射恢复（[Interrupts Docs](https://docs.langchain.com/oss/python/langgraph/interrupts)）。
6. **长时挂起后的陈旧状态重校验**：官方特别提示——人工审批可能跨越数小时甚至数天，恢复后在 `execute_approved_action` 真正执行落库副作用前，必须**重新读取最新业务事实与合规状态**（例如该`服务工单`是否已被他人接管、余额/规则是否变更），切勿假定暂停前的世界快照依然有效。

### 2.2 节点重放副作用防范与 `durability` 模式选择

官方提供三种检查点持久化模式（[Checkpointers / Durability Docs](https://docs.langchain.com/oss/python/langgraph/checkpointers)）：

| `durability` 模式 | 落盘时机 | 进程崩溃恢复能力 | 性能开销 | Wings 建议 |
| :--- | :--- | :--- | :--- | :--- |
| `"sync"` | **每步进入下一步前同步落盘** | 最高（不丢已完成 super-step） | 较高（每次步进同步等待 PG） | **受控写操作 / 多步 HITL 流程必选** |
| `"async"` | 下一步执行的同时异步落盘 | 中（崩溃窗口可能丢最后一步） | 适中 | 纯只读长流程备选 |
| `"exit"` | 仅图结束、报错或 `interrupt()` 时落盘 | 无（中断外崩溃全丢） | 最低 | 仅限幂等、短耗时、无写副作用子图 |

**四条幂等铁律**（对齐 `ADR-0003`、`ADR-0009`）：
1. 任何非幂等写库/外发动作**不得**与 `interrupt()` 同处一个节点且位于 `interrupt()` 之前；
2. `execute_approved_action` 执行业务写操作必须携带确定性业务幂等键（Wings 已在 `policy_gate.py:28-49` 实现 `IdempotencyKey`），并与`审计事件（AuditEvent）`共享同一 PostgreSQL ACID 事务；
3. 流式通知（如 `emit_policy_interrupt`）置于 `await_approval` 之前的独立节点，避免恢复重放时向前端重复推送确认卡；
4. 若工具执行完落库后、图检查点落盘前发生进程崩溃，恢复时节点可能重试，必须依靠数据库唯一约束/幂等键兜底。

---

## 主题 3：多 Worker 共享持久化运行时（`APP_WORKERS > 1`）

### 3.1 `AsyncPostgresSaver` 并发访问特性与硬边界（源码核验）

直接审阅 `langchain-ai/langgraph` 仓库 `libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py`（tag `checkpointpostgres==3.2.1` 及 `main` 分支）与 `base.py`：

1. **锁行为纠正（关键源码事实）**：
   - 早期社区 Issue（如 [#7259](https://github.com/langchain-ai/langgraph/issues/7259)，closed）曾报告 `AsyncPostgresSaver` 的实例级 `self.lock = asyncio.Lock()` 会序列化连接池请求，PR [#7269](https://github.com/langchain-ai/langgraph/pull/7269) 后已通过另一提交合入主干与 `3.2.1`。
   - 当前源码 `aio.py:429-433`（`main`）：
     ```python
     lock = nullcontext() if isinstance(self.conn, AsyncConnectionPool) else self.lock
     async with lock, _ainternal.get_connection(self.conn) as conn:
     ```
   - **硬边界**：只有传入 `AsyncConnectionPool` 才能真正并行读写检查点！若传入单个 `AsyncConnection`，仍会触发进程内 `self.lock` 串行化（社区实测在单连接上跑 `Send` 并行分支甚至可能卡死）。
2. **`AsyncConnectionPool` 生产必填连接参数**：
   - `autocommit=True`：`setup()` 与无显式事务路径依赖自动提交；
   - `prepare_threshold=0`：禁用自动预处理语句，避免连接池切换或未来引入 PgBouncer 事务池模式时抛出 `InvalidSqlStatementName`；
   - `row_factory=dict_row`：`AsyncPostgresSaver` 内部按字典列名读取行；
   - `options=f"-c search_path={schema}"`：保持 `langgraph` Schema 物理隔离。
3. **`setup()` 多进程竞态与事务冲突风险**：
   - `base.py:85-92` 的 `MIGRATIONS` 包含三条 `CREATE INDEX CONCURRENTLY IF NOT EXISTS ...`；PostgreSQL 禁止在事务块内执行 `CREATE INDEX CONCURRENTLY`（见 [#7630](https://github.com/langchain-ai/langgraph/issues/7630)），因此 `setup()` 必须在 `autocommit=True` 且无外层事务的独立连接上运行。
   - `aio.py:95-120` 的 `setup()` 先 `SELECT v FROM checkpoint_migrations ORDER BY v DESC LIMIT 1`，再逐条执行 DDL 并 `INSERT INTO checkpoint_migrations (v) VALUES (%s)`——**内部完全没有 PostgreSQL 咨询锁**！多 Worker 并发调用 `setup()` 会引发主键冲突或 DDL 锁等待。
   - 正常运行时表写入（`base.py:137-162`）均使用 `INSERT ... ON CONFLICT ... DO NOTHING / DO UPDATE`，多进程访问**不同 `thread_id`** 完全安全。
4. **同 `thread_id` 跨进程并发写入无互斥保护**：`AsyncPostgresSaver` 本身**不提供**针对同一 `thread_id` 的分布式锁或乐观并发版本号。若两个 Worker 同时对同一 `thread_id` 执行 `ainvoke` 或 `Command(resume=...)`，可能发生检查点分叉或后写覆盖。必须由应用层通过 **数据库行级锁 / `pg_try_advisory_xact_lock` / 槽位租约表** 保证单 `thread_id` 同一时刻仅有一个活跃运行实例。

### 3.2 跨进程 SSE 事件桥接：`LISTEN/NOTIFY` vs 持久化事件表

| 维度 | 纯 PostgreSQL `LISTEN/NOTIFY` | 纯持久化事件表（轮询） | **推荐混合方案：持久化事件表 + `LISTEN/NOTIFY` 唤醒** |
| :--- | :--- | :--- | :--- |
| **单条载荷上限** | 硬限制 **< 8000 字节**（按 UTF-8 字节计，中文约 2600 字以内）[PG16 Docs](https://www.postgresql.org/docs/16/sql-notify.html) | 无此限制（支持完整步骤快照/工具载荷） | `NOTIFY` 仅发 `{"run_id": ..., "seq": N}` 门铃信号（< 100 字节） |
| **事务一致性** | 仅在事务 `COMMIT` 后投递；回滚自动丢弃；**同事务内完全相同的 channel+payload 会被去重合并** | ACID 强一致 | 写入事件行与 `pg_notify` 在同一事务提交，保证不早于数据可见 |
| **断线/重启回放** | **零持久化（Fire-and-forget）**，断线/重启期间事件永久丢失 | 天然支持按 `Last-Event-ID` / `seq` 断点续读 | 重连先按 `seq > last_seq` 查表补齐，再挂监听追实时流 |
| **实时延迟** | 毫秒级推送 | 取决于轮询间隔（如 200–500ms） | 毫秒级推送（`NOTIFY` 失效时可退化短轮询兜底） |
| **连接占用与驱动约束** | 每个 Worker 需独占 **1 条 `autocommit=True` 长连接** 跑 `async for n in conn.notifies()`（期间**不可**复用执行 SQL）[Psycopg 3 Docs](https://www.psycopg.org/psycopg3/docs/advanced/async.html) | 仅复用现有连接池 | 每个 Worker 仅常驻 1 条轻量监听连接（`N` Worker = `N` 条） |
| **PgBouncer 兼容性** | **`LISTEN` 严禁走事务池模式**（`NOTIFY` 可走事务池）[PgBouncer FAQ](https://www.pgbouncer.org/features.html) | 完全兼容事务池 | 监听连接直连 PG 或走 `session` 池，业务请求仍可走事务池 |
| **队列容量边界** | 服务器级共享异步队列（默认 `max_notify_queue_pages` 上限约 8GB）；但**大事务高频 `NOTIFY` 会引发队列膨胀或阻塞提交** | 受磁盘与 TTL 清理策略约束 | 仅在步骤事件/周期性 delta 批刷时发通知，不逐 token 写表+`NOTIFY` |

> **关键设计取舍（Token Delta vs Step 事件）**：若把每个 LLM Token 逐字写入 PostgreSQL 事件表，会造成严重写放大。推荐**结构化步骤事件（`tool_start`、`tool_result`、`interrupt`、`done`、`error`）逐条落表并 `NOTIFY`**，而 **文本 Delta 按 150–250ms 微批合并（coalesce）落表/广播**，或在连接同机时走进程内直推、跨进程重连时通过批刷快照无缝衔接。

### 3.3 进程重启与优雅/异常恢复模式

1. **活跃运行租约表（`active_thread_runs`）**：在 `APP_WORKERS > 1` 下替代纯内存字典，记录 `(thread_id PRIMARY KEY, staff_id, worker_id, status, started_at, heartbeat_at, cancel_requested)`。
   - **单会话互斥与跨进程停机**：启动前 `INSERT ... ON CONFLICT DO NOTHING` 抢占租约；用户点击「停止生成」时，无论请求落到哪个 Worker，均更新 `cancel_requested = true` 并 `pg_notify` 对应 Worker 触发本地 `task.cancel()`。
   - **崩溃孤儿任务回收**：Worker 异常崩溃/OOM 被杀后，`heartbeat_at` 超过阈值（如 30s）的运行记录由启动巡检或定时扫描标记为 `failed`（`finish_reason="worker_restart"`），并将已落盘的部分步骤/文本固化到 `work_thread_messages`，避免前端侧栏永久显示「生成中」。
2. **中断挂起态天然跨重启**：处于 `await_approval` 的流程状态已持久化在 `langgraph` Schema（`checkpoints` / `checkpoint_blobs` / `checkpoint_writes`），重启后任何 Worker 收到审批 API 请求均可从 PostgreSQL 恢复执行。

---

## 对 Wings 现有代码的具体影响与架构建议

对照当前代码库逐项定位的现状缺口与演进路线：

| 现状位置 | 核实到的问题 / 缺口 | 建议演进动作（优先级） |
| :--- | :--- | :--- |
| `backend/src/wings/platform/agent_runtime/checkpointer.py:22-48` | 每次调用 `open_postgres_checkpointer` **新建并销毁单连接 `AsyncConnection`**（触发 `self.lock` 串行化），且每次都调用无咨询锁的 `await saver.setup()` | **P0**：在 `app.py` `lifespan` 初始化进程级共享 `AsyncConnectionPool`（`autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row`, `search_path=langgraph`）并注入 `AsyncPostgresSaver(pool)`；将 `await saver.setup()` 迁至 `bootstrap.py:run_serialized_migrations`（复用 `ALEMBIC_MIGRATION_LOCK_ID` 或专用咨询锁）只执行一次 |
| `backend/src/wings/platform/agent_runtime/loop.py:529-551` & `341-349` | `execute_or_gate_tools` 顺序遍历 `last_msg.tool_calls`；若批次含 `[call_1(AUTO_ALLOW), call_2(REQUIRE_APPROVAL), call_3]`，命中 `call_2` 即 `return`，**丢弃 `call_3` 的 `ToolMessage`**；开启 `continue_reasoning_after_approval=True` 后回注 LLM 将因孤儿 `tool_call` 触发 400 错误 | **P0**：命中 `REQUIRE_APPROVAL` 前，先为同批尚未执行的后续 `tool_calls` 补充占位 `ToolMessage`（如 `{"status": "deferred_pending_approval"}`）或拆分为“先执行只读/记录挂起意图，将写审批工具逐个串行化挂起”，确保任何时候回到 `llm_reason` 时 `tool_call_id` 严格配对 |
| `backend/src/wings/platform/agent_runtime/loop.py:161-177` | `_LoopGraphState` 全部字段均无 Reducer（默认覆写） | **P1（引入 `Send` 前）**：新开并行核查子图或为汇总状态添加 `Annotated[list[...], operator.add]` / 去重合并 Reducer（特别关注 `evidence_items`、`tool_empty_reasons`、`errors` 与 `metrics` 累加） |
| `backend/src/wings/platform/agent_runtime/loop.py:1144-1156, 1187-1216` | 未传递 `max_concurrency`、`recursion_limit`（默认高达 `10007`！）与 `durability`；`resume()` 仅支持单值 `Command(resume=resume_payload)` | **P1**：显式传入 `recursion_limit`（如 `max_steps * 3 + 4`）、`max_concurrency`（受配置约束，如 `<= 4`）与 `durability="sync"`（含审批写链路）；若引入并行中断，升级 `resume()` 支持 `interrupt_id -> payload` 映射 |
| `backend/src/wings/platform/workspace/run_manager.py:162-173` | `ActiveThreadRunManager` 使用纯进程内存字典与 `asyncio.Queue`，`APP_WORKERS > 1` 时必然发生跨进程状态脑裂（并发上限失效、SSE 重连 404、停止按钮失效、重启丢失运行态） | **P2（放开 `APP_WORKERS > 1` 前）**：在保持 `ADR-0001` 单 PostgreSQL 不引入 Redis 的前提下，新增 `active_thread_runs` 租约表 + `run_stream_events` 持久化事件表 + 每 Worker 单连接 `LISTEN/NOTIFY` 唤醒桥接；`run_manager` 对外接口保持不变，平滑切换底层实现 |
| `backend/src/wings/api/app.py:364` | `create_async_engine(..., pool_pre_ping=True)` 未显式配置 `pool_size` / `max_overflow`（SQLAlchemy 默认 `5 + 10 = 15`/Worker），再叠加独立的 `AsyncConnectionPool` 与监听连接，易在多 Worker 下触及 PG `max_connections=100` | **P1/P2**：按公式 `(SQLA_max + Checkpointer_max + 1_listen) * APP_WORKERS <= PG_max_connections - 10` 显式配置并暴露环境变量 |
| `backend/src/wings/platform/agent_runtime/maintenance.py:21-24, 139-140` | `_TICKET_THREAD_RE` / `_COMPLIANCE_REVIEW_THREAD_RE` 仅识别旧两类线程 ID；未来 `WorkThread` 或子图多步审批挂起的检查点会被默认永久保留，导致 `langgraph` Schema 无限膨胀 | **P2**：在启用 `WorkThread` 检查点或新插件线程前缀时，同步扩展 `_is_thread_protected` 识别规则并纳入 TTL 巡检 |

---

## 明确风险与硬边界

1. **禁止在 `APP_WORKERS > 1` 下直接开启现有 `ActiveThreadRunManager`**：会立即导致跨进程 SSE 重连失败、重复启动同一`工作会话`与「停止生成」失效。一期应保持 `APP_WORKERS=1`（与 `.env.example:5`、`docker-compose.yml:33` 一致），待租约表与事件桥接就绪后再解锁多 Worker。
2. **禁止在 PgBouncer 事务池上运行 `LISTEN` 或未设 `prepare_threshold=0` 的 `AsyncPostgresSaver`**：前者直接失效，后者报 `InvalidSqlStatementName`。
3. **禁止依赖 `NOTIFY` 传输全文或大 JSON 快照**：UTF-8 > 8000 字节会直接报错失败；多字节中文会提前触顶。
4. **禁止将 `Send` 并行 Worker 直接绑定到 `checkpointer=True`**：官方明确提示同一节点或分支多次调用同一 `checkpointer=True` 子图会产生命名空间冲突。
5. **禁止在不修补 `loop.py` 孤儿 `tool_call` 与 `metrics` 并发归并的情况下直接打开 `continue_reasoning_after_approval=True` + 批量工具调用**：会引发上游 LLM API 400 或成本熔断失效。
6. **禁止在无 `idempotency_key` 与陈旧状态二次校验的情况下执行审批后落库**：`interrupt()` 重放及长时人工审阅窗口会放大重复执行与状态覆盖风险。

---

## 参考来源

### 外部一手文档与源码
1. LangGraph Graph API（Reducers / Super-steps / Re-execution & Idempotency）：https://docs.langchain.com/oss/python/langgraph/graph-api
2. LangGraph `Send` API & Map-Reduce：https://docs.langchain.com/oss/python/langgraph/graph-api-send-command
3. LangGraph Control Flow（`max_concurrency`）：https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow
4. LangGraph Interrupts（Node Replay / Side Effects / Parallel Interrupts ID Map）：https://docs.langchain.com/oss/python/langgraph/interrupts
5. LangGraph Subgraphs Persistence（`checkpointer=None|True|False`）：https://docs.langchain.com/oss/python/langgraph/use-subgraphs
6. LangGraph Fault Tolerance（`RetryPolicy` / `TimeoutPolicy` / `error_handler`）：https://docs.langchain.com/oss/python/langgraph/fault-tolerance
7. LangGraph Graph API Nodes（`error_handler`, `langgraph>=1.2`）：https://docs.langchain.com/oss/python/langgraph/graph-api-nodes
8. LangGraph Checkpointers（`durability="exit"|"async"|"sync"`）：https://docs.langchain.com/oss/python/langgraph/checkpointers
9. LangGraph Official Plan-and-Execute Tutorial：https://github.com/langchain-ai/langgraph/blob/main/docs/docs/tutorials/plan-and-execute/plan-and-execute.ipynb
10. `langchain-ai/langgraph` 源码 — `libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py`（tag `checkpointpostgres==3.2.1` 及 `main`，`setup()` L95-120、`_cursor()` L429-433）：https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py
11. `langchain-ai/langgraph` 源码 — `libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py`（`MIGRATIONS` `CREATE INDEX CONCURRENTLY` L85-92、`ON CONFLICT` L137-162）：https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py
12. `langchain-ai/langgraph` 源码 — `libs/langgraph/langgraph/types.py`（`RetryPolicy` L497-516、`TimeoutPolicy` L530-534、`Send` L811、`Command` L906、`interrupt()` L976-999）：https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/types.py
13. `langchain-ai/langgraph` 源码 — `libs/langgraph/langgraph/pregel/_loop.py`（嵌套子图 `durability="exit"` / `checkpointer=False` 重跑约束 L717-727）：https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/pregel/_loop.py
14. `langchain-ai/langgraph` 源码 — `libs/langgraph/langgraph/_internal/_config.py`（`DEFAULT_RECURSION_LIMIT = "10007"`）：https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/_internal/_config.py
15. GitHub Issue `#7259`（`AsyncPostgresSaver` `asyncio.Lock` 并发限制与基准数据）：https://github.com/langchain-ai/langgraph/issues/7259
16. GitHub PR `#7269`（已关闭，相关修复已由其他提交进入 `3.2.1`/`main`）：https://github.com/langchain-ai/langgraph/pull/7269
17. GitHub Issue `#7630`（`setup()` 在事务块中因 `CREATE INDEX CONCURRENTLY` 失败）：https://github.com/langchain-ai/langgraph/issues/7630
18. PostgreSQL 16 Official Documentation — `NOTIFY`（8000 字节上限、事务提交投递、重复合并与队列上限）：https://www.postgresql.org/docs/16/sql-notify.html
19. Psycopg 3 Official Documentation — Asynchronous `notifies()` & `autocommit=True`：https://www.psycopg.org/psycopg3/docs/advanced/async.html
20. PgBouncer Official Feature Matrix（事务池不支持 `LISTEN`）：https://www.pgbouncer.org/features.html

### Wings 仓库内部证据
- `GLOSSARY.md`（领域术语基准）
- `docs/adr/0001-python-modular-monolith-single-postgres.md`
- `docs/adr/0003-langgraph-runtime-with-explicit-domain-state-and-ag-ui.md`
- `docs/adr/0009-unified-langgraph-runtime-and-policy-gated-write-tools.md`
- `docs/adr/0010-unified-workthread-management-and-staff-view-state.md`
- `backend/uv.lock:545-605`（依赖版本锁定）
- `docker-compose.yml:3,33`、`.env.example:5`
- `backend/src/wings/api/bootstrap.py:23,89-100,127-134`
- `backend/src/wings/api/app.py:273-381`
- `backend/src/wings/platform/agent_runtime/checkpointer.py:22-48`
- `backend/src/wings/platform/agent_runtime/loop.py:161-177,341-349,529-551,669-816,1144-1221`
- `backend/src/wings/platform/agent_runtime/policy_gate.py:28-49,116-139,171-188`
- `backend/src/wings/platform/agent_runtime/maintenance.py:21-24,111-140`
- `backend/src/wings/platform/workspace/run_manager.py:162-373`
