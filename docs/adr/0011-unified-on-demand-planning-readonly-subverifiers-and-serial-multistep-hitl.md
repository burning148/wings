---
status: accepted
---

# 采用统一单图按需规划、纯只读 1 层并行子核查与单步串行多步审批续跑（细化 ADR-0003 与 ADR-0009）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 自包含闭环、[ADR-0002](./0002-in-process-model-gateway-without-proxy.md) 进程内 `ModelGateway` 及 [ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) 全站单一 LangGraph `StateGraph` 与 `ToolPolicyGate` 红线的前提下，确立 Wings 复杂编排与多步审批续跑的四大核心架构决策（并正式回应 [ADR-0003](./0003-langgraph-runtime-with-explicit-domain-state-and-ag-ui.md) 对 `deepagents` 的二期预留）：

1. **统一单图与按需编排原语**：全站 4 条业务流（`服务工单（Ticket）`、`合规预审单（ComplianceReview）`、`工作会话（WorkThread）` 自由查证与线程指令）继续运行于同一套 `AgentLoopRunner` `StateGraph`，不拆“简单图/复杂图”，也不增设前置规则或独立分类路由器。将「显式计划步骤（支持动态 Replan）」与「受控并行子核查扇出」作为主推理节点按需调用的一等编排原语（由 `AgentLoopConfig` 控制开关与上限）；简单单主体请求不调用该原语，保持零额外往返延迟与既有 `SafeReplyDeltaEmitter` 流式直出体验。
2. **纯只读 1 层并行子核查子图**：复杂多主体核查采用 LangGraph `Send` 动态扇出 + `checkpointer=None` 隔离状态子图，硬锁死 `include_write_tools=False`，**严禁**在并行分支内发起任何受控写工具或触发 `interrupt()`，且严格限定为 **1 层扇出（禁止子核查递归派生子子核查）**；子分支无条件继承父图 `CallerTrustScope` 并按单个核查目标向下收窄绑定字段（如单 `worker_id` / `site_id`），平台硬配置封顶扇出数（默认 ≤ 8）与顶层 `max_concurrency`（默认 ≤ 4）；所有受控写操作与人工审批统一收口到主图串行发起。单个子分支内部捕获异常归入结构化 `errors` 通道（局部失败不炸毁其余成功分支），成功分支产出的`证据引证（EvidenceCitation）`按 `(source_type, ref_id)` 确定性去重归并；只要存在任意失败或超时分支，汇总必须显式标注未核查覆盖范围，且对可自动闭环的`处置事项（WorkItem）`强制 **Fail-Closed 禁止自动放行，转入`人工审批单（ApprovalRequest）`**。子分支保持上下文隔离，仅向主图返回结构化 `SubVerificationResult` 与去重`证据引证`（不将原始多轮对话与中间工具报文摊平灌入主图 `messages`），其耗时与工具明细以嵌套折叠节点写入 `work_thread_messages.trace_json`（对齐 [ADR-0010](./0010-unified-workthread-management-and-staff-view-state.md)）。子核查默认直接继承父图模型档位，Token 成本账本与跨分支模型降级延后至安全与成本治理专题统一规划。
3. **单步串行多步审批续跑状态机**：启用 `continue_reasoning_after_approval` 时，单轮工具批次顺序执行前置 `AUTO_ALLOW` 只读调用，命中首个 `REQUIRE_APPROVAL` 受控写工具即挂起生成单张待决`人工审批单（ApprovalRequest）` / `拟议动作（ActionProposal）`，同时对同批尚未执行的后续 `tool_calls` 写入确定性占位 `ToolMessage`（彻底根除 `loop.py:529-551` 早退遗留孤儿 `tool_call` 导致上游 API 400 的隐患）；仅工具显式声明 `continue_reasoning_after_approval=True` 时批准后回注续跑（否则维持 `ADR-0009` 默认确定性收尾）。单次运行显式收紧 `recursion_limit`（取代 LangGraph Python 默认的 `10007`）、限制串联审批步数上限（默认 ≤ 3）、含写审批链路强制 `durability="sync"`；若中途触达步数或审批链上限，确定性收敛收尾并清晰汇报已完成与未完成项。任一步审批被驳回时立即以 `status="rejected"` 干净终结，前序已人工批准落库的业务事实与`审计事件（AuditEvent）`原样保留、绝不自动回滚；人工改参批准（`Edit & Approve`）续跑时以最终实际落库参数与 `edited_by_human=True` 强锚定事实，禁止同轮再次推翻或覆盖人工已改定字段。受控写工具须声明确定性前置版本/状态校验，在 `execute_approved_action` 落库前与业务写入在**同一 PostgreSQL 事务内**复核，发生陈旧状态冲突时确定性拒执并记录`审计事件`、终结挂起（不静默覆盖，也不按旧上下文自动重跑）；挂起态默认设置可配置的 `72 小时` 有效期，超时由后台巡检（`maintenance.py`）标记失效并回收对应检查点。
4. **不直接引入 `langchain-ai/deepagents` SDK，原生 LangGraph 吸收其高壁垒模式**：基于对 `langchain-ai/deepagents` `0.7.54`（commit `bb3a0ee8`）一手源码的专项审计，明确不引入 `deepagents` 框架依赖，而是在现有原生 LangGraph `StateGraph` 中按需吸收其经源码验证的高价值工程模式。同时将「运行中实时人工插话纠偏（Live Steering）」划出本轮演进范围，继续复用 [ADR-0010](./0010-unified-workthread-management-and-staff-view-state.md) 的「停止生成 + 追发新消息」交互。

