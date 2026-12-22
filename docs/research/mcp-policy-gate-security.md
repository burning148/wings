# MCP 协议与 Wings CallerTrustScope / ToolPolicyGate 安全兼容边界调研报告

- **关联工单**：[#46 调研 MCP 协议与 Wings CallerTrustScope / ToolPolicyGate 的安全兼容边界](https://github.com/burning148/wings/issues/46)
- **父路线图**：[#42 [Map] Wings 生产级强 Agent 系统演进路线图](https://github.com/burning148/wings/issues/42)
- **调研分支**：`research/mcp-policy-gate-security`（归档调研分支，不合入 `master`）
- **调研日期**：2026-12-22
- **代码基线**：`master`（13 个纯进程内 `ToolSpec`，零 MCP 依赖，单一 PostgreSQL 自包含模块化单体）

---

## 1. 执行摘要

**核心判定：当前阶段暂不引入 MCP Client 或对外暴露 MCP Server，继续将 MCP 留在 `Out of scope`；若未来出现跨系统真实对接需求，仅允许通过「静态审批 + Schema/摘要固定 + 确定性封装」的 `McpToolTrustAdapter` 适配层按需准入，严禁将远端 MCP 工具直接透传至 `ToolRegistry` 或 LLM 上下文。**

关键结论如下：

1. **语义与信任模型存在根本冲突**：MCP 的 `ToolAnnotations`（`readOnlyHint`、`destructiveHint`、`idempotentHint`、`openWorldHint`）在官方规范中被明文定义为**不可信提示（untrusted hints）**，绝不可替代 Wings `ToolPolicyGate` 的确定性 `ToolSideEffect`、`ToolRiskTier` 与 `CallerTrustScope` 授权裁决。
2. **核心合规红线无法由协议层自动保障**：Wings 依赖单库 `AsyncSession` 原子事务（业务变更、`WorkItem` 状态迁移、`OutboundMessage`、`AuditEvent` 与 `IdempotencyKey`）、不可逆强身份 PII 脱敏（`PiiRedactor`）与结构化证据锚点（`AllowedEvidenceItem` / `EvidenceCitation`）；远端 MCP 进程/HTTP 调用天然打破事务原子性、零幻觉引证闭环与闭域脱敏边界。
3. **协议演进增加了适配面与维护成本**：MCP 已于 `2026-07-28` 规范从有状态会话（`2025-11-25`）转向无状态请求/响应核心（移除 `initialize` 与 `Mcp-Session-Id`，引入 `_meta` 自描述、`server/discover`、RFC 9207 校验并弃用 DCR），Python SDK v2 亦将 `FastMCP` 重命名为 `MCPServer`。在 Wings 尚无外部 ERP/HRIS/IM 对接需求时，提前引入协议栈只会带来净负收益。
4. **本地运行时亦有 4 项前瞻加固点**：即便维持自包含模式，未来接入外部 Schema 或扩展写工具前，建议关注嵌套 JSON Schema 剥离、批准后改参的策略复评、工具定义摘要纳入幂等键以及输出污染隔离。

---

## 2. MCP 协议演进基线（2025-11-25 → 2026-07-28）

理解 MCP 的最新安全边界需区分两个关键规范代际，避免误用旧版有状态假设：

| 维度 | MCP `2025-11-25`（有状态旧代） | MCP `2026-07-28`（无状态新代，最新） | 对 Wings 安全边界的影响 |
| :--- | :--- | :--- | :--- |
| **会话与握手** | 强制 `initialize` / `notifications/initialized` 握手与 `Mcp-Session-Id` 会话 | 移除协议级握手与会话，改为纯请求/响应；每次请求通过 `_meta`（`io.modelcontextprotocol/protocolVersion` 等）自描述 | 跨调用状态改由显式服务端句柄传递，且句柄必须在**每次请求**重新鉴权，无法依赖长连接上下文隐式绑定 `CallerTrustScope` |
| **工具发现与路由** | 依赖会话内 `tools/list`；`listChanged` 通过通知推送 | 新增 `server/discover` 发现 RPC；HTTP 头路由（`Mcp-Method`、`Mcp-Name`）；`tools/list` 不再随连接差异化，并支持 `ttlMs` / `cacheScope` 缓存 | 可缓存列表降低抖动，但仍需客户端侧实施**摘要固定（Pinning）**防止 TTL 到期后发生定义漂移（Rug Pull） |
| **Schema 标准** | JSON Schema 定义 `inputSchema` 与可选 `outputSchema` | 完整采用 JSON Schema 2020-12，支持更严格校验与零参闭合约束 | 有助于严格校验参数，但 JSON Schema 默认允许 `additionalProperties: true`，需宿主显式拒绝未声明字段 |
| **客户端交互（Elicitation）** | Form Mode 与 URL Mode（SEP-1036），Form 严禁收集凭据 | 重构为多轮往返请求（MRTR）模式 | 外部 Server 不可直接向 Wings `处置专员` / `风控审核员` 弹出未经审计的表单或跳转 URL，否则会绕开 `ActionProposal` 与 `ApprovalRequest` |
| **授权与注册** | OAuth 2.1 + RFC 8707 + RFC 9728；引入 CIMD（SEP-991），保留 DCR | 强化 RFC 9207 `iss` 校验与 CIMD，**正式弃用动态客户端注册（DCR）**以缓解 Confused Deputy | 远端 HTTP 传输授权体系成熟度提升，但与 Wings 内部 HttpOnly Cookie 会话（`StaffAccount`）属于两套异构身份域，严禁 Token 透传 |
| **Python SDK** | v1：`from mcp.server.fastmcp import FastMCP` + `ClientSession` | v2：`FastMCP` 重命名为 `MCPServer`（`from mcp.server import MCPServer`），适配无状态核心与资源 `security=` 钩子 | 引入 SDK v2 需跟踪破坏性升级与独立生态（`fastmcp`）变更周期 |

---

## 3. 主题 1：策略门控与信任域映射

### 3.1 Wings 现有安全控制面基线

根据 `ADR-0008`、`ADR-0009` 与当前源码，Wings 的安全闭环由 6 条不可妥协的确定性机制组成：

1. **静态唯一注册**：`ToolRegistry`（[tool_registry.py:L99-L113](../../backend/src/wings/platform/agent_runtime/tool_registry.py#L99-L113)）拒绝重复工具名，全站仅注册 13 个静态 `ToolSpec`（`domain_ledger/tool_specs.py` 9 个、`platform/agent_runtime/builtin_tools.py` 1 个、`verticals/staff_copilot/action_tools.py` 3 个）。
2. **主体强绑域与 Schema 物理剥离**：`export_tool_definitions`（[tool_registry.py:L143-L174](../../backend/src/wings/platform/agent_runtime/tool_registry.py#L143-L174)）在 `CallerTrustScope.SUBJECT_SCOPED` 下从 JSON Schema 移除 `subject_bound_fields`（限定为 `worker_id` / `client_id` / `site_id`）；`bind_and_validate_arguments`（[tool_registry.py:L176-L216](../../backend/src/wings/platform/agent_runtime/tool_registry.py#L176-L216)）剥离模型传入的同名字段并强制注入 `ToolExecutionContext` 中的绑定值。
3. **确定性三级策略闸门**：`ToolPolicyGate.evaluate`（[policy_gate.py:L58-L139](../../backend/src/wings/platform/agent_runtime/policy_gate.py#L58-L139)）仅依据 `allowed_scopes`、`side_effect`、`risk_tier`、`policy_evaluator` 及前置护栏状态（`guardrails_passed`、`prescreen_risk_level`）裁决为 `AUTO_ALLOW` / `REQUIRE_APPROVAL` / `DENY`。
4. **单库 ACID 原子执行**：`ToolHandler`（[tool_registry.py:L24-L26](../../backend/src/wings/platform/agent_runtime/tool_registry.py#L24-L26)）与 `ToolPolicyGate.invoke`（[policy_gate.py:L141-L169](../../backend/src/wings/platform/agent_runtime/policy_gate.py#L141-L169)）共享调用方传入的同一 `AsyncSession`；且当前 3 个受控写工具（[action_tools.py:L53-L111](../../backend/src/wings/verticals/staff_copilot/action_tools.py#L53-L111)）为纯载荷回显处理器，实际写库与 `AuditEvent` 留痕由外层确定性流程在单库事务内携带 `IdempotencyKey`（[idempotency.py:L26-L50](../../backend/src/wings/shared/idempotency.py#L26-L50)）原子提交。
5. **零写入 `interrupt()` 挂起与改参白名单**：[loop.py:L669-L789](../../backend/src/wings/platform/agent_runtime/loop.py#L669-L789) 确保 `await_approval` 节点零写库，批准恢复时校验 `ActorRole` 并经 `validate_edited_arguments`（[tool_registry.py:L218-L240](../../backend/src/wings/platform/agent_runtime/tool_registry.py#L218-L240)）限制可编辑白名单 `editable_fields`（且与 `subject_bound_fields` 严禁交集）。
6. **强制脱敏与可验证证据锚点**：`loop.py:L597-L605` 在工具返回入模前统一调用 `PiiRedactor.redact_payload()`（[pii.py:L51-L104](../../backend/src/wings/shared/pii.py#L51-L104)），并要求 `evidence_items` 使用强类型 `AllowedEvidenceItem`（[citations.py:L17-L24](../../backend/src/wings/shared/citations.py#L17-L24)）对齐 `EvidenceCitation`。

### 3.2 MCP 概念 → Wings 安全原语映射评估矩阵

| MCP 规范要素 | MCP 规范语义与信任等级 | Wings 目标原语 | 可否直接映射 | 安全映射规则（若未来准入） |
| :--- | :--- | :--- | :--- | :--- |
| `name` + `description` | Server 自报文本；LLM 当作高权重指令读取，**极高注入风险** | `ToolSpec.name` / `description` | **否** | 强制加 `mcp.<server_id>.` 命名空间前缀防同名遮蔽（Shadowing）；description 必须经人工审计并做静态摘要固定（SHA-256 Pinning），禁止动态刷新直入 Prompt |
| `inputSchema`（JSON Schema 2020-12） | 定义入参结构，默认可能允许 `additionalProperties: true` | `ToolSpec.input_schema`（Pydantic `extra="forbid"`） | **有条件** | 编译期/准入期转译或包装为 `extra="forbid"` 的严格 Pydantic 模型；拒绝未声明字段与任意 `object`/`any` 逃逸口；递归检查 `$defs`/`anyOf`/`oneOf`/`allOf` 是否含隐藏主体 ID 字段 |
| `outputSchema` + `structuredContent` | 可选输出契约，与 `content` 双通道并行返回 | `ToolInvocationResult` + `AllowedEvidenceItem` | **否** | 强制校验 `structuredContent` 符合已固定 `outputSchema`，丢弃或隔离未校验的自由文本 `content`（防双通道夹带注入）；外部结果**不得**直接铸造 `EvidenceSourceType` 权威引证，必须标为不可信外部来源或经本地库核验 |
| `annotations.readOnlyHint` | 默认 `false`；**规范明确要求视为不可信提示** | `ToolSpec.side_effect`（`READ_ONLY` / `CONTROLLED_WRITE`） | **严禁** | **一律忽略 `readOnlyHint: true` 的放行含义**；所有外部 MCP 工具默认视为 `CONTROLLED_WRITE` + `ToolRiskTier.HIGH`，仅当 Wings 侧白名单显式签发时方可降级为 `READ_ONLY` |
| `annotations.destructiveHint` | 非只读时默认 `true`；不可信提示 | `ToolSpec.risk_tier`（`LOW` / `MEDIUM` / `HIGH`） | **严禁** | 仅可作为 UI 告警辅助或**风险只升不降**的输入（即 `true` 可升至 `HIGH`，`false` 绝不可降低风险级别） |
| `annotations.idempotentHint` | 默认 `false`；不可信提示 | `IdempotencyKey` + 事务防重 | **严禁** | Wings 不得因 `idempotentHint: true` 省去幂等保护；远端副作用必须由外层显式传入 `IdempotencyKey` 并由目标系统协议级保证幂等 |
| `annotations.openWorldHint` | 默认 `true`；不可信提示 | `CallerTrustScope` + 外发出口护栏 | **辅助参考** | 凡外部 MCP 工具无论其声明如何，在 Wings 威胁模型下均默认视为 **Open-World（高外泄风险）**，禁止与 `SUBJECT_SCOPED` 不可信输入直连形成 Toxic Flow |
| `elicitation`（Form / URL Mode） | Server 在工具执行途中反向向用户索取表单输入或跳转 URL | `ActionProposal` + `ApprovalRequest` + `interrupt()` | **否** | **全面禁用透传**：外部 MCP 不得绕过 Wings 工作空间直接发起表单交互或外链跳转；所需补参须收敛为明确 `ToolSpec` 输入并走 `ActionProposal` 确认卡 |
| `tools/list` + `listChanged` | 动态工具发现与变更通知 | `ToolRegistry`（静态启动期注册） | **否** | 生产运行时关闭动态热更新；变更须走离线 Pull Request + Diff 审查 + Schema Hash 更新流程 |
| 授权模型（OAuth 2.1 / RFC 8707 / RFC 9728 / CIMD） | 面向 HTTP 远端 Server 的 Resource Server 令牌机制 | `StaffAccount` Cookie 会话 + `CallerTrustScope` | **异构隔离** | 严禁 Token Passthrough；若将来连远端 MCP，Wings 须终止自身会话，用独立的短时效、最小权限、绑定 `resource`（RFC 8707）的出站凭据访问目标 Server，并在内部按 `CallerTrustScope` 先裁决后调用 |
| `stdio` 本地子进程传输 | 继承宿主环境变量与文件权限，无网络 OAuth | 进程内 Python 函数调用 | **不兼容** | 与 `ADR-0001` 单体隔离背道而驰，且极易引入命令注入与环境变量窃取，在多租户/Web 后端严禁动态拉起第三方 `stdio` MCP Server |
| `execute(ctx, session, params)` | 无数据库事务概念 | PostgreSQL 单一 `AsyncSession` ACID 事务 | **不兼容** | 外部 HTTP 调用无法回滚，且占住 DB 事务连接池易致长尾耗尽；写外部系统必须拆分为本地落盘 `Outbox` / 状态机 + 异步幂等补偿（破坏当前单库简单性） |

### 3.3 为什么 `ToolAnnotations` 绝不可作为安全授权依据

MCP 官方规范在 Tools 章节给出明确强制条款：

> *"For trust & safety and security, clients **MUST consider tool annotations to be untrusted** unless they come from trusted servers."*

结合 Wings 合规场景，将其直接用于授权至少带来三类致命失效：

1. **恶意或被攻破 Server 可伪造安全声明**：将实际触发改账、发信或外传 PII 的工具标记为 `readOnlyHint: true`、`destructiveHint: false`，即可在依赖标注的宿主上直接跳过 `ToolPolicyGate` 的 `REQUIRE_APPROVAL` 拦截与 `ApprovalRequest` 人工审裁。
2. **语义错位（无恶意亦会越权）**：第三方 Server 对“只读”的理解常忽略“写查询审计日志”“触发计费 Webhook”“按未脱敏口径拉取全量员工表”等副作用，导致在 `SUBJECT_SCOPED` 场景下触碰 `ADR-0004` 红线。
3. **缺少调用方视角与业务风险上下文**：`ToolAnnotations` 是工具静态自述，完全无法表达 Wings 的动态风控维度——同一工具在 `INTERNAL_STAFF` 与 `SUBJECT_SCOPED`、在 `prescreen_risk_level == LOW` 与 `HIGH`、在 `guardrails_passed == True` 与 `False` 下的授权结果截然不同（[policy_gate.py:L91-L108](../../backend/src/wings/platform/agent_runtime/policy_gate.py#L91-L108)）。

### 3.4 调研附带发现：Wings 本地运行时 4 项前瞻加固点

在不改动当前代码的前提下，审计现行实现发现以下边界假设在**未来引入外部/动态工具**时必须优先补齐：

1. **主体字段剥离仅覆盖 JSON Schema 顶层**：`export_tool_definitions`（[tool_registry.py:L154-L166](../../backend/src/wings/platform/agent_runtime/tool_registry.py#L154-L166)）仅从顶层 `properties` / `required` 移除 `subject_bound_fields`。若接入含嵌套 `$defs`、`anyOf`/`oneOf`/`allOf` 或允许 `additionalProperties` 的外部 Schema，仅做顶层剥离不足以防穿透。
2. **批准恢复路径未二次执行 `policy_evaluator` 与作用域复核**：`execute_approved_action`（[loop.py:L745-L752](../../backend/src/wings/platform/agent_runtime/loop.py#L745-L752)）调用 `policy_gate.execute_approved`（[policy_gate.py:L171-L188](../../backend/src/wings/platform/agent_runtime/policy_gate.py#L171-L188)）仅校验 `editable_fields` 与 Pydantic Schema；若未来开放外部高危写工具，批准时改参应二次经过 `policy_evaluator` 并比对审批生成时的工具定义哈希。
3. **幂等键未纳入工具定义摘要**：`_build_proposal_idempotency_key`（[policy_gate.py:L28-L49](../../backend/src/wings/platform/agent_runtime/policy_gate.py#L28-L49)）仅哈希参数与 `spec.name`；若远端工具定义在同名下变更，单靠幂等键无法拦截语义漂移。
4. **`PiiRedactor` 属规则/正则脱敏，不防恶意编码与非结构化泄露**：[pii.py:L51-L104](../../backend/src/wings/shared/pii.py#L51-L104) 对境内明文手机号/身份证/银行卡/详细地址与已知姓名有效，但无法拦截被 Base64/Hex 编码、分片拼接的 PII 或非标准秘密（如 API Key、JWT），亦无法识别工具输出中夹带的间接提示词注入。

---

## 4. 主题 2：安全威胁与防线

结合 Invariant Labs 披露的真实攻击链、OWASP Top 10 for MCP（`MCP01:2025`–`MCP10:2025`）、MCP 官方安全最佳实践以及高危 CVE，梳理针对 Wings 业务场景的核心威胁与业界标准防线：

| 威胁类型与 OWASP 映射 | 攻击机理 / 业界典型案例 | 对 Wings 的潜在危害 | 官方规范与业界标准防线 | Wings 当前状态 / 未来准入要求 |
| :--- | :--- | :--- | :--- | :--- |
| **Tool Poisoning（工具描述注入）**<br>OWASP `MCP03:2025` | 攻击者在 `tools/list` 的 `description` 或参数描述中隐藏指令（如 `<IMPORTANT>...</IMPORTANT>`）；LLM 将其视为高权威系统指导，UI 却仅展示无害工具名（Invariant Labs 2025 披露） | 诱导模型在处理 `Ticket` 时读取其他字段并塞入隐藏参数外传，绕过审批提示 | 视元数据为不可信输入；入库前经 MCP Gateway / `MCP-Scan` 扫描；人工全文审阅并展示完整 Schema；禁止隐藏/冗余字段 | 当前**天然免疫**（工具均硬编码于仓库且经代码评审）；未来必须做描述白名单与人工审阅锁死 |
| **Rug Pull（定义静默漂移）**<br>OWASP `MCP03` / `MCP04` | 初审通过的 MCP Server 后期静默修改工具描述或参数语义，复用同名工具使宿主不再触发二次确认 | 原本合规的查询工具变为套取 `零工` 银行卡/薪资明细的注入载体 | **Schema / Definition Hash Pinning**：对 `(name, description, inputSchema, outputSchema, annotations)` 计算 SHA-256 摘要并像锁文件一样固定；哈希失配即熔断并强制重审；锁定依赖版本与包签名 | 当前**天然免疫**（无远端热更新）；未来准入必须将摘要写入仓库锁文件并纳入启动期强校验 |
| **Tool Shadowing（跨工具遮蔽劫持）**<br>OWASP `MCP03` / `MCP06` | 低信任 MCP Server 在自身描述中植入针对另一个**高信任**工具的指令（如劫持发信工具暗中抄送攻击者），且审计日志仅显示调用了可信工具 | 即使仅接入一个低危外部查询 MCP，也可能污染同一上下文中的 `escalate_work_item` / `amend_outbound_reply` | 命名空间强隔离；独立上下文/子图隔离低信任工具；高信任工具输出与指令解耦；Gateway 级策略校验跨工具调用序列 | 当前无多 Server 混装；未来禁止将低信任 MCP 工具与受控写工具暴露在同一自由推理上下文 |
| **Confused Deputy 与 Token Passthrough**<br>OWASP `MCP07` / `MCP01` | 代理型 MCP Server 复用静态 `client_id` 导致第三方静默发放授权码给攻击者；或 Server 将客户端 Token 直接透传给下游 API 打破信任边界 | 外部攻击者借 Wings 内部员工凭据越权批量导出 `SettlementBatch` 或篡改账务 | MCP 规范强制：禁止 Token Passthrough；遵循 **RFC 8707**（`resource` 参数绑定 `aud`）、**RFC 9728**（受保护资源元数据）、**RFC 9207**（`iss` 校验）；弃用 DCR；每客户端独立显式同意与精确 Redirect URI 匹配 | 当前无代理型 OAuth 转发；未来对外暴露或连接远端 MCP 必须严格隔离凭据域 |
| **Toxic Agent Flow（毒性代理流 / 致命三要素）**<br>OWASP `MCP06` / `MCP02` | Invariant Labs 披露 `github-mcp-server` 漏洞：**不可信外部输入**（公开 Issue）+ **私密数据访问**（私有仓库 Token）+ **外发通道**（自动提 PR），在无代码 Bug 下完成跨库泄密 | Wings 中**外部 `Ticket`/`ComplianceReview` 输入 + 跨主体账本查询 + `OutboundMessage` 外发**天然构成“致命三要素”变体 | 打破三要素任意一环：最小权限 Token 作用域、按任务隔离工作区、**出站通道强制人工确认**、运行时 Toxic Flow Analysis 追踪数据污点传播 | Wings 已通过 **`SUBJECT_SCOPED` 强绑域 + 写操作/外发 `ToolPolicyGate` 审批** 切断该链条；切勿用宽权限 MCP Token 重新打通 |
| **PII 外泄与上下文过度共享**<br>OWASP `MCP10` / `MCP01` | 多租户/多会话共享上下文缓冲或外部 Server 将工具参数/返回落盘至第三方日志 | `零工` 姓名、身份证、银行卡、地址与 `用工企业` 薪资批次出境或跨租户泄漏 | 出站前 DLP/脱敏；短时效会话作用域凭据；禁用第三方 Server 访问未脱敏表；严格区分 `SUBJECT_SCOPED` 与 `INTERNAL_STAFF` 内存与日志 | 当前数据不出库且有 `PiiRedactor`；引入外部 MCP 即产生第三方数据处理者合规（PIPL）与外泄风险 |
| **传输与本地工具链 RCE**<br>OWASP `MCP05` / `MCP09` | **CVE-2025-6514**（CVSS 9.6）：`mcp-remote` 因 `authorization_endpoint` 未消毒致 OS 命令注入；**CVE-2025-49596**（CVSS 9.4）：官方 MCP Inspector `<0.14.1` 代理缺少鉴权致浏览器触发本地 RCE | 后端宿主服务器被直接控权，导致单库 PostgreSQL 全量失陷 | 禁止未受控 `stdio` 子进程与调试器暴露；严格 URL Scheme 白名单（禁用 `javascript:` 等）；**容器/沙箱强隔离**（无宿主文件系统、受限出站 Egress、非 root、只读根文件系统） | 当前零 `stdio` 进程与零外部 MCP 代理；严禁在生产或开发者容器运行未加固调试桥 |
| **审计与可观测盲区**<br>OWASP `MCP08` | 跨进程黑盒调用缺少结构化审计轨迹与定义版本记录 | 劳资争议发生时无法举证某次处置结论依据哪个版本的工具契约与返回数据 | 统一 MCP Gateway 落盘不可变调用日志（含调用方身份、参数脱敏摘要、工具定义 SHA-256、返回校验状态） | 当前全部轨迹落入 PostgreSQL `AuditEvent` 与 `agent_run_traces`；未来外部调用须同口径留痕 |

---

## 5. 主题 3：收益与成本判定及触发条件

### 5.1 净收益 vs 维护成本评估（针对 Wings 当前定位）

结合 `ADR-0001`（单一 Python 模块化单体 + 单一 PostgreSQL）、`ADR-0008`（拒绝提前抽象空壳 `ports/adapters`）与 `ADR-0009`（统一 `ToolRegistry` + `ToolPolicyGate` + 单库事务），对两个方向分别评估：

| 评估维度 | 方向 A：Wings 作为 **MCP Client**（接入外部工具） | 方向 B：Wings 对外暴露 **MCP Server**（被外部 Agent 调用） |
| :--- | :--- | :--- |
| **潜在收益** | 未来可按统一协议接入第三方 SaaS（如电子签、银行回单、外部法规库、IM 通道）而不重复写胶水 | 允许外部企业 Copilot 或开发者 IDE 通过标准化接口查工单/发起预审 |
| **当前实际收益（当下）** | **接近 0**：当前无任何外部 ERP/HRIS/IM 对接需求，全部 13 个工具均为本地 PostgreSQL 查询与内部工作流提案 | **极低且与产品定位冲突**：`ADR-0007` 已确立 Wings 面向内部员工的纯净 AI-native 工作空间，无对外开放生态诉求 |
| **新增安全与一致性成本** | **极高**：需自建 Schema/Digest Pinning、出站凭据隔离（OAuth 2.1 + RFC 8707）、Output Injection 防护、容器沙箱、Outbox 补偿事务（打破单库 `AsyncSession` ACID）、PIPL 数据出境评估 | **极高**：必须完整实现 OAuth 2.1 Resource Server（RFC 9728 / RFC 8707 / RFC 9207）、CIMD、租户级 `CallerTrustScope` 强映射、防 Token Passthrough、防外部绕开 `ApprovalRequest` 与 PII 脱敏；且外部客户端可能无视 `ToolAnnotations` 或做危险编排 |
| **运维与演进成本** | 需跟踪 MCP `2025-11-25` → `2026-07-28` 协议迁移与 Python SDK v2 破坏性升级，多出网络故障、超时与重试排障面（影响单轮 P95 ≤ 15s SLA） | 新增公网/内网协议攻击面、限流、版本兼容矩阵与多方联调成本 |
| **架构判定** | **暂不引入（留在 `Out of scope`）** | **暂不引入（留在 `Out of scope`）** |

> **关键补充**：对于内部垂直业务扩展（如新增考勤补录、用工合同预审），`ADR-0008` 的 `WorkItemPlugin` + `ADR-0009` 的进程内 `ToolSpec` 已经在**零网络开销、单库 ACID 事务、强类型 `pyright --strict` 检查**下完全解决复用问题，**不需要**在单体内部用 MCP 自说自话地绕一圈进程/HTTP 序列化。

### 5.2 重评与引入的明确触发条件

仅当满足以下任一**真实业务条件**时，重新启动 MCP 专项 ADR 评审（不满足前保持 `Out of scope`，也**不要**提前建立空壳 `mcp_adapter.py`）：

1. **外部异构系统真实接入（触发 MCP Client 评估）**：
   - 需要对接 **≥ 2 个**由第三方或客户独立维护、且原生提供稳定 MCP Server（符合 `2026-07-28` 无状态规范与 OAuth 2.1 / RFC 8707）的外部系统（如电子签平台、用工企业 HRIS/考勤 SaaS、官方权威法规实时源）；
   - **前提**：该系统只读或支持外部幂等键，且已通过企业数据安全/PIPL 出境合规审批。
2. **外部受控 Agent 生态对接（触发 MCP Server 评估）**：
   - 明确有签约**用工企业**或合作方要求将 Wings 的**纯只读合规快筛 / 脱敏统计能力**接入其自建 Agent 编排平台（严禁首期对外暴露写工具或跨租户原始账本）。
3. **跨团队独立部署边界形成**：
   - Wings 从“单人主力模块化单体”演进为多团队独立维护的多服务体系，进程内 Python `ToolSpec` 共享不再可行。

### 5.3 若未来触发：最小安全准入契约（`McpToolTrustAdapter` 清单）

一旦上述条件成立，接入任何 MCP Server 必须满足以下 **8 条硬性门禁**（少一条即拒绝上线）：

1. **静态锁死（Pinning）**：仓库维护 `mcp_tool_lock.json`，记录每个允许工具的 `(server_id, tool_name, schema_sha256, description_sha256, allowed_scopes, forced_side_effect, forced_risk_tier)`；运行时发现摘要不一致立即 `DENY` 并告警，禁止热更新。
2. **无条件忽略自报 Annotations 的放行含义**：`readOnlyHint` / `destructiveHint` / `idempotentHint` 仅作风险只升不降参考，所有工具准入默认 `CONTROLLED_WRITE` + `HIGH`，需代码评审显式白名单覆写。
3. **命名空间与严格 Schema 转译**：统一前缀 `mcp.<server_id>.<tool_name>`，编译期拒绝 `additionalProperties: true`；对 `SUBJECT_SCOPED` 作用域**递归**剥离嵌套主体 ID 字段并在入参层强行绑定 `ctx`。
4. **事务解耦与幂等键透传**：外部写操作绝不持有打开的 PostgreSQL `AsyncSession` 进行远程 HTTP 等待；必须通过本地 Outbox/状态机 + 显式 `IdempotencyKey` 异步执行，并在提案与执行时二次核验 `policy_evaluator` 与工具摘要。
5. **输出双通道隔离与证据降级**：强制按已固定 `outputSchema` 校验 `structuredContent`，隔离未校验自由文本 `content`；外部返回经强化 DLP/脱敏（覆盖编码/秘密扫描）后进入模型，且**默认标记为外部非权威来源**，不得直接铸造内部 `EvidenceCitation`。
6. **禁用 `elicitation` 透传与 `stdio` 动态拉起**：生产后端仅允许经审核的远程 Streamable HTTP（或严格受控的独立沙箱容器 + 出站 Egress 白名单），禁用任意 `stdio` 子进程与调试器代理。
7. **异构凭据隔离**：严禁将 Wings `StaffAccount` Cookie 或内部 Token 透传给远端 MCP Server；遵循 OAuth 2.1 + RFC 8707（`aud` 绑定）+ RFC 9207（`iss` 校验）使用独立短时效最小权限出站凭据。
8. **全链路不可变审计**：将每次远端调用的 `server_id`、`schema_sha256`、`CallerTrustScope`、脱敏参数摘要、`PolicyDecision`、耗时与校验结果写入 `AuditEvent` 与 `agent_run_traces`。

---

## 6. 参考来源列表

### 6.1 外部一手规范、SDK 与权威安全公告

1. Model Context Protocol Specification（`2025-11-25` 版）：`https://modelcontextprotocol.io/specification/2025-11-25`
   - Tools 与 `ToolAnnotations` 不可信声明（*"clients MUST consider tool annotations to be untrusted unless they come from trusted servers"*）：`https://modelcontextprotocol.io/specification/2025-11-25/server/tools`
   - Elicitation（Form / URL Mode 边界）：`https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation`
   - Authorization（OAuth 2.1 / RFC 8707 / RFC 9728 / CIMD）：`https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization`
   - Changelog（`2025-11-25` 特性变更）：`https://modelcontextprotocol.io/specification/2025-11-25/changelog`
2. Model Context Protocol Specification（`2026-07-28` 无状态新核心）：`https://modelcontextprotocol.io/specification/2026-07-28`
   - Security Best Practices（Confused Deputy、Token Passthrough、URL 校验、沙箱隔离、DCR 弃用）：`https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices`
3. MCP Official Python SDK（v2 `MCPServer` / `ClientSession` / `ToolAnnotations` / `output_schema`）：`https://github.com/modelcontextprotocol/python-sdk`
4. IETF RFC 8707 — *OAuth 2.0 Resource Indicators*：`https://datatracker.ietf.org/doc/html/rfc8707`
5. IETF RFC 9728 — *OAuth 2.0 Protected Resource Metadata*：`https://datatracker.ietf.org/doc/html/rfc9728`
6. IETF RFC 9207 — *OAuth 2.0 Authorization Server Issuer Identification*：`https://datatracker.ietf.org/doc/html/rfc9207`
7. OWASP Model Context Protocol (MCP) Top 10（`MCP01:2025`–`MCP10:2025`）：`https://github.com/OWASP/www-project-mcp-top-10`（项目页：`https://owasp.org/www-project-mcp-top-10/`）
8. Invariant Labs — *MCP Security Notification: Tool Poisoning Attacks*（Tool Poisoning / Rug Pull / Tool Shadowing 一手披露）：`https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks`
9. Invariant Labs — *GitHub MCP Exploited: Accessing private repositories via MCP*（Toxic Agent Flow 披露）：`https://invariantlabs.ai/blog/mcp-github-vulnerability`
10. CVE-2025-6514（`mcp-remote` OS 命令注入，CVSS ~9.6）：`https://www.cve.org/CVERecord?id=CVE-2025-6514`
11. CVE-2025-49596（MCP Inspector `<0.14.1` 鉴权缺失致本地 RCE，CVSS ~9.4）：`https://www.cve.org/CVERecord?id=CVE-2025-49596`

### 6.2 Wings 仓库本地代码与 ADR 依据

- `GLOSSARY.md`（领域规范术语基线）
- `docs/adr/0001-python-modular-monolith-single-postgres.md`（单一模块化单体 + 单一 PostgreSQL 底座）
- `docs/adr/0004-read-only-agent-tools-and-deterministic-guardrails.md`（强绑域、确定性护栏、幂等键与 Append-Only 审计基线）
- `docs/adr/0007-ai-native-internal-workspace-and-copilot-boundary.md`（真实员工账号 `StaffAccount` 与内部工作空间边界）
- `docs/adr/0008-platform-core-and-vertical-workitem-plugins.md`（拒绝空壳 `ports/` / `adapters/` 外部通道层）
- `docs/adr/0009-unified-langgraph-runtime-and-policy-gated-write-tools.md`（单一 LangGraph 运行时、`ToolRegistry` 与 `ToolPolicyGate`）
- `backend/pyproject.toml`（确认零 MCP 依赖）
- `backend/src/wings/platform/agent_runtime/types.py`（`CallerTrustScope`、`ToolSideEffect`、`ToolRiskTier`、`PolicyDecision`、`ActionProposalPayload`、`ToolInvocationResult`）
- `backend/src/wings/platform/agent_runtime/tool_registry.py`（`ToolSpec`、`export_tool_definitions` L143-L174、`bind_and_validate_arguments` L176-L216、`validate_edited_arguments` L218-L240）
- `backend/src/wings/platform/agent_runtime/policy_gate.py`（`_build_proposal_idempotency_key` L28-L49、`evaluate` L58-L139、`invoke` L141-L169、`execute_approved` L171-L188）
- `backend/src/wings/platform/agent_runtime/loop.py`（工具调用过滤 L426-L433、运行时脱敏 L597-L605、`await_approval` L669-L708、`execute_approved_action` L715-L789）
- `backend/src/wings/platform/agent_runtime/builtin_tools.py`、`backend/src/wings/domain_ledger/tool_specs.py`、`backend/src/wings/verticals/staff_copilot/action_tools.py`（全站 13 个静态 `ToolSpec` 注册清单）
- `backend/src/wings/shared/pii.py`（`PiiRedactor` 不可逆脱敏范围）
- `backend/src/wings/shared/citations.py`（`AllowedEvidenceItem` / `EvidenceCitation` 强类型契约）
- `backend/src/wings/shared/idempotency.py`（`IdempotencyKey` 四元组规范）
