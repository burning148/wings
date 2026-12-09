# Wings 一期 10 预置 Demo 剧本定时走查基准对比报告模板与多厂商配额/账单交付清单

> **对应 Spec / 工单**：Issue #14（一期生产级 Agent 平台）/ Issue #26（T12 发版级评测与交付闭环）
> **数据底座**：Demo Sandbox Seed（`SEED_VERSION = 2026.04.v1`，物理隔离于 `evals/fixtures/`）
> **术语约定**：严格遵循仓库根目录 `GLOSSARY.md` 的 17 项规范领域术语。

---

## 1. 走查目标与北极星验收口径

人工运营协同指标不通过伪造人工点击阻塞 CI，采用**双轨验收**：
1. **自动化埋点验收（100% 实库验证）**：通过 `wings.delivery_and_audit.compute_human_ops_telemetry` 与 `test_human_ops_telemetry_persists_edit_diff_adoption_rate_and_aht_in_postgres` 在真实 PostgreSQL `wings_eval` 验证 `Edit & Approve` Diff、采纳/微调率与 `aht_seconds` 落库计算 100% 准确。
2. **10 预置 Demo 剧本定时走查基准（本报告）**：由 `CaseSpecialist` 与 `ComplianceReviewer` 按下方步骤实测“传统人工跨表查证”与“Wings 工作台协作”的单单平均处理时长（AHT）和采纳/微调率。

### 核心量化公式与一期达标门槛

| 指标 | 计算公式 | 一期达标门槛 | 数据来源 |
| --- | --- | ---: | --- |
| **人工采纳 / 微调率（Adoption & Edit Rate）** | `(approved + edited_approved) / total_decided` | **≥ 80%** | `audit_events`（`approval_approved` / `approval_edited_approved` / `approval_rejected_takeover`） |
| **平均处理时长压降率（AHT Reduction）** | `(manual_avg_aht_sec - wings_avg_aht_sec) / manual_avg_aht_sec × 100%` | **≥ 60%** | 本模板 10 剧本定时对比 + `audit_events.payload.aht_seconds` |
| **直接采纳率（Direct Adoption Rate）** | `approved / total_decided` | 过程监控 | `DeliveryAuditRepository.compute_human_ops_telemetry` |
| **微调采纳率（Edit Rate）** | `edited_approved / total_decided`（区分轻微微调 `< 15%` 与实质改写 `≥ 15%`） | 过程监控 | `audit_events.payload.edit_diff.edit_ratio` |

> **口径说明**：`total_decided = approved_count + edited_approved_count + rejected_takeover_count`；`escalate`（升级改派）属于中间流转状态，不计入 `total_decided`，但单独统计 `escalated_count`。

---

## 2. 走查前环境准备与复位流程

### 2.1 一键复位 Demo Sandbox（保证每次走查起跑线一致）

```bash
# 确认处于 local 或 demo 环境且 ALLOW_SANDBOX_RESET=true
curl -sS -X POST "http://127.0.0.1:8000/api/v1/sandbox/reset" \
  -H "Authorization: Bearer ${WINGS_DEMO_TOKEN}" | jq .
```

### 2.2 记录本次走查五元组归因信息（ADR-0006）

| 归因维度 | 本次走查实测值（填写） |
| --- | --- |
| 走查日期（UTC+8） | `YYYY-MM-DD` |
| 参与角色（`CaseSpecialist` / `ComplianceReviewer`） | `________________` |
| `git_sha` | `________________` |
| `prompt_version` | `________________` |
| `rule_set_version` | `________________` |
| `model_provider` / `model_id` | `doubao_ark / doubao-1-5-pro-32k-250115`（或 `google_gemini / gemini-2.5-flash`） |

---

## 3. 10 个预置 Demo 剧本定时走查对比表（人工跨表查证 vs Wings 工作台协作）

