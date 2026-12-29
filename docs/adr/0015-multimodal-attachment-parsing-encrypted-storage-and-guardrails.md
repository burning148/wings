---
status: accepted
---

# 确立多模态业务附件本地解析流水线、单库加密存储与防注入隐私护栏

在坚持 [ADR-0001](./0001-python-modular-monolith-single-postgres.md) 单一 Python 模块化单体与单一 PostgreSQL 自包含闭环、[ADR-0002](./0002-in-process-model-gateway-without-proxy.md) 统一应用内 `ModelGateway` 路由、[ADR-0004](./0004-read-only-agent-tools-and-deterministic-guardrails.md) 确定性护栏与不可逆 `PiiRedactor`、[ADR-0010](./0010-unified-workthread-management-and-staff-view-state.md) `员工账号（StaffAccount）` 视图隔离及 [ADR-0014](./0014-hybrid-compliance-knowledge-rule-governance-precedents-and-dreaming-memory.md) `员工工作记忆（StaffMemory）` 来源绑定红线的前提下，确立面向非结构化`业务附件（Attachment）`与`附件提取片段（AttachmentExtract）`的完整接入、解析、溯源与安全合规边界：

1. **统一上传句柄、接入范围、硬限额与防 IDOR 一次性绑定**：
   - 采用统一平台附件上传接口（`POST /api/v1/attachments` 返回 `attachment_id`）+ 宿主引用绑定模式，同步覆盖内部工作台 `工作会话（WorkThread）` 对话/跟进与外部事件 `处置事项（WorkItem）` 建单/跟进（`服务工单（Ticket）`、`合规预审单（ComplianceReview）`、`结算异常核销单（SettlementReconciliation）`）。
   - 首批支持 **PDF（`.pdf`）、电子表格（`.xlsx` / `.csv`，兼容 `.xls` 只读）及常见图片（`.png` / `.jpg` / `.jpeg` / `.webp`）**，暂不含 Word（`.docx`，后续按需扩充）。强制执行硬限额：单文件 ≤ 10 MB、PDF ≤ 30 页、表格解压后 ≤ 50 MB 且单表 ≤ 20,000 行、单次消息/单次建单 ≤ 3 个附件、单 `WorkThread` / `WorkItem` 累计 ≤ 10 个附件（总计 ≤ 50 MB），超限直接 413/422 拒收。
   - **防 IDOR 一次性绑定契约**：附件上传后初始处于 `unbound`（24 小时孤儿 TTL）并强制锚定上传主体——内部工作台上传记录 `uploaded_by_staff_id`，仅允许同一 `StaffAccount` 在本人有权访问的 `WorkThread` / `WorkItem` 发消息或建单时同事务原子转为 `bound`；外部事件上传须经受服务凭证/外部事件鉴权保护的上传通道（严禁匿名无鉴权上传），记录外部调用方作用域并在对应建单/跟进中一次性原子绑定。附件转为 `bound` 后永久锁定宿主，严禁二次改绑或跨宿主复用。
2. **一期纯本地 MIT/Apache 确定性解析栈与两段式异步契约**：
   - 严选许可证友好、轻量 CPU 友好本地解析栈：Excel/CSV 采用 `python-calamine` / `openpyxl`（强制配合 `defusedxml`），原生电子 PDF 采用 `pdfplumber` + `pypdfium2`，扫描 PDF 与考勤/沟通截图采用 `RapidOCR`（`onnxruntime` + PP-OCRv5 Mobile）；**明确规避 AGPL-3.0 强传染性的 `PyMuPDF` / `pymupdf4llm` 与高内存/重镜像的 `Docling`**。
   - **一期零图像外发 VLM**：不直接接入视觉模型兜底，彻底规避自动图像打码漏检（人脸、二维码、定位图及 OCR 错字逃逸）引发的 PII 外泄风险与单轮 ¥0.04 预算击穿风险；低置信度 OCR、手写或模糊截图一律 Fail-Closed 挂起 `人工审批单（ApprovalRequest）` 由员工核验加密原件。仅在 `ModelGateway` 预留多模态内容块扩展位供后续按需演进。
   - **两段式异步解析**：上传接口同步完成文件魔数、大小、页数/ZipBomb 防护校验、EXIF/图片元数据剥离与 AES-256-GCM 加密写入 `attachment_blobs`，立即返回 `attachment_id`（`parse_status="pending"`）；后台在隔离进程/线程超时下完成解析与脱敏，写入 `attachment_extracts` 并更新为 `ready` / `partial` / `failed`。前端在 `WorkThread` 选文件后即预解析展示进度胶囊；`WorkItem` 建单若关联未就绪附件则在工作流入口等待有限超时（如 30s），超时或 `failed` 一律 Fail-Closed 转 `ApprovalRequest`。
