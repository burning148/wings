---
status: accepted
---

# 确立多 Worker 单库高可用运行时、持久化事件总线、统一后台作业队列与优雅停机断点策略

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 自包含闭环、[ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) 统一 LangGraph 与 `ToolPolicyGate`、[ADR-0010](./0010-unified-workthread-management-and-staff-view-state.md) 后台并行执行体验，并统一承接 [ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md)（72h 审批 TTL）、[ADR-0014](./0014-hybrid-compliance-knowledge-rule-governance-precedents-and-dreaming-memory.md)（`员工工作记忆（StaffMemory）` 静默抽取与周期 Dreaming 巩固）及 [ADR-0015](./0015-multimodal-attachment-parsing-encrypted-storage-and-guardrails.md)（两段式本地异步附件解析与三档留存清理）异步负载的前提下，将当前进程内内存态运行时演进为生产级多 Worker 高可用运行时底座：

1. **单一 PostgreSQL 跨 Worker 运行态协调与 Redis 量化触发阈值**：
   - 在 `APP_WORKERS > 1` 下不引入 Redis 等额外有状态中间件，采用 **「`active_thread_runs` 租约表 + `run_stream_events` 持久化事件表 + 每 Worker 1 条常驻 `LISTEN/NOTIFY` 门铃连接」** 承载跨进程运行态协调：
     - **零 TOCTOU 并发互斥与限额**：抢占运行槽位时，在单事务内通过 `pg_advisory_xact_lock(hashtext('staff_run_slot:' || staff_id))` 串行化该 `员工账号（StaffAccount）` 的并行活跃数校验（默认上限 `3`）与租约写入，叠加部分唯一索引 `UNIQUE (thread_id) WHERE status IN ('reserved', 'running', 'cancelling')` 强制单 `工作会话（WorkThread）` 互斥；`reserved` 预占态设 `30s` 超时防建单前崩溃永久占坑。
     - **事件表分层写入与 `Last-Event-ID` 断点续传**：结构化事件（`thread_created`、`progress`、`interrupt`、`done`、`error`）逐条 ACID 落表并同事务 `pg_notify` 仅发送 `< 100B` `{run_id, seq}` 门铃信号；高频文本 `delta` 在执行侧按 **200ms 或累计 ≥ 128 字符微批合并** 且落盘前经 `PiiRedactor` 脱敏，终态/取消时强制 flush。每帧输出标准 SSE `id: {run_id}:{seq}`，`GET /api/v1/workspace/threads/{thread_id}/run/stream` 支持 `Last-Event-ID` 请求头及 `?after_seq=` 增量续传（零重复帧）；未携带游标时回放当前运行已落盘步骤与脱敏文本，且对刚结束运行在保留期内直接返回终态 `done` 帧而非 `404`。
     - **跨进程显式停止（`POST /run/stop`）**：任意 Worker 鉴权确认发起人归属后，原子置位 `cancel_requested = true` 并同事务 `pg_notify` 通知宿主 Worker 取消本地协程，等待 ≤ `10s` 监听终态事件；若宿主心跳已超时判定死亡，则就地走孤儿回收固化半截脱敏回复为 `stopped` 后返回最新 `WorkThreadDetail`；若宿主存活但超 10s 仍在收尾，则返回当前最新 `WorkThreadDetail`（带 `stopping` 状态）避免 HTTP 504。
   - **Redis 引入量化硬阈值**：仅当单实例并发活跃 SSE 流持续超过 `200`、或事件表写 IOPS / PostgreSQL `NOTIFY` 队列持续触发告警、或出现跨机房多活诉求时，再沿深模块切缝插拔 Redis 适配器。
