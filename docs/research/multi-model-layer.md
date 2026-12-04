# 多模型统一调用层方案及主流模型兼容性调研报告

- **调研日期**：2026-12-04
- **关联 Issue**：`burning148/wings#3`（《调研多模型统一调用层方案及主流模型兼容性》），隶属探索地图 `burning148/wings#1`
- **调研范围**：
  - **五大目标模型提供商**：OpenAI、Anthropic Claude、Google Gemini、字节火山方舟（豆包 / Ark）、DeepSeek
  - **三类统一调用架构**：独立代理网关（LiteLLM Proxy、One-API / New-API）、应用内 SDK / 库抽象（LiteLLM Python SDK、PydanticAI、LangChain 模型适配层、Vercel AI SDK，附 Go 生态 CloudWeGo Eino 参考）、自研薄适配层（OpenAI-compatible + 差异协议薄适配）
- **约束前提**：灵活用工领域生产级 Agent 一期，从 0 到 1、无存量系统、**仅 1 人主力 + AI 协同开发**、低运维负担、强 AI 可导航性；前端倾向 React，后端/Agent 倾向 Python / Go。

---

## 结论速览（Executive Summary）

1. **证伪“纯 OpenAI-compatible 一刀切”假设**：五家厂商中仅 **OpenAI、火山方舟（Ark）、DeepSeek** 的原生协议基于 OpenAI Chat Completions 体系；**Anthropic 官方明确声明其 OpenAI 兼容层仅用于测试评估，会静默忽略 `response_format`、`strict: true` 工具约束、不暴露 Extended Thinking 块且不支持 Prompt Caching**；**Google Gemini 的 OpenAI 兼容层在多轮 Tool Calling 中必须透传非标 `extra_content.google.thought_signature`，否则直接报 HTTP `400`**。因此生产级 Agent **必须对 Anthropic 与 Gemini 走原生协议（或由使用原生 SDK 的库承接）**，不能依赖有损协议翻译。
2. **一期不建议部署独立代理网关（LiteLLM Proxy / One-API / New-API）**：独立网关解决的是“多团队虚拟 Key、租户配额计费、跨语言统一出口”问题；对 1 人冷启动项目，它会凭空引入额外状态基础设施（PostgreSQL + Redis）、多一跳延迟与事件循环阻塞排查面、有损协议转换导致的 Thinking/Caching 失效，以及 LiteLLM 近期真实暴露的 PyPI 供应链安全事件（`1.82.7`/`1.82.8`、`1.107.0`）维护风险。
3. **推荐落地方案（按后端技术栈收敛）**：
   - **若后端选 Python（一期首选）**：采用 **「PydanticAI 原生模型抽象层（`pydantic_ai.models` + `direct` / `Agent`）+ 自研极薄业务 ModelGateway Facade（约 150~250 行）」**。PydanticAI 底层直连 OpenAI / Anthropic / Google GenAI 官方 SDK，并通过 `DeepSeekProvider` 与 `OpenAIProvider(base_url=...)` 原生兼容 DeepSeek 与火山方舟；内建 `ThinkingPart` 跨轮次状态回传、三级结构化输出降级（`NativeOutput` → `ToolOutput` → `PromptedOutput`）、`ModelFallback` 主备切换、`UsageLimits` 与 `genai-prices` 精确成本核算，零额外运维进程，强类型契约极度契合 AI 协同开发。
   - **若后端选 Go**：首选 **CloudWeGo Eino（`eino` + `eino-ext`）**（字节官方开源，原生内置 OpenAI / Claude / Gemini / 火山方舟 Ark / DeepSeek 全部五家模型组件），或基于三家官方 Go SDK（`openai-go`、`anthropic-sdk-go`、`google.golang.org/genai`）自研约 400~600 行薄适配层。
   - **若后端/BFF 选 TypeScript（与 React 同构）**：首选 **Vercel AI SDK（`ai` + `@ai-sdk/*`）**，原生支持五家（方舟走 `@ai-sdk/openai-compatible`）、内置 `Output.object` 结构化降级与统一 `reasoning` 流协议。
4. **演进留缝**：所有业务代码只依赖项目内部定义的薄 Facade（`ModelGateway` 端口），把“任务路由（主力/快模型/推理模型）、重试熔断、主备 Fallback、Token/成本归因”收口在单一模块内；未来团队扩张确需统一管控虚拟 Key 与审计网关时，可零业务入侵切换底层 Base URL 或接入网关。

---

## 一、五大主流模型提供商一线协议与真实坑点核实

本节全部依据五家厂商一手官方文档核实，聚焦生产级 Agent 最容易“上线即踩坑”的四项能力：**Tool Calling、Structured Output、流式与 Thinking/Reasoning 透传、Token 统计与兼容性边界**。

### 1.1 五大厂商核心能力与真实坑点对比矩阵

