# `langchain-ai/deepagents` 源码架构、核心价值与 Wings 适配边界调研

- **关联工单**：[burning148/wings#55](https://github.com/burning148/wings/issues/55)（服务于 [#47](https://github.com/burning148/wings/issues/47) 架构决策）
- **调研基线（一手源码）**：
  - `langchain-ai/deepagents`：`bb3a0ee859926294fe94d97185097e52d23d8d3e`（`libs/deepagents` 发布版本 `0.7.54`）
  - Wings 仓库：`master` `389bdb3`
- **术语约定**：本文业务与平台术语严格遵循仓库根目录 [`GLOSSARY.md`](../../GLOSSARY.md)。

---

## 执行摘要

通读 `langchain-ai/deepagents` `0.7.54` 一手源码并与 Wings 现有 `platform/agent_runtime`、`model_gateway` 及 `ADR-0002` / `0003` / `0009` / `0010` 逐行比对后，核心事实如下：

1. **上游边界澄清**：外界常与 `deepagents` 绑定的两个能力——`TodoListMiddleware`（`write_todos`）与 `HumanInTheLoopMiddleware`——实际**均归属上游 `langchain.agents.middleware`**，并非 `deepagents` 自研核心。自 `deepagents==0.7.0`（`CHANGELOG.md:547`）起，`create_deep_agent` **已默认移除 `TodoListMiddleware`**，仅在 OpenAI Codex 特定模型 Profile 中按需挂载。
2. **真正高壁垒的工程机制**：`deepagents` 的真实技术含金量集中在四处——**非破坏性 `SummarizationEvent` 覆层与溢出兜底裁剪**、**大工具输出/二进制块卸载（含内容寻址 Blob 与首尾预览元信息）**、**`DeltaChannel` 状态增量归并**，以及**`SubAgentMiddleware` 的私有状态隔离与防并行键冲突设计**（注意：其同步子代理通过 `ToolNode` 并发调 `task` 工具实现，**并未使用 LangGraph 原生 `Send` API**）。
3. **与 Wings 底座的结构性阻抗**：`create_deep_agent` 强绑定 `langchain.agents.create_agent`、`BaseChatModel` 协议与不可剔除的 `FilesystemMiddleware` / `SubAgentMiddleware`（`graph.py:283-310`），且默认注入 `recursion_limit: 9_999`（`graph.py:1108`）、默认开启允许 LLM 调 `edit_file` 修改指令文件的 `MemoryMiddleware` 语义、并在 `backend/uv.lock` 上与 Wings 存在多处核心依赖版本断层（`langgraph 1.2.25` vs `>=1.3.5`、`langchain 1.5.2` vs `>=1.7.1`、缺失 `langchain-anthropic` 与 `wcmatch`）。
4. **底座耦合实证**：Wings 的核心合规与成本壁垒——进程内 `ModelGateway`（`ADR-0002`：三层预算硬熔断、豆包 `reasoning_content` / Gemini `thought_signature` 跨厂商切换剥离、三段式流式超时、`SafeReplyDeltaEmitter` 流式 PII 脱敏）、`ToolRegistry` + `CallerTrustScope`（`SUBJECT_SCOPED` 强绑域与 JSON Schema 物理裁剪）、`ToolPolicyGate`（`ADR-0009`：单 `AsyncSession` ACID 事务、幂等键、改参白名单、`continue_reasoning_after_approval` 默认确定性收尾）——在 `deepagents` 中**无原生一等槽位**，强行引入要么重写适配器架空 `ModelGateway`，要么在 Middleware 内部二次包裹破坏单事务与流式契约。
5. **客观路径建议**：在 Wings 已对齐的「统一单图按需编排 + 纯只读 1 层 `Send` 子核查 + 单步单挂起多步审批续跑」需求下，**路径 C（不引入 `deepagents` SDK 依赖，在原生 LangGraph `StateGraph` 中精准吸收其源码级优秀设计模式）**综合收益/风险比最优；路径 A 改造成本与合规回退风险极高；路径 B 在 `WorkThread` 局部混用会直接打破 `ADR-0009`「全站单一执行模型」并引入双套依赖与可观测体系。

---

## 一、`langchain-ai/deepagents` 源码级核心价值解构

### 1.1 依赖与装配拓扑

`libs/deepagents/pyproject.toml`（L2-3、L22-31）声明版本为 `0.7.54`，核心运行时依赖如下：

| 依赖包 | `deepagents==0.7.54` 要求 | Wings `backend/uv.lock` 现状 | 差异 |
| :--- | :--- | :--- | :--- |
| `langgraph` | `>=1.3.5,<2.0.0` | `1.2.25` | 需升级次版本 |
| `langchain` | `>=1.7.1,<2.0.0` | `1.5.2` | 需升级次版本 |
| `langchain-core` | `>=1.9.6,<2.0.0` | `1.9.2` | 需升级补丁版本 |
| `langchain-anthropic` | `>=1.9.2,<2.0.0` | **未安装** | 新增强制依赖（`ADR-0002` 一期仅激活豆包+Gemini） |
| `langchain-google-genai` | `>=4.4.3,<5.0.0` | `4.5.4` | 满足 |
| `langsmith` | `>=0.18.0` | `0.16.9` | 需升级（Wings `ADR-0006` 不绑定商业 LangSmith） |
| `wcmatch` | `>=11.0` | **未安装** | 新增依赖（文件系统权限通配匹配） |

> 注：Wings `backend/pyproject.toml` 并未直接声明 `langchain`，`1.5.2` 为间接锁定版本；`langchain-openai==1.8.8` 亦不在 `deepagents` 强制依赖内。

`create_deep_agent`（`libs/deepagents/deepagents/graph.py:313-1115`）本质上是**构建一组有序 `AgentMiddleware` 栈后透传调用 `langchain.agents.create_agent`**（L1093-1115）。装配顺序如下：

1. **核心底座（Core Stack，L990-1023）**：
   - `FilesystemMiddleware`（**不可排除**，见 `_REQUIRED_MIDDLEWARE` L283-286）
   - `SubAgentMiddleware`（有同步子代理时挂载；**不可排除**，默认自动塞入 `general-purpose` 子代理，除非 Profile 显式禁用 `general_purpose_subagent.enabled=False`，L922-923）
   - `_ParentNotifierMiddleware`（异步远程子代理完成后唤醒父图，L1013）
   - `create_summarization_middleware(model, backend)`（L1014）
   - `PatchToolCallsMiddleware`（L1015）
   - `AsyncSubAgentMiddleware`（仅当传入含 `graph_id` 的 `AsyncSubAgent` 时挂载，L787-788、L1019-1022）
2. **用户自定义 `middleware`**（按 `.name` 原位替换同名默认中间件，或插入 `_main_core_names` 之后、尾部之前，L240-280、L1063）。
3. **尾部栈（Tail Stack，L1030-1073）**：
   - Harness Profile `extra_middleware`
   - `SkillsMiddleware`（仅传 `skills` 时）
   - `append_prompt_caching_middleware`（懒加载 `AnthropicPromptCachingMiddleware`，并按需探测 Bedrock/Fireworks/OpenAI）
   - `MemoryMiddleware`（仅传 `memory` 时）
   - `HumanInTheLoopMiddleware`（仅当 `interrupt_on` 或 `permissions` 含 `mode="interrupt"` 时）
   - `UnsupportedContentMiddleware`（无条件）
   - `ModelRefusalMiddleware`（来自 `langchain.agents.middleware`，无条件）
   - `_ToolExclusionMiddleware`（Profile 配置了 `excluded_tools` 时，放最后防止被自定义 `wrap_model_call` 恢复）
4. **最终编译配置（L1106-1114）**：强行 `.with_config({"recursion_limit": 9_999, "metadata": {"ls_integration": "deepagents", ...}})`。

### 1.2 逐模块审计：高壁垒工程机制 vs 薄封装/上游复用

| 模块 | 源码位置（`libs/deepagents/deepagents/`） | 归属 | 工程含金量评级 | 事实摘要 |
| :--- | :--- | :--- | :--- | :--- |
| **`TodoListMiddleware` / `write_todos`** | 仅在 `profiles/harness/_openai_codex.py:19,77` 引用；`CHANGELOG.md:547` | **上游 `langchain`** | 上游薄状态工具 | **不再由 `deepagents` 默认启用**（`0.7.0` 破坏性变更）。Wings 若仅需轻量规划列表，无需依赖 `deepagents`。 |
| **`HumanInTheLoopMiddleware`** | `graph.py:13,1053` + `middleware/_fs_interrupt.py:1-203` | **上游 `langchain` + 文件权限胶水** | 中（胶水层精致） | 审批暂停/恢复引擎完全来自 `langchain.agents.middleware.HumanInTheLoopMiddleware`。`deepagents` 自研部分仅 `_fs_interrupt.py`：把 `FilesystemPermission(mode="interrupt")` 编译为 `InterruptOnConfig(when=predicate)`，并处理了符号链接解析、`path="."` 归一化为 `"/"` 防绕过、`glob` 绝对路径/.. 逃逸等边界。 |
| **`SummarizationMiddleware`（非破坏性压缩）** | `middleware/summarization.py:189-215, 557-644, 1129-1174, 1967-2108, 2165-2254` | **`deepagents` 核心自研**（包裹上游 `LCSummarizationMiddleware`） | **极高** | ① **非破坏性 `SummarizationEvent`**：不向 `state["messages"]` 写 `RemoveMessage(id=REMOVE_ALL_MESSAGES)`，而是把 `(cutoff_index, cutoff_message_id, summary_message, file_path, created_at_index)` 存为私有字段，每次模型调用前动态合成有效消息列表，完整保留原始日志用于审计/回放；② **卸载 + 摘要并发执行**：`asyncio.gather` 并行将历史写入 Backend Markdown 与调用摘要 LLM；③ **溢出兜底**：识别 `ContextOverflowError` 及 HTTP 400/413/422 特征文本后仅做 1 次压缩重试，并配合 `_overflow_clip.py` 并发卸载尾部超大连续 `ToolMessage`；④ **绑定推理块剥离**：`_drop_bound_reasoning` 专门处理 Claude/Bedrock-Claude 在摘要改写前置历史后思维块失效拒单的问题。 |
| **`FilesystemMiddleware` + 大结果卸载** | `middleware/filesystem.py:220-246, 398-450, 1214, 1398-1424, 1867-1875, 2016, 3916-4066` + `_message_eviction.py:1-295` + `_blob_offload.py:1-357` | **`deepagents` 核心自研** | **极高（偏通用文件/代码场景）** | ① **大工具输出自动卸载**：默认阈值 `20_000 * 4 = 80_000` 字符（排除 `ls/glob/grep/read_file/edit_file/write_file/delete`），写失败返回 `None` 保留原文不丢数据；② **`ContentPreview` 精确丢失标记**：用布尔字段 `lines_omitted` 与 `lines_clipped` 生成准确提示语，避免正则误判正文里的 `... [N lines truncated] ...`；③ **同路径并发写互斥**：`_parallel_file_mutation_error` 阻止单次 LLM 响应内多个并行工具改写同一路径；④ **SHA-256 内容寻址 Blob 卸载**：二进制块写 `{prefix}/blobs/<sha256>` 并在回填时二次校验哈希完整性（`_blob_offload.py:282`）；⑤ `FilesystemPermission` 仅在工具层生效、不保护直调 Backend（`graph.py:548-551`）。 |
| **`SubAgentMiddleware`（`task` 工具）** | `middleware/subagents.py:54-73, 415-448, 490-542, 717-742, 845-1027` | **`deepagents` 核心自研** | **高** | ① **非 LangGraph `Send`**：全文检索 `libs/deepagents/deepagents` 无任何 `Send(` 调用；并行依赖 LLM 单轮发出多个 `task` 工具调用，由 `ToolNode` 并发执行 `atask()`；② **私有状态隔离与去重归并**：通过 `_EXCLUDED_STATE_KEYS`、`private_state_keys`（反射提取 `PrivateStateAttr`）与 `_is_unchanged()` 剔除子图未修改的键，避免并行 `task` 触发 `InvalidUpdateError` 或累加 Reducer 双倍计算；③ **`TaskToolSchema._reject_unknown_keys`**：防模型把指令误填进 `prompt` 等虚构参数并静默丢弃；④ **`checkpoint_ns` 追踪**：用 `stream_mode=["values", "checkpoints"]` 捕获子图命名空间存入 `ToolMessage.artifact`；⑤ **`mode="fork"`（实验性 Beta）**：保留父图 system prompt 字节完全一致以复用 Prompt Cache 前缀，把子任务指令下移到 task 消息里。 |
| **`DeltaChannel` 状态归并** | `graph.py:77-80` + `middleware/filesystem.py:1398-1423` | **底层 `langgraph.channels.delta` + 薄集成** | 高（但底层归属 LangGraph） | 通过 `DeltaChannel(_messages_delta_reducer, snapshot_frequency=50)` 与 `DeltaChannel(_file_data_delta_reducer, snapshot_frequency=50)` 将 Checkpointer 存储增长从 `O(N²)` 压至 `O(N)`。该通道原语**属于 `langgraph>=1.3.5` 本身**，并非 `deepagents` 独有。 |
| **`PatchToolCallsMiddleware`** | `middleware/patch_tool_calls.py:11-52` | **`deepagents` 自研** | 中（短小精悍，52 行） | 扫描 `AIMessage.tool_calls` 与 `invalid_tool_calls`，为未获 `ToolMessage` 回应的 `tool_call_id` 补齐 `status="error"` 的占位 `ToolMessage`。**局限**：仅挂在 `before_agent` 钩子上，不覆盖图运行中途 `interrupt()`/恢复导致的未闭合工具调用。 |
| **`MemoryMiddleware`** | `middleware/memory.py:105-196, 297-435` | **`deepagents` 自研** | 低（面向个人编码助手） | 启动时加载 `AGENTS.md`（剥离 HTML 注释且保留代码块）注入 System Prompt；内置 `MEMORY_SYSTEM_PROMPT` 积极诱导 LLM **调用 `edit_file` 自动把用户邮箱、偏好、纠正写回记忆文件**，直接不适用于多员工隔离的企业合规平台。 |
| **`AsyncSubAgentMiddleware`** | `middleware/async_subagents.py:51-120` | **`deepagents` 自研** | 中（强耦合 Agent Server） | 依赖 `langgraph_sdk.get_client()` 对接远端 Agent Protocol 服务（LangGraph Platform / 自建 Agent Server），与 Wings `ADR-0001` 单进程模块化单体 + `ADR-0010` 进程内后台任务注册表拓扑不匹配。 |
| **`UnsupportedContentMiddleware`** | `middleware/unsupported_content.py:117-215` | **`deepagents` 自研** | 中 | 按 `model.profile` 在单次请求前将当前模型不支持的多模态块替换为文本占位，**不篡改持久化的 thread state**，切换回支持多模态的模型时原图仍在。 |
| **`_ToolExclusionMiddleware`** | `middleware/_tool_exclusion.py:34-101` | **`deepagents` 自研** | 低 | `wrap_model_call` 过滤工具 + `wrap_tool_call` 按名拒绝；源码注释（L43-44）明确声明**“这不是安全边界（not a security surface）”**。 |
| **`Backend` 抽象体系** | `backends/{protocol,state,store,composite}.py` | **`deepagents` 自研** | 高（但 `StateBackend` 依赖私有内部 API） | 统一 `ls/read/grep/glob/write/edit/delete/upload_files/download_files` 接口及 `CompositeBackend` 前缀路由；但 `StateBackend`（`backends/state.py:7,94-120`）直接读写 `langgraph._internal._constants` 的 `CONFIG_KEY_READ` / `CONFIG_KEY_SEND` 私有常量，升级风险较高。 |
| **`RubricMiddleware`** | `middleware/rubric.py:1-120` | **`deepagents` 自研** | 中（高 Token 成本） | 每次准备结束时拉起独立 grader 子代理评估是否 `needs_revision`，循环重跑直到 `satisfied` 或达 `max_iterations`——与 Wings 单 `Ticket` ≤ ¥0.10 预算约束冲突。 |

---

## 二、与 Wings 现有底座的源码级兼容性与强行桥接成本

### 2.1 对照矩阵

| Wings 核心底座与约束 | 源码证据（Wings） | `deepagents==0.7.54` 对应机制与证据 | 兼容性判定 | 强行桥接成本与风险 |
| :--- | :--- | :--- | :--- | :--- |
| **`ModelGateway`（`ADR-0002`）**：按 `fast`/`standard`/`reasoning` 三档路由、跨厂商 Fallback 前剥离加密签名、豆包 `reasoning_content` 与 `stream_usage=True` | `model_gateway/gateway.py:210-327`、`adapters.py:78-116, 377-596`、`sanitization.py:10-84` | `resolve_model()`（`_models.py:35-58`）强绑定 `BaseChatModel \| str`；`_drop_bound_reasoning()`（`summarization.py:580-644`）**仅剥离 Claude/Bedrock-Claude 摘要前历史**，不管跨厂商 Fallback 切换豆包↔Gemini 时的 `thought_signature` 400 拒单 | **不兼容（语义错位）** | 需额外实现一套 `WingsGatewayChatModel(BaseChatModel)` 适配器把 `ModelGateway` 伪装成 LangChain 聊天模型，把三档路由、消息序列化、思考块与 `thought_signature` 来回翻译两遍；且 `deepagents` 内部 `SummarizationMiddleware` 会绕开 `TierSelector` 直呼模型实例。 |
| **三层成本预算熔断 & 三段式超时**：单轮 ¥0.04、单 `Ticket` ¥0.08（对齐 ≤ ¥0.10 红线）、日/月预算 5s TTL 缓存 Fail-Closed、建连/首 Token/总超时 | `model_gateway/budget.py:54-207`、`adapters.py:221-374`、`loop.py:308-340, 640-650` | 无费用预算原语；`create_deep_agent` 默认注入 `recursion_limit: 9_999`（`graph.py:1108`）；`SubAgentMiddleware` 与 `SummarizationMiddleware` 会自发触发额外模型调用 | **严重冲突** | 若忘记覆盖 `recursion_limit` 或子代理未共享 `metrics` 累加器，单次长程推理即可击穿预算；必须自研共享线程安全成本上下文并穿透到每个 `SubAgent`、`Summarization`、`ModelRetry` 中间件。 |
| **结构化输出三级降级 & `SafeReplyDeltaEmitter` 流式 PII 脱敏**：`strict_schema` → `tool_calling` → `json_repair`；20 字符前瞻窗口流式脱敏 `reply_text` | `model_gateway/gateway.py:333-478`、`platform/agent_runtime/stream.py:108-163`、`loop.py:228-235, 272-275` | 依赖 `langchain.agents.structured_output` 的 `ResponseFormat`（`AutoStrategy` / `ProviderStrategy` / `ToolStrategy`），无 20 字符前瞻脱敏流式提取器 | **冲突** | 需关闭 `create_deep_agent` 内置 `response_format` 并把 `SafeReplyDeltaEmitter` 重写成自定义回调 + 旁路提取节点，丧失 `ModelGateway.invoke_structured` 统一收口。 |
| **`ToolRegistry` + `CallerTrustScope`（`ADR-0009`）**：`SUBJECT_SCOPED` 物理剥离 JSON Schema 中 `worker_id`/`client_id`/`site_id`，并在执行前强制覆盖防注入 | `platform/agent_runtime/tool_registry.py:143-216` | 工具以 `BaseTool` / `StructuredTool` 注册进图；`_ToolExclusionMiddleware` 仅按工具名增删且自述**非安全边界**（`_tool_exclusion.py:43-44`）；`FilesystemPermission` 仅保护内置文件工具 | **部分可桥接，但默认有越权面** | 必须为每个 `ToolSpec` 动态包装一层作用域投影后的 `StructuredTool`，同时**显式屏蔽** `deepagents` 强行捆绑且不可排除的 `FilesystemMiddleware` 内置工具（`ls`/`read_file`/`write_file`/`edit_file`/`delete`/`glob`/`grep`/`execute`）与默认 `general-purpose` 子代理，否则暴露不必要的工具面与提示词噪声。 |
| **`ToolPolicyGate`（`ADR-0009`）**：单 `AsyncSession` ACID 事务（工具禁止自行 commit）、业务幂等键、改参白名单、`continue_reasoning_after_approval=False` 默认确定性执行收尾 | `platform/agent_runtime/policy_gate.py:28-188`、`loop.py:669-811` | `HumanInTheLoopMiddleware` 仅提供 `approve/edit/reject/respond` 通用拦截，无 SQLAlchemy `AsyncSession` 传递契约，无单事务原子提交约定，无幂等键生成，且批准工具后默认**回注 `ToolMessage` 并继续让 LLM 推理** | **严重冲突** | 需废弃/替换 `HumanInTheLoopMiddleware` 改写为自定义审批中间件，并在 LangGraph `context` 中穿透 `AsyncSession`；同时需确保并行 `ToolNode` 不会把同一非线程安全 `AsyncSession` 交给多个并发写协程（**SQLAlchemy `AsyncSession` 禁止同实例并发操作！**）。 |
| **PostgreSQL 单库自包含 & 极简依赖（`ADR-0001` / `ADR-0006`）** | `backend/pyproject.toml`、`checkpointer.py:21-48` | 强制引入 `langchain-anthropic`、`wcmatch`、升级 `langgraph>=1.3.5` / `langchain>=1.7.1` / `langsmith>=0.18.0`；`AsyncSubAgentMiddleware` 另绑 `langgraph_sdk` Agent Server | **中度冲突** | 增加供应链升级负担与未激活厂商 SDK 依赖，且 `deepagents` 状态/工具与 Wings 现有 `agent_run_traces` / `audit_events` 指标模型需双写映射。 |

### 2.2 额外发现：Wings 现有 `loop.py` 存在一处真实可修的“未闭合 `tool_call`”隐患

在对比 `PatchToolCallsMiddleware`（`patch_tool_calls.py:11-52`）与 Wings 源码时，发现 Wings `backend/src/wings/platform/agent_runtime/loop.py` 存在一个具体边界缺陷：

- 当 LLM 在单轮响应中发出多条 `tool_calls`（例如 `[read_a, write_b]` 或 `[write_a, read_b]`）且其中一条触发 `PolicyDecision.REQUIRE_APPROVAL` 时，`execute_or_gate_tools` 在 L529-551 **立即 `return`**，未给后续 sibling `tool_call` 记录 `ToolMessage`。
- 若该工具设置 `continue_reasoning_after_approval=True`，`execute_approved_action`（L791-811）在恢复执行后**仅补回 `pending_tool_call_id` 对应的 1 条 `ToolMessage`**，其余未执行的 `tool_call_id` 将成为“孤儿工具调用（dangling tool call）”，回注大模型（尤其是 Gemini/OpenAI/方舟严格校验配对协议时）会触发 HTTP `400` 拒单。

该问题无论是否引入 `deepagents`，都应在 Wings 后续演进（`#47` / 多步审批续跑）中修复。

---

## 三、三路径客观对照

围绕 Wings 已对齐的目标形态——**「统一单图按需编排 + 纯只读 1 层 `Send` 子核查 + 单步单挂起多步审批续跑」**——三种路径的源码事实对比如下：

| 评估维度 | 路径 A：全面引入 `deepagents` SDK 替代/包裹 `AgentLoopRunner` | 路径 B：仅在局部场景（如 `WorkThread` 分析子图）混合引入 `deepagents` | 路径 C：不引入 `deepagents` SDK，在原生 LangGraph `StateGraph` 精准吸收其源码模式 |
| :--- | :--- | :--- | :--- |
| **核心优势** | 立即获得 `SummarizationMiddleware`、大输出卸载、`SubAgentMiddleware`、`UnsupportedContentMiddleware` 等成熟封装与社区跟进 | 保留单据流水线的强确定性，同时在自由分析场景尝试复用 `deepagents` 现成能力 | **100% 保全 `ModelGateway` / `ToolRegistry` / `ToolPolicyGate` / `ADR-0009` 单事务契约**；零多余强制依赖（无需 `langchain-anthropic` / `wcmatch`）；可精准落地真正的 **1 层纯只读 `Send` 并行扇出**与单步单挂起多步续跑 |
| **与 Wings 目标需求贴合度** | **低**：强绑定不可排除的 `FilesystemMiddleware` 与非 `Send` 的 `task` 子代理模型；`TodoListMiddleware` 也已默认移除，并不“开箱自带规划” | **低**：局部混用仍需解决 `ModelGateway` 适配器、预算透传、`SUBJECT_SCOPED` 隔离与 `AsyncSession` 并发问题，且无法享受 `deepagents` 擅长的代码沙箱价值 | **极高**：完全按灵活用工风控语义定制（如只读 `Send` 并发子核查共享只读会话工厂、写工具严守单事务 `ToolPolicyGate`、规划状态显式建模进领域 State） |
| **底座改造成本** | **很高**：需重写 `BaseChatModel` 桥接层、重写审批与单事务中间件、禁用/屏蔽 8 个内置文件工具与默认 `general-purpose` 子代理、覆盖 `recursion_limit: 9_999`、升级 4 个核心依赖并新增 2 个依赖 | **高**：除了要付路径 A 几乎全部的桥接成本，还要维护**两套执行引擎、两套追踪与流式事件转换、两套消息格式**（`GatewayMessage` vs `AnyMessage`） | **低～中**：复用现有 `AgentLoopRunner`、`StreamSink`、`RunMetricsAccumulator`，仅需按需引入 3–5 个内聚的小模块（孤儿 `tool_call` 修补、大输出预览卸载、按需 `Send` 只读扇出节点、可选 `SummarizationEvent` 非破坏性压缩） |
| **合规与安全风险** | **高**：`recursion_limit=9_999` 易失控烧费；`MemoryMiddleware` 提示词诱导写回记忆；`FilesystemPermission` 不拦直调 Backend；并行 `ToolNode` 共用 `AsyncSession` 存在竞态风险 | **中高**：违反 `ADR-0009`「全站单一 LangGraph 执行模型」，长期导致工具权限规则、PII 脱敏、审计追踪在两条引擎间漂移分叉 | **低**：所有安全红线继续由 `ToolRegistry`、`ToolPolicyGate`、`BudgetGuard`、`SafeReplyDeltaEmitter` 单点把守 |
| **长期维护与升级成本** | **高**：`deepagents` 仍处于 `0.x` Beta 高频破坏性演进期（如 `0.7.0` 一次性移除了 `TodoListMiddleware`、`BASE_AGENT_PROMPT`、`files_update` 等大量 API）；`StateBackend` 依赖 LangGraph 私有内部常量 | **最高**：需同时跟踪 `deepagents 0.x` 破坏性升级与 Wings 自研运行时的双线演化 | **最低**：仅依赖稳定的 `langgraph`（可选升至 `>=1.3.5` 以原生使用 `DeltaChannel`）与 `langchain-core`；吸收的模式代码总量预计仅几百行，完全可控 |

---

## 四、最值得 Wings 借鉴的具体源码实现细节与避坑清单

以下所有条目均精确锚定 `langchain-ai/deepagents` commit `bb3a0ee859926294fe94d97185097e52d23d8d3e`（`0.7.54`）。

### 4.1 值得直接吸收进 Wings 原生 LangGraph 的实现细节

1. **孤儿 `tool_call` 修补（`libs/deepagents/deepagents/middleware/patch_tool_calls.py:11-52`）**
   - **机制**：遍历历史 `AIMessage.tool_calls` 与 `invalid_tool_calls`，对比已有的 `ToolMessage.tool_call_id` 集合，为所有未回应调用补齐 `status="error"` 的占位 `ToolMessage`。
   - **Wings 改进落地**：不能只放在 `before_agent`（启动前）；应在 Wings `execute_or_gate_tools` 触发 `REQUIRE_APPROVAL` 早退时，或 `execute_approved_action(continue_reasoning_after_approval=True)` 回注结果前执行，明确告知 LLM 其余 sibling 工具调用因等待审批或被中断而未执行，彻底消除多工具并发遇挂起时的 HTTP `400` 拒单风险。

2. **非破坏性 `SummarizationEvent` 覆层（`libs/deepagents/deepagents/middleware/summarization.py:189-215, 599-624, 1129-1174`）**
   - **机制**：不在 `state["messages"]` 上做破坏性删改，而是将 `(cutoff_index, cutoff_message_id, summary_message, file_path, created_at_index)` 存为独立私有状态字段；重建请求视图时优先按 `cutoff_message_id` 定位（比纯数组下标更稳健）。
   - **Wings 落地**：完美契合 `ADR-0006` 合规审计留痕要求——PostgreSQL 实表与原始消息日志永不被摘要覆盖，仅在送给 `ModelGateway` 前按覆层投影。

3. **大工具输出卸载 + `ContentPreview` 精确丢失元信息（`libs/deepagents/deepagents/middleware/_message_eviction.py:64-157, 260-295` & `_overflow_clip.py:53-206`）**
   - **机制**：
     - 超过阈值时保留首尾 N 行并截断超长单行（`PREVIEW_LINE_CHAR_LIMIT = 1000`），用显式布尔字段 `lines_omitted` / `lines_clipped` 动态拼装 `preview_note`，绝不通过文本正则反推是否发生过截断。
     - 写后端失败返回 `None` 时保留原文，宁可让上层兜底也不静默丢数据。
     - 在发生上下文溢出错误时，专门对末尾连续 `ToolMessage` 批次并发卸载裁剪（`_aclip_overflow_tail`）。
   - **Wings 落地**：无需虚拟文件系统，Wings 可将超大只读查数结果（如长班次/结算批次明细）写入同库临时表或 `work_thread` 关联的受控工件存储，并向 LLM 返回带准确丢失说明的结构化预览与分页查询指引（例如 `offset`/`limit`）。

4. **跨并行子核查的状态隔离与“未变动键剔除”（`libs/deepagents/deepagents/middleware/subagents.py:54-73, 456-500, 845-862`）**
   - **机制**：
     - 将仅属父图的私有字段排除在子图输入与输出之外；
     - 回写父图时用 `_is_unchanged(key, value, inputs)` 丢弃未修改的键，防止多个并行子图回写同一键触发 `InvalidUpdateError` 或导致累加 Reducer 双倍计算。
     - 同时参考 L875-885：读取子图结果时反向扫描最后一个**非空** `AIMessage` 文本，规避部分模型在工具调用后偶发输出空 `end_turn` 消息的问题。
   - **Wings 落地**：极适合 Wings 的「1 层纯只读 `Send` 子核查」归并节点——子核查仅返回窄 Schema 的结构化结论与 `AllowedEvidenceItem` 列表，并显式去重。

5. **`TaskToolSchema._reject_unknown_keys` 严格入参纠错（`libs/deepagents/deepagents/middleware/subagents.py:507-542`）**
   - **机制**：当工具需要框架注入隐藏参数（无法简单使用 `extra="forbid"`）时，在 Pydantic `model_validator(mode="before")` 中计算 `unknown = keys - model_fields - injected_args`，主动把模型幻觉出来的多余参数名（如误把 `description` 写成 `prompt`）报错回喂给模型，避免静默忽略导致空跑成功。
   - **Wings 落地**：可作为 `ToolRegistry` 的通用防护选项，提升复杂参数工具（尤其多参数核查/提案工具）的首轮准确率。

6. **按需引入 `DeltaChannel` 优化 Checkpointer 体积（`libs/deepagents/deepagents/graph.py:77-80` & `middleware/filesystem.py:1398-1423`）**
   - **机制**：当 `WorkThread` 长对话与多步核查使 `AsyncPostgresSaver` 检查点体积呈 `O(N²)` 膨胀时，升级 `langgraph>=1.3.5` 后可直接在原生 `StateGraph` 的 `messages` 等高频追加通道上使用 `DeltaChannel(..., snapshot_frequency=50)` 压至 `O(N)`。**无需为此引入 `deepagents`**。

7. **按模型能力按需屏蔽多模态块的无损视图过滤（`libs/deepagents/deepagents/middleware/unsupported_content.py:117-215`）**
   - **机制**：切换主备模型（如多模态 Gemini 回退到纯文本豆包槽位）时，仅在出站请求视图中将不支持的图片/PDF 块替换为文本占位，**不篡改持久化的会话状态**。
   - **Wings 落地**：未来接入多模态单据图片/合同解析时，可直接将该模式沉淀进 `ModelGateway` 的跨厂商回退清洗层（与 `strip_provider_thought_signatures` 并列）。

8. **按路径/同键拒绝单轮并行写冲突（`libs/deepagents/deepagents/middleware/filesystem.py:220-246`）**
   - **机制**：在单次 LLM 响应内检查是否对同一目标发出了多条并发写操作，命中则直接返回明确错误让模型串行重试。
   - **Wings 落地**：未来支持同一 `WorkItem` 多写工具提案时，可复用该思路在 `ToolPolicyGate` 前置拦截同实体冲突写操作。

### 4.2 潜在坑点与避坑清单

1. **中文场景下的 `NUM_CHARS_PER_TOKEN = 4` 失真**（`filesystem.py:1214`）：该常量按英文 4 字符 ≈ 1 Token 估算；中文汉字通常约为 0.6–1.5 Token/字，照抄 `20_000 * 4 = 80_000` 字符阈值会导致实际上下文已达 50k–120k Tokens 仍不触发卸载。Wings 应按中英文混合保守系数（或按 UTF-8 字节/真实 tokenizer 粗估）校准。
2. **`recursion_limit: 9_999` 成本炸弹**（`graph.py:1108`）：`deepagents` 为长程编码默认把递归上限拉到 9999，直接违背 Wings 低延迟与单 `Ticket` ≤ ¥0.10 红线。
3. **默认 `MemoryMiddleware` 提示词越权风险**（`memory.py:105-170`）：内置指令鼓励 LLM 主动调 `edit_file` 写回用户邮箱和规则偏好；在内部多人协作与强合规场景中，这会造成跨员工视图污染、PII 泄漏与非受控规则漂移。
4. **`StateBackend` 耦合 LangGraph 私有内部常量**（`backends/state.py:7,94-120`）：直接依赖 `langgraph._internal._constants` 的 `CONFIG_KEY_READ` / `CONFIG_KEY_SEND`，在 `langgraph` 大/次版本升级时有破裂风险。
5. **文档与实现漂移警示**：仓库内自动生成的 `libs/deepagents/THREAT_MODEL.md`（L55、L160）仍沿用旧版说明声称默认栈含 `TodoList`，而 `CHANGELOG.md:547` 与 `graph.py:990-1074` 证实 `0.7.0+` 已移除默认挂载。一切架构判断务必以当前源码为准，切勿采信二手文章或过时文档。
6. **并发执行与 `AsyncSession` 冲突**：`SubAgentMiddleware` 的并发 `task` 或原生 LangGraph 的并行 `Send` 子核查均会并发运行多个协程；Wings 若启用并发只读子核查，**每个并发分支必须通过 `async_sessionmaker` 独立开启只读 `AsyncSession`**，严禁共享单个 `AsyncSession` 实例（参见 `loop.py:79-85` 的 `SessionProvider` 设计）。