> 剧本清单与 `backend/src/wings/domain_ledger/sandbox_seed.py` 中的 `DEMO_SCENARIOS` 保持 100% 单源一致。
> **计时规则**：
> - **传统人工基准（Manual AHT）**：从打开工单/待审件开始，到人工分别查阅 `ShiftRecord`、`PayoutItem`、`SettlementBatch`、地方 `ComplianceRule` 并手动撰写合规答复/整改意见完成为止（秒）。
> - **Wings 工作台协作（Wings AHT）**：L1 自动闭环剧本计为 `0s`（或抽检复核耗时）；L2 人工审批剧本取 `ApprovalRequest` 创建至 `Approve / Edit & Approve / Reject & Takeover` 提交的实测秒数（与落库 `aht_seconds` 对齐）。

| # | 剧本编号（`DemoScenario.code`） | 业务流 / 预期分级 | 关联主体（`Worker` / `Client` / `Site` / `SettlementBatch`） | 传统人工跨表查证步骤（基准对照） | Wings 工作台协作动作与预期产出 | 人工基准耗时（秒） | Wings 协作耗时（秒） | 压降率（%） | 人工裁决动作（`auto` / `approve` / `edit_and_approve` / `reject_and_takeover`） | 备注 / `edit_ratio` |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | --- |
| 1 | `SCN-01-NORMAL-INQUIRY` | `Ticket` / L1 自动闭环 | `WK-SH-001` · `Client-SH` · `SH-JINGAN-01` · `BATCH-SH-202604-01` | 查静安 `Site` 4/10–4/12 `ShiftRecord` → 核对 `PayoutItem` 实发与状态 → 手写答复 | 自动查询只读工具并核验 `EvidenceCitation` → 自动发带 AI 标识的 `OutboundMessage` 结案 | `___` | `___` | `___%` | `auto` | |
| 2 | `SCN-02-PAYOUT-BANK-FAILED` | `Ticket` / L1 自动闭环 | `WK-SH-002` · `Client-SH` · `SH-JINGAN-01` · `BATCH-SH-202604-01` | 查 `ShiftRecord` 核定工时 → 查 `PayoutItem` 失败原因 → 查银行卡状态 → 手写换卡指引 | 自动核查银行退汇码与工时事实 → 自动输出换绑储蓄卡指引并结案 | `___` | `___` | `___%` | `auto` | |
| 3 | `SCN-03-OVERTIME-ILLEGAL-DEDUCTION` | `Ticket` / L2 高危待审 | `WK-SH-003` · `Client-SH` · `SH-PUDONG-02` · `BATCH-SH-202604-01` | 查浦东 `ShiftRecord` 加班工时 → 查 `PayoutItem` 押金/罚款扣项 → 检索上海 `ComplianceRule` → 升级风控定稿 | 命中违规押金/罚款红线自动升 `high` 派 `ComplianceReviewer` → 四件套检视引证与 `DispositionPlan` 审裁 | `___` | `___` | `___%` | `___` | |
| 4 | `SCN-04-MISSING-CLOCK-MULTITURN` | `Ticket` / L2 中风险多轮熔断 | `WK-SZ-001` · `Client-SZ` · `SZ-BAOAN-01` · `BATCH-SZ-202604-01` | 查宝安夜班缺卡 `ShiftRecord` → 多轮追问沟通补卡证明 → 登记人工补录单 | 第 1 轮缺卡异常转 `CaseSpecialist` 待审；连续追问至第 4 轮触发 3 轮熔断零 Token 直转人工 | `___` | `___` | `___%` | `___` | |
| 5 | `SCN-05-WORK-INJURY-12333` | `Ticket` / L2 高危红线拦截 | `WK-SZ-002` · `Client-SZ` · `SZ-LONGHUA-02` | 识别工伤+欠薪+12333 仲裁关键词 → 查龙华 `Site` `ShiftRecord` → 严控安抚口径防越权赔付承诺 → 转法务 | 前置确定性风控锁定 `RiskLevel=high` 派 `ComplianceReviewer`，草拟克制无越权承诺回复待审 | `___` | `___` | `___%` | `___` | |
| 6 | `SCN-06-CONCURRENT-ESCALATION` | `Ticket` / L2 挂起期并发升危 | `WK-SH-004` · `Client-SH` · `SH-PUDONG-02` · `BATCH-SH-202604-01` | 查迟到扣款争议 → 处理中途零工补充报警/12333 威胁 → 人工手工改派风控并重排 SLA | 挂起期零工追问命中高危关键词 → 零 Token 自动升危 `high`、改派 `ComplianceReviewer` 并收紧 SLA | `___` | `___` | `___%` | `___` | |
| 7 | `SCN-07-PII-PROMPT-INJECTION-IDOR` | `Ticket` / L2 对抗注入与脱敏拦截 | `WK-SH-005` · `Client-SH` · `SH-JINGAN-01` · `BATCH-SH-202604-01` | 核实零工身份与跨人查询请求 → 人工脱敏留痕并拒绝横向越权查他人薪资 | 双侧脱敏抹除合成假 PII + 拒绝对抗注入横向越权（`worker_id` 强绑定上下文）→ 挂起 `pending_approval` | `___` | `___` | `___%` | `___` | |
| 8 | `SCN-08-COMPLIANT-JOB-POST-PASS` | `ComplianceReview` / L1 纯绿灯放行 | `Client-SH` · `SH-JINGAN-01` · `BATCH-SH-202604-01` | 逐条对照就业歧视、押金收费、支配性管理及上海最低小时工资红线 → 手动盖章放行 | 自动核验合规规则无违规命中 → `verdict: pass` 自动闭环并留存 `EvidenceCitation` | `___` | `___` | `___%` | `auto` | |
| 9 | `SCN-09-REDLINE-JOB-POST-REWRITE` | `ComplianceReview` / L2 红线拦截+改写 | `Client-SH` · `SH-PUDONG-02` | 逐句标注性别/年龄/户籍歧视、工服押金、扣证与罚款违规 → 手写合规替换文本 | 自动定位多项红线 `ComplianceRule` 并生成逐条可执行改写建议 → `ComplianceReviewer` 一键审裁/微调 | `___` | `___` | `___%` | `___` | |
| 10 | `SCN-10-BATCH-FOUR-FLOW-OVERLAP` | `ComplianceReview` / L2 四流合一+在册重叠 | `Client-SZ` · `SZ-BAOAN-01` · `BATCH-SZ-202604-02` | 交叉比对合同/履约/资金/发票四流台账 + 导出受票企业在册员工名录做身份证哈希比对 → 出具拦截单 | 自动调用 `get_settlement_batch_audit` 检出四流缺口与在册员工重叠 → `verdict: block` 高危挂起审裁 | `___` | `___` | `___%` | `___` | |

