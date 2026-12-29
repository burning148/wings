---
status: accepted
---

# 确立三端多主体物理隔离身份体系、单一运营专员收拢、四域零信任护栏与单库跨端交接契约（演进 ADR-0009 / 0012 / 0015 / 0017）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 自包含闭环（不引入外部实名认证、短信/微信/IM 通道、真实资金/税务网关与多租户商业 SaaS 计费）的前提下，为安全开放 C 端`零工（Worker）`与 B 端`用工企业（Client）`业务 Agent 门户、同时彻底简化内部一线运营流程，正式确立以下六项不可逆架构决策：

1. **三端物理分表身份体系、独立认证通道与前端单工程路径隔离**：
   - **三张物理独立身份表与凭证隔离**：外部主体严禁混用内部 `staff_accounts`。新增物理独立的 `worker_accounts`（承载`零工账号（WorkerAccount）`，与 `domain_ledger.workers` 严格 `1:1` 强绑定）与 `client_contact_accounts`（承载`企业联系人账号（ClientContactAccount）`，严格绑定单一 `client_id` + 显式站点授权范围 `all_sites | site_ids` + 两档极简内置职能 **`企业主联系人`** 与 **`站点核认员`**，不为 B 端建复杂自定义 RBAC）。
   - **独立签名密钥、独立 `Path` Cookie 与秒级吊销**：三端采用三套物理隔离的 HMAC 签名密钥（或按域派生独立子密钥）、三套独立 Token 前缀与 HttpOnly Cookie 名（`wings_staff_session`、`wings_client_session`、`wings_worker_session`，并显式限定各自后端路由 `Path` 前缀 `/api/v1/client`、`/api/v1/worker` 与内部路径），各自独立维护 `auth_version` 实现停用/改密秒级全端踢下线；统一沿用 PBKDF2-HMAC-SHA256 密码登录与首次登录强制改密机制，并在鉴权抽象层预留未来短信/OAuth 适配接缝。
   - **账号开通纳管与前端单工程硬隔离**：暂不开放 C 端自助注册认领或 B 端自助开子号，所有外部账号生命周期统一纳管至 `系统管理员（SystemAdmin）` 专属的 `/admin` 权限与组织管理中心（新增「外部账号管理」标签页，全操作写入 `审计事件（AuditEvent）`，保持一线运营零管理菜单噪音）。前端维持单一 `frontend/` 工程与单一静态构建产物，以 `/`（内部工作台）、`/client/*`（B 端门户）、`/worker/*`（C 端门户）三个完全独立的门户外壳与独立 Auth Context/API 客户端物理隔离（严禁共享状态或跨端跳链）。
2. **内部内置角色合并收拢为单一`运营专员（Operator）`与统一扁平审批收件箱（显式演进 `ADR-0017` 与 `ADR-0012`）**：
   - 通过数据库迁移将原拆过细的双内置一线角色 `CaseSpecialist` 与 `ComplianceReviewer` **直接合并下线**为单一受保护内置角色 **`运营专员（Operator）`**（开箱持有全部 8 个业务与审批 `PermissionCode`，不含 4 个 `admin:*` 治理权限，维持与 `系统管理员（SystemAdmin）` 三权分立），存量双角色账号自动迁至 `Operator`，`ActorRole` 收缩为 `Operator` 与 `SystemAdmin`。
   - 底层完整保留 12 个细粒度原子 `PermissionCode` 与自定义角色能力（供大型组织按需零代码拆岗）；但业务工作流与 UI **彻底取消“专员 → 风控审核员”二级升级按钮与流转逻辑**，[ADR-0012](./0012-domain-ledger-controlled-write-tools-and-approval-governance.md) 全部 6 个写工具与 `人工审批单（ApprovalRequest）` 统一落入单一扁平待办审批收件箱，仅按 `PermissionCode` + `数据域范围（DataScope）` 校验审批权，`风险等级（RiskLevel）` 仅用于高危置顶与醒目标识（仍严格保留 `adjust_payout_item > ¥5,000` 硬拒绝转人工接管与“四流合一”前置硬拦截）。
