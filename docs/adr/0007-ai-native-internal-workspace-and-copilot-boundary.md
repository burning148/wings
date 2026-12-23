---
status: accepted
---

# 采用单一内部 AI-native 智能工作空间、真实员工账号鉴权与内外部只读查证分界

面向人力服务商内部员工（`处置专员` 与 `风控审核员`）重构为单一纯净的 AI-native 智能工作空间：前端全面移除演示工具、10 剧本生成器、重置沙盒、Prompt 溯源、回归导出与 Token 预算监控等工程要素，且不保留隐藏运维路由（修订 [ADR-0006](./0006-postgres-audit-otel-and-layered-eval-loop.md) 的前端边界，使审计与评测回归能力纯粹下沉至后端数据库与 CLI）；采用标准 `StaffAccount`（邮箱/手机号 + 密码，基于 PostgreSQL `staff_accounts` 表与签名 HttpOnly Cookie 会话）完成真实登录并自动绑定岗位视野，彻底消除登录选角色与界面切身份控件。同时延伸 [ADR-0004](./0004-read-only-agent-tools-and-deterministic-guardrails.md) 的信任分界：外部接入事件（`Ticket` / `ComplianceReview`）继续执行严格的主体标识强绑域，而已鉴权的内部员工 `WorkThread` 对话副驾驶开放跨主体纯只读查证（零工、班次、结算、批次与即席合规预审），但任何对外写副作用（`OutboundMessage`、人工接管、升级转交与重开纠偏）仍仅能在员工显式一键确认后由确定性节点落盘执行；主界面采用极简双分区单侧栏、流式人话进度折叠摘要、内联微调草稿卡与底部自然语言指令替代传统多 Tab 与多按钮表单工作台。

## Considered Options

- **多角色混装单应用 + 登录身份选择器**：让用户在一套前端内自行挑选零工、企业或内部岗位进入，看似功能齐全实则充满测试演示感，无法形成专注真实的生产级用户体验。
- **保留 `/ops` 隐藏前端路由承载演示与回归导出**：虽可暂留工作台调试入口，但会在产品代码库与构建产物中持续残留非业务界面与交互噪音，违背纯净产品定位。
- **对内部员工 Copilot 直接开放 LLM 写工具**：虽能省去确认环节，但一旦模型误判意图或文本歧义就可能绕过核对直接外发答复或篡改业务状态，破坏零误发合规底线。

## Consequences

- **生产产品体验与工程运维彻底分离**：真实用户仅看到围绕 `待你确认` 与自由 `WorkThread` 的对话式工作空间，后端 `agent_run_traces`、`audit_events` 与离线 Eval/导出流程通过 CLI 与服务端静默维护，审计留痕无损保留。
- **后续实现需补齐真实鉴权与内部只读 Copilot 接口**：上线前需落地 `StaffAccount` 账号登录、岗位鉴权中间件以及面向内部只读查证的 `WorkThread` 对话编排接口。

> **演进注记**：内部员工 `WorkThread` 副驾驶已由 [ADR-0008](./0008-platform-core-and-vertical-workitem-plugins.md) 与 [ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) 统一纳入单一 LangGraph 运行时与 `ToolPolicyGate` 分级写工具策略（低风险写工具可确定性直通，中高风险与关键变更仍强制经 `ActionProposal` 确认卡片显式批准）；前端采用后端驱动的通用 `WorkItem` 与 `ActionProposal` 投影。

> **演进注记**：[ADR-0017](./0017-rbac-data-scope-permission-system-provider-resilience-and-coarse-budget.md) 保持一线业务员的纯净 AI 工作空间不变，同时为具备管理权限的账号（含新增内置角色`系统管理员（SystemAdmin）`）开放独立路由的「权限与组织管理」中心，并将固定双角色鉴权升级为「功能权限点 + 权限角色 + 三级数据域范围」完备权限模型。
