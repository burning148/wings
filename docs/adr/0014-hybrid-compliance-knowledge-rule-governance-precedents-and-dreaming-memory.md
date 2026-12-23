---
status: accepted
---

# 确立混合检索合规知识库、受控规则版本治理、历史判例库与静默 Dreaming 工作记忆架构（演进 ADR-0005）

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 PostgreSQL 模块化单体、[ADR-0004](./0004-read-only-agent-tools-and-deterministic-guardrails.md) 确定性后置护栏、[ADR-0010](./0010-unified-workthread-management-and-staff-view-state.md) `员工账号（StaffAccount）` 视图隔离与 [ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md) 只读子核查契约的前提下，对 [ADR-0005](./0005-structured-compliance-rules-and-turn-rehydrated-context.md) 的知识与记忆层作出系统性演进：

1. **单库向量/词法混合检索底座与 Embedding 网关硬边界**：
   - 将 PostgreSQL 镜像升级至官方 `pgvector/pgvector:0.8.2-pg16`（修复 CVE-2026-3172，启用 `halfvec` 与 `hnsw.iterative_scan`）。所有向量检索统一采用 `halfvec(1024)` + HNSW（事务内 `SET LOCAL hnsw.iterative_scan = relaxed_order`）+ 修复后的 `pg_trgm` 操作符谓词（`%`/`<%` 走 GIN 索引，取代当前 `service.py` 中无法走索引的裸 `similarity()` 调用，并保留 2 字中文短词精确词典/子串兜底，暂不自行编译维护 `pg_bigm`/`zhparser` 镜像）+ RRF（`k = 60`）混合召回；精排阶段先采用确定性业务特征加权（管辖区、风险等级、时效衰减），暂不引入第三方 Cross-Encoder Reranker API。
   - 在 `model_gateway` 内新增零数据库依赖的独立 `EmbeddingGateway` 协议（配套 `FakeEmbeddingAdapter` 支撑离线单测/CI，模型配置与单价纳入 `model_routing.yaml` 与 `pricing_catalog.yaml`）；线上主模型锁定国内直连、数据不出境的火山方舟 `doubao-embedding-large-text-250515`（调用 `langchain-openai` 时强制 `check_embedding_ctx_length=False` 并对降维向量显式 L2 归一化）。**严禁将 Embedding 接入跨厂商/跨代际自动 Fallback**；主 Embedding 不可用时优雅降级为纯词法检索并记录 `retrieval_mode="lexical_degraded"`；未来切换模型须按 `embedding_model_key` 走双列/版本蓝绿全量重算。
2. **动态管辖区白名单与双层合规知识模型（`ComplianceRule` + `RegulationClause`）**：
   - 引入动态白名单表 `public.compliance_jurisdictions`（`适用管辖区（ComplianceJurisdiction）`，状态 `draft | active | suspended`），移除 `SH`/`SZ` 数据库 `CHECK` 约束、`schemas.py` 字面量与 `service.py` 静态未覆盖城市黑名单；仅当管辖区为 `active` 且挂有生效规则时允许放行，未命中白名单的城市参数或文本识别出的未覆盖城市仍严格返回 `unsupported_jurisdiction` 并触发 `post_guard` Fail-Closed（绝不静默退化为仅套用全国规则）。
   - 精编结构化 `合规规则（ComplianceRule）` 继续承担前置红线快筛、确定性数值参数与风险底线判定；同时新增 `RegulationDocument` + `法规条文（RegulationClause）` 补充层，按自然条/款边界切分（拒绝固定字数硬切），以 `doc_code@version#clause_no` 作为唯一引证锚点纳入混合检索。在 `EvidenceSourceType` 中新增 `REGULATION_CLAUSE` 由 `post_guard` 执行 100% 确定性存在性与版本核验，但硬性规定：`RegulationClause` 不参与前置红线快筛，且仅引用长文条文而缺乏结构化 `ComplianceRule` 或台账实据支撑时**不得独立放行 `auto_closable=True`**。
