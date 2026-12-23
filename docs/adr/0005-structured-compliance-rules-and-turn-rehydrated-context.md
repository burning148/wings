---
status: accepted
---

# 采用版本化结构化合规规则库与按轮确定性上下文重构（一期不引入向量检索与跨轮长寿命 Checkpoint）

一期法规检索与多轮上下文工程坚持“强确定性、零幻觉引证、严格成本可控”原则，确立两项核心架构取舍：
1. **法规知识库与检索**：在单一 PostgreSQL 内新增独立的第 7 个深模块 `compliance_knowledge`（相对 ADR-0001 原定 6 模块的显式演进），将国家核心红线与上海/深圳城市用工参数以版本化结构化 **合规规则（`ComplianceRule`）** 管理，作为 `intake_and_guard` 前置红线快筛与 `search_compliance_rules` 检索工具的单一真相源；一期检索采用结构化过滤（类别 + 国家/城市管辖区）结合 PostgreSQL 原生 `pg_trgm` 与精编同义词打分，**不引入 Embedding 模型与 `pgvector` 向量检索**。
2. **多轮上下文工程与记忆边界**：每个服务工单（`Ticket`）的每一轮跟进均启动独立的 LangGraph 执行线程（`thread_id = ticket:{id}:turn:{turn_no}`，在可观测层以统一 `session_id = ticket_id` 串联），进入第 2/3 轮时由确定性装配器从 PostgreSQL 领域实表重构精简上下文包（前轮脱敏对话与正式 `OutboundMessage` 终稿 + 前轮已核验 `EvidenceCitation` 结构化键值台账），**不做跨轮 Checkpoint 复用、不做 LLM 历史摘要、不建可逆 PII 映射表，且一期完全关闭跨工单长期用户记忆**。

## Considered Options

- **一期引入 `pgvector` + 第三方 Embedding API 混合检索**：面对一期 30~80 条精编法规红线与两城参数，引入向量化会带来额外 Embedding 模型厂商依赖与维度锁定、文本切片断章及召回漂移评测负担，收益远低于确定性结构化检索；待二期扩展至百城政策或海量非结构化案例时，再沿 `compliance_knowledge` 切缝在内部叠加混合检索适配器。
- **跨 3 轮复用同一长寿命 LangGraph Checkpoint（`thread_id = ticket:{id}`）**：在强审计、带人工 `Edit & Approve` 改写且轮次间隔常跨小时/跨天的工单场景中，复用旧 Checkpoint 既容易导致“Checkpoint 内 AI 原始草稿”与“真实发出的 `OutboundMessage` 人工终稿”脑裂，也会在跨发版升级图结构/工具 Schema 时引发反序列化故障；同时原始 `ToolMessage` 堆积或 LLM 摘要压缩都会威胁数值保真与 ≤ ¥0.10 单单成本红线。
- **将法规库收纳在 `domain_ledger` 内部并保持 6 模块总数**：会迫使 `intake_and_guard` 反向依赖业务底盘，且容易与工作台一键 `Reset Sandbox` 的业务仿真数据生命周期耦合；独立为 `compliance_knowledge` 后依赖单向清晰，Demo Sandbox 与 Eval Fixtures 可共用同一套只读版本化法规基线。

## Consequences

- **法条引证 100% 零幻觉与未覆盖城市 Fail-Closed**：前置快筛命中规则可直接预注入当轮上下文及其 `evidence_index`，后置护栏以“前轮已核验白名单 ∪ 当轮工具返回 `evidence_index`”校验 `rule_code@version` 与关键数值；遇到非上海/深圳等未覆盖城市或检索空结果时显式返回 `unsupported_jurisdiction` / `no_matching_rule` 并转 `ApprovalRequest`，杜绝模型凭记忆编造地方口径。
- **单轮近似纯函数、天然支持单轮回放与分层熔断**：`AsyncPostgresSaver` 仅承担单轮内 `ApprovalRequest` 挂起/恢复的短期检查点并可按 TTL 清理；单轮执行强制受限于超长原文先全量快筛再转人工（> 2,000 / 4,000 字符）、≤ 4 次工具调用、≤ 5 步推理、单轮 ¥0.04 / 单工单累计 ¥0.08 费用硬熔断以及第 4 次追问前置零 Token 熔断。
- **合规预审复审串联最小豁免**：虽关闭跨工单长期记忆，但针对携带 `previous_review_id` 的 `ComplianceReview` 复审单，允许确定性注入上一单已落盘的违规项清单与裁决摘要，支持逐项核验用工企业整改情况。

> **演进说明**：面向百城政策与长文法规的 `pgvector` 混合检索、PostgreSQL 受控规则版本发布/回滚流、组织级 `历史判例（PrecedentCase）` 及静默 `Dreaming` 私有 `员工工作记忆（StaffMemory）` 演进方案已由 [ADR-0014](./0014-hybrid-compliance-knowledge-rule-governance-precedents-and-dreaming-memory.md) 正式定案；本 ADR 的结构化红线快筛、未覆盖城市 Fail-Closed 与单工单按轮重构原则继续保留。