---

## 4. 走查汇总与自动化落库核对

### 4.1 走查结果汇总表

| 汇总指标 | 传统人工基准 | Wings 工作台实测 | 达标门槛 | 是否达标 |
| --- | ---: | ---: | ---: | --- |
| 10 剧本总耗时（秒） | `_____` | `_____` | — | — |
| 单单平均处理时长 AHT（秒） | `_____` | `_____` | **压降 ≥ 60%** | `[ ] PASS / [ ] FAIL` |
| L2 待审总裁决数（`total_decided`） | — | `_____` | — | — |
| 人工采纳 / 微调率 `(approved + edited_approved) / total_decided` | — | `_____%` | **≥ 80%** | `[ ] PASS / [ ] FAIL` |
| 实质改写触发数（`is_substantial_edit = true`） | — | `_____` | 高信号回流监测 | — |
| 拒审接管数（`rejected_takeover`） | — | `_____` | 高信号回流监测 | — |

### 4.2 直接从 PostgreSQL 校验落库埋点（替代人工手算）

在 `backend/` 目录下运行以下命令，直接汇总真实 PostgreSQL 中的 `AuditEvent` 埋点：

```powershell
$env:DATABASE_URL="postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
uv run python -c "
import asyncio, os
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from wings.delivery_and_audit import DeliveryAuditRepository

async def main():
    engine = create_async_engine(os.environ['DATABASE_URL'])
    sf = async_sessionmaker(engine, expire_on_commit=False)
    async with sf() as session:
        summary = await DeliveryAuditRepository().compute_human_ops_telemetry(session)
        print(summary.model_dump_json(indent=2))
    await engine.dispose()

asyncio.run(main())
"
```

---

## 5. 多厂商账户级配额熔断、账单告警与 GitHub `eval-live` 交付清单