3. **宿主内确定性局部查证、受控只读工具与表格同表指纹脱敏**：
   - **一期附件不入 `pgvector` 向量库**：在单文件硬限额内仅执行宿主内确定性局部查证（PostgreSQL `pg_trgm`/关键词过滤、页码范围读取、表格参数化过滤/聚合），零 Embedding 调用开销且杜绝跨宿主向量泄漏风险。
   - **防上下文爆炸与 2 个受控只读工具**：上下文仅预注入附件清单元数据、脱敏摘要/统计与安全告警标记，严禁将整份 PDF 或全量表格塞入 Prompt；在 `INTERNAL_STAFF` 与 `SUBJECT_SCOPED` 同步注册 2 个严格受当前宿主 `attachment_ids` 白名单隔离的只读工具（兼容 [ADR-0011](./0011-unified-on-demand-planning-readonly-subverifiers-and-serial-multistep-hitl.md) 纯只读 `Send` 子核查）：
     1. `read_attachment_extract`：按页码范围或关键词拉取 PDF/图片/文档脱敏 `AttachmentExtract` 片段与定位锚点；
     2. `query_attachment_table`：对 Excel/CSV 执行安全参数化列过滤、计数/求和与异常行切片（单次上限 50 行），**严禁公式动态求值或任意表达式/代码执行**；仅以 `data_only=True` 读取缓存值，检出未缓存公式单元格即记入 `security_flags` 并触发 `WorkItem` Fail-Closed。
   - **表格敏感列整列脱敏与同表短指纹**：除 `PiiRedactor` 逐格扫描外，表头命中敏感同义词（姓名/证件号/手机号/银行卡/收款账号/住址等）时强制整列脱敏，并对身份证/银行卡/手机号等标识列采用**单附件临时随机盐单向短指纹**（如 `[CARD#a3f1]`，解析结束即销毁盐值、不存可逆映射），在不泄露任何明文 PII 的前提下支撑 `SettlementReconciliation` 等场景检测同表重复卡号/重复人员。
4. **`AttachmentExtract` 证据引证效力与前端原文核验**：
   - 在 `EvidenceSourceType` 中新增 `ATTACHMENT_EXTRACT`，其 `record_id` 精确锚定 `att_{id}#p{page}_b{n}` 或 `att_{id}#s{sheet}!{range}`，将脱敏定位与关键标量写入 `AllowedEvidenceItem`，零改动复用 `post_guard.py` 扁平标量精确核验。
   - **后置护栏硬红线**：附件源自外部/上传方，属不可信佐证材料，**绝不允许仅凭 `AttachmentExtract` 单独放行 `auto_closable=True`**；必须有权威 `合规规则（ComplianceRule）` 或 `domain_ledger` 台账事实支撑，且一旦存在解析失败、低 OCR 置信度、隐藏文本/隐藏表告警、未缓存公式或与台账事实存在差异，一律强制 Fail-Closed 挂起 `ApprovalRequest`。
   - 前端点击 `AttachmentExtract` 证据芯片时打开轻量抽屉/弹层，按 `locator` 在图片/PDF 目标页叠画 `bbox` 高亮框或在 Excel/CSV 局部表格中高亮命中行/单元格。
5. **单库加密独立分表、宿主权限继承、原件查看审计与三档留存**：
   - 物理拆分元数据表 `attachments` 与加密二进制分表 `attachment_blobs`（PostgreSQL `bytea` + 应用层 AES-256-GCM 加密，支持 `encryption_key_id` 轮转，**严禁使用 `pg_largeobject`**），避免 TOAST I/O 拖慢常规列表查询；同时定义 `AttachmentBlobStore` 存储抽象接缝，预留大容量场景平滑外迁至加密对象存储的能力。
   - 附件访问权限严格继承宿主边界：私有自由对话 `WorkThread`（`owner_staff_id != None`）附件仅归属 `StaffAccount` 本人可见；业务 `WorkItem` 附件继承该事项的岗位可见性（`CaseSpecialist` vs `ComplianceReviewer`）；所有预览与下载均经认证接口实时鉴权，严禁暴露未鉴权静态 URL。
   - 前端默认仅展示脱敏文本与结构化摘要；员工显式触发「查看原件」解密原件时，强制实时写入 `审计事件（AuditEvent）`（记录操作人、附件 ID 与宿主上下文）。
   - 实行三档可配置留存策略：① `unbound` 孤儿附件 **24 小时**物理清除；② 未转为正式业务证据的自由对话附件默认 **90 天**清除加密原件 `attachment_blobs`（保留脱敏 `attachment_extracts` 摘要供审计）；③ 关联正式 `WorkItem` 或高危审批证据链的附件原件至少保留 **2 年（730 天）**，到期仅标记待法务确认归档/销毁，严禁静默硬删。