## Considered Options

- **全站强制前置独立 Planner 节点（Plan-and-Execute）或按入口维护“规则快筛 + 独立 `FAST` 分类器”双图路由**：前者让占多数的简单单主体查证白白增加 1 次串行 LLM 往返延迟并推迟流式首字输出；后者引入易碎的入口特判与双套图维护分裂。采用统一单图按需调用规划/扇出原语可兼顾架构统一与零简单场景税，否决。
- **直接全面引入或局部混用 `langchain-ai/deepagents` SDK**：一手源码审计（`0.7.54` / `bb3a0ee8`）证实：① `TodoListMiddleware` 已于 `0.7.0` 默认移除且与 `HumanInTheLoopMiddleware` 同属上游 `langchain`，`SubAgentMiddleware` 并未使用 LangGraph `Send` API 而是走 `ToolNode` 并发；② `create_deep_agent` 强绑定 `BaseChatModel`、不可排除 `FilesystemMiddleware` 与 `SubAgentMiddleware`、默认 `recursion_limit=9_999`，且存在 6 项核心依赖断层（要求 `langgraph>=1.3.5`、`langchain>=1.7.1`、`langchain-anthropic>=1.9.2` 等）；③ 会直接打穿 Wings 进程内 `ModelGateway`（豆包/Gemini 跨厂商思维签名剥离与流式 PII 脱敏）及 `ToolPolicyGate`（同 `AsyncSession` 单库 ACID 事务、确定性幂等键、改参白名单与同事务陈旧状态复核），局部混用更会违背 `ADR-0009` 单一执行模型。否决，改为只吸收源码模式。
- **允许并行子核查分支发起写操作与并行多 `interrupt()`，或支持递归多级子核查**：并行多中断与并发写会引入审批竞态、跨分支单 `AsyncSession` 冲突与不可控递归扇出爆炸，否决。
- **计划级一次性预批、驳回后由 LLM 自动重试提案，或中途驳回时自动执行前序补偿回滚**：一次性预批削弱高危写操作逐项审裁底线；驳回后自动死缠重提易诱发审批疲劳与合规绕过；自动反向写回滚会制造危险的二次副作用，否决。
- **陈旧状态冲突时静默按旧快照覆盖落库或自动按旧上下文重跑**：跨小时/跨天挂起期间底层台账、接管归属或`合规规则`可能已变更，静默覆盖破坏数据一致性，自动重跑可能基于过时线索重复发起错误提案，否决。

## Consequences

- **明确后续工程实现与可吸收源码模式清单**：实施本决策时须优先修补 `loop.py:529-551` 孤儿 `tool_call` 占位问题与 `checkpointer.py` 共享连接池基座，并优先吸收 `deepagents` 源码中的高壁垒模式——非破坏性 `SummarizationEvent` 覆层、大工具结果预览卸载（`ContentPreview` 显式截断标志，注意避免照搬英文 `NUM_CHARS_PER_TOKEN=4` 估算）、私有状态隔离与 `_is_unchanged()` 归并校验、未知幻觉参数拦截回喂错误、按需升级 `langgraph>=1.3.5` 原生复用 `DeltaChannel` 压降 Checkpointer 体积，以及出站无损过滤跨模型不支持的多模态块。
- **领域词汇表保持纯净**：`GLOSSARY.md` 不混入 `Send` 子图、占位 `ToolMessage`、检查点等运行时实现术语。
- **下游依赖解阻与延后项清晰**：本决策直接为前端多步规划与多步审批链交互原型提供契约输入；跨分支 Token 成本账本与模型档位优化统一交由后续安全与成本治理专题决策。

> **演进注记**：本决策延后的并行子核查成本账本与模型档位策略已由 [ADR-0017](./0017-rbac-data-scope-permission-system-provider-resilience-and-coarse-budget.md) 收口——取消细粒度单轮/单单预算硬熔断，并行子核查默认直接继承父图模型档位并统一记入后台消费账本，同时强制继承并受账号三级 `数据域范围（DataScope）` 硬过滤约束。