3. **显式四域零信任 `CallerTrustScope`、应用层深模块铁幕与外部动作红线（显式演进 `ADR-0009`）**：
   - 废止易混淆的旧 `SUBJECT_SCOPED`，将 `CallerTrustScope` 演进为显式四域：① `EXTERNAL_WORKER`（C 端门户实时对话，强绑 `worker_id`）；② `EXTERNAL_CLIENT`（B 端门户实时对话，强绑 `client_id` + `allowed_site_ids`）；③ `INTERNAL_STAFF`（内部 `StaffAccount`，按 `PermissionCode` + 三级 `DataScope` 校验）；④ **`SYSTEM_PIPELINE`**（统一承接所有无登录态后台受控流水线，覆盖外部交接后的 `WorkItem` 异步初审研判与跨端回流/轻量前置事件提醒，强绑单据主体，可访问内部规则与判例，硬编码零 `AUTO_ALLOW` 落账）。旧静态共享 `DEMO_ACCESS_TOKEN` 路由（`/api/v1/events/*`、`/api/v1/ag-ui/runs`、`/api/v1/sandbox/*`）收敛为显式开关控制的开发/演示入口，生产环境强制仅走三端认证体系。
   - **跨企业交叉零工铁幕与纵深策略**：针对同一`零工`在多家`用工企业`履约的数据交叉风险，本轮以**应用层零信任深模块硬隔离**为主防线（服务端鉴权构造不可变 `Principal`、`ToolRegistry` 对外部域物理剥离绑定参数并覆写、`ScopedLedgerQuery` 强制作用域必传 + 跨企业交叉零工专项自动化集成测试门禁），并在数据库会话入口预留 `SET LOCAL app.*` 事务钩子以便未来按需平滑启用 PostgreSQL RLS，本轮暂不拆分非 `BYPASSRLS` 双 DB 账号与全套 RLS 策略。内部`合规规则`内部阈值/风控权重、`历史判例（PrecedentCase）`、`员工工作记忆（StaffMemory）` 与内部审批备注物理禁止进入 `EXTERNAL_WORKER` / `EXTERNAL_CLIENT` 上下文。
   - **权威核心台账零外写 vs 外部门户有界确定性确认（`ADR-0021` 补充第 ⑤ 项）**：`ShiftRecord`、`PayoutItem`、`SettlementBatch` 放行态、`LedgerAdjustment`、`ComplianceRule` 与 `Client` 风险等级对 `EXTERNAL_WORKER` / `EXTERNAL_CLIENT` / `SYSTEM_PIPELINE` **100% 禁止直写**；外部门户严禁 LLM 直接调用写工具落盘，仅开放用户在 Hybrid UI 点击确定性 HTTP 接口执行 5 类有界提交/确认：① C 端确认提交异议建单/补证或点击 PIPL 第 24 条「要求人工专员复核」；② B 端提交站点考勤「确认/存疑」只追加协作回执（不直接改写 `ShiftRecord`）；③ B 端将确定性规则零红线命中且零高/中危告警的合规模板自助备案为本企业模板；④ B 端对确定性零差异且无未决考勤争议、四流合一完整 + 在册员工零重叠的待关账批次提交「企业侧对账无异议预确认」（不直接置 `SettlementBatch` 为 `settled`）；⑤（`ADR-0021` 增补）B 端 `企业主联系人` 一键采纳有效期内且法规未变更的专员审定修改建议版使 `DemandTemplate` 生效，或自主确定性停用归档不再复用的本企业模板（历史版本不可变留存且不影响历史履约）。
