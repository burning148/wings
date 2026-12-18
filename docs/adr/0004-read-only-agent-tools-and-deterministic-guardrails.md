---
status: accepted
---

# Agent 工具层 100% 纯只读强绑域，写副作用与安全校验全面下沉确定性护栏

一期 Agent 运行时中，暴露给 LLM 的全部 Tools 严格限定为 **100% 纯只读查询工具**，且禁止模型自由传入 `worker_id` 或 `client_id` 等主体标识（统一由确定性运行时上下文强绑定，仅开放时间范围、单据类型等过滤参数）。所有带状态变更的写库副作用（落盘 `DispositionPlan`、生成 `ApprovalRequest`、变更 `Ticket`/`ComplianceReview` 状态、写入 `OutboundMessage` 与审计事件）均移出 LLM Tool 层，收口到确定性外层 LangGraph 节点中以单一 PostgreSQL ACID 事务 + 业务幂等键执行，并辅以“风险等级只升不降、`EvidenceCitation` 强一致核验、外发 PII 复检、代码层强制注入 AI 显式标识”的确定性后置护栏。

## Considered Options

- **将发回复、建审批单、修改状态封装为 LLM Write Tools（靠 Prompt 约束与 Tool 审批拦截）**：符合不少通用 Agent 教程的直观写法，但一旦遭遇提示词注入、模型幻觉参数或 LangGraph 恢复重跑，极易产生横向越权、绕过审批误外发或重复副作用；且一期业务底盘本就禁止自动改账，开放写 Tool 徒增攻击面。
- **信任 LLM 自主评估风险等级与自我添加 AI 显式标识**：无法兑现灵活用工场景下高危劳资投诉拦截召回率 ≥ 98%、零幻觉引证 = 100%、PII 零明文外泄 = 100% 与 AI 标识覆盖率 = 100% 的一票否决合规底线。

## Consequences

- **根除横向越权与幻觉误外发**：即便外部输入触发提示词注入，模型既无跨主体查询参数可用，也无任何写库/外发工具可调；任何规则预判的高危单据不可被模型降级绕过审批，任何未能在工具返回载荷中核验通过的数值或法条引证均会被后置护栏拦截转入 `ApprovalRequest`。
- **事务原子性与审计可追溯**：确定性写节点包裹在单库 ACID 事务内并携带 `(entity_type, entity_id, turn_no, action_type)` 业务幂等键，单步失败可原子回滚；已落盘的 `OutboundMessage` 与审计轨迹采用 Append-Only 禁止物理删除，事后发现误判通过“重开纠偏（`Reopen & Amend`）”追加更正记录，满足劳资争议司法存证要求。
- **二期受控写能力扩展路径**：未来若开放受控业务写操作（如经审批后同步考勤补录工单），仍沿用本架构——由 LLM 产出结构化纠偏建议载荷，经 `ApprovalRequest` 人工批准后由确定性外层执行节点带幂等键调用下游接口，而非直接向 LLM 暴露裸写 Tool。

> **演进注记**：
> - 已鉴权的内部员工 `WorkThread` 对话副驾驶只读查证信任边界已由 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md) 明确延伸（允许已登录员工主动发起跨主体纯只读检索与即席合规检查）；外部事件输入的主体强绑域规则以及“写副作用 100% 收口确定性节点 + 显式人工确认”的合规铁律维持不变。
> - “100% 禁止 LLM 注册写工具”的一刀切限制已由 [ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) 正式修订为“允许通过统一 `ToolRegistry` 注册写工具 + 确定性 `ToolPolicyGate`（`AUTO_ALLOW / REQUIRE_APPROVAL / DENY`）分级审批 + 单库 ACID 事务幂等执行”；原有主体强绑域、确定性护栏、业务幂等键与 Append-Only 审计底线继续全量有效。