6. **隐私与间接提示词注入分级护栏（不设境内外路由区分）**：
   - 本轮**暂不引入境内外模型路由隔离（不考虑数据出境分流）**，继续统一复用 [ADR-0002](./0002-in-process-model-gateway-without-proxy.md) `ModelGateway` 路由与 Fallback，将隐私与安全防线彻底聚焦于「本地不可逆 PII 脱敏 + 防注入护栏 + 高敏原件阻断外送」：
     1. **随机 nonce Spotlighting 隔离**：所有附件提取文本外送 LLM 前强制包裹随机 nonce 标签（`<untrusted_attachment_{nonce} ...>`）并经 `prescreen.py` 注入正则扫描；
     2. **隐藏内容告警升档**：检出 PDF 白底白字/微字号（`< 4pt`）/不可见 Unicode/BIDI 控制符或 Excel 隐藏工作表/隐藏行列/批注时，剥离不混入正文、记入 `security_flags`，并将 `WorkItem` 风险底线抬升至 `MEDIUM`（禁自动闭环，仍可只读辅助分析）；
     3. **极端注入直转人工**：命中极端越权/指令覆盖模式时，直接 `skip_llm=True`、`RiskLevel=HIGH` 转 `风控审核员（ComplianceReviewer）` 人工接管；
     4. **高敏证件阻断外送**：检出居民身份证正反面、银行卡拍照等高敏证件特征时，标记 `sensitive_pii_document`，阻断文本外送任何外部模型并直接挂起 `ApprovalRequest` 由人工在审计留痕下核验原件；
     5. **`StaffMemory` 防跨会话投毒联动**：延续 [ADR-0014](./0014-hybrid-compliance-knowledge-rule-governance-precedents-and-dreaming-memory.md) Provenance Binding 红线，后台 `StaffMemory` 静默抽取器**物理剔除所有附件提取片段与附件工具输出**。

## Considered Options

- **采用 `PyMuPDF` / `pymupdf4llm` 或 `Docling` 承担本地解析**：前者受 AGPL-3.0 强传染许可约束存在商业合规隐患，后者镜像 2–4 GB、生产需 8–16 GB RAM 突破当前轻量单体容器边界，否决。
- **一期即启用“本地 bbox 打码 + 外部 VLM 视觉兜底”**：自动图像打码无法保证对人脸、二维码、定位图及 OCR 错字达到 100% 召回，且多页渲染易击穿单轮 ¥0.04 预算熔断并引入多模态网关改造复杂度，否决；改由纯本地解析 + 低置信度 Fail-Closed 转人工。
- **使用 PostgreSQL `pg_largeobject` 存附件或将 `bytea` 直接放入 `attachments` 元数据表**：`pg_largeobject` 缺乏外键级联删极易孤儿膨胀且全局权限弱；单表混存 `bytea` 会拖慢常规工作空间查询，均否决。
- **将上传的业务附件切片写入 `pgvector` 做语义检索**：在 30 页 PDF / 20,000 行表格硬限额下收益有限，反而增加 Embedding 延迟、费用与跨会话/跨事项隔离复杂度，否决。
- **在 `ModelGateway` 增设 `domestic_only` 强制按境内外分流附件调用**：当前阶段暂不将跨境模型路由隔离作为本轮约束，增加路由分叉复杂度，否决并记录至路线图范围外边界，统一以本地不可逆脱敏与高敏原件阻断外送兜底。

## Consequences

- **数据库与后端契约演进**：后续实施需新增 Alembic 迁移落地 `attachments`、`attachment_blobs`、`attachment_extracts` 表及索引，扩展 `EvidenceSourceType.ATTACHMENT_EXTRACT`、`AttachmentBlobStore` 抽象、统一上传与鉴权预览/下载 API、2 个宿主白名单隔离只读工具、`post_guard` 不可单独自动闭环规则及 `StaffMemory` 抽取过滤；前后端变更后须同步导出 OpenAPI 并执行 `npm run api:generate`。
- **与后续路线图工单协同**：异步解析任务执行器、超时隔离与三档留存定时清理任务将与多 Worker 运行时架构决策工单协同落盘；文档隐藏文本、OCR 注入与敏感证件 Fail-Closed 将作为强制对抗样本纳入安全红队与新能力 Eval 闭环。

> **演进注记**：[ADR-0018](./0018-three-tier-identity-zero-trust-external-agents-and-cross-portal-handoff.md) 将`业务附件（Attachment）`宿主范围延伸至`外部服务会话（ExternalThread）`，明确跨端隐私铁幕（B 端站点核认物理禁止解密 C 端未脱敏原件，仅可见脱敏摘要与`附件提取片段`，仅内部`运营专员`经 `attachment:view_original` 权限与审计留痕可查原件），并将外部消息与 `OutboundMessage` 电子存证留存统一对齐 730 天基线。
