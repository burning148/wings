---
status: accepted
---

# 采用全站单一 LangGraph 执行模型、统一 ToolRegistry 与策略门控分级写工具（修订 ADR-0004 与 ADR-0007）

针对四条平行工作流重复实现工具循环与执行模型割裂的问题，确立全站**单一 LangGraph `StateGraph` 执行模型**（细化并统一 [ADR-0003](./0003-langgraph-runtime-with-explicit-domain-state-and-ag-ui.md)）：`platform/agent_runtime` 沉淀共享图原语（`BoundedToolLoop`、`ToolPolicyGate`、`StructuredOutputRunner`、`StreamSink`、`TraceRecorder`），无论是 `WorkItem` 处置流水线还是内部员工 `WorkThread` 自由查证/线程指令均基于同一套 `StateGraph` 装配；纯只读场景按需零 Checkpointer 低延迟流式直出，可能触发人工审批挂起的流程统一挂载 `AsyncPostgresSaver` 与独立无副作用 `interrupt()` 节点。同时建立声明式统一 **`ToolRegistry`**：每项查数与业务变更能力仅维护一份实现，按调用方信任域 **`CallerTrustScope`**（`SUBJECT_SCOPED` 受限主体提交 vs `INTERNAL_STAFF` 已鉴权内部员工）在运行时执行主体强绑域与 JSON Schema 参数裁剪，并由工具自身统一完成 PII 脱敏与 `EvidenceCitation` 自动注册。本决策**正式修订 [ADR-0004](./0004-read-only-agent-tools-and-deterministic-guardrails.md) 与 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md)**：解除“LLM 100% 禁止注册写工具”的一刀切限制，允许业务通过 `ToolRegistry` 声明式注册具备写数据能力的工具，同时将“写能力注册”与“写权限/审批裁决”彻底解耦——所有写工具调用在落库前 100% 经过确定性 **`ToolPolicyGate`** 按工具风险级别、调用方信任域、岗位权限与确定性护栏结果裁决为三级之一：`AUTO_ALLOW`（低风险确定性直通）、`REQUIRE_APPROVAL`（拦截落盘 `ApprovalRequest` 或渲染 `ActionProposal` 确认卡并触发 `interrupt()` 挂起）或 `DENY`（硬拒绝）。在单一 PostgreSQL 自包含模式下，所有写工具的 `execute(ctx, session, params)` 统一复用调用方传入的同一 `AsyncSession`（禁止工具内部自行提交），使业务数据变更、`WorkItem` 状态迁移、`OutboundMessage`、`AuditEvent` 与业务幂等键在同一 ACID 事务内原子提交；人工批准或改参批准（`Edit & Approve`）时，修改字段必须命中该工具声明的可编辑白名单并二次通过 Pydantic Schema 与后置护栏校验，批准后默认由确定性节点带幂等键直接执行并记录 Diff 审计收尾，仅当工具或工作流显式声明 `continue_reasoning_after_approval = True` 时才将执行结果回注 LLM 续跑后续步骤。

## Considered Options

- **继续维持“单据流用 LangGraph + 对话流手写 while 循环”的双执行模型**：导致两套流式输出、两套工具循环、两套挂起确认机制长期分叉，新增写工具审批时无法统一复用 `interrupt()`，否决。
- **彻底移除 LangGraph，全改自研纯 Python 异步状态机**：与 [ADR-0003](./0003-langgraph-runtime-with-explicit-domain-state-and-ag-ui.md) 冲突，需自行重造写工具中途挂起/恢复的持久化检查点引擎，且丧失二期向多步子图平滑演进的能力，否决。
- **维持 ADR-0004“LLM 绝不注册任何写工具”的绝对禁令**：每新增一种业务写操作（如考勤补录、补贴调整、单据流转）都必须绕过工具系统单独硬编码草稿 Schema 与旁路状态机，严重阻碍多业务快速扩展；改由 `ToolPolicyGate` 在确定性代码层把守审批门禁，可在不放松合规底线的前提下极大提升扩展性。
- **人工批准写工具后无条件将结果送回 LLM 再跑一轮推理总结**：既增加额外 Token 与延迟，又存在审批人刚改完金额或答复后被 LLM 二次漂移改写的合规风险，否决；改为默认确定性执行收尾、按需显式续跑。

## Consequences

- **四条合规安全红线毫不动摇**：① `SUBJECT_SCOPED` 信任域下读写工具均强制主体绑定与 Schema 裁剪，杜绝提示词注入横向越权；② 审批决策权 100% 在确定性 `ToolPolicyGate` 而非 Prompt/LLM；③ 写执行强制携带业务幂等键且 `interrupt()` 独立零写库副作用，防止恢复重跑重复写库；④ 全部写操作与改参 Diff 写入 Append-Only `AuditEvent`，与业务变更共享单库 ACID 事务。
- **工具层代码体量与跨流耦合大幅收敛**：合并 `domain_ledger/tools.py` 与 `internal_read_tools.py` 的双份查数逻辑，四条千行平行工作流可收敛为各自轻量的声明式图装配。

> **演进注记**：[ADR-0018](./0018-three-tier-identity-zero-trust-external-agents-and-cross-portal-handoff.md) 废止旧 `SUBJECT_SCOPED`，将 `CallerTrustScope` 演进为显式四域（`EXTERNAL_WORKER`、`EXTERNAL_CLIENT`、`INTERNAL_STAFF`、`SYSTEM_PIPELINE`），并确立外部 C/B 端物理独立的 `外部服务会话（ExternalThread）`（零 Checkpointer 无状态流式运行、经 `AudienceEventProjector` 白名单投影与内部敏感模式出站拦截，严禁 LLM 直接调用台账写工具落盘，所有外部确认均走单库 ACID 交接桥与确定性 HTTP 接口）。