2. **滚动发布优雅排水与进程崩溃 Fail-Closed 断点策略**：
   - **已进入 `interrupt()` 的审批挂起态**：依赖 `durability="sync"` 落盘于 `langgraph` Schema，天然跨重启、跨任意 Worker 通过 `Command(resume=...)` 无损恢复。
   - **运行态遭遇滚动发布（SIGTERM）**：立即将 `/readyz` 切为 `draining` 摘除新流量，等待有限宽限期（默认 `25–30s`，容器 `stop_grace_period: 35s`）让即将完成的轮次自然收尾；超窗任务走协作取消，将已完成步骤与已输出脱敏文本持久化并标记 `finish_reason="interrupted_by_restart"`，前端柔和提示并提供一键重试/继续入口。
   - **运行态遭遇意外崩溃 / OOM**：不跨进程自动静默续跑（避免无人工感知下二次扣费、状态漂移与毒丸任务循环崩溃）；心跳连续 `45s`（每 `10s` 续期一次）超时后由单活巡检原子回收孤儿租约，从 `run_stream_events` 提取最后脱敏步骤与半截文本固化为 `finish_reason="worker_crashed"` 并写入 `审计事件（AuditEvent）`。
   - **契约枚举扩展**：`TraceFinishReason` 从 `Literal["completed", "stopped"]` 扩展为 `Literal["completed", "stopped", "interrupted_by_restart", "worker_crashed"]`。
3. **统一后台异步作业队列与同镜像角色隔离**：
   - 在单一 PostgreSQL 内建立轻量持久化作业表 `platform_background_jobs`（基于 `SELECT ... FOR UPDATE SKIP LOCKED` 抢占 + 租约心跳 + 指数退避重试，默认最多 `3` 次，超限转 `dead_letter` 保留 `30` 天告警）与 PostgreSQL 咨询锁单活周期调度器，统一承接 `ADR-0015` 附件两段式解析（超限进死信同步置 `parse_status="failed"` 触发 Fail-Closed）、`ADR-0014` 会话后静默记忆抽取与周期 Dreaming 巩固、标题生成及全系统 TTL 维护任务。
   - 保持单一 Docker 镜像，通过 `--role=all | web | worker` 开关按需部署：本地开发与轻量生产默认 `--role=all`（CPU 密集的 PDF/Excel/`RapidOCR` 解析运行于受限子进程池防阻塞 asyncio 事件循环），高负载生产可按 `--role=web` 与 `--role=worker` 拆容器物理隔离 CPU 与 Web SSE 流量。
4. **生产并发基线、连接池硬预算、Checkpointer 池化与探针加固**：
   - 确立单机/小集群默认目标基线：`APP_WORKERS = 2–4`（支持约 30–100 名内部员工日常并行使用），PostgreSQL 目标 `max_connections >= 200`。
   - **Checkpointer 池化与迁移收口**：废弃 `checkpointer.py` 每次请求新建单连接及无锁调用 `setup()` 的旧模式，改为在 `app.py` `lifespan` 初始化进程级共享 `AsyncConnectionPool`（强制 `autocommit=True, prepare_threshold=0, row_factory=dict_row, search_path=langgraph`）并注入 `AsyncPostgresSaver(pool)`；将 `setup()` 迁入 `bootstrap.py:run_serialized_migrations` 的 `ALEMBIC_MIGRATION_LOCK_ID` 咨询锁内单次执行（同步兼容未来 PgBouncer：业务池与 Checkpointer 可走事务池，`LISTEN` 独立走直连/session DSN）。
   - **连接池硬预算公式与过载背压**：显式环境变量化并收敛每 Worker 连接上限（默认 SQLAlchemy `pool_size=6, max_overflow=4` + Checkpointer `max_size=4` + `1` 条 `LISTEN` 连接 = 峰值 `15` 连接/Worker；`4` Worker 合计 `60` 连接，启动时校验预算合理性）；每 Worker 限制并发活跃 SSE 连接数（默认 `64`，超限返回 `429`）；`LISTEN` 连接断线按 `1s → 2s → 5s → 10s` 退避重连，断连期间订阅自动无感降级为 `500ms` 短轮询兜底。
   - **探针修复与职责分离**：修复 `DatabaseReadinessProbe` 改为复用 `lifespan` 共享引擎（严禁每次 `/readyz` 新建销毁 `AsyncEngine`）；`/healthz` 保持纯进程轻量活性检查（不碰 DB 防级联重启）；`/readyz` 增加 `draining` 门控（立即 `503`）、`pgvector` 扩展检查及 `LISTEN` 状态汇报（退化轮询时记 `degraded` 告警不误杀流量）。