| 维度 | OpenAI | Anthropic Claude | Google Gemini | 字节火山方舟（豆包 / Ark） | DeepSeek |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **推荐生产协议** | Chat Completions `/v1/chat/completions` 或 Agent 向 **Responses API** `/v1/responses` | **原生 Messages API**（`/v1/messages`）；官方明确 OpenAI 兼容层仅用于测试评估 | **原生 Gemini API**（`google-genai` SDK）；OpenAI 兼容端点有非标字段陷阱 | **OpenAI 兼容 Chat API** `/api/v3/chat/completions` 及 Responses API（或官方 `arkruntime` SDK） | **OpenAI 兼容 Chat API** `https://api.deepseek.com`（Strict Tool 需 `/beta` 端点） |
| **Tool Calling & 并行调用** | 原生支持并行调用（`parallel_tool_calls`）；支持 `strict: true` 严格入参 Schema；注意 Responses API 下强迫单一 `tool_choice` 与并行调用存在细微差异 | 原生支持并行 `tool_use` 与 `strict: true`（受限 Schema 子集）；**要求所有 `tool_result` 块必须集中放在下一条 `user` 消息开头（任意文本之前）**，每个 `tool_use_id` 必须一一对应（跳过/失败需返回 `is_error: true`） | 原生支持并行 `functionCall`；**Gemini 2.5/3/4 思考模型会在工具调用 part 上附带加密 `thought_signature`（并行调用附在首个 `functionCall` 上），多轮回传遗漏直接报 `400`** | 支持标准 OpenAI `tools` 及并行工具调用；支持 `strict: true`（随模型版本开放）；另内置联网搜索/知识库/Remote MCP 等平台工具 | 支持标准 `tools` 及并行调用，**支持在 Thinking Mode 下调用工具**；工具参数 `strict: true` 处于 Beta，需切至 `https://api.deepseek.com/beta` |
| **Structured Output（JSON Schema 严格约束）** | 原生强支持：`response_format: {type: "json_schema", strict: true}`（Responses API 为 `text.format`）；**硬约束**：所有对象必须 `additionalProperties: false` 且全字段入 `required`（可选字段必须写成 `["type", "null"]`） | **原生支持** `output_config.format`（`type: "json_schema"`，基于语法约束解码）；需满足受限 JSON Schema 子集（`additionalProperties: false`、无递归等）。**OpenAI 兼容层会静默忽略 `response_format`** | 原生支持 `response_mime_type: "application/json"` + `response_schema` / JSON Schema（支持 `anyOf`、`$ref`、键序保持）；OpenAI 兼容层在复杂嵌套与 `strict: true` 可选字段上偶发校验偏差 | 支持 `response_format: {type: "json_schema", json_schema: {..., strict: true}}`（部分旧版本/特定接入点仍处 Beta 或仅支持 `json_object`，取决于具体 Doubao Seed 模型版本） | **仅原生支持 `response_format: {type: "json_object"}`**（不提供 `response_format` 级 `json_schema` 强约束），且要求 Prompt 含 `"json"` 字样；严格 Schema 需依赖 `/beta` 的 Strict Tool Calling 或应用层 Pydantic 校验重试 |
| **流式输出 & 增量 Tool Call** | Chat API 走 `choices[0].delta.tool_calls` 分片拼接；Responses API 为语义事件流（`response.function_call_arguments.delta`），**二者流解析器不兼容** | SSE 事件流（`content_block_start` / `content_block_delta` 含 `input_json_delta` / `thinking_delta`），结构清晰但与 OpenAI delta 异构 | 原生流按完整/增量 `functionCall` parts 返回；经 OpenAI 兼容层流式输出时需小心保留 `extra_content` 扩展字段 | 标准 OpenAI SSE `delta.content` 与 `delta.tool_calls` | 标准 OpenAI SSE `delta.content` 与 `delta.tool_calls`；`json_object` 下务必合理设置 `max_tokens` 防止半截 JSON 截断 |
| **Reasoning / Thinking 字段与多轮回传规则** | Responses API 返回独立 `reasoning` item；推理模型需用 `reasoning_effort` 控制；部分推理模型不接受 `temperature` | `thinking` / `redacted_thinking` 内容块带加密签名；**带工具调用的多轮循环中，必须将上轮 `thinking`/`redacted_thinking` 原样回传**；**启用 Extended Thinking 时不能使用强制 `tool_choice`（如 `any` 或指定工具）** | 通过 `reasoning_effort`（兼容层）或 `thinkingConfig` 控制；**Gemini 2.5 Pro / 3 / 4 无法彻底关闭 Thinking**；加密 `thought_signature` **必须原样回传**否则 `400` | 流式为 `delta.reasoning_content`；通过 Chat API `thinking: {type: "enabled" \| "disabled"}` 或 Responses API `reasoning.effort` 控制；带思考标签模型默认开启 | 流式为 `delta.reasoning_content`；支持 `extra_body={"thinking": {"type": "enabled" \| "disabled"}}`；**思考模式下多轮工具调用必须将同轮 `reasoning_content` 回传 API，否则直接报 `400`**（开启新用户轮次时可清空以省 Token）；思考模式限制 `temperature` 等采样参数 |
| **流式 Token 统计与缓存计费** | Chat API 流式默认不返回 `usage`，必须显式传 `stream_options: {"include_usage": true}`（最后一块 `choices=[]` 携带 `usage`）；自动 Prompt Caching | SSE 初始与结束事件分别给出 `input_tokens`、`output_tokens` 及显式 `cache_creation_input_tokens` / `cache_read_input_tokens`；OpenAI 兼容层不支持显式 Prompt Caching | 原生流返回 `usageMetadata`（含 `thoughtsTokenCount`、`cachedContentTokenCount`） | 支持 `stream_options: {"include_usage": true}` 在末 chunk 返回 `usage`；模型调用需注意使用**推理接入点 ID（`ep-...`）或支持的 Model ID** | 兼容 `stream_options: {"include_usage": true}`，返回 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` 及 `completion_tokens_details.reasoning_tokens` |

### 1.2 关键一手事实与必避深坑（带原始引用）

1. **Anthropic OpenAI 兼容层不可用于生产 Agent**：
   - 官方文档（[Anthropic OpenAI SDK Compatibility](https://docs.anthropic.com/en/api/openai-sdk) / [Claude Structured Outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)）明确指出：`https://api.anthropic.com/v1/` 仅面向快速测试与评估。通过该兼容层调用时，`response_format`（JSON mode / `json_schema`）、工具上的 `strict: true`、显式 Prompt Caching 均被忽略或不支持，且 OpenAI SDK 无法标准解析 Claude 的 `thinking` 块；若要使用 `output_config.format`、`strict: true` 工具调用及 [Extended Thinking 与工具交错执行](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)，必须走原生 Messages API。
   - 同时需注意 Claude 原生协议的两个强约束：① [Parallel Tool Use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/implement-tool-use) 要求所有 `tool_result` 块必须置于下一条 `user` 消息最前端；② 启用 Extended Thinking 时若强制指定 `tool_choice`（如 `any` 或具体工具名）会触发 API 报错，只能用 `auto`。