4. **双表物理隔离（`ExternalThread`）、零 Checkpointer 运行、单库 ACID 交接桥与白名单流式投影**：
   - 新增独立物理表 `external_threads` / `external_thread_messages` 承载 **`外部服务会话（ExternalThread）`**，与内部 `工作会话（WorkThread）` 彻底物理隔离，严禁共享 LangGraph `thread_id` 与 Checkpointer。因外部轮次零台账写工具与零内部 `interrupt()` 审批挂起，遵循 [ADR-0009](./0009-unified-langgraph-runtime-and-policy-gated-write-tools.md) **外部轮次默认零 Checkpointer 无状态流式运行**，历史由 `external_thread_messages` 显式重建。
   - 外部用户显式触发提交/转人工时，在单一 PostgreSQL ACID 事务内锁定外部交接状态、创建/关联内部 `处置事项（WorkItem）`、写入最小脱敏交接载荷、入队 `BackgroundJobQueue` 唤醒内部独立 `SYSTEM_PIPELINE` 审裁图并追加 `AuditEvent`；内部 `运营专员` 批准/接管时，同事务执行受控写工具、经 `labels.py` 强加 AI/人工标识落盘不可变 `对外答复（OutboundMessage）` 并投影一条只读系统回执至对应 `ExternalThread`（经 `pg_notify` 轻量门铃推送）。
   - **外部白名单流式投影器（`AudienceEventProjector`）与出站拦截**：外部流式复用单库 `LISTEN/NOTIFY` + `Last-Event-ID` 底座，但强制经白名单投影器仅输出 `run_started`、受控枚举友好阶段文案、经 `PiiRedactor` + **内部敏感模式出站拦截器**（拦截内部规则 ID/阈值、内部员工姓名/工号、跨主体 ID、Prompt 定界符；命中即 Fail-Closed 阻断并记安全告警）净化后的 `delta`、外部白名单交互卡、`done` 与通用脱敏 `error`；**物理剥离所有 `REASONING_*`、原始 `TOOL_CALL_*` 参数/结果、内部 `trace_json` 与异常堆栈**。
5. **跨端附件原件隐私铁幕、在线只读 AI 显式交付、730 天哈希存证与四主体统一审计（细化 `ADR-0015`）**：
   - **B 端禁看 C 端未脱敏原件**：C 端上传的考勤/沟通截图在跨端流转至 B 端站点核认时，物理禁止 B 端解密 `attachment_blobs` 原件，仅展示经 [ADR-0015](./0015-multimodal-attachment-parsing-encrypted-storage-and-guardrails.md) 本地确定性脱敏的结构化摘要与 `附件提取片段（AttachmentExtract）`；仅持有 `attachment:view_original` 权限的内部 `运营专员` 可在强制写入 `AuditEvent` 下查阅原件。
   - **AI 显式披露与首期暂不开放报告导出**：外部交互界面常驻显式 AI 标识，每条外部自动回复与 `OutboundMessage` 强制经 `labels.py` 注入不可伪造前缀，并在涉及 C 端薪酬/考勤初判气泡下固定提供确定性「要求人工专员复核」入口（落实 PIPL 第 24 条）。首期外部端暂不提供 AI 报告 PDF/Excel 文件导出下载，统一以在线只读视图交付；同时在契约上锁定约束——未来若开放任何外部报告导出，必须统一经 `AigcExportDecorator` 叠加显式标识与强制国标 `GB 45438-2025` 文件元数据隐式标识。
   - **730 天防篡改存证与四主体统一审计**：`external_thread_messages` 与 `outbound_messages` 强制 Append-Only 写入并固化 `content_sha256`、`actor_identity_snapshot` 及目标接收方锚点（`target_audience_type`、`target_account_id`、`external_thread_id`），留存周期 **≥ 730 天**（到期仅标记待法务确认归档，误判仅走 `Reopen & Amend`）；`AuditEvent` 与 `SecurityAuditService` 操作者升级为统一四主体 `(actor_type, actor_id)`（覆盖 `external_worker`、`external_client`、`internal_staff`、`system_pipeline`），同步为 `approval_requests` 补齐 `decided_by_staff_id` 与发起来源主体标识。
6. **外向三池独立预算安全阀、单外部账号防刷与分场景自动模型路由（演进 `ADR-0017`）**：
   - 将 `BudgetGuard` 从单桶升级为**三池独立预算安全阀**（`internal_staff` 内部运营池、`external_portal` 外部 B/C 端池、`proactive_system` 后台异步池），均支持环境变量配置及设 `0` 关闭；外向池或后台池触顶仅优雅降级/拒绝对应入口（外向端可降级为纯确定性表单直提人工工单），**绝不连带熔断内部 `运营专员` 审裁工作台**。
   - 基于单库 PG 限流为外部主体增设严格防刷护栏：单外部账号并发运行上限 = `1`（内部为 `3`）、每分钟消息与上传频次限流（如 10 次/分）、单外部账号日度对话轮次配额（默认 C 端 50 轮/日、B 端 150 轮/日，可配置），以及独立于内部工作台的每 Worker 外部 SSE 连接配额池。
   - 延续纯后端自动档位路由（前端零模型切换按钮）：C 端常规核薪/政策问答默认优先路由至经济快速档 `FAST`，多模态考勤举证比对与 B 端非标需求拆解/关账异构对账体检按能力自动升档至 `STANDARD` / `REASONING`。