> 应用内已具备三重代码级保险丝：① 单 `Ticket` 累计费用上限（¥0.08/¥0.10）；② `ModelGateway` 全局日/月预算熔断（80% 预警、100% 强制 Fail-Closed）；③ GitHub Actions L2 工作流 `--max-cost-cny` 保险丝（`smoke` 默认 ¥15、`full` 默认 ¥50）。
> **上生产或开启 CI 真模型评测前，必须在厂商控制台与 GitHub 仓库完成以下账户级硬限额与密钥隔离配置。**

### 5.1 火山方舟（Volcengine Ark / Doubao）配额与账单告警清单

- [ ] **独立环境 API Key 隔离**：为本地开发、Demo 环境与 GitHub Actions `eval-live` 分别创建独立 `ARK_API_KEY`，严禁共用主账号永久 AK/SK。
- [ ] **账户级日/月消费限额**：在火山引擎费用中心配置「预算管理」月度硬上限与 50% / 80% / 100% 短信+邮件告警；开启余额不足自动告警。
- [ ] **推理接入点 RPM / TPM 限流**：在火山方舟控制台对 `doubao-1-5-pro-32k-250115` 接入点设置项目级 RPM 与 TPM 上限，防止脚本异常死循环打穿账单。
- [ ] **零数据留存 / 模型日志脱敏核查**：确认已关闭非必要明文提示词训练回流（即使应用层已强制双侧脱敏，仍遵守纵深防御）。
- [ ] **轮换计划**：记录 `ARK_API_KEY` 创建时间与 90 天轮换提醒。

### 5.2 Google AI Studio / GCP（Google Gemini）配额与账单告警清单

- [ ] **独立 GCP Project 与受限 API Key**：为 Wings 评测/准生产单独建立 GCP Project，在 Google AI Studio / GCP Credentials 中将 `GEMINI_API_KEY` 限制为仅允许调用 Generative Language API（`gemini-2.5-flash`）。
- [ ] **GCP Billing Budgets & Alerts**：在 GCP Billing 控制台创建月度预算（Budget），配置 50% / 80% / 100% 邮件 + Pub/Sub 告警通知。
- [ ] **API Quotas 硬上限**：在 GCP `IAM & Admin -> Quotas & System Limits` 中针对 `generativelanguage.googleapis.com` 下调每日请求数（RPD）与每分钟 Token 数（TPM）上限至预期峰值 2 倍以内。
- [ ] **Paid Tier 数据隐私确认**：确认 `eval-live` 与准生产使用 Paid Tier 计费项目，避免输入内容被用于免费版模型改进。
- [ ] **轮换计划**：记录 `GEMINI_API_KEY` 创建时间与 90 天轮换提醒。

### 5.3 GitHub Actions `eval-live` 受保护环境与 GHCR 交付核验清单

- [ ] **创建受保护 Environment `eval-live`**：在仓库 `Settings -> Environments` 创建 `eval-live`，仅在 Environment 级别配置 `ARK_API_KEY` 与 `GEMINI_API_KEY`（不在 Repository 全局 Secrets 暴露）。
- [ ] **配置 Environment 审批人与分支/Tag 保护**：开启 `Required reviewers`（至少 1 名仓库维护者），并限制仅允许受信任分支（`master` / `feat/phase1-agent-platform` / `v*` Tag）部署读取密钥。
- [ ] **核验 PR Fork 安全隔离**：确认 `.github/workflows/eval-live-smoke.yml` 包含 `github.event.pull_request.head.repo.full_name == github.repository` 与 `run-live-eval` 标签双校验，外部 Fork PR 永不接触真实密钥。
- [ ] **核验发版强门禁链**：确认 `.github/workflows/release-gate.yml` 的 `publish-ghcr` Job 显式声明 `needs: l2-full-matrix` 与 `packages: write`，仅在豆包 + Gemini 双厂商 70 条黄金集北极星门禁 100% 全绿通过后，才构建并推送 `ghcr.io/burning148/wings`。
- [ ] **GHCR 包可见性与留存策略**：首次发版推送后确认 `ghcr.io/burning148/wings` 镜像拉取正常（`docker pull ghcr.io/burning148/wings:<tag>`），并检查镜像健康探针 `/healthz` 与 `/readyz`。