2. **Gemini 3 / 4 与 2.5 思考模型的 `thought_signature` 强制回传坑**：
   - 根据 [Google Gemini Thought Signatures 官方文档](https://ai.google.dev/gemini-api/docs/thought-signatures) 与 [Gemini OpenAI Compatibility 文档](https://ai.google.dev/gemini-api/docs/openai)，现代 Gemini 思考模型在输出 `functionCall` 时会携带加密的 `thought_signature`（并行调用时挂在首个 `functionCall` 上）。在 OpenAI 兼容层下该签名藏在非标字段 `extra_content.google.thought_signature` 中。
   - **真实坑点**：绝大多数“按 OpenAI 标准字段反序列化再重建消息历史”的通用网关或手写封装会直接丢弃 `extra_content`，导致 Agent 多轮工具调用的第二跳稳定抛出 `400 Invalid Argument (Function call is missing a thought_signature in functionCall parts)`。
3. **DeepSeek 思考模式 + 工具调用的 `reasoning_content` 回传坑与 JSON Schema 现状**：
   - 根据 [DeepSeek Thinking Mode 指南](https://api-docs.deepseek.com/guides/thinking_mode) 与 [Function Calling 指南](https://api-docs.deepseek.com/guides/function_calling)，DeepSeek 新一代模型支持在 Thinking Mode 下执行工具调用，但 API 合约规定：**在同一轮用户请求触发的多步工具调用子循环中，必须将 assistant 返回的 `reasoning_content` 原样随 `tool_calls` 回传**，否则抛出 HTTP `400`（`The reasoning_content in the thinking mode must be passed back to the API`）。同样，标准 OpenAI 序列化器会丢弃该非标字段。
   - 在结构化输出上，[DeepSeek JSON Output 指南](https://api-docs.deepseek.com/guides/json_mode)仅提供 `response_format: {"type": "json_object"}`（且必须在 Prompt 中提及 `json`），不提供 OpenAI 式的 `response_format.json_schema` 语法约束解码；若需要严格 Schema 约束，需使用 `https://api.deepseek.com/beta` 端点的 Strict Tool Calling（`strict: true`），或在应用层采用“Tool 输出 / Prompted JSON + Pydantic 校验重试”降级。
4. **OpenAI 两条协议分叉与 `strict: true` 的 Schema 改写负担**：
   - 根据 [OpenAI Structured Outputs 文档](https://platform.openai.com/docs/guides/structured-outputs) 与 [Function Calling 文档](https://platform.openai.com/docs/guides/function-calling)，`strict: true` 要求递归给每个 `object` 注入 `"additionalProperties": false` 并将全部属性放入 `required`（可选字段改为 `anyOf` / `["T", "null"]`），否则直接拒单。
   - 此外，[OpenAI Chat Completions 与 Responses API](https://platform.openai.com/docs/guides/migrate-to-responses) 的输入输出结构与 SSE 事件流完全不同，若一期追求五家统一，以 Chat Completions（或由多模型 SDK 内部按需映射到 Responses API）作为统一抽象更稳妥。
5. **字节火山方舟（豆包 / Ark）的接入点与模型能力分化**：
   - 根据 [火山方舟官方帮助文档（文档库 82379）](https://www.volcengine.com/docs/82379)，Ark 数据面 `/api/v3/chat/completions` 与 OpenAI 协议高度对齐，主流 Doubao Seed 系列支持并行工具调用、`stream_options: {"include_usage": true}`、`thinking: {"type": "enabled" | "disabled"}`、`delta.reasoning_content` 及 `response_format.json_schema`（`strict: true`）。
   - **真实坑点**：① 火山方舟部分模型需在控制台创建推理接入点并使用 `ep-xxxx` ID（或新版支持直接传 Model ID），且同系列不同版本对 `json_schema` 与 `thinking` 参数的支持状态不一致（部分处于 Beta），切模型时需做能力清单（Capability Profile）配置；② 带深度思考标签的模型**默认开启深度思考**，若在低延迟路由/分类节点忘记传 `thinking: {"type": "disabled"}`，会导致延迟暴涨和大量思考 Token 计费。

---

## 二、三类多模型统一调用方案系统对比

### 2.1 方案 A：独立代理网关（LiteLLM Proxy、One-API / New-API）

#### 1. LiteLLM Proxy
- **一手来源**：[LiteLLM Proxy Architecture](https://docs.litellm.ai/docs/proxy/architecture)、[LiteLLM Routing & Fallbacks](https://docs.litellm.ai/docs/routing)、[LiteLLM Volcengine Provider](https://docs.litellm.ai/docs/providers/volcengine)、[GitHub: BerriAI/litellm](https://github.com/BerriAI/litellm)
- **工作原理**：独立部署的 Python（FastAPI/Uvicorn）OpenAI 兼容网关，前端承接 Virtual Key 鉴权与 RPM/TPM 限流，中间经 `Router` 完成负载均衡、重试、冷却（`allowed_fails` / `cooldown_time`）与模型级 `fallbacks`，底层调用 `litellm.completion()` 翻译至 100+ 上游厂商（含 `volcengine/<endpoint-id>`），异步写入 PostgreSQL 与观测回调。
- **优势**：
  - 跨语言统一（Python/Go/TS 均可只用 OpenAI SDK 连网关）。
  - 企业级治理能力齐全：虚拟 Key、按团队/用户预算硬限额、集中式价格表（`model_prices_and_context_window.json`）与 Prometheus 指标。
  - 已专门针对 DeepSeek `reasoning_content`、Anthropic `thinking_blocks` 和 Gemini `thought_signature`（`provider_specific_fields.thought_signature`）做了适配。
- **生产真实风险与代价**：
  - **运维负担重**：生产启用 Key/预算/多实例限流需要同时运维 **LiteLLM Proxy + PostgreSQL + Redis** 三件套。
  - **性能与排障黑盒**：官方文档自身披露存在 Uvicorn/ASGI 事件循环排队延迟（应用日志不可见的 pre-handler queue delay，需监控 `/health/backlog` 与 `x-litellm-overhead-duration-ms`）、大 Payload 缓冲与内存泄漏/OOM 调优问题。
  - **供应链安全警示**：由于在 AI 基础设施中集中掌握所有厂商 API Key，LiteLLM 已多次成为供应链攻击重点目标——官方及安全机构均记录了 `1.82.7` / `1.82.8`（PyPI 投毒）与 `1.107.0` 恶意发布事件，若用于生产必须锁死经 Cosign 验签的官方镜像、禁止浮动标签并建立独立升级回归流程。
  - **版本迭代快、破坏性变更频繁**：适配 100+ 厂商导致依赖树极庞大，升级极易引入边缘协议回归。

#### 2. One-API / New-API
- **一手来源**：[GitHub: songquanpeng/one-api](https://github.com/songquanpeng/one-api)、[GitHub: QuantumNous/new-api](https://github.com/QuantumNous/new-api)
- **工作原理**：Go（Gin）编写的单体/轻量容器网关，定位是“多渠道 API Key 聚合、分发与额度计费资产管理系统”，将不同上游渠道翻译为统一 OpenAI 格式（New-API 扩展了 Claude/Gemini 协议互转与更多推理字段透传）。
- **优势**：Go 单二进制/Docker 部署极轻、内存占用远低于 Python 网关、中文社区与国内模型（豆包/DeepSeek/中转渠道）适配快。
- **对生产级 Agent 的致命短板**：
  - **本质是“渠道分销/计费网关”，而非“Agent 运行时协议层”**：当客户端以 OpenAI 格式穿过网关调用 Claude 或 Gemini 时，属于**有损协议翻译**——上游厂商高频更新的 Agent 特性（Claude Prompt Caching 头失效、Extended Thinking 签名透传、Gemini `thought_signature`、严格 JSON Schema 校验失败时的应用级降级）极易在中间层丢失或滞后。
  - **无法承接语义级 Fallback**：网关只能基于 HTTP 429/5xx 切渠道，无法根据“Structured Output Pydantic 校验失败”或“思考模式与强制工具调用冲突”做应用层智能重试或降级。
  - 仍需独立部署网关服务与数据库（SQLite/MySQL/PostgreSQL），增加 1 人团队的故障点。

---

### 2.2 方案 B：应用内 SDK / 库抽象（LiteLLM Python SDK、PydanticAI、LangChain、Vercel AI SDK、CloudWeGo Eino）

| 代表库 | 适用语言 | 底层协议策略 | 五家原生支持现状 | Structured Output 降级 | Thinking / 签名多轮保真 | Fallback / 重试 / 计费 | 1 人 + AI 协同体验 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **PydanticAI**（[`pydantic/pydantic-ai`](https://github.com/pydantic/pydantic-ai)） | Python | **直连各家官方 SDK**（`openai`、`anthropic`、`google-genai`），无有损协议翻译 | OpenAI / Anthropic / Gemini / DeepSeek 均为一等内置 Provider；火山方舟用 `OpenAIProvider(base_url=...)` + `OpenAIModelProfile` 10 行接入 | **极佳**：内置三级模式 `NativeOutput`（原生 JSON Schema）、`ToolOutput`（工具兜底）、`PromptedOutput`（纯文本兜底）+ Pydantic 校验失败自动回环自修复 | **极佳**：统一 `ThinkingPart` 抽象，自动保留并跨轮回传思考块与签名；支持独立无状态调用 [`pydantic_ai.direct.model_request`](https://ai.pydantic.dev/direct/) | 内置 [`ModelFallback`](https://ai.pydantic.dev/capabilities/model-fallback/)（支持按异常或响应校验触发）、`UsageLimits` 防死循环熔断、官方 [`genai-prices`](https://github.com/pydantic/genai-prices) 精确计费（含缓存与推理 Token） | **极佳**：纯 Python 类型驱动、代码可读性极高、零额外进程、与 OpenTelemetry / Logfire 无缝集成 |
| **LiteLLM Python SDK**（[`BerriAI/litellm`](https://github.com/BerriAI/litellm)） | Python | 库内统一转换为 OpenAI 格式响应 | 全部五家开箱支持（含 `volcengine/`） | 依赖上游透传，复杂 Schema 跨模型降级需业务自写 | 支持 `reasoning_content` / `thinking_blocks` / `thought_signature` 映射，但抽象层复杂偶有边缘 bug | `litellm.Router` 具备最成熟的 `fallbacks` + `allowed_fails`/`cooldown_time` 熔断 + `completion_cost` 计费 | **一般**：依赖树庞大、强动态字典/魔术字段导致 IDE 与 AI 静态导航较差，且需严防 PyPI 供应链风险（可关注新版精简包 `litellm-core`） |
| **LangChain 模型层**（[`langchain-ai/langchain`](https://github.com/langchain-ai/langchain)） | Python / TS | 通过独立包 `langchain-openai` / `langchain-anthropic` / `langchain-google-genai` / `langchain-deepseek` 封装原生 SDK | 五家均支持（火山方舟走 `ChatOpenAI(base_url=...)`） | `with_structured_output(Schema, include_raw=True)` 支持 `json_schema` / `function_calling`，但切 fallback 模型时需手动保证策略兼容 | 思考内容常塞在 `additional_kwargs["reasoning_content"]` 或非统一 block 中，部分场景（如 DeepSeek 思考工具循环）仍需手动修补历史序列化 | `with_fallbacks([...])`、`with_retry()`、`usage_metadata` 统一统计；但无开箱精确成本核算 | **中等**：概念与抽象层级偏重（Runnable/LCEL/多包版本对齐），若只为“多模型调用层”引入 LangChain 显得杀鸡用牛刀 |
| **Vercel AI SDK**（[`vercel/ai`](https://github.com/vercel/ai)） | TypeScript / JS | 直连各家独立 Provider 包（`@ai-sdk/openai`、`@ai-sdk/anthropic`、`@ai-sdk/google`、`@ai-sdk/deepseek`、`@ai-sdk/openai-compatible`） | 五家全覆盖（方舟走 `@ai-sdk/openai-compatible`） | **极佳**：`streamText` + `Output.object(zodSchema)`，且在 Anthropic 遇递归/开放对象等不支持 Schema 时**自动降级为 JSON-tool 模式** | **极佳**：统一可移植 `reasoning` 参数与流式 `part.type === 'reasoning'`，允许 `providerOptions` 精细覆写 | `maxRetries` 内置重试，流式 UI 协议与 React（`useChat`）天然同构；多模型自动 Fallback 需写极简包装或挂 Vercel AI Gateway | **极佳（仅当后端/BFF 选 TS）**：若后端定 Python/Go，引入 Node BFF 只为调模型会增加跨语言维护成本 |
| **CloudWeGo Eino**（[`cloudwego/eino`](https://github.com/cloudwego/eino) + [`eino-ext`](https://github.com/cloudwego/eino-ext)） | Go | 直连各家官方 Go SDK（含 `google.golang.org/genai` 与火山方舟原生 `ark` SDK） | **五家原生一等支持**（`openai`、`claude`、`gemini`、`ark`、`deepseek` 全在 `eino-ext` 中） | 强类型 Tool Calling + 各 Provider 结构化配置 | 原生支持方舟/DeepSeek 推理字段与回调监控 | 强类型 Graph/Chain 编排与 HITL Interrupt/Resume；跨 Provider Fallback 与成本表需自行补齐薄封装 | **良好（仅当后端选 Go）**：Go 生态目前最贴合国内+海外五家模型的生产框架 |

---

### 2.3 方案 C：自研薄适配层（OpenAI-compatible + 差异协议薄适配）

- **典型架构**：在项目内定义统一的 Domain Port（例如 `ModelPort`：`generate()` / `stream()`），内部维护 **3 个极薄的原生适配器**（而不是 1 个通用 OpenAI 适配器）：
  1. `OpenAICompatAdapter`（基于官方 `openai` SDK）：服务 **OpenAI、火山方舟（Ark）、DeepSeek**，通过显式的 `ModelProfile`（能力标志位表）处理三者差异：
     - OpenAI：支持 `json_schema` strict、强制 `additionalProperties: false`、`stream_options.include_usage=True`；
     - 火山方舟：`base_url=https://ark.cn-beijing.volces.com/api/v3`、显式控制 `thinking.type`、`delta.reasoning_content`；
     - DeepSeek：工具调用思考模式下在同轮子循环保留 `reasoning_content` 回传、非 `/beta` 端点将 `json_schema` 自动降级为 `json_object` + Prompt Schema + 本地 Pydantic 校验重试。
  2. `AnthropicAdapter`（基于官方 `anthropic` SDK）：原生走 Messages API，完整支持 `output_config.format`、`strict: true` 工具、Prompt Caching、`thinking`/`redacted_thinking` 原样回传、以及 `tool_result` 前置聚合。
  3. `GeminiAdapter`（基于官方 `google-genai` SDK）：原生走 Gemini API，自动保真 `thought_signature`、`response_schema` 约束与 `usageMetadata`。
- **优势**：
  - **绝对可控与零黑盒**：无第三方框架升级破坏性变更、无供应链大依赖树、每行协议转换代码均在仓库内可被 AI 直接阅读与单元测试覆盖。
  - **精准掌控业务级韧性**：限流重试（`tenacity`）、主备模型按错误类型/超时/Schema 校验失败自动 Fallback、按租户/业务单据的精确成本归因完全贴合灵活用工领域模型。
- **劣势与隐性维护成本**：
  - **前期样板代码与协议追踪负担**：要手写并长期维护 3 套流式 Tool Call 增量拼装、3 套 Thinking 块与签名回传、3 套 JSON Schema 规范化器（OpenAI strict 改写 vs Claude 受限子集 vs Gemini Schema 差异），保守需 **800~1,500 行高密度胶水代码 + 大量契约测试**。
  - 每当 OpenAI Responses API 演进、Claude 推出新 Adaptive Thinking 参数或 Gemini 4 调整签名规则时，这 1 人开发者必须亲自翻文档修适配器——这正是 **PydanticAI 模型层** 已经替全社区维护好的非差异化苦活。

---

## 三、全维度综合决策矩阵（结合“1 人 + AI 协同开发”约束）

| 评估维度 | 独立代理网关（LiteLLM Proxy / New-API） | 应用内重型/聚合 SDK（LiteLLM SDK / LangChain） | 应用内原生协议模型层 + 极薄业务 Facade（**推荐：PydanticAI / Eino / Vercel AI SDK**） | 纯自研薄适配层（3 套官方 SDK 手写封装） |
| :--- | :--- | :--- | :--- | :--- |
| **Tool Calling（并行 + 多轮）保真度** | ⭐⭐⭐（New-API 跨协议易丢特性；LiteLLM 较好但有代理层翻译 bug 风险） | ⭐⭐⭐⭐（LiteLLM 偶有映射滞后；LangChain 需配齐各 provider 包） | ⭐⭐⭐⭐⭐（直连官方 SDK，完整保留 Claude `tool_result` 语义、Gemini `thought_signature`、DeepSeek `reasoning_content`） | ⭐⭐⭐⭐⭐（完全掌控，但须手写维护三套状态机与流式增量拼装） |
| **Structured Output 严格约束与降级** | ⭐⭐（网关无法感知应用层 Schema 校验失败并触发自动降级/自修复） | ⭐⭐⭐⭐（LangChain 支持较好；LiteLLM 需业务自补降级） | ⭐⭐⭐⭐⭐（PydanticAI 三级 `Native`/`Tool`/`Prompted` + 自动校验自修复；Vercel AI SDK 自动降级） | ⭐⭐⭐⭐（可控，但需手写三家 Schema 清洗器与降级重试循环） |
| **流式输出 & Thinking/Reasoning 透传** | ⭐⭐⭐（多一跳 SSE 转发与缓冲，调试流中断困难） | ⭐⭐⭐⭐（字段名与结构在不同 provider 间仍存在边角不一致） | ⭐⭐⭐⭐⭐（统一 `ThinkingPart` / `reasoning` 流事件，保留加密签名） | ⭐⭐⭐⭐⭐（完全按前端 SSE 协议定制，但三套流解析器开发量大） |
| **Token 统计、成本核算、限流与 Fallback** | ⭐⭐⭐⭐⭐（天然强项：虚拟 Key、RPM/TPM、集中成本账本） | ⭐⭐⭐⭐（LiteLLM Router 的冷却/熔断最全；LangChain 缺开箱计费） | ⭐⭐⭐⭐⭐（`ModelFallback` + `UsageLimits` + `genai-prices` + 极薄 Facade 补齐业务级限流/熔断/账本） | ⭐⭐⭐⭐（全部自控，但需自建价格表更新机制与冷却器） |
| **运维复杂度（1 人开发）** | ⭐（需额外部署网关 + PG + Redis，多一层故障面与安全升级面） | ⭐⭐⭐⭐（零额外进程，但 LiteLLM 依赖树庞大且需严防供应链风险） | ⭐⭐⭐⭐⭐（零额外进程，随主后端单体发布，依赖清晰轻量化） | ⭐⭐⭐⭐⭐（零额外进程，依赖最少） |
| **AI 协同开发可导航性与维护成本** | ⭐⭐（问题横跨业务代码 + YAML 配置 + 外部网关黑盒，AI 难端到端排障） | ⭐⭐⭐（LiteLLM 动态参数多；LangChain 抽象层深） | ⭐⭐⭐⭐⭐（强静态类型 + 清晰源码 + 薄业务 Facade 隔离，AI 极易理解与编写单测） | ⭐⭐⭐（代码都在本仓但协议胶水占比高，分散 1 人在灵活用工核心业务上的精力） |

---

## 四、针对本项目的落地架构建议（供 Issue #6 架构选型直接引用）

### 4.1 推荐选型策略：分层“薄 Facade + 原生协议库”

为了兼顾 **“协议零失真”**、**“零额外运维”** 与 **“不被单一框架锁死”**，建议采用以下二层结构：

```text
[灵活用工 Agent 业务编排 / 用例层]
          │  (仅依赖本仓强类型接口与领域事件)
          ▼
[自研极薄 ModelGateway Facade (~150-250 行)]
  ├── 能力路由表（按场景分档：routing/extraction 用快模型，复杂匹配/合规审查用旗舰/思考模型）
  ├── 统一配置与密钥管理（ModelProfile：显式声明每家/每模型是否支持 strict JSON、是否默认开 thinking）
  ├── 韧性策略（主备跨厂商 Fallback 链 + 超时/429 指数退避重试 + 简单滑动窗口限流）
  └── 统一观测与成本账本（记录 request_id、provider、model、input/output/cached/reasoning tokens、折算费用）
          │
          ▼
[原生协议多模型执行库（不自造协议翻译轮子）]
  ├── Python 栈首选：PydanticAI 模型层（pydantic_ai.models + direct.model_request / Agent）
  │     ├── OpenAI       -> OpenAIChatModel / OpenAIResponsesModel (原生 openai SDK)
  │     ├── Anthropic    -> AnthropicModel (原生 anthropic SDK)
  │     ├── Gemini       -> GoogleModel (原生 google-genai SDK)
  │     ├── DeepSeek     -> OpenAIChatModel(provider=DeepSeekProvider())
  │     └── 火山方舟 Ark  -> OpenAIChatModel(provider=OpenAIProvider(base_url="https://ark.cn-beijing.volces.com/api/v3"))
  └── (备选) Go 栈首选：CloudWeGo Eino (eino-ext: openai / claude / gemini / ark / deepseek)
```

### 4.2 五家模型统一落地契约（一期防踩坑清单）

1. **Structured Output 统一降级链（必须内置）**：
   - 定义业务 Schema 时统一使用强类型模型（Python Pydantic v2 / Go Struct + JSON Schema），并在 Facade 层按 `ModelProfile` 自动分流：
     - **Level 1（优先）**：OpenAI / Claude / Gemini / 支持 `json_schema` 的豆包 Seed 接入点 → 走原生严格 `json_schema`（自动补齐 `additionalProperties: false` 与可空字段）。
     - **Level 2（自动降级）**：DeepSeek 或遇复杂递归/开放字典 Schema → 自动切换为 **Tool Output**（强约束单次工具调用回填结构）或 `json_object` + Prompt 注入 Schema。
     - **Level 3（校验自修复）**：所有响应落地前必须过本地 Pydantic 强校验；校验失败将精准错误摘要回喂模型自动重试 1~2 次，仍失败则触发跨厂商 Fallback 模型。
2. **Thinking / Reasoning 状态机隔离规范**：
   - 统一内部消息模型包含显式 `thinking_parts`（携带 `content` 与不透明 `signature` / `provider_metadata`），**禁止将消息历史粗暴降维成 `{role, content}` 字典后再重建**。
   - **默认显式开关**：在 `ModelProfile` 中显式配置每个任务的思考模式——对火山方舟豆包等“默认开启深度思考”的模型，在分类、字段抽取、简单查询节点**必须显式传 `thinking: {"type": "disabled"}`**，避免隐性延迟与 Token 账单飙升。
   - **跨厂商 Fallback 清洗规则**：当单轮请求失败触发跨厂商 Fallback（例如从 DeepSeek 切到 Claude 或 Gemini）时，**必须剥离源厂商专属的加密 `signature` / `thought_signature` 仅保留纯文本上下文**，避免目标厂商因不识别异构签名而二次报 `400`。
3. **流式输出与 Token 核算规范**：
   - 对外向 React 前端输出统一的领域 SSE 事件协议（如 `thinking.delta`、`text.delta`、`tool.call`、`tool.result`、`approval.required`、`done` + `usage`），彻底屏蔽五家底层 SSE 差异。
   - 所有 OpenAI 兼容通道（OpenAI / 方舟 / DeepSeek）强制默认附加 `stream_options: {"include_usage": true}`；成本核算基于 `genai-prices`（或轻量可热更 JSON 单价表，特别维护豆包与 DeepSeek 人民币/美元价格及缓存命中价），并按“单次 Agent Run”累计 `UsageLimits` 硬上限防止死循环烧钱。
4. **演进到独立网关的触发阈值（何时才考虑加网关）**：
   - 仅当未来出现以下任一需求时，才通过 Facade 配置无缝引入独立网关（如自建 Go 轻量网关或严格验签锁版的 LiteLLM Proxy / 云托管网关）：① 多业务线/多团队共享 API Key 并需要独立财务分账与配额审批；② 多语言微服务都需要统一调模型且需集中合规审计出口；③ 高并发 QPS 下需要跨多实例分布式 Redis TPM 限流与多区域多 Key 池化调度。

---

## 五、参考一手来源清单（Primary Sources）

### 模型提供商官方文档
1. OpenAI Structured Outputs Guide: https://platform.openai.com/docs/guides/structured-outputs
2. OpenAI Function Calling Guide: https://platform.openai.com/docs/guides/function-calling
3. OpenAI Responses API Migration Guide: https://platform.openai.com/docs/guides/migrate-to-responses
4. Anthropic OpenAI SDK Compatibility: https://docs.anthropic.com/en/api/openai-sdk
5. Anthropic Structured Outputs: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
6. Anthropic Extended Thinking: https://platform.claude.com/docs/en/build-with-claude/extended-thinking
7. Anthropic Tool Use Implementation & Parallel Tool Use: https://platform.claude.com/docs/en/agents-and-tools/tool-use/implement-tool-use
8. Google Gemini API OpenAI Compatibility: https://ai.google.dev/gemini-api/docs/openai
9. Google Gemini API Thought Signatures: https://ai.google.dev/gemini-api/docs/thought-signatures
10. Google Gemini API Structured Output: https://ai.google.dev/gemini-api/docs/structured-output
11. Google Gemini API Function Calling: https://ai.google.dev/gemini-api/docs/function-calling
12. 火山引擎·火山方舟大模型平台官方文档（文档库 82379）: https://www.volcengine.com/docs/82379
13. DeepSeek Thinking Mode Guide: https://api-docs.deepseek.com/guides/thinking_mode
14. DeepSeek Function Calling Guide: https://api-docs.deepseek.com/guides/function_calling
15. DeepSeek JSON Output Guide: https://api-docs.deepseek.com/guides/json_mode

### 开源网关与多模型 SDK 官方文档/仓库
16. LiteLLM GitHub Repository: https://github.com/BerriAI/litellm
17. LiteLLM Proxy Architecture: https://docs.litellm.ai/docs/proxy/architecture
18. LiteLLM Routing, Retries, Cooldowns & Fallbacks: https://docs.litellm.ai/docs/routing
19. LiteLLM Volcengine Provider Docs: https://docs.litellm.ai/docs/providers/volcengine
20. One-API Official Repository: https://github.com/songquanpeng/one-api
21. New-API Official Repository: https://github.com/QuantumNous/new-api
22. PydanticAI Official Repository & Models Overview: https://github.com/pydantic/pydantic-ai 、https://ai.pydantic.dev/models/
23. PydanticAI Model Fallback & Thinking & Direct API: https://ai.pydantic.dev/capabilities/model-fallback/ 、https://ai.pydantic.dev/capabilities/thinking/ 、https://ai.pydantic.dev/direct/
24. Pydantic `genai-prices` Official Repository: https://github.com/pydantic/genai-prices
25. LangChain Chat Models Docs: https://docs.langchain.com/oss/python/langchain/models
26. Vercel AI SDK Official Docs & Repository: https://ai-sdk.dev/docs/foundations/providers-and-models 、https://github.com/vercel/ai
27. CloudWeGo Eino & Eino-Ext Official Repositories (Go): https://github.com/cloudwego/eino 、https://github.com/cloudwego/eino-ext