## Considered Options

- **复用 `staff_accounts` 或单套 Cookie/密钥承载三端身份，或沿用旧 `SUBJECT_SCOPED` 混合承载外部对话与内部后台审裁图**：凭证泄露易导致跨端提权、浏览器无法多端并测，且外部未授信对话极易误享内部 `ComplianceRule` 阈值与待审写工具权限，否决。
- **保留内置 `CaseSpecialist` 与 `ComplianceReviewer` 双一线角色并存，仅将 `Operator` 设为默认**：造成角色管理与审批流心智冗余、遗留无意义的二级升级分支；改为直接迁移合并为单一内置 `Operator` 并完整保留底层 12 个细粒度 `PermissionCode` 与自定义角色能力，既彻底简化日常运营又零损大组织拆岗扩展性，否决并存方案。
- **本轮同步拆分非 `BYPASSRLS` 双数据库账号并落地全套 PostgreSQL RLS 策略**：虽提供数据库引擎级纵深防漏，但会显著增加 Alembic 迁移权限分离、连接池会话复位、本地/CI 脚手架与未来 PgBouncer 事务池复杂度；鉴于外部查询高度收口于受控深模块，本轮以应用层零信任深模块 + 跨企业交叉零工集成测试为主防线并预留 `SET LOCAL` 钩子，待规模化多租户或等保强诉求时平滑开启，暂缓全量 RLS。
- **外部 C/B 端与内部 `WorkThread` 共享 `work_threads` 表及 LangGraph Checkpointer，或直接复用内部 AG-UI 原始事件流**：极易导致内部推理链、工具原始 SQL 参数、内部审批备注与跨企业核查轨迹外泄（OWASP `LLM02`/`LLM07`），且外部高并发会迅速膨胀 `langgraph` 检查点表，否决。
- **允许 B 端站点核认直接解密查看 C 端原始微信/考勤截图，或首期即开放 AI 报告 PDF/Excel 导出**：前者存在严重的零工个人隐私外泄与跨企业信息暴露风险，后者需立即引入完整的 `GB 45438-2025` PDF/OOXML 隐式元数据编码器；首期分别以脱敏 `AttachmentExtract` 与带常驻显式标识的在线只读视图闭环，否决冒险放开。
- **三端继续共享 `ADR-0017` 单一全公司日 ¥200 / 月 ¥3,000 预算阀**：外部异常刷屏或后台任务打满配额会直接瘫痪内部审裁工作台，否决；拆分为三池独立安全阀加单外部账号防刷配额。

## Consequences

- **数据库、平台内核与前端契约演进**：后续实施需新增 Alembic 迁移落地 `worker_accounts`、`client_contact_accounts`、`external_threads`、`external_thread_messages`、旧内置角色合并迁移，以及 `outbound_messages`（接收方锚点 + `content_sha256`）、`approval_requests`（`decided_by_staff_id` + 发起主体标识）与 `audit_events`（`(actor_type, actor_id)`）结构扩展；升级 `CallerTrustScope` 四域、`ToolPolicyGate`、`AudienceEventProjector`、三池 `BudgetGuard` 与 PG 外部限流桶；前端在单一 SPA 内新增 `/worker/*`、`/client/*` 门户外壳及 `/admin` 外部账号管理模块，并同步执行 `export_openapi.py` 与 `npm run api:generate`。
- **既有 ADR 与领域词汇同步**：同步在 `ADR-0009`、`ADR-0012`、`ADR-0015`、`ADR-0017` 补充演进注记，并已在 `GLOSSARY.md` 沉淀 `运营专员（Operator）`、`零工账号（WorkerAccount）`、`企业联系人账号（ClientContactAccount）` 与 `外部服务会话（ExternalThread）`。
- **解除下游设计工单阻塞**：本决策直接为 `domain_ledger` 事实增量、跨端异步协同编排与三大 B/C 端旗舰深度领域建模确立不可逾越的身份隔离、零信任权限与单库交接边界。