5. **统一 TTL 清理矩阵与通用检查点保护升级**：
   - 全部阈值支持环境变量配置：终态 `active_thread_runs` 保留 **7 天**；终态 `run_stream_events` 保留 **24 小时**并按 `5,000` 行/批分片删除；已完成 `platform_background_jobs` 保留 **7 天**、`dead_letter` 保留 **30 天**；终态 `langgraph` 检查点保留 **7 天**。
   - 升级 `maintenance.py`：废弃仅匹配 `ticket:*` / `compliance_review:*` 两个硬编码正则的旧逻辑，统一查询全部未终结 `人工审批单（ApprovalRequest）`（覆盖 `服务工单`、`合规预审单`、`结算异常核销单`、`工作会话` 及未来任意插件）与活跃 `active_thread_runs` 作为保护集，并将 `ADR-0011` 72h 过期审批回收与 `ADR-0015` 三档附件留存巡检（24h 孤儿 / 90d 对话原件 / 730d 待法务归档标记）统一收编进 PG 咨询锁周期调度器。
6. **平台深模块切缝与文档边界**：
   - 在平台层确立两个高内聚深模块切缝：① **`ThreadRunRuntime`**（演进取代 `ActiveThreadRunManager`，提供 `PostgresThreadRunRuntime` 生产适配器与 `InMemoryThreadRunRuntime` 离线单测适配器）；② **`BackgroundJobQueue`**（封装入队、消费、重试、死信、咨询锁周期调度与 CPU 子进程池隔离）。
   - 保持 `GLOSSARY.md` 纯净，不将平台运行时基础设施术语灌入灵活用工领域词汇表。

## Considered Options

- **当前直接引入 Redis + Celery / Dramatiq 承载流式广播与后台队列**：虽能绕开单库写入考量，但打破 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 PostgreSQL 自包含闭环，在数十级并发规模下显著抬高部署与一致性排障成本，否决；改为深模块接缝 + 量化阈值按需演进。
- **进程意外崩溃后跨 Worker 自动从最近 `durability="sync"` 检查点静默续跑**：在强合规与单轮费用硬熔断场景下，无人工感知的重入易造成重复 LLM 扣费、外部查询状态漂移及毒丸任务死循环，否决并纳入本轮范围外边界；改为优雅排水 + 崩溃 Fail-Closed 显式中断并保留进度引导重试。
- **仅落盘结构化步骤事件、不落盘 `delta` 文本**：虽可进一步减少写库，但跨 Worker 断线重连或刷新页面时丢失已生成正文且崩溃无法保留半截脱敏回复，否决；采用 200ms / 128 字符脱敏微批合并平衡写频与连续体验。
- **`LISTEN` 连接中断时直接将 `/readyz` 置为 `503` 摘除实例**：单条长连接瞬时闪断易导致误摘流与雪崩，否决；改为自动退化 `500ms` 短轮询兜底并后台指数退避重连。
- **继续沿用进程内 `asyncio.create_task` 与手工 CLI 运维承载附件解析、Dreaming 与 TTL 清理**：重启即丢排队任务、多 Worker 下重复执行且 OCR 会阻塞 Web SSE 事件循环，否决；统一收口至 PG `SKIP LOCKED` 作业表与咨询锁周期调度器。

## Consequences

- **解锁 `APP_WORKERS > 1` 生产部署**：彻底消除进程内状态脑裂、`AsyncPostgresSaver` 单连接锁串行化与 `setup()` 并发竞态，以及 `probes.py` 临时建引擎和 `maintenance.py` 检查点盲区等既有隐患。
- **数据库与前后端契约演进**：后续实施需新增 Alembic 迁移落地 `active_thread_runs`、`run_stream_events`、`platform_background_jobs` 表与部分唯一索引，扩展 `TraceFinishReason` 与 SSE `id:`/`Last-Event-ID` 协议（前端 `sse.ts` 与 `workspace.ts` 同步适配重连与中断提示，并运行 `export_openapi.py` 与 `npm run api:generate`）。
- **与后续安全与成本专题协同**：多 Worker 下的并发槽位、SSE 限流、连接池指标与后台作业死信告警将与生产级安全、成本治理与 Eval 闭环决策衔接落地。