3. **Git 基线种子 + PostgreSQL 不可变规则版本受控发布/回滚流**：
   - 保留 `config/compliance_rules/` Git YAML 作为空库冷启动基线种子与 `wings_eval` 确定性评测夹具；运行期以 PostgreSQL 不可变 `(rule_code, version)` 版本行为权威真相源，并移除 `post_guard.py` 中对本地 YAML 的 `@lru_cache` 隐式回退，统一读取库内生效快照。
   - 仅授权 `风控审核员（ComplianceReviewer）` 执行规则发布与回滚；发布前必须通过确定性预检（Schema 校验、正则编译与防 ReDoS 校验、数值边界校验及受影响 `历史判例` 预览）并经显式二次确认，同时预留 `REQUIRE_DUAL_REVIEW_FOR_RULE_RELEASE` 系统开关支持生产按需开启四眼双人复核。每次发布/回滚写入单调递增的不可变 `RuleRelease` 快照（新 `rule_set_version`、`diff_json` 与 `AuditEvent`）；**回滚不物理删除新版本行**，而是原子切换 `is_active` 指针回到目标历史版本并追加 `action="rollback"` 的 `RuleRelease`，确保历史 `EvidenceCitation` 永不悬空。
   - 在 `INTERNAL_STAFF` 作用域下仅向 `ComplianceReviewer` 开放 1 个受控写工具 `propose_compliance_rule_draft`（强制 `REQUIRE_APPROVAL`），**只允许创建 `draft` 状态草稿**，严禁 Agent 直接发布 `active` 或触发回滚。
4. **组织级历史判例库（`PrecedentCase`）的入库门槛、`advisory_only` 护栏与法规联动失效**：
   - 物理独立建表 `public.precedent_cases`，仅存储脱敏问题/处置摘要，严格绑定 `rule_set_version`、`referenced_rule_refs` 与 `referenced_clause_refs`。**彻底禁止 `ai_auto` 自动闭环单据入库**；仅从高信号人工终审单据（`ComplianceReviewer` 终审、`edit_and_approve` 人工改写、`reject_and_takeover` 接管）自动提炼脱敏 `candidate` 判例草稿（或支持审核员审批时一键勾选同步转 `active`），入库执行三层去重（L1 SHA-256 精确唯一索引、L2 余弦 `>= 0.92` 近重复合并/刷新 `hit_count`、L3 相似度 `>= 0.90` 但风险/结论冲突时强制交 `ComplianceReviewer` 仲裁）。
   - 新增只读检索工具 `search_precedent_cases`（兼容 `ADR-0011` 子核查，`SUBJECT_SCOPED` 按管辖区与品类强过滤，`INTERNAL_STAFF` 按岗位过滤 `visibility_role`），在 `EvidenceSourceType` 中新增 `PRECEDENT_CASE`（`record_id = case_ref`）供前端追溯展示并由 `post_guard` 校验判例存在且 `status='active'`，**同时硬编码将 `PRECEDENT_CASE` 排除在 `post_guard` 自动闭环所需最低权威证据计数（`verified_ok_count`）之外**，从代码层锁死 `advisory_only` 边界。
   - 任何 `ComplianceRule` 或 `RegulationDocument` 发布/回滚时，同事务通过 JSONB 索引自动将引用受影响规则/条文的判例置为 `stale`（常规检索自动隐藏，Fail-Closed），由 `ComplianceReviewer` 在待复核队列逐条确认恢复 `active` 或归档/替代（`superseded_by_id`）。`Reset Sandbox` 仅清理标记 `is_sandbox=true` 的仿真衍生判例，绝不破坏预置标准判例与 `wings_eval` 隔离。
