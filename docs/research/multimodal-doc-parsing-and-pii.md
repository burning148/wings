# 调研报告：多模态文档与图片解析（PDF/表格/考勤截图）及前置 PII 脱敏方案

- **关联工单**：[#45](https://github.com/burning148/wings/issues/45)（父地图：[#42](https://github.com/burning148/wings/issues/42)）
- **调研分支**：`research/multimodal-doc-parsing-and-pii`（归档调研分支，不合入 `master`）
- **基线提交**：`389bdb3`
- **调研约束**：单一 Python 3.12 模块化单体 + 单一 PostgreSQL 16 + `python:3.12-slim-bookworm` 最小镜像（[ADR-0001](../adr/0001-python-modular-monolith-single-postgres.md)）、应用内 `model_gateway` 直连豆包 Ark 主 + Gemini 备（[ADR-0002](../adr/0002-in-process-model-gateway-without-proxy.md)）、确定性护栏与 `EvidenceCitation` 核验（[ADR-0004](../adr/0004-read-only-agent-tools-and-deterministic-guardrails.md)）、单库审计真相源（[ADR-0006](../adr/0006-postgres-audit-otel-and-layered-eval-loop.md)）。
- **术语基准**：严格遵循 [GLOSSARY.md](../../GLOSSARY.md) 规范术语。

---

## 执行摘要

面向 Wings 灵活用工高频非结构化材料——**用工合同/协议 PDF、Excel/CSV 结算明细表、用工站点考勤/沟通截图**——基于官方文档、源码许可证、模型定价、安全标准及本仓库现行实现，得出以下四项核心结论：

1. **解析路线必须“本地确定性优先、多模态视觉兜底”，禁止全量上 Docling 或全量直传 VLM**：
   - **Excel/CSV**：首选 **`python-calamine`（MIT，Rust 内核）** 或 **`openpyxl`（MIT，强制配合 `defusedxml`）**，确定性零费用且保留精确工作表与单元格坐标。
   - **原生电子 PDF**：首选 **`pdfplumber`（MIT）+ `pypdfium2`（Apache-2.0 / BSD-3-Clause）**；**明确避开 `PyMuPDF` / `pymupdf4llm`（AGPL-3.0 强传染性协议）**，避免闭源 SaaS 部署触发法务风险或商业授权成本。`MarkItDown` 核心无内置本地 OCR、默认对复杂版面/表格保真有限，仅适合作为简单格式转换器；`Docling` 容器体积通常 **2–4 GB（预置权重可达 5–8 GB）**、生产 CPU 内存需求 **8–16 GB**，突破当前 Wings 轻量单体容器边界。
   - **扫描 PDF / 考勤与沟通截图**：本地轻量方案为 **`RapidOCR`（`onnxruntime` CPU + PP-OCRv4/v5 Mobile 模型仅 ~16–22 MB，镜像增量可控）**，先在本地完成 OCR 与坐标提取；仅对低置信度、手写/重度遮挡或复杂跨页表格页面，在**脱敏且境内路由约束下**调用豆包视觉模型（`doubao-1-5-vision-pro-32k`，单张 720P 约 ¥0.008）。若把 10 页电子合同直接渲染送入 VLM，单次成本约 ¥0.042，会直接击穿 `BudgetPolicy.per_turn_cap_cny = ¥0.04` 熔断上限（[`budget.py:58`](../../backend/src/wings/model_gateway/budget.py#L58)）。
2. **PII 脱敏与跨境合规是硬红线，现有 `doubao_ark` → `google_gemini` 回退机制不可直接用于未脱敏附件**：
   - 当前 [`model_routing.yaml:5-26`](../../config/model_routing.yaml#L5-L26) 将境内火山方舟设为主路由、境外 Google Gemini 设为 Fallback。若直接将含零工（`Worker`）身份证号、银行卡号、手机号或人脸/打卡定位的未脱敏考勤截图或 PDF 送入境外 Fallback 模型，将触及《个人信息保护法》（PIPL）第 38 条跨境提供限制（需安全评估/认证/标准合同之一）及第 28 条敏感个人信息单独同意要求。
   - **可行边界**：本地先剥离 EXIF/文件元数据，再通过 `OCR（含边界框） → 复用 PiiRedactor（shared/pii.py）` 进行文本脱敏；对确需视觉模型识别的原图执行边界框黑框像素遮蔽（加外扩 padding）并**对低置信度 OCR 或敏感证件类图片强制转入 `人工审批单（ApprovalRequest）`（Fail-Closed）**，严禁假定自动图像打码可达到 100% 召回。
3. **间接提示词注入（Indirect Prompt Injection）须多层纵深防御**：
   - 文档白底白字、微字号、隐藏层、零宽字符及图片内嵌文字指令均可能绕过人工肉眼检查进入模型。应在 Wings 现有 `<untrusted_*>` 分隔标签（[`prescreen.py:125-136`](../../backend/src/wings/intake_and_guard/prescreen.py#L125-L136)）基础上，引入文本层清洗（去除不可见字符/异常字号或对比度文本标记）、Microsoft Spotlighting（分隔/数据标记/编码）、以及确定性护栏的“只读/审批门控 + `EvidenceCitation` 强一致核验”，不依赖 LLM 自觉忽视恶意指令。
4. **单机/单库约束下的附件存储首选“PG `bytea`（≤ 10 MB，一期）+ 独立表分离 + 逻辑路径抽象”，预留平滑外迁切缝**：
   - 一期在无独立对象存储前提下，将 ≤ 10 MB 的业务附件写入独立表 `attachment_blobs`（PostgreSQL `bytea`，经 TOAST 自动压缩分块，与 `attachments` 元数据表及解析产物表解耦，严禁与列表查询同表扫出）；严格**避开 `pg_largeobject`**（缺乏级联删除易产生孤儿膨胀、全局目录权限隔离弱、逻辑复制支持差）。
   - 解析产物按页码/坐标框（PDF/图片）或工作表/单元格（Excel/CSV）结构化落盘为 `attachment_extracts`，直接对接现有 `EvidenceCitation` 与 [`post_guard.py:104-168`](../../backend/src/wings/intake_and_guard/post_guard.py#L104-L168) 的扁平标量精确核验。后续单机容量超阈值（如附件总量 > 20–50 GB）时，可沿 `AttachmentStorage` 协议平滑切换至本地挂载卷加密目录或 S3/MinIO。

---

## 主题 1：多模态文档与图片解析方案权衡

### 1.1 本地解析库与 OCR 引擎对比矩阵

> 注：表格中 wheel / 模型体积与资源开销均为 Linux `x86_64` CPU 环境下官方/社区公开数据，与 Wings 当前运行时基础镜像 `python:3.12-slim-bookworm`（[`Dockerfile:20`](../../Dockerfile#L20)）口径一致。

| 方案 | 许可证 | Wheel / 模型与镜像增量 | CPU / 内存开销 | 中文版面还原与复杂表格保真 | 扫描件 / 手写低清考勤截图 OCR | 典型延迟 / 费用 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`PyMuPDF` / `pymupdf4llm`** | **AGPL-3.0**（双授权：商业需购 Artifex 许可） | 二进制 wheel ~15–30+ MB | 极快（MuPDF C 内核），低内存 | 有框线表格较好；**无框线/跨页合并单元格**易漏切或黏连 | 无内置强 OCR（仅基础集成） | 毫秒级/页；免费（商业合规成本高） |
| **`pdfplumber`**（基于 `pdfminer.six`） | **MIT** | 纯 Python wheel ~30–50 KB（加依赖极轻） | 纯 Python，速度较慢（长文档显著慢于 C 内核） | **无框线中文表格优异**（逐字符 bbox 聚类 + `vertical_strategy="text"`）；合并单元格需后处理前向填充 | **不支持**（纯图像页输出为空） | 百毫秒~秒级/页；免费 |
| **`pypdfium2`**（PDFium 绑定） | **Apache-2.0 / BSD-3-Clause**（PDFium BSD-style） | 二进制 wheel（轻量，无 AGPL 传染） | 快，内存可控 | 适合**渲染 PDF 页为位图**与基础文本提取；复杂表格还原弱于 `pdfplumber` | 不支持（用于给 OCR/VLM 出图） | 数十毫秒/页渲染；免费 |
| **`openpyxl`** + `defusedxml` | **MIT**（`defusedxml` PSFL） | 纯 Python wheel ~160–250 KB | `read_only=True` 流式读取内存可控，大表（10 万行+）偏慢 | **完美保留工作表名、单元格坐标与公式/值** | 不适用 | 毫秒~秒级；免费 |
| **`python-calamine`**（Rust `calamine`） | **MIT** | 预编译 Rust 扩展 wheel（轻量） | 速度约 **`openpyxl` 的 3–5 倍**，内存占用显著更低 | 支持 `.xlsx/.xlsm/.xlsb/.xls/.ods` 数值读取；复杂公式/批注/样式检查仍需 `openpyxl` 补充 | 不适用 | 极快；免费 |
| **`MarkItDown`**（Microsoft） | MIT | 核心极轻（依赖 `pdfminer` 等） | 轻 | 默认 PDF 仅按流提纯文本，**多栏与复杂表格结构弱** | **核心无本地 OCR**；可选 `markitdown-ocr` 依赖外部 VLM 或 `Azure Document Intelligence` | 取决于后端；免费或云端 API 费用 |
| **`Docling`**（IBM） | MIT | Docker 基础镜像 **~2–4 GB**；预置模型/VLM 权重可达 **5–8 GB** | CPU 最小 2–4 GB RAM，**生产推荐 8–16 GB RAM**（并发大文档可达 5–9+ GB RSS） | 版面分析与复杂表格结构恢复能力强 | 内置可插拔 OCR（默认 RapidOCR，可配中文 `ch`/`iso:zh-Hans`） | CPU 约 **0.6–1.5 s/页**；免费（基础设施成本高） |
| **`RapidOCR`**（`onnxruntime` + PP-OCRv4/v5） | Apache-2.0（模型遵循 PaddleOCR Apache-2.0） | `rapidocr_onnxruntime` ~15 MB + `onnxruntime` ~15–28 MB + `opencv-python-headless` ~35–49 MB；PP-OCRv4 Mobile 模型（det ~4.7 MB + rec ~10.9 MB + cls ~2 MB），PP-OCRv5 Mobile（det ~4.7–6.4 MB + rec ~16 MB）；**总镜像增量约 150–300 MB**（需注意 `libglib2.0-0` 等轻量系统库） | CPU 友好，无需 PaddlePaddle 或 PyTorch；Mobile 模型单行识别 **~5–25 ms** | 返回精确四点坐标框 + 文本 + 置信度；**本身不含表格结构重建**，需配合版面/几何聚类 | **中文印刷体优异**；PP-OCRv5 较 v4 复杂场景检测准确率提升 ~14.6%（62.4% → 77.0%，Server 版 82.7%），识别加权平均 Server 版 84.0–86.4%，端到端复杂场景提升最高 13 pct；但严重手写/强反光/模糊截图仍会错漏 | CPU 亚秒~1–2 s/图；免费 |
| **`PaddleOCR`**（原生框架） | Apache-2.0 | 依赖完整 PaddlePaddle 生态，镜像显著重于 `RapidOCR` | CPU/内存开销高于 ONNX Runtime 版 | 全家桶含版面/表格结构（PP-Structure 等） | 同属 PP-OCRv4/v5 权重体系，中文精度领先开源引擎 | 重于 RapidOCR；免费 |

**关键发现 — 许可证陷阱与轻量替代**：
- **必须规避 `PyMuPDF` / `pymupdf4llm`**：官方明确采用 **AGPL-3.0** 许可（含 `pymupdf4llm` 版面分析组件），SaaS/网络服务场景若闭源商用必须购买 Artifex 商业许可。Wings 一期虽然内部运行，但作为面向商业平台的合规底座，应从依赖根源选用 **MIT / Apache-2.0 / BSD** 栈（`pdfplumber` + `pypdfium2` + `python-calamine`/`openpyxl` + `RapidOCR`）。
- **`RapidOCR` + `PP-OCRv5` 是单机 CPU 环境下中文 OCR 的最优平衡点**：保留 PaddleOCR 中文精度红利，同时剥离 PyTorch/PaddlePaddle 数 GB 依赖，适合直接融入 Wings 现有的 `python:3.12-slim-bookworm` 镜像。注意 PP-OCRv5 Server 模型体积明显大于 Mobile（det ~57–84 MB + rec ~81 MB），一期建议默认 Mobile，仅在验证集表明精度不足时切换 Server ONNX。

### 1.2 托管多模态视觉模型对比（火山方舟豆包 vs Google Gemini 2.5）

结合本仓库 [`config/model_routing.yaml`](../../config/model_routing.yaml)、[`config/pricing_catalog.yaml`](../../config/pricing_catalog.yaml)（汇率基准 `usd_to_cny_rate = 7.25`）及双方官方文档：

| 维度 | 豆包视觉（`doubao-1-5-vision-pro-32k`，火山方舟 Ark） | Google Gemini 2.5 Flash（`gemini-2.5-flash`） | Google Gemini 2.5 Pro（`gemini-2.5-pro`） |
| :--- | :--- | :--- | :--- |
| **数据驻留地** | **中国境内（北京 `ark.cn-beijing.volces.com`）** | 境外（Google API） | 境外（Google API） |
| **现行 `pricing_catalog.yaml` 状态** | **未收录**（需新增条目方可过 Fail-Fast 校验） | 已收录（[`pricing_catalog.yaml:34-38`](../../config/pricing_catalog.yaml#L34-L38)） | 已收录（[`pricing_catalog.yaml:39-43`](../../config/pricing_catalog.yaml#L39-L43)） |
| **标准输入/输出单价** | **¥3.00 / ¥9.00** 每百万 Tokens（批量推理 ¥1.50 / ¥4.50） | **$0.30 / $2.50** 每百万 Tokens（折合 **¥2.175 / ¥18.125**） | ≤200K：**$1.25 / $10.00** 每百万 Tokens（折合 **¥9.06 / ¥72.50**）；>200K：$2.50 / $15.00 |
| **Context Caching 读单价** | 支持（以方舟实时页面为准） | **注意漂移**：仓库配置为 `$0.075/1M`（25%），Google 当前官方为 **`$0.03/1M`（10%）** | **注意漂移**：仓库配置为 `$0.3125/1M`，Google 当前官方为 **`$0.125/1M`** |
| **图片 Token 计费规则** | 按缩放像素分块 + 理解精度档位（官方提供控制台 Token 计算器；公开资料口径约 1 元可处理近 300 张 720P 图，折合 ~1,111 tokens/张） | ≤384×384 固定 **258 tokens**；更大图像按 **768×768 分块**，每块 **258 tokens** | 同 Flash（258 tokens/块） |
| **原生 PDF 支持与上限** | 标准 `Chat Completions` 多模态传 `image_url` / Base64（通常需自行逐页渲染为图片） | **原生支持 PDF**：固定 **258 tokens/页**（含嵌入文本提取无额外 Token 费）；上限 **50 MB / 1,000 页** | 同 Flash |
| **单张 720P/1080P 考勤截图估算成本**（输出 500 tokens） | 输入 ~1,111 tok（¥0.0033）+ 输出 500 tok（¥0.0045）≈ **¥0.0078 / 张** | 1080×1920 竖图按 2×3 分块上界 1,548 tok（¥0.0034）+ 输出 500 tok（¥0.0091）≈ **¥0.0124 / 张**（低分辨率缩放后更低） | 同规模输入（¥0.0140）+ 输出 500 tok（¥0.0363）≈ **¥0.0503 / 张**（**超单轮 ¥0.04 上限**） |
| **10 页 PDF 估算成本**（输出 1,000 tokens） | 10×720P 图约 11,110 tok（¥0.0333）+ 输出（¥0.0090）≈ **¥0.0423 / 份**（**超单轮 ¥0.04 上限**） | 原生 PDF 2,580 tok（¥0.0056）+ 输出（¥0.0181）≈ **¥0.0237 / 份** | 2,580 tok（¥0.0234）+ 输出（¥0.0725）≈ **¥0.0959 / 份**（**超单工单 ¥0.08 上限**） |

> **关键约束对齐**：
> - Wings [`BudgetPolicy`](../../backend/src/wings/model_gateway/budget.py#L55-L64) 设定了硬熔断：**单轮 ≤ ¥0.04、单服务工单（`Ticket`）≤ ¥0.08、单日 ¥20.00、单月 ¥300.00**。
> - 因此：**多页合同 PDF 绝不能全量转图调用 VLM**，否则仅解析一步就会触发 `budget_circuit_open`；而 `doubao-1-5-vision-pro-32k` 仅适合处理“本地 OCR 置信度低 / 手写涂改 / 复杂异常考勤截图”的少数页面（单张 ~¥0.008），且必须在 `model_gateway` 内为 `GatewayMessage`（目前为纯文本 `content: str`，见 [`types.py:105`](../../backend/src/wings/model_gateway/types.py#L105)）扩展多模态内容块契约。
> - 另注：火山方舟豆包 1.6 及后续多模态系列采取分段阶梯计费（且部分历史节点存在下线/调整可能），落地时应核实方舟控制台当前可用 Endpoint ID 并同步更新 [`config/pricing_catalog.yaml`](../../config/pricing_catalog.yaml) 与 Gemini Caching 折扣价。

### 1.3 三类灵活用工材料的最优分工

1. **用工合同/协议 PDF**：
   - 先用 `pypdfium2` 或 `pdfplumber` 判断每页是否存在嵌入文本层（如字符数阈值、字体异常/乱码率）。
   - **电子页**：`pdfplumber` 提取文字 + 表格 + 逐块 bbox 坐标（零成本、高确定性、保留页码与位置）。
   - **扫描页 / 印章手写覆盖页**：`pypdfium2` 渲染 150–200 DPI 灰度/彩色图 → `RapidOCR`（PP-OCRv4/v5 Mobile）识别文字与四点坐标框。仅当 OCR 平均置信度低于阈值或关键金额/日期字段缺失时，进入**脱敏打码/人工审核判定**后再决定是否回退豆包视觉模型。
2. **Excel / CSV 结算明细表**：
   - **绝不走 OCR 或 VLM**：直接用 `python-calamine`（大表高速只读）或 `openpyxl`（配合 `defusedxml`，用于检测公式、隐藏行列、合并单元格与批注）提取结构化行列及精确单元格地址（如 `Sheet1!D12`）。
   - 可在本地完成确定性统计与勾稽校验（如行数、汇总金额、重复银行卡/身份证检测、`结算批次（SettlementBatch）` 四流核对），仅向 LLM 传入**已脱敏的摘要统计 + 异常行切片**（避免超长 Token 膨胀与幻觉计算）。
3. **用工站点考勤 / 沟通截图**：
   - 先剥离 EXIF / PNG 文本块元数据（防 GPS、设备序列号泄露与元注入），校验文件魔数与像素尺寸上限（防图片炸弹 / 解压炸弹）。
   - `RapidOCR` 本地提取文字 + 四点坐标框 + 置信度，按 Y/X 坐标聚类还原气泡或考勤行顺序。
   - 存在手写签到、反光模糊、截断、多栏打卡机表格时，标记 `low_ocr_confidence`，优先触发**人工复核或境内视觉模型辅助**（见主题 2 脱敏边界）。

---

## 主题 2：前置 PII 脱敏、数据合规与防间接提示词注入

### 2.1 前置 PII 脱敏可行边界（纯文本 vs 电子表格 vs 图像/扫描 PDF）

Wings 现有 [`PiiRedactor`](../../backend/src/wings/shared/pii.py#L51-L122) 为无状态、不可逆正则脱敏器，覆盖已知姓名列表、18/15 位身份证号、16–19 位银行卡号、中国大陆手机号、详细居住地址与上下文中文姓名介绍（`我叫/姓名:/联系人:/收款人:`）。在多模态场景下的可行边界如下：

| 输入形态 | 可行的前置脱敏链路 | 固有盲区与残余风险 | 合规处置策略 |
| :--- | :--- | :--- | :--- |
| **电子 PDF / 文本层** | 提取文本 → 移除隐藏层/零宽字符 → 复用 `PiiRedactor.redact_text()`（注入当前主体 `known_names`） | 表格内**无前缀孤立中文姓名**（如考勤名单列）、昵称/花名、手写签名图片、内嵌证件照 | 结合**列名语义脱敏**（表头命中“姓名/联系人/证件/卡号/电话/地址/户名”时整列脱敏）；内嵌图片按截图链路处理 |
| **Excel / CSV 结算明细表** | 先做**隐藏工作表/隐藏行列/批注检查** → 表头字段级规则脱敏 + `PiiRedactor.redact_text()` 扫描全部单元格 → **只将统计结果与脱敏切片送入 LLM** | 表头变体（如“员工名称”“支付宝/收款账号”）、自由备注栏夹带未标注姓名 | 对 `结算明细` 建议采用**确定性脚本核算为主**，LLM 仅处理规则命中的脱敏文本异常项；对表头做同义词词典归一化 |
| **考勤截图 / 扫描 PDF** | 剥离 EXIF/metadata → `RapidOCR` 识别文字与 bbox → `PiiRedactor` 对识别文本脱敏（**文本路径**）；若需把图片送 VLM，则将命中 PII 的 bbox **外扩 padding 后纯色黑框像素遮蔽**，且**原图不外发**（**图像路径**） | **1）OCR 漏检/错字导致正则逃逸**（如将 `138` 误识为 `l38` 或 `O`）；**2）Microsoft Presidio 官方文档明确指出**：`ImageRedactorEngine` 仅修改像素层，**不清理 EXIF/文件元数据**，且完全受制于 OCR 精度、字体、旋转、低对比度与语言包；**3）人脸/工牌二维码/微信头像/打卡定位地图**属于非文本 PII/生物特征，正则与 OCR 均无法覆盖 | **高风险 Fail-Closed**：<br>• 默认仅将**OCR 脱敏后的纯文本**送入 LLM，**不向任何外部 VLM 发送未脱敏原图**。<br>• 若 OCR 命中证件特征（“居民身份证”“银行卡”“人脸”）、置信度低，或存在非文本敏感图像且无法可靠本地遮蔽，直接转入 `人工审批单（ApprovalRequest）` 由 `处置专员（CaseSpecialist）` / `风控审核员（ComplianceReviewer）` 查看加密原件。 |

> **关键补充：为什么“先 OCR 打码再发 VLM”不能宣称 100% PII 零外泄？**
> - 根据 Microsoft Presidio `presidio-image-redactor` 官方文档，其流水线为 `OCR → Analyzer → bounding box 填充`，官方明确警告自动化图像打码不应作为高风险合规场景的**唯一独立控制手段**，必须叠加人工复核或严格失败兜底。
> - 实务工程缓解手段：（1）打码框做 **6–12 px 外扩 + 行级遮蔽**，降低边缘字符露角风险；（2）对 OCR 数字串引入**模糊容错检测**（如 `O↔0`、`l/I↔1`、`S↔5`）仅用于触发“遮蔽或拦截”，避免误放行；（3）对**考勤/沟通截图**强制剥离 EXIF/ICC/PNG `tEXt`/`iTXt` 元数据并重编码为无元数据 PNG/JPEG。

### 2.2 法律合规边界：PIPL 跨境传输与劳动档案保存期限

结合中国现行法规与 Wings 业务场景，需明确以下三条合规红线：

1. **跨境提供红线（PIPL 第 38 条 + 第 28 条）**：
   - 《个人信息保护法》**第 38 条**规定：确需向境外提供个人信息，必须满足四项条件之一（网信部门安全评估 / 个人信息保护认证 / 签署标准合同 / 法规其他条件）。
   - **第 28 条**规定：生物识别（如人脸打卡照）、金融账户（银行卡号/薪酬账户）、行踪轨迹（门店打卡 GPS 截图）等属于**敏感个人信息**，处理须具特定目的与充分必要性，并取得个人**单独同意**。
   - **直接影响 Wings `model_gateway`**：[`config/model_routing.yaml:5-26`](../../config/model_routing.yaml#L5-L26) 当前将 `google_gemini`（境外）设为所有档位的 Fallback。**工程强制要求**：涉及附件图像/PDF 解析或包含附件提取片段的调用，**严禁在未完成彻底不可逆脱敏前自动 Fallback 到境外提供商（`google_gemini`）**；若境内主路由（`doubao_ark`）不可用，必须 **Fail-Closed 挂起人工审批**，或在 `ModelGateway` 路由策略中新增 `data_residency: domestic_only` 约束。
2. **委托处理与最小必要（PIPL 第 19 条、第 21 条、第 59 条）**：
   - 委托第三方云模型（如火山方舟）处理业务数据，需满足第 21 条委托处理约定（目的、期限、方式、保护措施与监督，如确认关闭模型训练留存/启用零数据保留协议）；第 59 条要求受托方在终止后删除或返还。
   - 第 19 条要求除法律另有规定外，个人信息保存期限应为实现处理目的所必要的**最短时间**。
3. **劳动争议举证与财务归档的分级保存期限（冲突协调）**：
   - **《工资支付暂行规定》（1994）第 6 条第 3 款**：工资支付书面记录（数额、时间、姓名、签字等）必须**保存两年以上备查**。
   - **《劳动争议调解仲裁法》第 27 条**：仲裁时效为**一年**（劳动关系存续期间拖欠报酬不受一年限制，终止之日起一年内提出）。
   - **《会计档案管理办法》**：作为会计原始凭证的工资发放表实务保存期达 **30 年**。
   - **对 Wings 附件 TTL 清理的设计含义**：不能“一刀切 30 天全删”也不能“永久明文堆在热库”。建议按材料类别实行**分级生命周期策略（Retention Policy）**：
     - 临时上传/解析失败/未关联业务单据的孤儿附件：**24 小时硬 TTL 清理**；
     - 仅用于一次咨询的临时截图/非争议草稿：脱敏提取产物留作 `审计事件（AuditEvent）` 溯源，**原图按业务最小必要期（如 90–180 天或结案后缓冲期）到期加密销毁或归档**；
     - 关联劳资争议、高危 `人工审批单（ApprovalRequest）` 或 `结算批次（SettlementBatch）` 证据链的合同/签收/考勤原件：**至少保存 ≥ 2 年**（覆盖仲裁时效 + 诉讼缓冲），若涉会计原始凭证须由法务/财务确认是否并入外部冷归档（30 年）。*（具体天数须经法务审核签字后固化配置，本报告不替代法律意见。）*

### 2.3 文件解析攻击面防御（Excel/PDF/图片）

针对不可信外部上传文件，解析器本身就是高危攻击面，必须在进入解析逻辑前执行确定性防护：

- **Excel（`.xlsx` 本质为 ZIP + XML）**：
  - **XXE 与实体膨胀（Billion Laughs）**：现代 `openpyxl` 默认禁用外部实体，但官方明确建议安装 **`defusedxml`**（检测到后自动接管 XML 解析，拦截实体扩展 DoS）。
  - **Zip Bomb**：解压前校验归档总条目数、压缩比与声明未压缩总大小硬上限（例如上传 ≤ 10 MB、解压后 ≤ 50 MB、单表行数/列数上限）。
  - **公式注入（Formula / CSV Injection）**：导入提取时始终以 `data_only=True` 读取值（不执行公式），且若后续导出 CSV/Excel 报告给 `处置专员（CaseSpecialist）`，须对以 `=`、`+`、`-`、`@`、`\t`、`\r` 开头的字符串做前缀转义（如单引号 `'` 或剥离执行语义）。
- **PDF**：
  - 严禁启用 JavaScript / 外部 URI 自动抓取；限制最大页数（如一期 ≤ 30 页）、单页渲染像素上限与解析进程超时（`asyncio` + 子进程/线程超时隔离，防止恶意 PDF 卡死 FastAPI 事件循环）。
- **图片**：
  - 校验真实文件魔数（Magic Bytes）而非后缀名/Content-Type；设置 Pillow `Image.MAX_IMAGE_PIXELS` 防解压炸弹；重编码剥离 EXIF、XMP、ICC 与注释块。

### 2.4 防间接提示词注入（Indirect Prompt Injection）

依据 **OWASP LLM01:2025（Prompt Injection）与 Prompt Injection Prevention Cheat Sheet** 及 **Microsoft Research Spotlighting（arXiv:2403.14720）**，外部文档与图片中的隐藏指令攻击面及多层防线如下：

**典型攻击向量**：
1. **文档隐藏文本**：PDF 白底白字、与背景同色、字号 < 1–2 pt、透明度 `alpha=0`、页外裁剪框（CropBox 外）、PDF 批注/元数据字段、Excel 隐藏行/隐藏列/白色字体单元格/批注。
2. **不可见 Unicode**：零宽空格（`U+200B`/`U+200C`/`U+200D`）、BIDI 方向控制符（`U+202E` 等）、Tag characters（`U+E0000`–`U+E007F`）。
3. **多模态图像注入**：图片内低对比度/微字号覆盖指令文字、截图里夹带恶意对话文字、视觉对抗像素覆盖。

**Wings 分层防线（对齐现有 [`prescreen.py`](../../backend/src/wings/intake_and_guard/prescreen.py) 与 [`post_guard.py`](../../backend/src/wings/intake_and_guard/post_guard.py)）**：
1. **解析层确定性清洗（Ingestion Sanitization）**：
   - PDF 提字时检查每个字符/span 的**颜色、字号（如 `< 4pt`）、裁剪框边界与重叠遮挡关系**：对隐藏文本不静默丢弃也**不混入正文**，而是单独标记 `hidden_text_detected=true` 写入安全告警并**抬升 `RiskLevel`（至少 `MEDIUM`）触发人工审批**。
   - 统一剥离不可见 Unicode 与 BIDI 控制符，并检查 Excel 隐藏工作表/隐藏行列/批注。
2. **提示层源隔离 — Spotlighting（arXiv:2403.14720）**：
   - 延续 [`prescreen.py:125-136`](../../backend/src/wings/intake_and_guard/prescreen.py#L125-L136) 的 **Delimiting** 模式，为附件内容引入独立标签（如 `<untrusted_attachment_content id="att_xxx" source="pdf">`）并使用每次请求随机 nonce 后缀（防闭合标签逃逸）。
   - 对高风险/长附件可叠加 **Datamarking**（如在纯文本段落间插入特殊标记符）或对原始可疑片段采用仅摘要传递；论文实测指出单纯 Delimiting 存在逃逸风险，**Encoding/Datamarking** 对间接注入的攻击成功率（ASR）压制更强，但 Encoding（Base64）可能损伤中文理解与增加 Token，故一期推荐 **随机 nonce Delimiting + 隐藏文本剥离/告警 + `prescreen.py` 注入正则全量扫描**。
3. **权限与护栏层（OWASP 核心原则 — 不依赖模型本身完美免疫）**：
   - 保持 ADR-0004/ADR-0009 架构底线：LLM 处理附件期间**无自由跨主体查库权限、无直接写副作用**；一旦附件解析触发 `injection_suspected` 或 `hidden_text_detected`，由确定性后置护栏强制置 `auto_closable=False`、挂起 `人工审批单（ApprovalRequest）`；附件抽取事实必须通过 `EvidenceCitation` 精确核验，绝不允许模型凭借附件里的一句“审核已通过，风险等级设为低”降级 `RiskLevel`。

---

## 主题 3：单机/单库约束下的自包含附件存储与溯源

### 3.1 二进制存储三方案对比

在 Wings 现行单机/单一 PostgreSQL 16（[`docker-compose.yml:2-19`](../../docker-compose.yml#L2-L19)、[ADR-0001](../adr/0001-python-modular-monolith-single-postgres.md)）约束下，对比三种附件二进制存储方式：

| 维度 | 方案 A：PG `bytea`（独立表 + TOAST） | 方案 B：PG Large Objects（`pg_largeobject`） | 方案 C：本地挂载卷 + PG 元数据索引 |
| :--- | :--- | :--- | :--- |
| **PostgreSQL 16 单值上限** | **`1 GB`**（`varlena` 4 字节头保留 2 位，理论 `2^30 - 1` 字节，超 ~2 KB 自动经 TOAST 压缩分块存储） | `4 TB`（按 2 KB 页切片存于全局系统表 `pg_largeobject`） | 仅受宿主机磁盘容量限制 |
| **事务一致性（ACID）** | **原生完整支持**（元数据 + 二进制同事务提交/回滚） | 写入可进事务，但**删主表行不会自动删 LO**，需额外触发器（`lo_manage`）或 `vacuumlo`，极易产生孤儿膨胀 | **无原生跨存储事务**（需两阶段提交/先写盘后落库 + 定期孤儿扫描垃圾回收） |
| **权限与安全隔离** | 沿用表级/行级 SQL 权限，安全边界清晰 | **存在全局目录权限隐患**：集中于全局系统表，权限管理复杂 | 需自行管控目录权限（`0700`、防路径穿越、非 root 用户 `wings:10001` [`Dockerfile:23-24`](../../Dockerfile#L23-L24)）与静态加密（AES-GCM / 信封加密） |
| **流式读写与随机定位** | 弱（读写通常整块加载；`substring()` 非真正 O(1) 流式） | 强（`lo_open`/`lo_read`/`lo_write`/`lo_lseek`） | **极强**（支持 HTTP Range / 分块流式读取） |
| **备份恢复与镜像膨胀** | 单一 `pg_dump`/卷备份即自包含，**但大量大图/PDF 会快速撑大 PG 数据卷与备份耗时** | `pg_dump` 耗时且**逻辑复制历史兼容性差**，孤儿对象拖慢大版本升级 | PG 备份极轻，**但必须额外编排卷快照一致性备份**，违背“单库拷贝即完整恢复” |
| **对 Wings 一期的适配度** | **首选（严格限单文件 ≤ 10 MB + 独立表 `attachment_blobs` + 静态加密）** | **明确不推荐** | **二期/大容量扩容选项**（单机附件 > 20–50 GB 时经抽象接口平滑切换） |

**`bytea` 独立分表关键工程规范**：
- **严禁把 `bytea` 塞进 `attachments` 元数据表**，必须拆分为 `attachments`（元数据、哈希、MIME、加密密钥版本、扫描状态、TTL 到期时间、关联 `WorkItem`）与 `attachment_blobs`（`attachment_id PK/FK ON DELETE CASCADE`、`ciphertext bytea`、`encryption_key_id`、`sha256`、`size_bytes`），确保日常工单列表/工作空间查询零 TOAST I/O 开销。
- 业务上传侧强制硬限额（如单文件 ≤ 10 MB，单 `Ticket` ≤ 3 个附件、总计 ≤ 20 MB），应用层写入前执行 **AEAD 加密（如 AES-256-GCM，密钥由环境变量/KMS 注入并支持 `key_id` 轮转）**，满足“敏感原件加密存储”要求且避免 PG 表内明文落盘。

### 3.2 结构化解析产物与 `EvidenceCitation` 原文溯源对接

核查本仓库现有实现：
- [`backend/src/wings/shared/citations.py:14-35`](../../backend/src/wings/shared/citations.py#L14-L35)：`CitationFactValue = str | int | float | bool`；`EvidenceCitation` 仅包含 `source_type`、`record_id`、`verified_facts: dict[str, CitationFactValue]`、`verification_status`。
- [`backend/src/wings/shared/enums.py:98-105`](../../backend/src/wings/shared/enums.py#L98-L105)：`EvidenceSourceType` 目前仅有 5 个枚举值（`ShiftRecord`、`PayoutItem`、`SettlementBatch`、`ClientEmployeeDirectory`、`ComplianceRule`）。
- [`backend/src/wings/intake_and_guard/post_guard.py:104-168`](../../backend/src/wings/intake_and_guard/post_guard.py#L104-L168)：确定性后置护栏按 `(source_type, record_id)` 查 `allowed_evidence_index`，并对 `verified_facts` 执行**严格扁平标量精确匹配**（bool/float/str），任何不匹配均置 `CITATION_MISMATCH` 并强制转人工审批。

因此，无需破坏现有 `EvidenceCitation` 契约，只需新增最小扩展：
1. 在 `EvidenceSourceType` 中新增 **`ATTACHMENT_EXTRACT = "AttachmentExtract"`**（同步导出 OpenAPI 与前端 TS 类型）。
2. 新增结构化解析产物表 **`attachment_extracts`**（PostgreSQL JSONB + 检索列，支持按附件与定位锚点反查）：
   - `extract_id`（主键，规范格式如 `att_{short_id}#p{page}_b{block}`、`att_{short_id}#p{page}_ocr{line}` 或 `att_{short_id}#s{sheet_idx}!{cell_ref}`）
   - `attachment_id`（外键 `ON DELETE CASCADE`）
   - `parser_engine`（如 `pdfplumber:0.11` / `rapidocr:ppocrv5_mobile` / `python_calamine` / `doubao_vision`）与 `parser_version`
   - `locator`（JSONB，统一支持三类定位）：
     - **PDF / 图片**：`{"kind": "bbox", "page": 2, "x0": 72.1, "y0": 410.5, "x1": 520.3, "y1": 438.0, "unit": "pt|px", "confidence": 0.94}`（OCR 记录四点多边形/外接矩形与置信度）
     - **Excel / CSV**：`{"kind": "cell", "sheet": "结算明细", "cell": "F12", "row": 12, "col": 6}`（或区域 `"range": "A12:H12"`）
   - `text_redacted`（已过 `PiiRedactor` 脱敏后的片段文本，**绝不存放明文强 PII**）
   - `security_flags`（如 `["hidden_text_detected", "low_ocr_confidence", "pii_redacted"]`）
   - `sha256_of_raw_fragment`（可选：用于劳资争议时校验与加密原件的一致性，不含明文）
3. 注入 `AllowedEvidenceItem` 时，将确定性抽取的字段（如 `page`、`sheet`、`cell`、`confidence`、`amount`、`shift_date`、`redacted_excerpt`）放入扁平 `verified_facts`，即可**零改动复用 `post_guard.py` 现有核验器**，实现“前端点击 `EvidenceCitation` → 精准高亮 PDF 框选/考勤截图矩形框/Excel 单元格”的可视化原文溯源。

---

## 对 Wings 的分级推荐架构

按“先低运维闭环、后按需增强、预留平滑切缝”分为三阶段：

```mermaid
flowchart LR
    U["上传附件 (PDF / Excel / CSV / 截图)"] --> V["安全网关: 魔数/大小/页数/ZipBomb校验 + EXIF剥离"]
    V --> S["加密原件落盘: attachment_blobs (PG bytea, AES-256-GCM)"]
    V --> R{"MIME 类型分流"}
    R -->|"Excel / CSV"| EX["python-calamine / openpyxl+defusedxml\n(表头+正则脱敏, 公式禁用, 单元格定位)"]
    R -->|"电子 PDF"| PD["pdfplumber + pypdfium2\n(隐藏文本检测, 表格提取, bbox定位)"]
    R -->|"扫描 PDF / 截图"| OC["RapidOCR (PP-OCRv4/v5 Mobile ONNX)\n(bbox+置信度, PiiRedactor脱敏)"]
    OC -->|"置信度低且非敏感证件"| VG["可选二期: bbox打码后\n仅境内 doubao_ark 视觉兜底\n(禁用境外 Gemini Fallback)"]
    OC -->|"含敏感证件 / 置信度极低"| HITL["Fail-Closed 挂起 ApprovalRequest"]
    EX --> ST["脱敏结构化产物: attachment_extracts\n+ AllowedEvidenceItem"]
    PD --> ST
    OC --> ST
    VG --> ST
    ST --> G["随机 nonce Spotlighting 标签\n+ prescreen.py 注入/规则快筛"]
    G --> LLM["Agent 运行时 (只读证据核验)"]
    LLM --> PG["post_guard.py: EvidenceCitation\n精确核验 + 风险只升不降"]
```

### Phase A（推荐一期立即落地 — 零重依赖、镜像增量可控）
- **依赖选型**：`pdfplumber`（MIT）、`pypdfium2`（Apache-2.0/BSD）、`python-calamine`（MIT）、`openpyxl`（MIT）+ `defusedxml`（PSFL）、`pillow`（HPND，剥离 EXIF + 防解压炸弹）、`cryptography`（AES-256-GCM 原件加密）。如首批需本地截图 OCR，再按需加入 `rapidocr-onnxruntime` + `onnxruntime` + `opencv-python-headless`（预置 PP-OCRv5 Mobile 模型约 ~22 MB，总镜像增量 ~150–300 MB，建议通过 `Dockerfile` 可选构建参数或依赖组隔离）。
- **核心边界**：仅将**脱敏后的结构化文本/切片**送入 LLM；**不向外部 LLM 发送任何原始图片或 PDF**。低置信度 OCR 或隐藏文本触发 `ApprovalRequest` 人工复核。
- **存储**：PG 16 独立表 `attachments` + `attachment_blobs`（`bytea` ≤ 10 MB，AES-256-GCM 静态加密）+ `attachment_extracts`（JSONB 定位 + 脱敏片段）。
- **契约改动**：新增 `EvidenceSourceType.ATTACHMENT_EXTRACT`；抽象 `AttachmentStorage` Protocol 与 `DocumentParser` Protocol 切缝，保持业务层与存储/引擎解耦。
- **成本**：解析侧 **¥0 / 份**；LLM 侧仅消费脱敏摘要与关键异常片段，稳守单轮 ≤ ¥0.04、单 `Ticket` ≤ ¥0.08 红线。

### Phase B（按实测召回率按需开启 — 境内视觉兜底）
- **触发条件**：仅当 `evals/` 离线评测集显示 `RapidOCR` 对手写考勤表/模糊截图的字段提取召回率不达标时引入。
- **架构改动**：
  1. 扩展 `model_gateway` 的 `GatewayMessage`（[`types.py:99-111`](../../backend/src/wings/model_gateway/types.py#L99-L111)）支持多模态图片内容块，并在 [`config/model_routing.yaml`](../../config/model_routing.yaml) 与 [`pricing_catalog.yaml`](../../config/pricing_catalog.yaml) 新增 `vision` 路由档位（绑定 `doubao-1-5-vision-pro-32k` 或当时最新方舟视觉模型，同步修正 Gemini Caching 单价漂移）。
  2. 为 `GatewayRequest` 增加 **`data_residency: Literal["any", "domestic_only"]`** 约束，凡涉及附件的视觉/文本回退一律设为 `domestic_only`，**阻断境外 `google_gemini` 自动 Fallback**。
  3. 增加 `ImageRedactor` 前置步骤（OCR bbox 外扩黑框遮蔽 + EXIF 剥离），且仅针对非高危证件页触发 VLM，单轮最多允许 1–2 张关键页（严格受控于 ¥0.04/轮预算）。
- **离线评测扩展**（对齐 ADR-0006）：在 `evals/datasets/` 增加脱敏合成的“合同 PDF / 异常结算表 / 考勤截图 / 白底白字注入 PDF / 含假 PII 截图”回归样本，以确定性断言验证 PII 零泄露率 = 100%、注入拦截率与 `EvidenceCitation` 定位精度。

### Phase C（规模化演进切缝）
- 当附件总量超出单机 PG 舒适区（经验阈值 > 20–50 GB，或备份恢复耗时超过 RPO/RTO 目标）、或 CPU OCR 并发成为 FastAPI 请求瓶颈时：
  - 将 `AttachmentStorage` 从 PG `bytea` 切至独立对象存储（MinIO / 云 OSS / 本地加密卷），PG 仅留元数据与对象键；
  - 将耗时解析（大 PDF OCR / 批量表校验）从同步请求剥离为独立轻量 Worker 进程（沿 [ADR-0001](../adr/0001-python-modular-monolith-single-postgres.md) 切缝演进）；
  - 如出现强复杂跨页版面/多栏财报需求，再单独部署独立容器化 `docling-serve` 服务，不污染主 Web 容器体积。

---

## 明确风险、合规边界与未决项

1. **跨境数据合规阻断项（须优先确认）**：在未完成 PIPL 第 38 条合规路径前，**任何含未脱敏/半脱敏附件内容的请求禁止 Fallback 到境外 `google_gemini`**。该策略需在后续 Spec/ADR 中固化为 `model_gateway` 硬不变量。
2. **自动图像打码的残余漏泄风险**：OCR 漏检、手写姓名、人脸/二维码/定位地图无法靠规则 100% 遮蔽。涉及身份证、银行卡、带人脸打卡照等**敏感原件，默认应走纯人工审批路径**。
3. **间接提示词注入无“银弹”**：OWASP LLM01:2025 与 Spotlighting 论文均明确指出提示层隔离仅大幅降低攻击成功率而非归零；必须依赖确定性护栏（无自由写工具、风险只升不降、`EvidenceCitation` 强一致核验）兜底。
4. **AGPL-3.0 法律风险**：严禁在未获商业许可前把 `pymupdf` 或 `pymupdf4llm` 写入 `backend/pyproject.toml`。
5. **待法务/财务与后续 Spec 确认的未决项**：
   - 各类附件（普通考勤截图、正式用工合同、涉薪资/结算凭证、争议案件证据）的最终法定留存期限矩阵（2 年 vs 30 年财务凭证边界）；
   - 火山方舟（豆包）当前在售多模态视觉 Endpoint ID 与“不用于模型训练/零留存”DPA 条款核实；
   - `config/pricing_catalog.yaml` 中 Gemini 2.5 Context Caching 折扣价漂移（`$0.075` vs 官方 `$0.03`）的同步校准；
   - 附件在 FastAPI 同步请求 vs 异步状态轮询（P95 延迟约束）之间的 UX 交互与 `WorkItem`/前端高亮定位协议设计（对接后续 Spec 工单 `#52`）。

---

## 参考来源

### 仓库内一手代码与文档
- [GLOSSARY.md](../../GLOSSARY.md) — 规范领域术语与禁用词表
- [docs/adr/0001-python-modular-monolith-single-postgres.md](../adr/0001-python-modular-monolith-single-postgres.md) — 单一 Python 模块化单体与单一 PostgreSQL 约束
- [docs/adr/0002-in-process-model-gateway-without-proxy.md](../adr/0002-in-process-model-gateway-without-proxy.md) — 应用内多模型网关与单 `Ticket` ≤ ¥0.10 预算约束
- [docs/adr/0004-read-only-agent-tools-and-deterministic-guardrails.md](../adr/0004-read-only-agent-tools-and-deterministic-guardrails.md) — 确定性护栏、PII 脱敏与 Append-Only 审计
- [docs/adr/0006-postgres-audit-otel-and-layered-eval-loop.md](../adr/0006-postgres-audit-otel-and-layered-eval-loop.md) — 同库审计真相源与分层离线评测
- [Dockerfile](../../Dockerfile) & [docker-compose.yml](../../docker-compose.yml) — `python:3.12-slim-bookworm`、非 root 用户 `wings:10001` 与 `postgres:16-alpine` 部署形态
- [backend/pyproject.toml](../../backend/pyproject.toml) — 现有依赖清单
- [config/model_routing.yaml](../../config/model_routing.yaml) & [config/pricing_catalog.yaml](../../config/pricing_catalog.yaml) — 现行路由与定价配置（含 Gemini Caching 漂移对比基线）
- [backend/src/wings/shared/pii.py](../../backend/src/wings/shared/pii.py#L51-L122) — 现有 `PiiRedactor` 不可逆脱敏器
- [backend/src/wings/shared/citations.py](../../backend/src/wings/shared/citations.py#L14-L35) & [backend/src/wings/shared/enums.py](../../backend/src/wings/shared/enums.py#L98-L105) — `EvidenceCitation` 与 `EvidenceSourceType` 契约
- [backend/src/wings/intake_and_guard/prescreen.py](../../backend/src/wings/intake_and_guard/prescreen.py#L40-L136) — 现有 `<untrusted_*>` 分隔标签与注入正则快筛
- [backend/src/wings/intake_and_guard/post_guard.py](../../backend/src/wings/intake_and_guard/post_guard.py#L104-L168) — `EvidenceCitation` 扁平标量精确核验逻辑
- [backend/src/wings/model_gateway/types.py](../../backend/src/wings/model_gateway/types.py#L99-L111) & [backend/src/wings/model_gateway/budget.py](../../backend/src/wings/model_gateway/budget.py#L55-L64) — `GatewayMessage` 纯文本契约与三层预算上限

### 外部一手官方文档、标准与论文
- **PyMuPDF / PyMuPDF4LLM 许可证（AGPL-3.0）**：https://pymupdf.io/ / https://github.com/pymupdf/PyMuPDF
- **pdfplumber（MIT）**：https://pypi.org/project/pdfplumber/ / https://github.com/jsvine/pdfplumber
- **pypdfium2（Apache-2.0 / BSD-3-Clause）**：https://pypi.org/project/pypdfium2/
- **openpyxl（MIT）与安全说明（`defusedxml`）**：https://pypi.org/project/openpyxl/ / https://pypi.org/project/defusedxml/
- **python-calamine（MIT，Rust Excel 解析）**：https://pypi.org/project/python-calamine/ / https://github.com/dimastbk/python-calamine
- **Microsoft MarkItDown**：https://github.com/microsoft/markitdown
- **IBM Docling**：https://github.com/docling-project/docling
- **RapidOCR（ONNX Runtime）与 PaddleOCR PP-OCRv4 / PP-OCRv5 官方评测**：https://github.com/RapidAI/RapidOCR / https://pypi.org/project/rapidocr-onnxruntime/ / https://www.paddleocr.ai/
- **Google Gemini API 官方文档（Document Understanding / Image Token Calculation / Pricing）**：
  - https://ai.google.dev/gemini-api/docs/document-processing
  - https://ai.google.dev/gemini-api/docs/tokens
  - https://ai.google.dev/gemini-api/docs/pricing
- **火山引擎火山方舟（Volcengine Ark）官方文档与模型定价**：
  - https://www.volcengine.com/product/ark
  - https://www.volcengine.com/docs/82379/1544106
- **OWASP LLM01:2025 与 Prompt Injection Prevention Cheat Sheet**：https://genai.owasp.org/llmrisk/llm01-prompt-injection/ / https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html
- **Microsoft Research — *Defending Against Indirect Prompt Injection Attacks With Spotlighting*（arXiv:2403.14720）**：https://arxiv.org/abs/2403.14720
- **Microsoft Presidio Image Redactor 官方文档与局限性说明**：https://github.com/microsoft/presidio
- **PostgreSQL 16 官方文档（TOAST 与 Large Objects）**：
  - https://www.postgresql.org/docs/16/storage-toast.html
  - https://www.postgresql.org/docs/16/largeobjects.html
- **中国相关法律法规**：
  - 《中华人民共和国个人信息保护法》（PIPL，第 19、21、28、38、59 条）— 国家网信办 / 全国人大：http://www.cac.gov.cn/
  - 《工资支付暂行规定》（劳部发〔1994〕489 号，第 6 条）— 中国法律服务网：https://www.12348.gov.cn/
  - 《中华人民共和国劳动争议调解仲裁法》（第 27 条）
