# PostgreSQL `pgvector` + `pg_trgm` 中文混合检索与判例记忆存储方案调研

- **关联工单**：[#44](https://github.com/burning148/wings/issues/44)（父地图：[#42](https://github.com/burning148/wings/issues/42)）
- **调研分支**：`research/pgvector-hybrid-search-and-memory`（归档分支，不合并主干）
- **基准代码**：`master`（`389bdb3`）
- **调研范围**：PostgreSQL 16 + `pgvector` 官方镜像与 `0.8.x` 扩展、中文混合检索与 RRF 重排、双厂商（火山方舟豆包 Ark / Google Gemini）Embedding 模型与 `model_gateway` 接入协议、单一 PostgreSQL 下的历史判例库与跨会话受控工作记忆存储模式。

---

## 执行摘要

1. **底座镜像升级与扩展能力**：Wings 当前使用 `postgres:16-alpine`（`docker-compose.yml:3`），未内置 `pgvector`。建议演进时切换至官方 Debian 系镜像 `pgvector/pgvector:0.8.2-pg16`（或锁定更新的 `0.8.x-pg16` 补丁版），以获得 `0.8.0` 引入的 **迭代索引扫描（`hnsw.iterative_scan`）**、`halfvec`（半精度，索引上限 4,000 维）以及 `0.8.2` 修复的并行 HNSW 构建堆缓冲区溢出漏洞（CVE-2026-3172）。切勿在生产/评测环境长期停留于 `0.8.0`/`0.8.1`。
2. **中文混合检索策略（分层渐进，不推翻确定性护栏）**：
   - 现有 `config/compliance_rules/` 仅含 **34 条**活跃 **合规规则（`ComplianceRule`）**（全国 22 条 + 上海 6 条 + 深圳 6 条）。在此规模下，全表扫描与精确/同义词加权已满足微秒级延迟与零幻觉 **证据引证（`EvidenceCitation`）** 要求，无需强上 HNSW。
   - **发现现有代码的真实索引误用隐患**：`backend/src/wings/compliance_knowledge/service.py:353-362` 直接调用 `func.similarity(...)` 与 `func.word_similarity(...)` 函数而非 `%` / `<%` 操作符，且无对应 `WHERE` 谓词，导致 PostgreSQL **不会使用** 已创建的 GIN 索引 `ix_compliance_rules_searchable_text_trgm`（`20260401_0003_create_compliance_rules.py:96-104`）。小表无感，但判例库与工作会话检索增长至数万行时必须改为操作符谓词或切换 GiST/全文索引。
   - 当规则库扩至百城政策或上线历史判例库（万级以上）时，推荐 **`halfvec(1024)` / `halfvec(1536)` + HNSW（`hnsw.iterative_scan = relaxed_order`） + `pg_trgm`（`%`/`<%`）或 `pg_bigm` + RRF（`k=60`）** 混合召回，保留现有 `rule_code@version` 与管辖区 Fail-Closed 校验。
3. **Embedding 双厂商选型与网关硬边界**：
   - **核心铁律**：不同厂商甚至同厂商不同代际 Embedding 模型（如 `gemini-embedding-001` 与 `gemini-embedding-2`）的**向量空间互不兼容**。**严禁**将 Embedding 接入现有 `ModelGateway` 的运行时跨厂商自动 Fallback 逻辑，否则会造成查询向量与入库向量空间错位、相似度彻底失真。
   - 推荐以火山方舟 **`doubao-embedding-large-text-250515`**（0.7 元/百万 tokens、4K 上下文、支持 2048/1024/512/256 维灵活降维、国内直连无需代理）或 **`doubao-embedding-text-240715`**（0.5 元/百万 tokens、原生 2560 维可降维）作为线上主模型；Google **`gemini-embedding-001`**（\$0.15/百万 tokens、Batch API 半价 \$0.075/百万 tokens、支持 `output_dimensionality` 768/1536/3072 与 `task_type`）作为可切换备选或离线对比基线。`text-embedding-004` 等旧型号已官方弃用，不可新接入。
   - 在 `wings.model_gateway` 中新增独立的 `EmbeddingProviderAdapter` / `EmbeddingGateway` 协议，并在数据库记录 `embedding_model_key` 与 `embedding_dim`，模型切换采用“双列/版本化索引蓝绿重算”。
4. **判例库与跨会话记忆存储模式**：
   - 在单一 PostgreSQL 内将 **“组织级历史判例库（`precedent_cases`）”** 与 **“员工级跨会话受控工作记忆（`staff_memories`）”** 物理拆表，延续 [ADR-0001](../adr/0001-python-modular-monolith-single-postgres.md)、[ADR-0005](../adr/0005-structured-compliance-rules-and-turn-rehydrated-context.md) 与 [ADR-0010](../adr/0010-unified-workthread-management-and-staff-view-state.md) 的边界。
   - 判例必须关联 `rule_set_version` 与 `referenced_rule_refs`；合规规则更新后自动标记相关判例为 `stale`（失效待复核），执行 Fail-Closed——AI 不得仅凭过期判例自动闭环，只能提示人工复核。
   - 多 **员工账号（`StaffAccount`）** 隔离以**应用层强绑定 `staff_id`/`role` 谓词**为主、可选 **PostgreSQL Row Level Security（RLS）** 纵深防御（注意 `LEAKPROOF`、`STABLE` 函数与非 owner 账号测试）。

---

## 一、Wings 现状基线与既有架构约束

基于对当前仓库代码与 ADR 的核查，演进方案必须兼容以下基线：

| 维度 | 当前实现 | 代码/文档出处 |
| :--- | :--- | :--- |
| PostgreSQL 镜像 | `postgres:16-alpine`，数据卷 `wings_pgdata` | `docker-compose.yml:2-13` |
| 库与 Schema 隔离 | `wings_demo` 与 `wings_eval` 双库；均启用 `pg_trgm` 并预建 `langgraph` Schema | `infra/postgres/init/01_init_databases.sql:1-14` |
| 已建 `pg_trgm` 索引 | `compliance_rules.searchable_text` 与 6 张工作空间/单据文本列均使用 `gin_trgm_ops` | `backend/alembic/versions/20260401_0003_create_compliance_rules.py:96-104`、`20260401_0011_add_workspace_trgm_indexes.py:19-43` |
| 合规规则规模与版本化 | 34 条活跃 **合规规则（`ComplianceRule`）**；`rule_set_version` 为 `"{catalog_version}@{sha256[:8]}"` | `config/compliance_rules/*.yaml`、`backend/src/wings/compliance_knowledge/loader.py:99-107` |
| 当前规则检索实现 | 先做管辖区 Fail-Closed，再用 `func.greatest(func.similarity(...), func.word_similarity(...))` + 同义词/子串确定性加分（`top_k <= 5`） | `backend/src/wings/compliance_knowledge/service.py:300-461` |
| 现有双厂商模型网关 | `doubao_ark`（`langchain-openai` 自定义端点）+ `google_gemini`（原生 `langchain-google-genai`）；仅支持 LLM 对话与 `ModelTier` 路由 | `docs/adr/0002-in-process-model-gateway-without-proxy.md`、`config/model_routing.yaml:1-31`、`backend/src/wings/model_gateway/adapters.py:40-46` |
| 成本与定价校验 | 启动时校验 `config/model_routing.yaml` 中所有激活模型均在 `config/pricing_catalog.yaml` 注册（`usd_to_cny_rate: 7.25`） | `config/pricing_catalog.yaml:1-43`、`backend/src/wings/model_gateway/gateway.py:67` |
| 员工身份与角色隔离 | `staff_accounts.id`（`VARCHAR(64)`）、`role IN ('CaseSpecialist', 'ComplianceReviewer')`；个人视图状态按 `(staff_id, thread_id)` 隔离 | `backend/src/wings/platform/workspace/models.py:23-42, 131-168`、`docs/adr/0010-unified-workthread-management-and-staff-view-state.md` |
| Python 依赖栈 | `langchain-openai>=1.8.8`、`langchain-google-genai>=4.5.4`、`langgraph>=0.4.0`、`langgraph-checkpoint-postgres>=2.0.0`、`psycopg[binary]>=3.2.3,<4.0.0`、`sqlalchemy[asyncio]>=2.0.36,<3.0.0` | `backend/pyproject.toml:6-22` |

> **关键设计约束（ADR-0005）**：[ADR-0005](../adr/0005-structured-compliance-rules-and-turn-rehydrated-context.md) 明确规定一期不使用 `pgvector` 与跨工单长期记忆，但显式预留了“二期扩展至百城政策或海量非结构化案例时，沿 `compliance_knowledge` 切缝在内部叠加混合检索适配器”的演进路径。

---

## 二、主题 1：中文混合检索与重排（`pgvector` + `pg_trgm` / FTS + RRF）

### 2.1 `pgvector` 官方镜像与 `0.8.x` 核心特性

- **官方镜像与操作系统差异**：官方镜像 `pgvector/pgvector:pg16`（推荐锁定补丁版本如 `pgvector/pgvector:0.8.2-pg16`）基于 Debian（`bookworm`/`trixie`），而 Wings 当前使用 `postgres:16-alpine`（musl libc）。切换镜像后需要关注容器体积增量（Debian 基础镜像通常大于 Alpine）以及 glibc/musl 字符序（Collation）差异——**跨基础镜像复用旧 `wings_pgdata` 数据卷可能出现索引排序规则告警或需 `REINDEX DATABASE`**，本地开发/演示库建议重建数据卷或执行 `ALTER DATABASE ... REFRESH COLLATION VERSION` 与全库重建索引。
- **关键版本里程碑**：
  - `0.8.0`（2024-10-30）：引入 **HNSW 与 IVFFlat 迭代索引扫描（iterative index scans）**，解决带 `WHERE` 过滤（如 `jurisdiction IN ('national','SH')`、`is_active = true`、`staff_id = ?`）时的“过度过滤导致返回行数不足 `LIMIT`”问题；改进过滤查询的查询规划器代价估算。
  - `0.8.1`（2025-09-04）：增加 PostgreSQL 18 支持并优化 `binary_quantize` 性能。
  - `0.8.2`（2026-02-25）：**修复安全漏洞 CVE-2026-3172**（并行 HNSW 构建期间的堆缓冲区溢出，可能导致数据库崩溃或跨关系内存泄露）。

### 2.2 索引类型、维度上限与量化对比

基于 `pgvector` 官方 README 的页大小约束与索引能力：

| 向量类型 / 索引 | 可建索引最大维度 | 单条 1536 维存储（约） | 构建/查询特性与适用场景 |
| :--- | :---: | :---: | :--- |
| `vector(N)`（FP32）+ HNSW | **2,000 维**（无索引精确扫描最多 16,000 维） | 6,144 Bytes | 召回率与 QPS 最优、无需训练阶段；**不可直接对 2560 / 3072 / 4096 维原始向量建 HNSW/IVFFlat** |
| `halfvec(N)`（FP16）+ HNSW | **4,000 维** | 3,072 Bytes | 存储与内存占用直接减半，可原生索引 `doubao-embedding-text`（2560 维）与 `gemini-embedding-001`（3072 维），精度损失极小；**推荐作为 Wings 默认类型** |
| `vector` + `bit`（二值量化）表达式索引 | **64,000 维** | 192 Bytes | 极致省内存，适合百万级以上初筛 + 原向量重排（re-ranking）；万级/十万级场景无必要 |
| IVFFlat | 2,000 维（`halfvec` 4,000 维） | 同上 | 需在已有数据上做 k-means 聚类训练，数据分布变化需重建；**对于持续写入且规模 < 50 万行的判例库与记忆库，HNSW 明显优于 IVFFlat** |

**HNSW 官方默认参数与调优建议**：
- 建索引参数：`m = 16`、`ef_construction = 64`（官方文档默认值）。对合规规则/判例库这种“读多写少、高召回要求”的场景，可适度提升至 `m = 16, ef_construction = 128`（仅增加构建时间，不影响存储）。
- 查询参数：`SET LOCAL hnsw.ef_search = 64;`（默认 `40`；若使用事务级连接池，必须用 `SET LOCAL` 避免污染连接状态）。
- 过滤召回保障（`pgvector 0.8+`）：
  ```sql
  SET LOCAL hnsw.iterative_scan = relaxed_order; -- 或 strict_order
  SET LOCAL hnsw.max_scan_tuples = 20000;        -- 官方默认上限
  SET LOCAL hnsw.scan_mem_multiplier = 2;        -- 官方默认（work_mem 倍数）
  ```
  `relaxed_order` 允许结果距离略微乱序但召回率与吞吐显著优于 `strict_order`；若下游要求严格按距离排序，可用 `MATERIALIZED` CTE 再排序（如 `ORDER BY distance + 0`，防止 PG17+ 优化器内联消除）。

### 2.3 中文词法检索：`pg_trgm` 的真实局限与替代方案对比

| 方案 | 能否在 `pgvector/pgvector:pg16` 开箱即用 | 中文短词（2 字）召回 | 索引能力与限制 | 维护成本与建议 |
| :--- | :---: | :---: | :--- | :--- |
| **`pg_trgm`（现状）** | **是**（PG 内置 contrib） | **弱**：基于 3 字符滑窗并依赖空格分词；“工伤”“押金”“欠薪”“加班”等 **2 字中文核心词** 缺乏独立 3-gram，易退化或漏召回 | `gin_trgm_ops` 仅加速 **`%`、`<%`、`<<%`、`LIKE`/`ILIKE`、正则操作符**，**不加速 `similarity()` 函数也不支持 KNN `ORDER BY <->`**；`gist_trgm_ops` 支持 KNN 排序但查询更慢、是有损索引 | **零额外镜像维护成本**。适合搭配 `ComplianceRule.searchable_text`（空格分隔关键词/同义词）及精确子串过滤，作为 Wings 一期/二期主力词法通道 |
| **`pg_bigm`** | 否（需自定义 Dockerfile 编译安装） | **强**：2 字符滑窗（2-gram），天然覆盖“工伤”“押金”“欠薪”等 2 字汉字词，且支持 `LIKE` 加速 | `gin_bigm_ops` 同样快读慢写，索引通常比中文场景下的 `pg_trgm` 更紧凑 | 中等（需自行构建维护 Docker 镜像并跟随 PG 小版本升级）。当中文自由文本（判例、工单正文）短词漏召严重时优先评估 |
| **`zhparser` / `pg_jieba`（原生 FTS）** | 否（需安装 C 扩展 + 词典） | **强**：支持中文语义分词、`tsvector`/`tsquery`、`ts_rank_cd` 与词典热更新 | GIN 索引紧凑、天然适配 `to_tsvector`；支持业务专有名词词典（如“四流合一”“支配性劳动管理”） | 较高（需维护镜像、自定义灵活用工领域词典、备份恢复依赖同名扩展） |
| **`paradedb` / `pg_search`（BM25）** | 否（独立发行镜像/扩展） | 强（可配 CJK tokenizer） | 原生 BM25 打分 | 最高（偏离“官方 PG 镜像 + 最小依赖面”原则，不建议当前引入） |

> **对 Wings 现有代码的精准诊断**：
> 在 `backend/src/wings/compliance_knowledge/service.py:353-376` 中，SQL 生成的是 `SELECT compliance_rules.*, GREATEST(similarity(...), word_similarity(...)) FROM compliance_rules WHERE is_active = true ...`，**没有使用 `%` / `<%` 操作符谓词**。依据 PostgreSQL 官方文档，GIN 索引 `ix_compliance_rules_searchable_text_trgm` 仅对 `%` / `<%` / `<<%` / `LIKE` / `ILIKE` / `~` 生效。当前 34 条规则全表扫描反而更快，但**将该写法直接复制到万级判例库或历史消息检索会导致全表 `Seq Scan`**。
>
> 演进建议：
> - **过滤谓词用 GIN 操作符**：`WHERE '查询词' <% searchable_text`（并按需设置 `SET LOCAL pg_trgm.word_similarity_threshold = 0.25;`）；注意 `<%` 参数顺序必须保持“查询词在左、索引列在右”以稳定命中索引。
> - **排序阶段**：若需要用 `pg_trgm` 直接取 Top-K 候选，对大表应使用 **`gist_trgm_ops`** 配合 `ORDER BY searchable_text <<-> '查询词' LIMIT 20`，或结合 `LIKE` + `similarity()` 在小候选集上二次打分。
> - **2 字中文词兜底**：由于 `pg_trgm` 对 2 字中文词的先天局限，**必须保留 Wings 现有 `search_keywords` / `synonyms` 精确匹配池与确定性词典扩展**（`service.py:66-90, 394-404`），并与向量召回互补。

### 2.4 RRF（Reciprocal Rank Fusion）混合召回 SQL 范式

根据 Cormack, Clarke & Büttcher（SIGIR 2009）经典定义，RRF 无需对不同量纲的分数（余弦距离 vs trigram 相似度 vs BM25）做脆弱的线性归一化：

$$\text{RRFscore}(d) = \sum_{r \in R} \frac{w_r}{k + \text{rank}_r(d)}$$

其中平滑常数 **$k = 60$** 为原论文试点实验确定的稳健默认值（抑制单一召回器排名 #1 的异常值主导，使多路同时命中的候选稳定靠前）；$w_r$ 为可选通道权重（默认均等 `1.0`）。

基于 Wings `public.precedent_cases` 或扩展后规则库的 SQL 范式（遵循 `pgvector-python` 官方 `rrf.py` 模式，并叠加管辖区/状态前置过滤与 `0.8+` 迭代扫描）：

```sql
-- 在同一事务内执行，SET LOCAL 避免污染连接池
SET LOCAL hnsw.ef_search = 64;
SET LOCAL hnsw.iterative_scan = relaxed_order;
SET LOCAL pg_trgm.word_similarity_threshold = 0.25;

WITH semantic_candidates AS (
    SELECT
        id,
        ROW_NUMBER() OVER (ORDER BY embedding <=> %(query_vec)s::halfvec(1024)) AS rank
    FROM public.precedent_cases
    WHERE status = 'active'
      AND jurisdiction IN ('national', %(city_code)s)
      AND embedding_model_key = %(model_key)s
    ORDER BY embedding <=> %(query_vec)s::halfvec(1024)
    LIMIT 30
),
lexical_candidates AS (
    SELECT
        id,
        ROW_NUMBER() OVER (
            ORDER BY word_similarity(%(query_text)s, searchable_text) DESC, id ASC
        ) AS rank
    FROM public.precedent_cases
    WHERE status = 'active'
      AND jurisdiction IN ('national', %(city_code)s)
      AND (
          %(query_text)s <% searchable_text
          OR searchable_text LIKE '%%' || %(short_term)s || '%%'
      )
    LIMIT 30
)
SELECT
    p.id,
    p.case_ref,
    COALESCE(1.0 / (60 + s.rank), 0.0) +
    COALESCE(1.0 / (60 + l.rank), 0.0) AS rrf_score,
    -- 可选：叠加时效衰减因子，详见第四章
    s.rank AS semantic_rank,
    l.rank AS lexical_rank
FROM semantic_candidates s
FULL OUTER JOIN lexical_candidates l ON s.id = l.id
JOIN public.precedent_cases p ON p.id = COALESCE(s.id, l.id)
ORDER BY rrf_score DESC, p.updated_at DESC
LIMIT 5;
```

> **关于重排（Rerank）**：在 30→5 的精排阶段，优先使用“**确定性业务特征加权**（精确法条/城市匹配、风险等级一致、时效衰减）”而非立刻引入第三家 Cross-Encoder Rerank API——既守住单工单 `<= ¥0.10` 与单轮 P95 `<= 15s` 红线，也减少额外外部依赖。若评测集（`evals/`）证实 RRF Top-5 召回仍不达标，再考虑接入火山方舟/第三方 Reranker 做离线对照实验。

---

## 三、主题 2：Embedding 模型选型与双厂商协议接入

### 3.1 火山方舟（豆包 Ark）与 Google Gemini 官方模型对比

| 对比项 | 火山方舟 `doubao-embedding-text-240715` | 火山方舟 `doubao-embedding-large-text-250515` | Google `gemini-embedding-001` | Google `gemini-embedding-2`（Multimodal） |
| :--- | :--- | :--- | :--- | :--- |
| **定位与中文能力** | 通用文本向量（中英双语） | 基于 Seed-1.5 架构增强，针对中文/多语言检索与 RAG 优化 | 统一多语言纯文本向量（100+ 语言） | 原生多模态向量（文本/图/视频/音/PDF） |
| **API 端点** | `POST {ARK_BASE_URL}/embeddings`（OpenAI 兼容） | `POST {ARK_BASE_URL}/embeddings`（OpenAI 兼容） | Gemini 原生 `embedContent` / `batchEmbedContents` | Gemini 原生 `embedContent` / `batchEmbedContents` |
| **默认 / 可选维度** | 默认 **2560** 维（支持降维至 2048/1024/512） | 默认 **2048** 维（或按配置支持 4096→2048/1024/512/256） | 默认 **3072** 维（MRL 推荐 **3072 / 1536 / 768**，范围 128–3072） | 默认 **3072** 维（MRL 推荐 **3072 / 1536 / 768**） |
| **最大输入上下文** | **4,096 tokens**（单条 UTF-8 ≤ 100,000 字节） | **4,096 tokens** | **2,048 tokens** | **8,192 tokens** |
| **任务类型区分（非对称检索）** | 文本数组直传（注意按模型文档检查指令前缀要求） | 同左（若用非对称检索需核验官方推荐 query/doc 指令） | **支持显式 `task_type`**：`RETRIEVAL_DOCUMENT`（可选 `title`）/ `RETRIEVAL_QUERY` / `SEMANTIC_SIMILARITY` | **忽略 `task_type` 字段**；需在文本中内联任务前缀指令 |
| **降维归一化注意点** | 截断降维后建议显式做 L2 归一化再算余弦距离 | 同左 | **非 3072 维截断后官方提醒需手动 L2 归一化** | 官方已自动归一化（auto-normalized） |
| **批量调用与限流坑点** | `input: list[str]` 原生批量（官方建议单次 ≤ 256 条，受控制台 RPM/TPM 档位约束） | 同左（按接入点 RPM/TPM 档位） | `batchEmbedContents` / Batch API；**RPM 按 batch 内单条文本计数而非 HTTP 次数**，易触发 `429` | 同左 |
| **公开定价（输入）** | **0.50 元 / 百万 tokens** | **0.70 元 / 百万 tokens** | **\$0.15 / 百万 tokens**（约 **1.09 元/百万**，按汇率 7.25）；Batch API 半价 **\$0.075 / 百万** | **\$0.15 / 百万 tokens** |
| **网络可达性与合规** | **国内直连（`NO_PROXY` 白名单已含 `ark.cn-beijing.volces.com`）**，数据不出境 | **国内直连**，数据不出境 | 需经 `GEMINI_PROXY_URL` 出境，含零工敏感信息时需先脱敏 | 同左 |
| **推荐角色** | 成本极低备选 / 轻量验证 | **主推线上默认模型**（中文检索精度高、直连低延迟、合规友好） | 离线评测对照 / 海外部署切换选项 | 仅当未来需图文/PDF 证据直检时再评估 |

> **弃用与兼容提醒**：Google `text-embedding-004`、`embedding-001`、`text-embedding-005`、`text-multilingual-embedding-002` 已官方弃用/退役，返回 `404`，**禁止新项目接入**。另外 `gemini-embedding-001` 与 `gemini-embedding-2` 的向量空间**互不兼容**。
>
> **价格核验说明**：部分二手博客误称豆包 Embedding 完全免费；经核查火山引擎官方文档，标准版 `doubao-embedding-text-240715` 公开价为 **0.5 元/百万 tokens**，Large 版 `doubao-embedding-large-text-250515` 为 **0.7 元/百万 tokens**（实际结算可能受代金券/免费额度/企业合同影响，应以控制台为准并写入 `config/pricing_catalog.yaml`）。

### 3.2 成本核算示例（对齐 Wings 单工单 `<= ¥0.10` 红线）

以主推 `doubao-embedding-large-text-250515`（0.70 元/百万 tokens）测算：
- **单次查询向量化**：假设中文工单/提问约 300 tokens（约 500 汉字），单次成本仅 **¥0.00021**（单工单占比 **< 0.3%**）。
- **千条判例/规则全量建库**：1,000 条 × 600 tokens ≈ 60 万 tokens，全量重建一次仅 **¥0.42**；10 万条历史判例全量重算仅 **¥42**。
- **对比维度选择成本**：以 **1024 维 `halfvec`** 平衡精度与存储——10 万条判例纯向量数据约 **200 MB**（含 HNSW 索引约 350–500 MB），完全可常驻单机 PostgreSQL `shared_buffers` 内，远低于引入独立向量库的运维成本。

### 3.3 `model_gateway` 协议接入与避坑清单

不建议将 Embedding 硬塞进现有 `LLMProviderAdapter.invoke()`（`backend/src/wings/model_gateway/adapters.py:40-46`），而应在同一深模块内平行新增极薄契约：

1. **新增协议与类型**（保持 `model_gateway` 零 DB 依赖）：
   - `EmbeddingProviderAdapter` Protocol：`embed(request: EmbeddingRequest) -> EmbeddingResponse`，输入含 `texts: list[str]`、`purpose: Literal["document", "query", "similarity"]`、`dimensions: int`、`timeout_policy`。
   - `DoubaoArkEmbeddingAdapter`：通过 `langchain_openai.OpenAIEmbeddings`（或极薄 `httpx.AsyncClient` 直连 `/api/v3/embeddings`），**务必设置 `check_embedding_ctx_length=False`**！否则 `langchain-openai` 默认调用 `tiktoken` 对 `doubao-*` 或 `ep-*` 接入点名做本地分词校验时会直接抛错或错算长度。同时对返回向量显式做 L2 归一化（尤其在指定非默认 `dimensions` 时）。
   - `GeminiEmbeddingAdapter`：基于 `langchain-google-genai` 4.x 的 `GoogleGenerativeAIEmbeddings`，将 `purpose` 映射至 `task_type`（`RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY` / `SEMANTIC_SIMILARITY`），透传 `GEMINI_PROXY_URL` 与 `output_dimensionality`，**非 3072 维时显式执行 L2 归一化**，并按单条文本数量而非 HTTP 请求数做批量分片（防止 `batchEmbedContents` 触发 `429`）。
   - `FakeEmbeddingAdapter`：基于确定性哈希生成归一化伪向量，保障 `USE_FAKE_PROVIDER=true` 与单测/E2E 零成本、离线可复现。
2. **禁止跨厂商自动 Fallback（关键差异）**：
   - LLM 文本生成可以在 `doubao_ark` 超时时无缝切至 `google_gemini`；
   - **Embedding 严禁跨模型/跨厂商静默 Fallback**！若主 Embedding API 不可用，混合检索应 **优雅降级为纯 `pg_trgm` + 关键词/同义词确定性检索**（并在响应/追踪元数据标注 `retrieval_mode="lexical_degraded"`），绝不能用备选模型的向量去查主模型构建的 HNSW 索引。
3. **配置与定价强校验**：
   - 在 `config/model_routing.yaml` 中独立增加 `embedding:` 节（例如 `active_key: "ark-large-1024-v1"`、`provider`、`model_id`、`dimensions`、`encoding: "halfvec"`、`normalize: true`），避免混入 `tiers: fast|standard|reasoning`。
   - 在 `config/pricing_catalog.yaml` 注册 Embedding 模型单价（`output_per_1m_tokens: 0`），沿用 `PricingCatalog` 启动 Fail-Fast 校验与日/月预算记账。
4. **SQLAlchemy + psycopg3 异步注册**：
   - 新增依赖 `pgvector`（Python 包）并在 `wings.platform.db` 中监听 `engine.sync_engine` 的 `connect` 事件执行 `dbapi_connection.run_async(register_vector_async)`，模型列使用 `from pgvector.sqlalchemy import HALFVEC` 声明 `mapped_column(HALFVEC(1024))`。

---

## 四、主题 3：判例库与跨会话受控工作记忆存储模式

### 4.1 明确边界：两类数据必须物理拆表

Wings 面向强合规与劳资争议存证场景，**历史判例**与**个人工作记忆**的生命周期、可见范围与失效策略截然不同，必须拆分为两张独立表（且均不触碰不可变的 `AuditEvent` 与 `OutboundMessage` 实表）：

| 维度 | 历史判例库（`public.precedent_cases`） | 跨会话受控工作记忆（`public.staff_memories`） |
| :--- | :--- | :--- |
| **业务语义** | 经 **人工审批单（`ApprovalRequest`）** 审结或确定性闭环且具参考价值的脱敏处置先例 | **员工账号（`StaffAccount`）** 在多条 **工作会话（`WorkThread`）** 中积累的个人偏好、常用核查模板、重点关注 **用工企业（`Client`）** 备注 |
| **可见与隔离范围** | 组织级共享，受 `visibility_role`（`CaseSpecialist` / `ComplianceReviewer` / `all`）与管辖区（`national` / `SH` / `SZ`）约束 | **严格按 `staff_id` 个人隔离**（可选显式共享至 `role` 范围，默认 `private`） |
| **可否作为自动闭环唯一依据** | **否**。仅作参考证据/草稿启发，仍需通过现行 **合规规则（`ComplianceRule`）** 与 **证据引证（`EvidenceCitation`）** 核验 | **否**。仅辅助内部工作空间检索与交互体验，严禁覆盖法规红线或跳过审批门控 |
| **PII 与脱敏要求** | 强制仅入库脱敏摘要（`problem_summary_redacted`、`resolution_summary_redacted`），不存零工原始身份证/手机号/薪资明文 | 同左；且写入需经用户显式确认或受控抽取，禁止把未经核实的 AI 幻觉直接写回长期记忆 |
| **失效触发器** | `rule_set_version` 变更或 `referenced_rule_refs` 中任一规则版本被停用/替代 | TTL 过期（`expires_at`）、用户手动编辑/删除、或被新记忆通过 `supersedes_id` 取代 |
| **时效衰减** | 较慢（如法务口径半衰期 **180 天**，受法规版本硬截断优先级高于时间衰减） | 较快（如工作上下文记忆半衰期 **30–60 天**，配合 `expires_at` TTL 清理） |

> **与 LangGraph `AsyncPostgresStore` 的取舍**：LangGraph 官方提供 `PostgresStore`（基于 `pgvector` 支持 `(namespace, key) -> JSON`、语义检索与 `start_ttl_sweeper()`）。对于自由形态的 `staff_memories`，可参考其 `(namespace, key, expires_at)` 设计；但对于**需要强结构化外键、精确去重、法规版本联动失效、复合 B-tree + HNSW + `pg_trgm` 混合检索、以及与 `AuditEvent`/`ApprovalRequest` 同事务 ACID 一致**的 `precedent_cases`，**直接由 Alembic 管理的领域表优于黑盒 `PostgresStore`**，且避免引入额外后台 sweeper 线程（单进程内可按 [ADR-0010](../adr/0010-unified-workthread-management-and-staff-view-state.md) 风格用定期轻量 SQL 清理任务替代）。

### 4.2 推荐表结构（PostgreSQL 16 + `pgvector` `halfvec`）

#### A. 组织级历史判例库：`public.precedent_cases`

```sql
CREATE TABLE public.precedent_cases (
    id                          VARCHAR(64) PRIMARY KEY,
    case_ref                    VARCHAR(64) NOT NULL UNIQUE,   -- 如 PREC-SH-2026-0001
    source_work_item_type       VARCHAR(32) NOT NULL
        CHECK (source_work_item_type IN ('Ticket', 'ComplianceReview')),
    source_work_item_id         VARCHAR(64) NOT NULL,
    source_approval_id          VARCHAR(64),                   -- 若经人工审裁产生，溯源审批单
    jurisdiction                VARCHAR(16) NOT NULL
        CHECK (jurisdiction IN ('national', 'SH', 'SZ')),
    category                    VARCHAR(64) NOT NULL,
    risk_level                  VARCHAR(16) NOT NULL
        CHECK (risk_level IN ('low', 'medium', 'high')),
    visibility_role             VARCHAR(32) NOT NULL DEFAULT 'all'
        CHECK (visibility_role IN ('all', 'CaseSpecialist', 'ComplianceReviewer')),

    -- 仅存储脱敏后的结构化判例文本
    title                       VARCHAR(200) NOT NULL,
    problem_summary_redacted    TEXT NOT NULL,
    resolution_summary_redacted TEXT NOT NULL,
    searchable_text             TEXT NOT NULL,                 -- 供 pg_trgm 检索与关键词兜底
    content_sha256              CHAR(64) NOT NULL,             -- 精确去重指纹

    -- 法规版本联动与失效追踪（Fail-Closed）
    rule_set_version            VARCHAR(64) NOT NULL,
    referenced_rule_refs        JSONB NOT NULL DEFAULT '[]'::jsonb, -- ["NAT-FEE-001@2026.1", ...]
    status                      VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'stale', 'superseded', 'archived')),
    stale_reason                VARCHAR(128),
    superseded_by_id            VARCHAR(64) REFERENCES public.precedent_cases(id),
    hit_count                   INTEGER NOT NULL DEFAULT 0,
    last_verified_at            TIMESTAMPTZ NOT NULL,

    -- 版本化向量列（显式记录模型指纹与维度，杜绝混用）
    embedding_model_key         VARCHAR(64) NOT NULL,          -- 如 ark-large-1024-v1
    embedding                   halfvec(1024),                 -- 允许 NULL 以支持词法降级入库

    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 精确去重（仅在 active/stale 状态内防止重复写入）
CREATE UNIQUE INDEX uq_precedent_cases_content_active
    ON public.precedent_cases (jurisdiction, category, content_sha256)
    WHERE status IN ('active', 'stale');

-- 业务前置过滤与法规版本失效扫描
CREATE INDEX ix_precedent_cases_filter
    ON public.precedent_cases (status, jurisdiction, category, visibility_role);
CREATE INDEX ix_precedent_cases_rule_refs_gin
    ON public.precedent_cases USING gin (referenced_rule_refs jsonb_path_ops);

-- 混合检索双索引（HNSW 局部索引仅覆盖 active + 当前活跃模型）
CREATE INDEX ix_precedent_cases_embedding_hnsw
    ON public.precedent_cases USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 128)
    WHERE status = 'active' AND embedding IS NOT NULL;
CREATE INDEX ix_precedent_cases_searchable_trgm
    ON public.precedent_cases USING gin (searchable_text gin_trgm_ops);
```

#### B. 员工级跨会话受控工作记忆：`public.staff_memories`

```sql
CREATE TABLE public.staff_memories (
    id                  VARCHAR(64) PRIMARY KEY,
    staff_id            VARCHAR(64) NOT NULL
        REFERENCES public.staff_accounts(id) ON DELETE CASCADE,
    scope               VARCHAR(16) NOT NULL DEFAULT 'private'
        CHECK (scope IN ('private')),                          -- 初期严格锁定 private，防越权
    memory_kind         VARCHAR(32) NOT NULL
        CHECK (memory_kind IN ('preference', 'client_note', 'checklist', 'pinned_fact')),
    source_thread_id    VARCHAR(64)
        REFERENCES public.work_threads(id) ON DELETE SET NULL,
    content_redacted    TEXT NOT NULL,
    content_sha256      CHAR(64) NOT NULL,
    embedding_model_key VARCHAR(64),
    embedding           halfvec(1024),
    status              VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'superseded', 'deleted')),
    supersedes_id       VARCHAR(64) REFERENCES public.staff_memories(id),
    expires_at          TIMESTAMPTZ,                           -- TTL 过期时间（preference 可为空）
    last_used_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX uq_staff_memories_dedup
    ON public.staff_memories (staff_id, content_sha256)
    WHERE status = 'active';
CREATE INDEX ix_staff_memories_staff_active_exp
    ON public.staff_memories (staff_id, status, expires_at);
CREATE INDEX ix_staff_memories_embedding_hnsw
    ON public.staff_memories USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 64)
    WHERE status = 'active' AND embedding IS NOT NULL;
```

### 4.3 相似去重、版本失效与时效衰减机制

1. **三层写入去重**：
   - **L1 精确去重**：对规范化脱敏文本（去首尾空白、统一全半角标点）计算 `SHA-256`，利用局部唯一索引拦截完全重复记录（零模型成本）。
   - **L2 近重复合并**：写入前按同 `(jurisdiction, category)`（判例）或同 `staff_id`（记忆）做一次 `LIMIT 3` 向量近邻查询：
     - 余弦相似度 `>= 0.92`（即 `embedding <=> new_vec <= 0.08`）：判例库跳过或累加 `hit_count`、刷新 `last_verified_at`；记忆库在用户确认后通过 `supersedes_id` 标记旧条为 `superseded` 并插入新条（保留演化轨迹，防止错误覆盖）。
     - `0.80 <= 相似度 < 0.92`：并存但记录 `near_duplicate_of` 提示供审核员合并。
   - **L3 冲突检测（高危隔离）**：若两条判例问题文本相似度 `>= 0.90` 但 `risk_level` 或最终处置结论冲突，严禁静默覆盖，必须转交 `ComplianceReviewer` 人工裁定（防止同案不同判污染判例库）。

2. **法规变更联动失效（硬约束）**：
   - 依托 `sync_compliance_rules()`（`backend/src/wings/compliance_knowledge/sync.py:43-100`）已有的“停用旧版而不物理删除”特性：
   - 每次规则同步检测到某 `(rule_code, version)` 被 `deactivated`（或新增了同 `rule_code` 的新版本）时，执行一次精确的 JSONB 包含扫描（命中 `ix_precedent_cases_rule_refs_gin`）：
     ```sql
     UPDATE public.precedent_cases
     SET status = 'stale',
         stale_reason = 'rule_version_updated',
         updated_at = now()
     WHERE status = 'active'
       AND referenced_rule_refs ?| %(affected_rule_refs)s;
     ```
   - 检索默认仅返回 `status = 'active'`；若审核员显式勾选“查看历史失效判例”，UI 必须高亮徽章标明“基于已停用规则版本，仅作历史参考”。

3. **时效衰减公式**：
   - 仅在 RRF 召回候选集（如 Top-30）上做轻量重排，避免破坏 HNSW 索引扫描：
     $$\text{final\_score} = \text{rrf\_score} \times \Big(\alpha + (1 - \alpha) \cdot \exp\big(-\frac{\ln 2 \cdot \text{age\_days}}{H}\big)\Big)$$
   - 推荐默认参数：判例库取地板系数 $\alpha = 0.65$、半衰期 $H = 180$ 天（保证经典高价值判例不因时间归零，但近期同类裁决适度优先）；工作记忆取 $\alpha = 0.40$、半衰期 $H = 45$ 天，并配合 `expires_at` 硬过期过滤。

### 4.4 多员工账号（`StaffAccount`）隐私隔离模式

1. **主防线（应用层强契约 + 类型约束）**：
   - 延续 `view_state.py` 与 `StaffPrincipal`（`backend/src/wings/platform/workspace/principal.py:10-18`）模式，Repository/Service 方法签名**强制要求显式传入 `principal: StaffPrincipal`**，禁止提供无主体的裸检索方法。
   - 查询 `staff_memories` 时固定附加 `WHERE staff_id = :staff_id AND status = 'active' AND (expires_at IS NULL OR expires_at > now())`。
   - 查询 `precedent_cases` 时按 `principal.role` 附加 `visibility_role IN ('all', :role)`（`ComplianceReviewer` 可按业务需要放宽为查看全部判例，`CaseSpecialist` 禁止读取标为 `ComplianceReviewer` 专属的高危法务内部裁决笔记）。
2. **纵深防线（可选 PostgreSQL RLS）**：
   - 对敏感度最高的 `staff_memories`，可启用 PostgreSQL 16 行级安全（RLS）：
     ```sql
     ALTER TABLE public.staff_memories ENABLE ROW LEVEL SECURITY;
     CREATE POLICY p_staff_memories_isolation ON public.staff_memories
         USING (staff_id = current_setting('wings.current_staff_id', true))
         WITH CHECK (staff_id = current_setting('wings.current_staff_id', true));
     ```
   - **关键工程陷阱（来自 PostgreSQL 16 官方文档）**：
     - 表 owner 与 `SUPERUSER` 默认**绕过 RLS**；若应用连接账号即建表账号，需使用独立非特权运行角色或显式 `FORCE ROW LEVEL SECURITY`，测试时务必用该运行角色执行 `EXPLAIN (ANALYZE, BUFFERS)`。
     - 连接池复用连接时**必须使用事务级 `SET LOCAL wings.current_staff_id = ...`**，禁止会话级 `SET` 以防跨请求串号。
     - RLS 策略中若调用自定义 PL/pgSQL 函数，应标记为 `STABLE` 并谨慎评估 `LEAKPROOF` 限制；否则优化器可能拒绝下推谓词导致 `Seq Scan`。本方案直接比较 `current_setting(...)` 内建 `STABLE` 函数并配合 `ix_staff_memories_staff_active_exp` 索引，最易被 PG 规划器高效执行。
3. **沙盒重置边界**：
   - 参考 [ADR-0005](../adr/0005-structured-compliance-rules-and-turn-rehydrated-context.md) 对 `compliance_rules` 的隔离原则，执行 `Reset Sandbox` 时应明确区分“仿真业务判例”与“受控长期记忆”，避免误删真实员工个人偏好或跨环境污染 `wings_eval`。

---

## 五、对 Wings 现有代码与基础设施的具体演进建议

按收益/成本比建议分三阶段实施（均保持单一 PostgreSQL 与模块化单体切缝不变）：

| 阶段 | 目标与改动范围 | 涉及关键文件 | 风险与验收标准 |
| :--- | :--- | :--- | :--- |
| **Phase A：底座就绪与现有索引修复** | 1. 将 `postgres:16-alpine` 切换至 `pgvector/pgvector:0.8.2-pg16`（同时更新 `01_init_databases.sql` 增加 `CREATE EXTENSION IF NOT EXISTS vector;`）<br>2. 在 `backend/pyproject.toml` 引入 `pgvector` Python 包并注册异步 codec<br>3. 修复工作空间/规则检索中只调用 `similarity()` 未配 `%`/`<%` 操作符谓词的问题 | `docker-compose.yml`、`infra/postgres/init/01_init_databases.sql`、`backend/pyproject.toml`、`backend/src/wings/platform/db.py`、`backend/src/wings/compliance_knowledge/service.py` | 切换 Debian 镜像需处理旧 `wings_pgdata` collation；`EXPLAIN ANALYZE` 确认大表下命中 GIN 索引 |
| **Phase B：Embedding 网关与判例库 MVP** | 1. 在 `model_gateway` 新增 `EmbeddingProviderAdapter`（`DoubaoArkEmbeddingAdapter` + `GeminiEmbeddingAdapter` + `FakeEmbeddingAdapter`），禁止跨厂商静默 Fallback<br>2. 扩展 `config/model_routing.yaml` 与 `pricing_catalog.yaml` 注册 Embedding 配置与单价<br>3. 新增 Alembic 迁移落地 `public.precedent_cases` 表及混合检索 RRF（`k=60`）+ 法规同步自动标记 `stale` | `backend/src/wings/model_gateway/`、`config/model_routing.yaml`、`config/pricing_catalog.yaml`、`backend/alembic/versions/`、`backend/src/wings/compliance_knowledge/sync.py` | 单测 100% 离线跑通（`FakeEmbeddingAdapter`）；线上实测单次 query 延迟与成本；在 `evals/` 补混合检索 Recall@5 对比基准 |
| **Phase C：受控工作记忆与规则混合适配器** | 1. 落地 `public.staff_memories` 表（`StaffPrincipal` 强隔离 + 可选 RLS + TTL 清理）<br>2. 当 `ComplianceRule` 扩展至百城/数百条时，在 `ComplianceKnowledgeService` 内部叠加可选语义召回分支与 RRF 融合，仍严格保留管辖区 Fail-Closed 与 `rule_code@version` 零幻觉校验 | `backend/src/wings/platform/workspace/`、`backend/src/wings/compliance_knowledge/service.py` | 跨 `StaffAccount` 越权回归测试为 0 泄漏；失效判例不会触发自动闭环；Embedding 故障时无感降级纯词法并写入追踪元数据 |

---

## 六、明确风险与硬边界

1. **禁止向量空间混用**：切勿在运行时将 `doubao_ark` Embedding Fallback 到 `google_gemini`，或在同一列混存 `gemini-embedding-001` 与 `gemini-embedding-2` 向量。切换模型必须新增 `embedding_model_key` 分区或蓝绿双列全量重算。
2. **禁止判例或记忆越权覆盖确定性护栏**：历史判例与 `staff_memories` 永远只作为上下文证据/交互辅助，不得绕过 `intake_and_guard` 前置红线快筛、`post_guard` 法条校验或 `ApprovalRequest` 人工审批门控。
3. **禁止绕过 `check_embedding_ctx_length=False`**：使用 `langchain-openai` 连接火山方舟时必须关闭 `tiktoken` 本地校验，否则非 OpenAI 模型名将引发运行期异常。
4. **注意 `pg_trgm` 2 字中文短词盲区**：在未引入 `pg_bigm`/`zhparser` 前，任何核心 2 字合规术语（如“押金”“压证”“工伤”“欠薪”“加班”）必须依赖 `search_keywords`/`synonyms` 精确词典与 `LIKE` 兜底，辅以语义向量补足召回。
5. **警惕 `pgvector` 旧版 CVE 与容器 Collation 漂移**：必须使用 `>= 0.8.2` 修复 CVE-2026-3172；从 `postgres:16-alpine` 切换至 Debian `pgvector/pgvector:0.8.2-pg16` 时禁止盲目复用未经 `REINDEX` / collation 刷新的旧数据卷。
6. **数据出境与隐私边界**：若切换或启用 Google `gemini-embedding-001`，发送至出境接口前必须确保文本已执行 PII 脱敏；涉及国内严格合规留存约束的生产环境默认使用火山方舟国内接入点。
7. **成本与连接池污染约束**：HNSW 过滤与 `pg_trgm` 阈值参数在事务内必须使用 `SET LOCAL`；RLS 会话变量同样必须 `SET LOCAL`；Embedding 批量重建任务须纳入预算监控并限流，防止触发 `429` 或突破预算熔断线。

---

## 参考来源（一手资料与官方仓库）

### PostgreSQL 与 `pgvector`
1. `pgvector` 官方仓库 README（索引类型、维度限制、HNSW/IVFFlat 参数、`halfvec` 与 `iterative_scan`）：https://github.com/pgvector/pgvector
2. `pgvector` 官方 `CHANGELOG.md`（`0.8.0` 迭代扫描、`0.8.1`、`0.8.2` CVE-2026-3172 修复）：https://github.com/pgvector/pgvector/blob/master/CHANGELOG.md
3. `pgvector-python` 官方 SQLAlchemy 2.0 / psycopg3 异步集成与 `HALFVEC` 示例：https://github.com/pgvector/pgvector-python
4. `pgvector-python` 官方 Hybrid Search RRF SQL 示例（`rrf.py`）：https://github.com/pgvector/pgvector-python/blob/master/examples/hybrid_search/rrf.py
5. PostgreSQL 官方新闻稿（pgvector 0.8.0 发布与 iterative index scans 说明）：https://www.postgresql.org/about/news/pgvector-080-released-2952/
6. PostgreSQL 16 官方文档 — `pg_trgm`（函数、操作符、阈值与 GIN/GiST 索引限制）：https://www.postgresql.org/docs/16/pgtrgm.html
7. PostgreSQL 16 官方文档 — Row Security Policies（RLS 与 `LEAKPROOF`）：https://www.postgresql.org/docs/16/ddl-rowsecurity.html
8. Docker Hub `pgvector/pgvector` 官方镜像标签：https://hub.docker.com/r/pgvector/pgvector/tags
9. RRF 原始论文 — Cormack, G. V., Clarke, C. L. A., & Büttcher, S. (2009), *Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods*, SIGIR 2009（平滑参数 $k=60$）：https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf

### Embedding 厂商与 SDK 文档
10. 火山方舟（Volcengine Ark）文本向量化 API `/api/v3/embeddings` 官方文档：https://www.volcengine.com/docs/82379/1521766
11. 火山方舟模型定价与向量化模型说明（`doubao-embedding-text-240715`、`doubao-embedding-large-text-250515`）：https://www.volcengine.com/docs/82379/1544106
12. Google Gemini API Embeddings 官方文档（`gemini-embedding-001`、`gemini-embedding-2`、`output_dimensionality`、`task_type`、弃用声明）：https://ai.google.dev/gemini-api/docs/embeddings
13. Google Developers Blog — *Gemini Embedding now generally available*（`gemini-embedding-001` \$0.15/1M、MRL 768/1536/3072）：https://developers.googleblog.com/en/gemini-embedding-available-gemini-api/
14. Google Developers Blog — *Gemini Batch API now supports Embeddings*（Batch 半价 \$0.075/1M）：https://developers.googleblog.com/en/gemini-batch-api-now-supports-embeddings/
15. LangChain `OpenAIEmbeddings` 官方 API 参考（`check_embedding_ctx_length=False`）：https://python.langchain.com/api_reference/openai/embeddings/langchain_openai.embeddings.base.OpenAIEmbeddings.html
16. LangGraph 官方文档 — `PostgresStore`（语义搜索、命名空间与 TTL Sweeper）：https://langchain-ai.github.io/langgraph/reference/store/

### Wings 仓库本地引用
- [GLOSSARY.md](../../GLOSSARY.md)
- [docker-compose.yml](../../docker-compose.yml)
- [infra/postgres/init/01_init_databases.sql](../../infra/postgres/init/01_init_databases.sql)
- [config/model_routing.yaml](../../config/model_routing.yaml)
- [config/pricing_catalog.yaml](../../config/pricing_catalog.yaml)
- [backend/pyproject.toml](../../backend/pyproject.toml)
- [backend/src/wings/compliance_knowledge/models.py](../../backend/src/wings/compliance_knowledge/models.py)
- [backend/src/wings/compliance_knowledge/service.py](../../backend/src/wings/compliance_knowledge/service.py)
- [backend/src/wings/compliance_knowledge/loader.py](../../backend/src/wings/compliance_knowledge/loader.py)
- [backend/src/wings/compliance_knowledge/sync.py](../../backend/src/wings/compliance_knowledge/sync.py)
- [backend/src/wings/model_gateway/adapters.py](../../backend/src/wings/model_gateway/adapters.py)
- [backend/src/wings/model_gateway/gateway.py](../../backend/src/wings/model_gateway/gateway.py)
- [backend/src/wings/platform/workspace/models.py](../../backend/src/wings/platform/workspace/models.py)
- [backend/src/wings/platform/workspace/principal.py](../../backend/src/wings/platform/workspace/principal.py)
- [docs/adr/0001-python-modular-monolith-single-postgres.md](../adr/0001-python-modular-monolith-single-postgres.md)
- [docs/adr/0002-in-process-model-gateway-without-proxy.md](../adr/0002-in-process-model-gateway-without-proxy.md)
- [docs/adr/0005-structured-compliance-rules-and-turn-rehydrated-context.md](../adr/0005-structured-compliance-rules-and-turn-rehydrated-context.md)
- [docs/adr/0010-unified-workthread-management-and-staff-view-state.md](../adr/0010-unified-workthread-management-and-staff-view-state.md)