5. **跨会话静默员工工作记忆（`StaffMemory`）与后台 Dreaming 巩固机制**：
   - 借鉴 Claude `Auto-Dream` 与 OpenAI `Dreaming V3` 的热/冷路径分离范式，建立零用户打扰的双阶段私有记忆体系，严格锁定 `scope = private`（应用层 `StaffPrincipal` 强绑定 + PostgreSQL RLS `SET LOCAL wings.current_staff_id` 纵深防线），**仅在 `INTERNAL_STAFF` 内部 `WorkThread` 中生效，彻底隔离于 `SUBJECT_SCOPED` 自动化工单处置流，且本轮不设团队共享自由记忆**（跨人共享的 `Client`/`Site` 经验归口结构化主数据备注或经审 `PrecedentCase`）。
   - **阶段一（Wake Extraction，会话后静默抽取）**：在内部会话结束或空闲后，由后台异步调用 `fast` 档位模型静默抽取持久偏好与关注上下文并脱敏写入 `public.staff_memories`（带 `source_thread_id`、`provenance='staff_authored'` 与默认 TTL），对话全程无弹窗确认。**防投毒硬红线（Provenance Binding）**：抽取器仅消费已认证 `StaffAccount` 本人的 `user` 消息与人工修正操作，物理剔除 `Worker`/`Client` 不可信正文与外部工具载荷，阻断跨会话静默记忆投毒（Sleeper Memory Poisoning）。
   - **阶段二（Dreaming Consolidation，后台周期巩固）**：在单一 PG 任务/咨询锁机制内按双门控（如距上次巩固 `>= 24h` 且新增 `>= 5` 条会话，或每日低峰定时）执行 4 步巩固：① 盘点活跃记忆；② 相对时间绝对化与近重复合并（余弦 `>= 0.92`）；③ 冲突消解（最新员工纠偏优先，旧条置 `superseded` 并挂 `supersedes_id` 保留审计溯源链）；④ 过期裁剪并刷新该员工的精简常驻摘要 `StaffMemoryProfile`（`<= 800 tokens`）用于新会话静默预注入，长尾细节按需走 `halfvec(1024)` 混合检索。
   - **无感但可控底线**：工作台设置提供「我的记忆」查看/单条删除/一键清空与「无痕临时会话（不读不写记忆）」开关；`Reset Sandbox` 绝不清空真实员工记忆；记忆永远不可覆盖 `ComplianceRule` 红线或跳过 `ApprovalRequest`。

## Considered Options

- **坚持纯 GitOps 规则管理（无运行时发布/回滚）**：零双源风险，但扩城与地方最低工资调整强依赖研发发版，无法满足风控/法务团队热更新与秒级回滚诉求，否决。
- **仅扩充结构化 `ComplianceRule` 而不建 `RegulationClause` 补充层**：维持单一引证体系，但难以承接复杂地方政策原文与司法指导案例的细粒度条文核查，否决。
- **对 `StaffMemory` 采用每次写入弹窗确认或同步阻塞抽取**：显著破坏内部工作台对话流畅度，与 Claude/OpenAI 静默记忆体验差距明显，改为「来源白名单静默抽取 + 后台 Dreaming 巩固 + 设置页事后可控」，否决显式弹窗方案。
- **开放团队共享自由工作记忆池**：易演变为未经审计与法规版本联动的“暗规则库”，放大越权与口径分裂风险，划入 `Out of scope`，否决。
- **自建编译 `pg_bigm`/`zhparser` 镜像或接入跨厂商 Embedding 自动 Fallback**：前者抬高镜像维护负担，后者导致向量空间错位彻底破坏召回准确性，均否决。

## Consequences

- **演进并细化 `ADR-0005`**：一期 `ADR-0005` 的结构化规则、按轮重构与确定性引证核验核心原则完整保留；其“不引入 `pgvector`”与“完全关闭跨会话长期记忆”的阶段性边界正式按本 ADR 升级。
- **明确后续实施与评测依赖**：落地本架构需同步推进底座镜像切换（含旧卷 collation 迁移指引）、`EmbeddingGateway`、4 组新表与索引的 Alembic 迁移、规则预检与回滚流、`post_guard` 新增引证枚举与 `advisory_only` 守卫、以及后台 Dreaming 任务队列（与多 Worker 运行时架构协同）和混合检索 Recall@5 / 记忆防投毒红队用例（交接给安全与 Eval 决策工单）。
