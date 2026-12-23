---
status: accepted
---

# 统一工作会话管理、员工账号级会话视图状态与多会话后台并行执行

延伸 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md) 的极简单侧栏原则与 [ADR-0008](./0008-platform-core-and-vertical-workitem-plugins.md) 的统一工作空间模型，不再在用户交互与会话管理层面将自由对话与业务处置事项割裂为两套体系：所有 `工作会话（WorkThread）` 提供完全一致的重命名、置顶、归档与软删除体验。为同时保障「员工整理个人会话绝不影响同事」与 [ADR-0006](./0006-postgres-audit-otel-and-layered-eval-loop.md) 的合规留痕底线，所有管理状态统一下沉至按 `(staff_id, thread_id)` 隔离的 `会话视图状态（ThreadViewState）` 表（`staff_thread_states`，承载 `custom_title`、`pinned_at`、`archived_at`、`deleted_at`），底层 `服务工单（Ticket）`、`合规预审单（ComplianceReview）`、`对外答复（OutboundMessage）`、`审计事件（AuditEvent）` 及运行追踪表保持只读不可损毁；软删除采用立即隐藏加 5 秒撤销提示（不设独立回收站），对仍处于 `pending` 的会话执行归档/删除时弹出二次确认而不强行阻断，且已归档或已软删除的会话在收到新的外部业务跟进重新进入 `pending` 时自动唤醒回活跃列表。在主流 Agent 交互体验上，确立五项标准机制：① 新对话采用懒创建（进入 `/` 空白画布不落库，发出首条消息时原子建会话并同步 `/threads/<id>` URL 深链）；② 侧栏采用「待你确认（无待办自动收起）→ 已置顶 → 时间分组（今天/昨天/近 7 天/更早）+ 轻量已归档入口」及游标分页，并复用 PostgreSQL `pg_trgm` 支持标题与消息正文全文检索及 `Ctrl/Cmd + K` 快捷搜索；③ 每轮 AI 回复将脱敏后的思考与工具执行轨迹持久化至 `work_thread_messages.trace_json`；④ 将 Agent 运行协程与单次 SSE HTTP 连接解耦，允许用户切换会话或刷新页面时原会话在后台继续并行执行并自动落盘（侧栏展示运行状态，切回可重连续看），仅在用户显式点击「停止生成」时中止执行并将用户提问、已输出的部分回复与已完成步骤落盘保留；⑤ 首轮对话先以截断摘要零延迟占位，再由后台 `ModelTier.FAST` 异步提炼 8–16 字中文标题（用户手动重命名后锁定不再覆盖，失败时静默回退）。

## Considered Options

- **按自由对话与业务事项拆分为两套管理权限与双 Tab 侧栏**：导致用户心智割裂、同类条目操作入口不一致，违背 [ADR-0007](./0007-ai-native-internal-workspace-and-copilot-boundary.md) 极简单侧栏原则，否决。
- **在共享 `work_threads` 表直接存储重命名、置顶、归档与软删除字段**：同岗位多个员工共享业务事项会话时，任一员工的个人整理或删除操作会直接波及同事工作区，引发误删待办事故，否决。
- **物理级联删除会话或增设独立回收站视图**：物理删除破坏劳资合规追溯与 LLM 成本核算，独立回收站增加非必要界面噪音，否决；采用账号级软删除加 5 秒撤销提示。
- **切换会话时自动中止原流式任务并截断保存**：虽实现简单，但无法满足主流 Agent 产品同时并行发起多个查证/预审任务并自由切换的高效体验，否决；改由服务端任务注册表解耦连接与执行，仅显式停止触发中止并保存半截回复。

## Consequences

- **数据库与运行时演进**：需新增 Alembic 迁移落地 `staff_thread_states` 表、`work_thread_messages.trace_json` 字段及 `pg_trgm` 检索索引；在 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单进程架构下，进程内后台任务管理器需施加单账号并发上限并继续受全局预算熔断保护（未来多 Worker 水平扩展时可平滑替换为外部事件通道）。
- **前后端契约与零漂移约束**：新增会话视图变更（重命名/置顶/归档/软删除/撤销）、游标分页、全文搜索与显式停止/重连流式接口后，需同步执行 `backend/scripts/export_openapi.py` 与前端 `npm run api:generate`。
- **业务与合规底线无损**：所有写工具审批门控（[ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md)）与底层业务/审计实表不可变性完全保留，且前后端无须破坏现有垂直插件隔离边界。

> **演进说明**：面向 `APP_WORKERS > 1` 的跨进程运行态协调（`ThreadRunRuntime` 深模块切缝与 `PostgresThreadRunRuntime`）、`Last-Event-ID` 断点续传、跨进程显式停止、优雅停机排水与 `TraceFinishReason` 四态模型已由 [ADR-0016](./0016-multi-worker-postgres-runtime-event-bus-background-jobs-and-graceful-recovery.md) 正式定案。
