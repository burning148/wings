---
status: accepted
---

# 采用同库 PostgreSQL 业务审计真相源 + 可插拔 OTel 观测，与确定性优先的分层离线评测闭环

一期在“1 人主力开发、单一 PostgreSQL 底座、高合规司法存证、严格单单成本红线（≤ ¥0.10）”约束下，在线可观测性与离线评测体系确立四项核心架构取舍：
1. **在线审计与可观测双轨解耦**：`delivery_and_audit` 深模块在单一 PostgreSQL 内维护不可变的 `agent_run_traces`（含单轮内每次模型调用与工具调用的脱敏 `step_spans`、Token 与估算费用、TTFT/总耗时及版本五元组）与 `audit_events`（裁决 Diff、引证核验与 `Reopen & Amend` 链）作为业务与司法存证唯一真相源；完整 LLM 原始瀑布图通过标准 OpenTelemetry（OTel）按需导出至外部 OTLP 后端（开发态默认零额外容器或挂载单容器 Arize Phoenix，生产可无缝切 Langfuse），主系统不强依赖常驻的重型外部观测栈。
2. **确定性优先的三层离线评测与跨家族裁判**：基于 `pytest` + 极薄 `evals/` 模块（引入 `openevals`/`agentevals` 评估原语），拆分 L1 确定性契约与护栏回归（`model_gateway` Fake Adapter，零 LLM 费用，每次 PR 硬阻断）、L2 真模型烟测与黄金集主备对比（发版/改 Prompt/换模型前跑豆包与 Gemini 矩阵）与 L3 脚本化多轮追问回放；约 80% 核心指标（路由、`RiskLevel`、工具轨迹、`EvidenceCitation`、PII 零泄露、AI 标识、成本/延迟）由确定性代码断言裁决，仅 2 项软质量（C 端答复清晰克制与无越权承诺、B 端改写建议可用性）交由跨家族 LLM-as-a-Judge 评判（严禁同模型自评）。
3. **两层漏斗式线上失败回流**：系统自动捕获并按失败模式去重 4 类高信号事件（`Reject & Takeover`、实质性 `Edit & Approve`、`Reopen & Amend`、确定性护栏/熔断故障）形成全自动待诊池；通过一键导出冻结脱敏工具快照并草拟标准 JSONL 回归用例，经开发者轻量 PR Review 后晋升合入 Git 回归集 `evals/datasets/regressions/`，拒绝无人值守直接写入黄金门禁集。
4. **Prompt 版本治理（Git 唯真相源 + 工作台只读检视）**：所有 Prompt 坚持 Code-as-Config（Git 静态版本化 + 启动内容指纹 `name_vN@sha256[:8]`），禁止一期在线热更绕过离线 Eval 门禁；同时提供只读 Prompt 检视视图与 Trace 一键溯源查看，兼顾可观测体验与零热更事故风险。

## Considered Options

- **将自托管 Langfuse v3 或商业 LangSmith 作为主系统必选 Trace 底座**：Langfuse v3 自托管需额外部署维护 ClickHouse + Redis + MinIO/S3，显著突破 1 人单库低运维红线；商业 LangSmith 存在厂商锁定且不适合作为劳资争议司法存证的本地真相源。
- **离线评测依赖“LLM 扮演零工自由对话”与“同模型 LLM-as-a-Judge 全面打分”**：自由对话模拟器引入不可控漂移与翻倍 Token 成本；将安全/事实红线交由 LLM 裁判或同家族自评会带来评判噪声与自评偏见，无法兑现 100% 零幻觉与 PII 零泄露硬门禁。
- **线上失败与人工审批修改全自动直接写入 CI 黄金门禁集**：一线 `CaseSpecialist` 的临时口吻偏好、个案通融或突发同类故障雪崩会迅速污染黄金集分布（Benchmark Rot），导致 CI 频繁误报阻塞正常发布。
- **一期自研可在线编辑与热更新的 Prompt 管理后台（CMS）**：简单的数据库文本编辑极易因改坏模板变量/防注入分隔符或绕过 Eval 门禁而打挂高合规主链路；补齐草稿/审批/灰度/回滚流则属重度造轮子（二期若确有非技术运营调词需求，优先直接集成 Langfuse Prompt Management）。

## Consequences

- **零额外基础设施即可全链路审计与门禁守门**：单容器 PostgreSQL 即可支撑完整单次模型/工具调用审计、成本归因、工作台只读 Prompt 溯源以及 L1 零费用 CI 硬阻断回归；需要深度 Span 瀑布图对比时再按需开启 OTLP 导出器对接 Phoenix/Langfuse。
- **所有指标波动可按五元组精确归因**：每条 `agent_run_traces` 与离线 Eval 报告强制落盘 `(git_sha, prompt_version, rule_set_version, model_provider, model_id)`，配合版本化 Git 黄金集（60~80 条全量 + 15~20 条 `smoke`）与主备双厂商矩阵评测，可清晰对比 Prompt、规则或模型切换前后的收益与回归。
- **合规红线与主业务数据严格零明文泄露**：`agent_run_traces`、`audit_events`、OTel Span 与导出回流的回归用例草稿均统一仅落脱敏文本，与 ADR-0004 的双侧脱敏与合成假 PII 机械断言保持 100% 一致。

> **演进注记**：前端工作台的只读 Prompt 溯源与回归用例导出界面已由 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md) 正式下线；后端同库 PostgreSQL 审计存证、OTel Span 导出以及 CLI 评测回流链路保持为唯一工程接口，继续全量有效。

> **演进注记**：[ADR-0017](./0017-rbac-data-scope-permission-system-provider-resilience-and-coarse-budget.md) 正式取消单 `Ticket` ≤ ¥0.10 费用硬门禁，并将不可变 `AuditEvent` 覆盖范围扩展至权限/账号变更 Diff、批量明细查询、查看加密原件与越权拦截；新能力离线 Eval 扩充、自动化安全红队与线上失败自动聚类晋升流暂划出本轮演进路线图，既有一期 `evals/` 套件原样保留。
