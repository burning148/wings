# 国内外灵活用工与人力服务领域三端 AI Agent 标杆落地形态与真伪需求分水岭一手调研报告

- **调研日期**：2026-12-28
- **关联工单**：`burning148/wings` [Issue #73](https://github.com/burning148/wings/issues/73)（隶属 Wayfinder 演进地图 [Issue #72](https://github.com/burning148/wings/issues/72)）
- **调研视角**：灵活用工平台 / 人力服务商面向 **C 端 `零工（Worker）`、B 端 `用工企业（Client）` 与内部服务商团队（`处置专员` / `风控审核员`）三端协同**的强 Agent 演进决策
- **资料口径**：全篇核心事实、产品能力、失败案例与法条红线均追溯至一手公开来源（国内外头部灵活用工/劳动力管理平台官方发布与工程文档、Anthropic / OpenAI / Gartner / NN/g 权威方法论、中外司法判例及中国国家部委官方法规原文）。领域术语严格遵循仓库根目录 `GLOSSARY.md`。

---

## TL;DR 核心结论与评估标尺速览

### 五大核心发现

1. **三端 Agent 落地的第一性分水岭是“认知与跨源推理胶水层” vs “CRUD 硬套聊天框”**：Gartner 于 2025 年 6 月预测，受成本飙升、价值不清与风控缺失影响，**超过 40% 的 Agentic AI 项目将在 2027 年底前被取消**，市场上数千家自称 Agent 的厂商中仅约 **130 家**具备真实 Agentic 能力（[Gartner, 2025](https://www.gartner.com/en/newsroom/press-releases/2025-06-25-gartner-predicts-over-40-percent-of-agentic-ai-projects-will-be-canceled-by-end-of-2027)）。Anthropic 与 OpenAI 官方工程指南均明确将**确定性工作流（Workflow）与标准表单作为默认选项**，仅在**非结构化/多模态输入拆解、跨源证据交叉核验、路径不可预知的多步规划与多方协商**环节引入 Agent（[Anthropic](https://www.anthropic.com/engineering/building-effective-agents)；[OpenAI](https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/)）。
2. **行业已验证最高 ROI 的三端强 Agent 形态集中在“异常核查、非标拆解与事前/事中风控”，而非全自动黑箱决策**：
   - **C 端**：高杠杆在于**多模态举证（聊天/签到截图、健康证/技能证）解析 + 跨台账核薪解释 + 争议前置分流**；低杠杆/高危在于把查工资条/报名列表套聊天框，或让 AI 无人工复核直接淘汰/扣款/承诺赔偿（参见 *Moffatt v. Air Canada* 法律追责与 *Klarna* 2025 年复杂争议人工回调）。
   - **B 端**：高杠杆在于**口语/表格需求拆解 + 防“支配性劳动管理”合规陪跑 + 关账前异构对账与“四流合一”穿透体检**（如 ADP Assist 发薪前异常侦测、Deel Compliance Hub、科锐“禾蛙”匹配提效 60%）；低杠杆在于用对话框替代排班表 CRUD 与固定 BI 看板。
   - **内部端**：高杠杆在于**主动式跨周期风险巡检（Proactive Agent）与复杂劳资争议全链路取证调解**，直接复用平台既有 `BackgroundJobQueue`、混合检索法规库与 `人工审批单（ApprovalRequest）` 闭环。
3. **两个极易被单端视角忽略的高价值盲区**：
   - **盲区 A（最高跨端杠杆）：考勤/扣款异议的“C 端举证 → B 端 `用工站点（Site）` 核认 → 内部裁决冲正”三端受控接力闭环**。一线灵工平台最耗人力的并非单端 FAQ，而是三方信息不对称的拉锯核证；共享 `domain_ledger` 与 `处置事项（WorkItem）` 使 Agent 成为严格受零信任权限隔离的结构化证据中继器。
   - **盲区 B（高合规杠杆）：法规/参数变更驱动的“存量在途模板与班次影响面主动巡检（Regulatory Drift Impact Agent）”**，解决更新 `合规规则（ComplianceRule）` 后仅拦截新单、放过在途隐患的治理盲区。
4. **中国三端灵工 Agent 必须从架构第一天焊死的四大硬红线**：
   - **防“支配性劳动管理”穿透**（最高法 2024 年第 42 批指导性案例 237–240 号）；
   - **PIPL 自动化决策拒绝权（第 24 条）+ 敏感信息单独同意（第 28–30 条）+ 禁人脸唯一考勤（2025 年 6 月施行）+ 严防外部触点 IDOR 越权**（警示 2025 年 McDonald's/Paradox 6,400 万求职者数据泄露）；
   - **AI 对外显式/隐式标识与防幻觉承诺**（2025 年 9 月《人工智能生成合成内容标识办法》 + *Air Canada* 判例）；
   - **“四流合一”与季度涉税报送防虚开**（2025 年国务院令第 810 号 + 税务总局 15/16 号公告）。
5. **面向 Wings 路线图（#75）的客观梯队基准（基于 30 分评估标尺）**：在坚持 `ADR-0001` 单库自包含、无外部语音/企微/银行网关约束下，**第一梯队（强推荐优先评估）**为：`簇 3（C 端自助核薪、多模态考勤举证与争议前置化解，26.40/30）`、`盲区 A（三端异常核证受控接力闭环，26.40/30）`、`簇 5（内部主动式风险巡检与复杂争议全链路取证，26.10/30）`、`簇 1（B 端需求拆解与全流程用工合规陪跑，24.60/30）`、`簇 4（B 端关账对账陪跑与四流合一风控体检，24.45/30）`；**有条件裁剪梯队**为 `簇 2（C 端匹配、资质核验与爽约补位，17.55/30）`——其“多模态资质件核验 + 工时红线预检”高价值可拆分复用，但“临期外呼补位与自动化匹配淘汰”既强依赖外部实时触达通道又直触 PIPL 第 24 条高危红线，不建议整包强推。

---

### 核心评估标尺速览（完整定义见第四章）

- **三道一票否决硬门禁**：① **非 CRUD 伪需求门禁**（标准表单/SQL/规则引擎 ≤3 步可确定性完成者淘汰）；② **合规与防幻觉门禁**（无 HITL 的自动淘汰/扣款/封号、LLM 裸算薪税或无授权法律承诺者淘汰）；③ **单库自包含门禁**（核心 ROI 强依赖外部外呼线路、企微/短信网关或真实银行/税局通道者须剥离或降级）。
- **六维加权打分卡（满分 30 分）**：非结构化/多模态认知杠杆（20%）+ 跨源推理与多步规划深度（20%）+ 三端协同与既有底座复用度（20%）+ 单位经济 ROI 与离线可测性（15%）+ 幻觉容错与合规风险可控度（15%）+ 自包含闭环度（10%）。

---

## 一、真伪需求分水岭：行业实证、交互铁律与失败教训

### 1.1 经济账底色：为什么灵活用工平台需要“高杠杆降本”而非“概念聊天框”

中国灵活就业人员规模约 **2 亿人**，但头部灵活用工服务商长期处于**低毛利、高周转**的薄利苦战结构：人瑞人才 2024 年综合灵活用工毛利率仅 **8.8%**、在岗 **41,868 人**、平均月度流失率 **6.8%**、全年滚动招聘 **40,691 人**（[人瑞人才 2024 年报, HKEX](https://www.hkexnews.hk/listedco/listconews/sehk/2025/0430/2025043001046_c.pdf)）；科锐国际在册外包人员超 **4.5 万人**、灵活用工毛利率长期维持在 **6% 左右**（[科锐国际 2024 年度披露](https://www.careerintlinc.com/news/759.html)）。

这意味着：任何无法显著压缩**单位异常处置耗时（AHT）、合规稽核人工成本或三方反复核证摩擦**的 AI 功能，都无法覆盖模型推理与治理成本，反而会在薄利模型下迅速沦为负 ROI 项目。

### 1.2 工程与交互的“真伪 Agent 分水岭”

综合四大权威一手来源，真 Agent 需求与“CRUD 硬套聊天框”伪需求的边界已高度清晰：

| 维度 | 伪 Agent 需求（CRUD 硬套聊天框 / Agent Washing） | 真高杠杆 Agent 需求（不可替代认知与协同层） | 一手方法论依据 |
| :--- | :--- | :--- | :--- |
| **控制流性质** | 路径 100% 已知、固定表单字段或 `if/else` 状态机（如填写固定班次表单、查看工资条明细、点击确认排班） | 路径取决于中间发现与多源证据结果（如拆解模糊投诉、动态决定追查哪些台账与法条、多步排查跨周异常） | [Anthropic: Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents)；[OpenAI: Practical Guide to Building AI Agents](https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/) |
| **输入形态** | 结构化枚举、精确时间戳、标准勾选框 | 高度非结构化与多模态：口语碎片文本、微信/纸质签到截图、手写单据、异构客户 Excel、杂乱合同条款 | 同上 + [Workday Frontline Agent 表格语义映射](https://community-content.workday.com/en-us/public/learn/resources/get-to-know-workday-ai/workday-s-ai-agents/agents-for-hr/frontline.html) |
| **交互范式（UX）** | 强迫用户把多字段录入串行敲进空白对话框，丧失字段可发现性、Tab 速度与即时内联校验 | **Hybrid UI（混合交互）**：对话/附件上传仅用于意图发现与非结构化取证；一旦进入数据写入或审批，立即收敛为结构化确认卡片/表单（`拟议动作` / `人工审批单`） | [NN/g: Less Chat, More Answer](https://www.nngroup.com/articles/less-chat-more-answer/)；[NN/g: 6 Types of Conversations with Generative AI](https://www.nngroup.com/articles/types-conversations-generative-ai/) |
| **计算与边界** | 让 LLM 充当算薪器、税率表、大规模排班求解器或直接改库执行者 | **确定性骨架 + Agent 胶水层**：算薪、计税、运筹排班与账本写入严格由确定性工具执行，Agent 负责取证、解释、拟议与护栏校验 | [Anthropic](https://www.anthropic.com/engineering/building-effective-agents)；[Gartner 2025 预警](https://www.gartner.com/en/newsroom/press-releases/2025-06-25-gartner-predicts-over-40-percent-of-agentic-ai-projects-will-be-canceled-by-end-of-2027) |

### 1.3 必须引以为戒的四大全球真实失败与追责判例

在向 C 端 `零工（Worker）` 与 B 端 `用工企业（Client）` 开放 Agent 触点前，以下四个真实行业事故直接划定了工程与法务红线：

1. ***Moffatt v. Air Canada*（2024 BCCRT 149）— C 端 AI 幻觉承诺的直接法律赔偿责任**：加拿大航空公司官网 AI 客服编造了不存在的“事后补申丧亲机票折扣”规则，航司抗辩称“聊天机器人是独立法律实体”。加拿大不列颠哥伦比亚省民事解决法庭（BCCRT）明确驳回该抗辩，判决航司因过失虚假陈述承担赔偿责任，确立**企业对面向外部的 AI 输出承担与官方静默文本完全同等的法律责任**（[CanLII / BCCRT 2024 判例报道](https://blog.canlii.org/2024/03/)）。→ **对 Wings 启示**：C/B 端 `对外答复（OutboundMessage）` 严禁无 `证据引证（EvidenceCitation）` 的口头政策承诺或金额估算。
2. ***Klarna* AI 客服 2024→2025 回调 — 过度自动化摧毁复杂账务争议质量**：Klarna 于 2024 年初高调宣布 OpenAI 驱动的客服替代约 700 名全职人力，但到 2025 年 5 月 CEO Sebastian Siemiatkowski 公开向媒体承认“成本曾是过于主导的评估指标，导致服务质量下降”，宣布重新招募人工团队形成**“常规查证 AI 秒回 + 复杂金融/退款争议无缝人工接管”**的混合模式（[CX Dive, 2025-05](https://www.customerexperiencedive.com/news/klarna-reinvests-human-talent-customer-service-AI-chatbot/747586/)）。→ **对 Wings 启示**：C 端核薪与考勤异议 Agent 必须内嵌清晰的 `风险等级（RiskLevel）` 升级阈值与一键人工兜底，不可把“零人工介入率”当作唯一 KPI。
3. ***Mobley v. Workday, Inc.*（N.D. Cal., Case No. 3:23-cv-00770）— AI 招聘筛选算法的反歧视连带责任**：原告起诉 Workday 的 AI 招聘筛选工具系统性歧视 40 岁以上、特定族裔及残障求职者；美国加州北区联邦法院于 2024 年 7 月裁定允许核心歧视诉求基于“代理理论（Agent Theory）”进入实质审理，后续进一步推进集体诉讼程序（[Justia 联邦法院案卷](https://law.justia.com/cases/federal/district-courts/california/candce/3:2023cv00770/411239/)；[Akin Gump 法律追踪](https://www.akingump.com/en/insights/ai-law-and-regulation-tracker/court-allows-discrimination-claims-against-ai-hiring-tool-to-proceed-or-mobley-v-workday-inc)）。叠加 **EU AI Act 附件三（Annex III Point 4）将招聘筛选、任务分配与履约评估列为高风险 AI**（[EUR-Lex Reg 2024/1689](https://eur-lex.europa.eu/eli/reg/2024/1689/oj/eng)）及 **NYC Local Law 144 强制年度偏见审计**（[NYC DCWP](https://www.nyc.gov/site/dca/consumers/automated-employment-decision-tools.page)），说明面向 C 端的自动筛选/派单降权属于全球最高法务敏感区。
4. ***McDonald's / Paradox Olivia（McHire）* 2025 年数据泄露 — 外部 AI 触点的对象级鉴权失效**：2025 年安全研究人员发现麦当劳约 90% 门店使用的第三方 AI 招聘机器人（Paradox Olivia）管理后台存在弱默认口令（`123456`）与 API 对象级越权漏洞（IDOR），导致超过 **6,400 万条**求职者对话记录与个人隐私暴露（[Dark Reading, 2025](https://www.darkreading.com/application-security/lessons-learned-mcdonalds-ai-flub)）。→ **对 Wings 启示**：向 C/B 端开放独立外向触点时，必须在工具层与数据访问层强制绑定主体验权（`worker_id` / `client_id` + `数据域范围（DataScope）`），绝不可将鉴权寄托于 Prompt 约束。

---

## 二、五大候选场景簇的一手标杆深度拆解

### 场景簇 1：B 端智能用工需求拆解、班次排期与全流程用工合规陪跑（防“假外包/事实劳动关系”）

#### 1. 国内外一手标杆案例与量化成效
- **科锐国际“禾蛙 AI 2.0” & CRE MatchSystem**：基于自研行业大模型与 9 大业务智能体辅助拆解客户非标岗位需求并进行人岗语义匹配，官方披露新算法使**人岗匹配准确率提升 60%**、简历筛选从半小时压缩至分秒级，此前平台实践亦验证发单到接单转化率提升约 3 倍（[科锐国际官网新闻](https://www.careerintlinc.com/media/766.html)）。
- **Workday Frontline Agent（Illuminate 体系）**：2025 年 5 月与 9 月官方发布，面向零售/餐饮/仓储等一线小时工管理者，支持通过自然语言及**LLM 驱动的电子表格时间/班次映射（Spreadsheet Time Entry）**处理排班变更、缺勤与非结构化班次表格导入（[Workday Newsroom, 2025-05](https://newsroom.workday.com/2025-05-19-Workday-Unveils-Next-Generation-of-Illuminate-Agents-to-Transform-HR-and-Finance-Operations)；[Workday Frontline Agent 官方文档](https://community-content.workday.com/en-us/public/learn/resources/get-to-know-workday-ai/workday-s-ai-agents/agents-for-hr/frontline.html)）。
- **Indeed Smart Sourcing & AI 职位生成**：利用微调 LLM 结合历史招聘行为反馈，将企业粗颗粒用工意图转化为结构化岗位要求并即时召回匹配人才（[Indeed Employers 官方页](https://www.indeed.com/employers/efficient-hiring)）。
- **BOSS 直聘南北阁大模型岗位合规风控 & 盖雅工场智能排班**：BOSS 直聘采用“垂类大模型语义巡检 + 人工复核”拦截隐蔽违规/虚假岗位；盖雅工场则清晰划清技术边界——用**运筹优化算法**处理波峰波谷、跨天倒班与工时硬约束求解，而非用 LLM 裸排班（[盖雅工场智能排班方案](https://www.gaiaworks.cn/solution/smart-schedulers.html)）。

#### 2. Agent 不可替代性拆解（真需求 vs 伪需求剥离）
- **真高杠杆（必须用 Agent）**：
  1. **非结构化用工意图拆解与反问澄清**：B 端 `用工企业（Client）` 店长/区域经理的真实输入往往是碎片化口语或临时粘贴的表格（如“周末华东 3 家大店要做会员日大促，各补 6 个理货打包的，要能搬 15 斤货、最好干过商超、晚上 10 点收尾”），Agent 需跨表读取 `用工站点（Site）` 历史班次模板、当地小时最低工资参数，识别缺失必填项并多轮定向追问，最终产出结构化需求草案。
  2. **隐蔽“支配性劳动管理”与歧视话术穿透式合规陪跑**：传统正则词库只能抓“限男性/35岁以下”，但抓不住 B 端经常写进岗位说明或现场管理要求里的隐性雷区（例如“必须每天 8:50 参加门店晨会服从店长统一排班考核、请假扣 200 元、须先办理个体户执照再结算”）。Agent 结合 `合规规则（ComplianceRule）`、`法规条文（RegulationClause）` 与 `历史判例（PrecedentCase）`，能够穿透语义识别“假外包真用工”风险，直接给出带法条引证的**合规改写方案**并按需触发 `合规预审单（ComplianceReview）`。
- **伪需求（坚决用确定性表单/算法，不用 Agent）**：
  - 已经标准化的固定门店复发单（直接“复制上周班次模板”表单 2 秒完成）；
  - 多门店、数十人、含连续工时与休息约束的大规模班表组合求解（必须交由确定性规则引擎或 CP-SAT/MIP 运筹求解器，LLM 仅做自然语言意图到约束参数的翻译）。

#### 3. 典型失败模式
- **“假外包合规洗白”反模式**：若 Prompt 设计不当，B 端诱导 Agent “帮我把强制考勤写得隐蔽一点以规避劳动关系”，Agent 若配合润色话术掩盖实质支配管理，将使平台陷入共同侵权与监管重罚。正确设计必须是**识别实质风险 → 阻断违规用工模式或建议切换合规用工形态（如非全日制/标准外包边界）**。
- **表单退化为冗长多轮盘问**：让 B 端为发一个常规班次回答 8 轮机器人提问，体验远差于带智能预填的结构化表单（违反 NN/g Hybrid UI 原则）。

#### 4. 中国劳动法/隐私/AI 合规红线
- **最高人民法院第 42 批指导性案例（237—240 号，2024 年 12 月）**：确立穿透合同名称的**“支配性劳动管理”五要素审查标准**（工时工作量自主度、劳动过程控制度、算法/纪律服从度、工作持续性、价格议价权），明确打击“强迫注册个体户再签承揽协议”（238 号案）与连环转包“假外包”（237 号案），同时在 239、240 号案中划出“必要运营管理”的正向边界（[237 号](http://gongbao.court.gov.cn/Details/e5f46511d36d24889d0e423f178fea.html)；[238 号](http://gongbao.court.gov.cn/Details/cc5ae5792c86f6988bead4c81940b3.html)；[239 号](http://gongbao.court.gov.cn/Details/12c8e86d2ccf8c17ffe51a9423b0fe.html)；[240 号](http://bgsfy.ahcourt.gov.cn/article/detail/2025/03/id/8744998.shtml)）。
- **《劳动合同法》第 68/72 条 & 《劳务派遣暂行规定》第 3 条**：非全日制用工在同一用人单位平均每日 ≤4 小时、每周 ≤24 小时、结算周期 ≤15 日；劳务派遣仅限“三性”岗位且占比 ≤10%（[劳动合同法](https://gzw.wuhan.gov.cn/zwgk/zcwj/zcfg/202004/t20200428_1182068.shtml)；[劳务派遣暂行规定](https://www.qzlc.gov.cn/wsbs/ztfw/jycy/zcwj/202211/t20221129_2809931.htm)）。
- **《网络招聘服务管理规定》（人社部令第 44 号）**：严禁性别、年龄、民族、地域等就业歧视性条件与收取押金（[法规原文](https://www.12371.cn/2020/12/25/ARTI1608871659112793.shtml)）。

#### 5. Wings 适配度评注
极高契合度。直接复用 Wings 既有的 `合规预审单（ComplianceReview）`、`合规规则（ComplianceRule）`、`适用管辖区（ComplianceJurisdiction）` 与 Phase 3 混合检索法规/判例底座，无需外部通道即可在 B 端受控门户形成“自然语言/表格输入 → 需求拆解 + 合规预审 + 改写确认 → 审核流转”的高杠杆闭环。

---

### 场景簇 2：C 端零工智能接单匹配、多模态资质入职核验（健康证/技能证/工时红线）与突发爽约补位调度

#### 1. 国内外一手标杆案例与量化成效
- **Instawork（美国小时工零工平台标杆）**：官方披露通过 AI 驱动的精准匹配、AI 语音技能筛选（Screening）与预测性防爽约干预（提前识别高风险班次、智能提醒、触发候补池与动态调薪 `Improve fill rate`），将班次**填补率（Fill Rate）维持在 ~90%**、**爽约率（No-show）压低至 ~3%**（远低于传统人力机构），且底层派单引擎（Dispatcher）通过独立工程架构实现了零停机算法演进（[Instawork AI 官方页](https://www.instawork.com/ai)；[Instawork 对比传统机构数据](https://www.instawork.com/compared-to/local-staffing-agencies)；[Instawork 工程博客](https://engineering.instawork.com/migrating-to-a-new-dispatch-algorithm-with-zero-downtime-c2576d002554)）。
- **Fountain（Frontline OS / Fountain Shift / Orchestra）**：面向餐饮、物流、零售高频一线用工，2025–2026 年连续推出 Frontline OS 与自定义 Agent 构建器 Orchestra，核心卖点即**自动化证件合规核验（资质/背景检查）**与**突发空班自动触达补位（Fountain Shift）**（[Fountain Shift](https://www.fountain.com/shift)；[Fountain Orchestra 官方发布](https://www.fountain.com/news/fountain-launches-orchestra-the-ai-agent-builder-for-frontline-workforce-teams)）。
- **ShiftKey & Wonolo**：ShiftKey 在医疗高频零工场景以严格的执业证照自动化校验与过期阻断为底盘；Wonolo 在仓储/零售日结场景结合历史履约评分与地理围栏实现分钟级匹配与快速发薪。
- **北森 AI 面试官（国内高频招聘实证）**：支持 27 种方言识别以覆盖制造业与连锁零售一线群体；公开客户案例显示茶颜悦色每周约 250 场初面中 **HR 初面工作量直降 90%**，奥比中光人机一致性达 **92%**，豪迈集团简历筛选周期从 30 天压缩至 **7 天**（[北森客户案例](https://www.beisen.com/customer/ai/277.html)；[奥比中光案例](https://www.beisen.com/res/3002.html)）。

#### 2. Agent 不可替代性拆解（真需求 vs 伪需求剥离）
- **真高杠杆（适合 Agent）**：
  1. **多模态非标资质件核验与工时红线交叉预检**：餐饮/商超/仓储 `零工（Worker）` 上传的手机拍照件往往存在歪斜、反光、发证机关格式各地不一（各地疾控中心健康证、叉车特种设备作业证、食品安全培训证）。多模态 Agent 结合确定性解析提取姓名、发证地、有效截止期、工种代码，并与目标 `用工站点（Site）` 岗位硬要求、当前周累计工时（防超非全日制/防疲劳上限）交叉核验，能用口语指引零工补拍或切换可接班次。
  2. **突发爽约/临时请假的例外协商**：当零工发来非标准消息（如“地铁故障晚到 40 分钟行吗”“只能干半天”）时，需要结合现场开班时间与候补池状态进行动态判断与多方协调。
- **伪需求或工程错配（不适合纯 LLM Agent）**：
  - 常规班次列表浏览、按距离/时薪排序筛选、一键抢单与 T-24h/T-2h 固定提醒回执（纯确定性推荐/排序算法 + 定时任务，硬套聊天框严重拖慢 C 端抢单效率）；
  - 高频实时突发爽约补位在真实生产中 **80% 依赖毫秒级短信/外呼/微信强触达与实时地理围栏定位**，在脱离外部 IM/语音通道的纯门户沙箱内，调度闭环体验失真严重。

#### 3. 典型失败模式
- **黑箱匹配/淘汰引发歧视诉讼与监管处罚**：直接用 LLM 根据零工自我介绍或隐含属性（年龄、口音、居住区域、历史偶发请假）做黑箱拒单或信用分降权，直接复刻 *Mobley v. Workday* 风险。
- **纯 VLM 幻觉伪造证件真伪结论**：多模态大模型无法鉴别 PS 伪造健康证，必须明确区分“字段语义核验与有效期/适用范围预筛”与“官方核验接口真伪鉴别”，存疑件强制转交人工复核。

#### 4. 中国劳动法/隐私/AI 合规红线
- **PIPL 第 24 条 & 《网络数据安全管理条例》（国务院令第 790 号）**：自动化决策（AI 筛选、派单排序、爽约降权）必须保证透明与公平，对个人权益有重大影响的决定，**零工有权要求说明，并有权拒绝仅通过自动化决策作出决定**（必须提供人工复核通道）（[PIPL 原文](https://www.cac.gov.cn/2021-08/20/c_1631050028355286.htm)；[国务院令第 790 号](https://www.mee.gov.cn/zcwj/gwywj/202410/t20241003_1087417.shtml)）。
- **PIPL 第 28—30、55 条（敏感个人信息）**：**健康证/体检信息属于“医疗健康”敏感个人信息**，实时打卡定位属于“行踪轨迹”敏感个人信息，须具备充分业务必要性（如食品安全法强制要求）、取得零工**单独同意**并事前开展个人信息保护影响评估（PIA），且严禁将原始证件照片/身份证号明文透传外部大模型。
- **《人脸识别技术应用安全管理办法》（2025 年 6 月 1 日施行）第 10 条**：严禁将人脸识别作为入职/考勤唯一验证方式，必须提供替代方式（[网信办令第 19 号](https://www.cac.gov.cn/2025-03/21/c_1744174262156096.htm)）。
- **人社部《新就业形态劳动者劳动规则公示指引》（人社厅发〔2023〕50 号） & 网信办《互联网信息服务算法推荐管理规定》第 20 条**：派单、爽约处罚与停单规则须经民主程序并**至少提前 7 日公示**，严禁“算法黑箱罚扣”（[算法推荐规定](https://www.cac.gov.cn/2022-01/04/c_1642894606364259.htm)）。

#### 5. Wings 适配度评注
**建议“拆解吸收、切忌整包照搬”**。该场景簇中的**多模态资质件合规核验 + 工时红线预检**天然复用 Phase 3 多模态 `业务附件（Attachment）` 解析与 `合规规则（ComplianceRule）`，值得拆分保留；但“实时智能派单匹配 + 临期爽约外呼补位”高度依赖外部通信触达与实时运筹推荐，且直面自动化决策监管红线，在 Wings 当前单库自包含路线下投入产出比偏低。

---

### 场景簇 3：C 端自助核薪、考勤举证（聊天/打卡截图交叉核验）与争议前置化解

#### 1. 国内外一手标杆案例与量化成效
- **金柚网“梧桐数字员工”**：面向企业一线员工提供 7×24 自助查询考勤、薪资明细与人事政策解释，直接承接高频重复性发薪日咨询峰谷（[金柚网梧桐产品页](https://m.joyowo.com/jjfa/gpt)）。
- **Workday Frontline Agent**：支持一线小时工直接通过自然语言查询排班、工时记录与异常打卡说明，将高频基础核查从门店主管和 HR 桌面上卸载（[Workday Frontline Agent](https://community-content.workday.com/en-us/public/learn/resources/get-to-know-workday-ai/workday-s-ai-agents/agents-for-hr/frontline.html)）。
- **Klarna 混合客服实践的反向验证**：Klarna 的实证揭示了 C 端账务类 AI 的真实能力边界——**带上下文的常规查账、状态查询与明细拆解可实现分钟级高满意闭环（2 分钟 vs 人工 11 分钟），但一旦涉及扣款争议、多方扯皮或合规申诉，必须立即无缝移交人工，否则满意度与信任崩塌**（[CX Dive, 2025-05](https://www.customerexperiencedive.com/news/klarna-reinvests-human-talent-customer-service-AI-chatbot/747586/)）。

#### 2. Agent 不可替代性拆解（真需求 vs 伪需求剥离）
- **真高杠杆（最能体现 Agent 跨源+多模态不可替代性）**：
  1. **跨多表确定性查账 + 人话逐项对账解释**：灵活用工发薪日 60%+ 压垮人工 `处置专员（CaseSpecialist）` 的工单并非静态 FAQ，而是带个人上下文的复杂查证（例如“我上周六在浦东店干到晚上 11 点，为什么结算明细里只给了 8 小时、还扣了 30 块？”）。Agent 调用只读确定性工具串联 `班次记录（ShiftRecord）`、`结算明细（PayoutItem）`、`台账调整记录（LedgerAdjustment）` 与当地小时最低工资/加班规则，自动拼装**逐项带 `证据引证（EvidenceCitation）` 的透明算账解释**，前置化解 60%–75% 误解型咨询。
  2. **多模态非结构化考勤举证的交叉核验**：`零工（Worker）` 极少会按财务规范填写申诉单，通常直接甩来 2 张模糊图片（与店长的微信临时调班/加班确认截图 + 门店纸质签到表照片）加一句语音转文字抱怨。Agent 通过 Phase 3 `业务附件（Attachment）` 解析生成带坐标定位的 `附件提取片段（AttachmentExtract）`，将其中的时间、站点、审批人姓名与平台 `班次记录` 打卡缺口自动交叉比对：
     - 证据链完整且差额明确 → 自动结构化建单并附带预填 `拟议动作（ActionProposal）` 推送 B 端/内部审核；
     - 证据缺失（如截图无日期或无店长确认）→ 精准告知缺哪一项补证，避免人工反复拉锯；
     - 触发高危红线（工伤、恶意拖欠、12333 投诉/劳动仲裁威胁、超额扣款）→ 立即阻断自动闭环，保留全量证据链生成高 `风险等级（RiskLevel）` `服务工单（Ticket）` 与 `人工审批单（ApprovalRequest）` 转交 `风控审核员（ComplianceReviewer）`。
- **伪需求（坚决用确定性 UI，不用 Agent）**：
  - 常规发薪日浏览个人 `结算明细（PayoutItem）` 列表、查看打卡日历、一键下载明细单（标准列表页清晰度与速度远胜聊天框）。

#### 3. 典型失败模式
- **LLM 裸算薪资与无授权赔付承诺（*Air Canada* 反模式）**：让大模型自行做工时加减、加班倍数或税费估算，或在未经审批前回复“确实少发了 120 元，明天补打给你”，极易引发金额幻觉与法律约束力纠纷。**铁律：所有金额/工时数字必须来自确定性工具返回值；任何补差/冲正承诺必须等 `人工审批单（ApprovalRequest）` 批准落账后方可确认。**
- **截图伪造盲信**：聊天截图极易 P 图伪造，Agent 只能将 `附件提取片段（AttachmentExtract）` 作为“待核验佐证”提交 B 端 `用工站点（Site）` 或内部复核，**严禁仅凭 C 端单方截图自动放行调账或自动闭环**（完全吻合 `GLOSSARY.md` 对 `附件提取片段` “不可独立替代权威台账事实放行自动闭环”的定义）。
- **对象级越权泄露（*McHire* 反模式）**：必须以会话主体 `worker_id` 在工具层硬编码行级隔离，杜绝 Prompt 注入套取其他零工的薪资或站点信息。

#### 4. 中国劳动法/隐私/AI 合规红线
- **《人工智能生成合成内容标识办法》（2025 年 9 月 1 日施行，国信办通字〔2025〕2 号） & GB 45438—2025**：面向 C 端 `零工（Worker）` 的每一次 `对外答复（OutboundMessage）` 与交互界面**必须添加清晰可感知的 AI 显式标识**，并在底层记录隐式元数据留痕，严禁伪装真人客服（[网信办原文](https://www.cac.gov.cn/2025-03/14/c_1743654685899683.htm)）。
- **人社部《新就业形态劳动者休息和劳动报酬权益保障指引》（人社厅发〔2023〕50 号）**：平台必须建立可供零工自主查询的工时台账与清晰报酬明细，确保法定节假日更高报酬与不低于小时最低工资标准（[泰州市人社局政策原文](https://rsj.taizhou.gov.cn/zfxxgk/fdzdgknr/bmwj/bmwj/art/2024/art_cafb8795372940d8ae7a184df5939aa3.html)）。
- **《个人信息保护法》最小必要与脱敏**：零工上传的聊天/签到截图常包含无关他人手机号、头像或身份证信息，解析入库与送入模型前须执行确定性脱敏与加密分级留存。

#### 5. Wings 适配度评注
**全池最高适配度之一**。完全在单库自包含体系内闭环，零外部支付/外呼依赖，直接打通 Wings 既有的 `班次记录（ShiftRecord）`、`结算明细（PayoutItem）`、`服务工单（Ticket）`、`人工审批单（ApprovalRequest）` 与 Phase 3 多模态附件定位能力，且极易构造高保真离线黄金评测集（核薪解释准确率、多模态举证字段定位准确率、高危争议召回率 ≥98%、零越权率 100%）。

---

### 场景簇 4：B 端账期对账陪跑、四流合一风控体检与用工经营洞察

#### 1. 国内外一手标杆案例与量化成效
- **ADP Assist Payroll Anomaly Detection（2025 年 9 月发布）**：ADP 在 Innovation Day 2025 及全球薪酬套件中正式推出发薪前 AI 异常侦测代理，在关账发薪前自动扫描工时未闭合、异常扣款波动与规则偏差，列出根因并给出待审核修正建议，官方披露**每发薪周期平均可为薪酬专员节省最高 30 分钟以上复核耗时**并显著降低错发返工（[ADP Media Center, 2025-09](https://mediacenter.adp.com/2025-09-03-ADP-Unveils-AI-Features-Built-for-HRs-Biggest-Challenges-at-Innovation-Day-2025)；[ADP Global Payroll AI Agent 发布](https://in.adp.com/about-adp/press-centre/adp-integrates-new-ai-agent--to-elevate-global-payroll-accuracy-and-efficiency.aspx)）。
- **Deel Payroll Detective & Compliance Hub**：Deel 在 AI Workforce 矩阵中部署“Payroll Detective”与“Compliance Hub”，在结算周期关闭前实时巡检缺失输入、异常跳变及跨法域合规分类风险，将超过 150 个法域的法规更新映射为可执行检查点（[Deel AI Workforce 发布](https://www.deel.com/blog/deel-launches-ai-workforce/)；[Deel Compliance Hub](https://www.deel.com/blog/regulatory-compliance-management-software-for-companies/)）。
- **易路 iBuilder 智能体平台**：在国内大型集团大促灵活用工与薪酬成本分析场景落地，结合抗幻觉架构做排班成本洞察与异常核查（[易路官网](https://eroad.ai/)）。
- **盖雅工场工时与成本方案**：印证国内连锁门店与工厂在多计薪口径、跨店支援分摊下，月底手工对表常耗时数天至数周，痛点核心在于**异构来源对账差异的定位与解释**（[盖雅工场工时与成本方案](https://www.gaiaworks.cn/Labor-Hours-and-Cost.html)）。

#### 2. Agent 不可替代性拆解（真需求 vs 伪需求剥离）
- **真高杠杆（必须用 Agent）**：
  1. **异构对账表语义对齐与差异根因批量归因**：B 端 `用工企业（Client）` 财务/店长上传的现场核对 Excel/CSV 千奇百怪（列名不统一、合并单元格、备注栏写着“张三替李四顶了 2 小时夜班，扣除工服押金 50”）。Agent 借助多模态/电子表格定位提取能力（`附件提取片段（AttachmentExtract）` 单元格锚点），将异构表与平台 `结算批次（SettlementBatch）`、`班次记录（ShiftRecord）` 自动比对，按“漏打卡/跨店支援/倍率口径差异/违规扣款”归类差异，并在需要时串联 Phase 2 `结算异常核销单（SettlementReconciliation）` 生成逐项解释报告。
  2. **关账前“四流合一”穿透式合规体检**：在 B 端确认 `结算批次（SettlementBatch）` 前，由**确定性风控规则引擎**扫描硬指标（在册员工身份重叠、同一零工高频大额接近 500 万红线、缺少打卡/验收业务流痕迹、扣款导致低于小时最低工资），再由 **Agent** 将分散的异常信号综合为 B 端财务/HR 能看懂的“风险体检报告 + 缺失业务凭证补正清单 + 法条引证”，把税务稽查炸弹拦在开票打款之前。
- **伪需求（坚决用确定性报表/引擎，不用 Agent）**：
  - 固定维度的月度用工花费趋势图、站点人效排行榜、标准账单 PDF/Excel 导出（BI 看板与确定性 SQL 报表更精准、零延迟、零幻觉）；
  - 实际算薪算税与资金结算计算（零容错，严禁 LLM 介入算术计算）。

#### 3. 典型失败模式
- **Text-to-SQL 经营洞察幻觉陷阱**：放任 Agent 针对开放式经营问题自由拼写 SQL 甚至自行汇总估算金额，在多门店跨月结转、红字冲正（`台账调整记录（LedgerAdjustment）`）场景下极易算错口径，引发 B 端对平台账务公信力的致命质疑。**解法：仅允许调用经过严格单元测试的预定义确定性聚合查询工具（Semantic Metric Tools），Agent 仅负责选工具、比对基准、归因解释。**
- **越界输出“税收筹划/避税建议”**：B 端常追问“怎么拆单发薪能少交税/规避 810 号令报送”。Agent 必须有硬红线拒答策略，只做**依法合规风险提示与“四流合一”凭证完备度体检**，严禁生成任何拆分收入、虚构业务或规避报送的建议。

#### 4. 中国劳动法/财税/隐私合规红线
- **国务院令第 810 号《互联网平台企业涉税信息报送规定》（2025 年 6 月施行） & 国家税务总局 2025 年第 15、16 号公告**：明确将灵活用工平台纳入法定季度报送主体，须核验身份与收入真实性并报送；个人劳务报酬适用累计预扣法，连续 12 个月累计超 500 万元须引导办理市场主体登记（[上海市税务局 810 号令全文](https://shanghai.chinatax.gov.cn/zcfw/zcfgk/swzsgl/202507/t476882.html)；[宁夏税务局 15 号公告](http://ningxia.chinatax.gov.cn/art/2025/6/26/art_14172_367233.html)；[江苏省税务局 16 号公告](https://jiangsu.chinatax.gov.cn/art/2025/6/30/art_8349_509969.html)）。
- **税务总局典型虚开案例（辽宁合众易薪案）**：严打无真实业务轨迹的“四流合一”断裂、**受票企业正式在册员工与平台零工身份重叠**及资金回流，查处采取“打平台、查下游”连环追责（[新疆税务局转发案例](https://xinjiang.chinatax.gov.cn/xwdt/ssyw/202512/t20251217_153769.htm)）。
- **B 端跨企业数据严格隔离**：B 端 `用工企业（Client）` 仅能访问归属自身的 `用工站点（Site）`、`结算批次（SettlementBatch）` 与经脱敏的关联明细，严禁通过聚合洞察反向推断或泄露其他合作企业的用工单价与零工隐私。

#### 5. Wings 适配度评注
高适配度，且与 Phase 2 已规划的 `结算异常核销单（SettlementReconciliation）`、`核销异常项（ReconciliationItem）` 及 `台账调整记录（LedgerAdjustment）` 形成天然的**B 端前置入口 → 内部批量核销**上下游协同；注意应将重心放在**异构对账差异归因 + 四流合一体检**，克制开放式 BI 聊天看板的投入。

---

### 场景簇 5：内部平台主动式风险巡检（Proactive Agent）与复杂劳资争议全链路取证调解

#### 1. 国内外一手标杆案例与量化成效
- **Deel Compliance Hub 主动监控 & ADP Assist 周期前巡检**：突破“等人来问才回答”的被动 Copilot 模式，通过定时或事件驱动任务在发薪前、法规变动时主动扫描异常并生成带上下文的待办工单（[Deel Compliance Hub](https://www.deel.com/blog/regulatory-compliance-management-software-for-companies/)；[ADP Innovation Day 2025](https://mediacenter.adp.com/2025-09-03-ADP-Unveils-AI-Features-Built-for-HRs-Biggest-Challenges-at-Innovation-Day-2025)）。
- **BOSS 直聘平台安全异步巡检**：利用大模型对海量历史与新增交互持续做异步语义扫描，识别隐蔽违规与群体欺诈模式，形成“AI 主动发现建单 → 人工风控复核处置”闭环。
- **人社部《新就业形态劳动者权益维护服务指南》（人社厅发〔2023〕50 号）**：明确要求平台建立畅通的内部申诉与企业内部劳动纠纷调解机制，对接“仲裁+调解+法院”多元化解，使得**事前隐患早发现 + 事后全链路证据链快速汇编**成为人力服务商的核心风控刚需（[福州市政府转发原文](https://www.fuzhou.gov.cn/zgfzzt/srsj/fzrs/ldgx/202403/t20240329_4801185.htm)）。

#### 2. Agent 不可替代性拆解（真需求 vs 伪需求剥离）
- **真高杠杆（Proactive Agent + 复杂调查 Agent 的核心战场）**：
  1. **跨时间窗口、跨多表的“弱信号聚合”主动巡检**：单看一次打卡、一条工单或一次结算往往都是正常的，但合在一起就是炸弹——例如：① 某 `用工企业（Client）` 下属某 `用工站点（Site）` 连续 3 周对同一批非全日制 `零工（Worker）` 排班超 24 小时/周，且 B 端备注频繁出现“服从店长考核”，正在滑向**事实劳动关系**；② 某 `结算批次（SettlementBatch）` 尚未发薪，但关联站点过去 48 小时突然涌现 5 起零工吐槽“计件单价被临时下调”，预示群体性劳资事件；③ 某站点连续出现零工未完成有效健康证更新仍被排入餐饮班次。传统单点规则引擎只能报碎片化红灯（告警风暴），而 Proactive Agent 可基于事件/定时触发聚合多维弱信号、抑制噪音，**自动创建去重后的高信噪比 `处置事项（WorkItem）` 与风险简报**，直推对应 `数据域范围（DataScope）` 的 `风控审核员（ComplianceReviewer）`。
  2. **复杂劳资争议的全链路取证与调解方案编排**：当某起投诉升级至 12333 举报/仲裁前夕或涉及工伤/群体欠薪时，传统法务与风控需跨 5–6 张表手工翻找数小时。Agent 通过 1 层并行子核查（直接复用 Phase 2 `ADR-0011`），同步拉取涉事零工全周期 `班次记录（ShiftRecord）`、`结算明细（PayoutItem）`、`台账调整记录（LedgerAdjustment）`、历史 `对外答复（OutboundMessage）`、`业务附件（Attachment）` 定位片段，并对照 `合规规则（ComplianceRule）`、`法规条文（RegulationClause）` 与 `历史判例（PrecedentCase）`（复用 Phase 3 `ADR-0014`），在分钟级产出**按时间轴编排、每条事实均带可追溯 `证据引证（EvidenceCitation）` 的取证包、败诉风险评估与调解底线建议**。
- **伪需求（坚决用确定性定时规则，不用 Agent）**：
  - 单字段硬阈值告警（如“待审批超 24 小时提醒”“健康证距到期不足 7 天提醒”），用纯 SQL/Cron 任务即可零成本实现，切忌为发简单通知调用大模型烧 Token。

#### 3. 典型失败模式
- **告警疲劳与 Token 账单失控**：若无前置确定性粗筛（SQL 漏斗先锁定候选异常切片），直接让 Proactive Agent 定时全量扫库，不仅推理成本爆炸，还会产生大量误报，导致 `风控审核员（ComplianceReviewer）` 彻底忽视预警队列。**铁律：确定性规则做 99% 粗筛降噪 → 仅对命中复合异常切片的少量主体唤醒 Proactive Agent 做深度归因建单（且严格实施熔断与预算上限）。**
- **主动巡检直接触发自动处罚（越权自动执行）**：若巡检 Agent 发现异常后自行冻结 `用工企业（Client）` 结算批次或封禁 `零工（Worker）` 账号，一旦误判即引发业务中断与法律索赔。必须严格执行**巡检只产出“待审处置事项 + `拟议动作（ActionProposal）`”，最终拦截/冻结由 `人工审批单（ApprovalRequest）` 批准生效**。

#### 4. 中国劳动法/隐私/AI 合规红线
- **权限与数据域硬隔离**：内部主动巡检任务与取证包必须严格继承 `员工账号（StaffAccount）` 的 `数据域范围（DataScope）` 与最小必要原则，严禁越权拼装其他用工企业数据。
- **可审计电子存证**：全链路取证过程、引用法规版本（防法规过期误用）与人工审裁记录必须写入不可篡改的 `审计事件（AuditEvent）`，满足劳动仲裁举证与税务稽查回溯要求。
- **PIPL 第 24 条**：任何风险评分或高危标签仅作为内部风控研判辅助，不得作为自动封禁或拒发报酬的唯一依据。

#### 5. Wings 适配度评注
**架构契合度极高**。Phase 1 已上线 `BackgroundJobQueue`、事件总线与熔断限流（`ADR-0016`/`0017`），Phase 2/3 已定案按需规划、1 层并行子核查、`WorkItemPlugin` 深模块接缝及混合法规/判例检索（`ADR-0011`–`0015`）；补齐“确定性粗筛 → 事件/定时唤醒 Proactive Agent → 自动孵化 `处置事项`”的编排闭环，是把既有内部工作台从“被动响应”跃迁为“主动护航”的最小增量、最高壁垒抓手。

---

## 三、值得补充的两个高价值盲区

在评估上述 5 大场景簇时，按单端视角（只看 C 端 / 只看 B 端 / 只看内部）极易漏掉两个真正能放大三端平台复利的盲区：

### 盲区 A：考勤/扣款/现场履约异议的“三端受控接力闭环（C 端举证 → B 端站点核认 → 内部裁决冲正）”
- **一线痛点**：灵活用工平台 70% 以上的考勤与扣款争议，卡死的不是“查不到系统记录”，而是**三方事实断层**——零工在 C 端发微信截图说“店长让我加了 2 小时班” → 平台 `处置专员` 线下转发给 B 端店长核实 → B 端店长口头或发新表确认“只加了 1.5 小时，后半小时在吃晚饭” → 内部重新核对规则并人工补差。
- **为何是极高 Agent 杠杆**：当三端共享同一套 `domain_ledger` 与统一 `处置事项（WorkItem）` 底座时，Agent 可以作为**跨端受控协作者**：
  1. 在 C 端接收非结构化举证并做多模态提取与缺口补全；
  2. 当判定需现场核认时，自动生成**面向 B 端 `用工站点（Site）` 联系人的脱敏结构化核认任务**（仅展示争议时段、核验要点与受控摘要，绝不泄露 C 端无关隐私或内部风控评级）；
  3. 收集 B 端确认/异议回复后，结合双方证据与 `合规规则（ComplianceRule）` 自动汇总差异、生成带 `证据引证（EvidenceCitation）` 的 `拟议处置方案（DispositionPlan）` 与 `拟议动作（ActionProposal）`（例如追加 `台账调整记录（LedgerAdjustment）`），交由内部 `处置专员`/`风控审核员` 一键审裁并同步生成带 AI 标识的 `对外答复（OutboundMessage）`。
- **与单端方案的本质区别**：直接消灭人工在三端之间来回复制粘贴、翻译上下文的“人肉中间件”成本，且完全在 Wings 自包含三端门户内闭环，零外部微信/外呼依赖。

### 盲区 B：法规与平台参数变更驱动的“存量在途影响面主动巡检（Regulatory Drift Impact Agent）”
- **一线痛点**：中国灵活用工地方参数与全国性法规高频调整（各城市年度最低工资上调、高温津贴期切换、2025 年人脸考勤与 810 号令涉税新规、新指导性案例发布）。传统合规预审只在“新发单/新提交”时触发，**已经生效的 B 端长期岗位模板、未来 7 天的已排班计划、以及在途未结 `结算批次（SettlementBatch）` 会成为合规漏网之鱼**。
- **为何是高 Agent 杠杆**：每当内部更新一条 `合规规则（ComplianceRule）`、`法规条文（RegulationClause）` 或 `适用管辖区（ComplianceJurisdiction）` 参数，触发事件驱动的 Proactive Agent 扫描受影响法域下的存量活跃岗位模板、未结批次与高风险站点的历史话术，逐条评估受影响程度（区分“硬违规必改”与“措辞建议优化”），并面向 B 端与内部风控自动推送带具体条款差异对比的整改清单。

---

## 四、可操作、可量化的「灵活用工高 Agent 杠杆场景评估标尺」

为支撑下游场景精选决策工单（[Issue #75](https://github.com/burning148/wings/issues/75)）严谨淘汰伪需求、锁定 2–4 个旗舰场景，提炼以下**两阶段评估标尺**：

### 第一阶段：三道一票否决硬门禁（Hard Gates）

任何候选场景或其子能力，**未通过以下任一门禁即直接否决或强制剥离改造**：

| 门禁编号 | 门禁名称 | 判定标准（触发即否决/剥离） | 改造出路 |
| :--- | :--- | :--- | :--- |
| **Gate 1** | **非 CRUD 伪需求门禁** | 任务输入为结构化固定字段、路径 100% 确定，传统表单/列表/SQL/定时规则可在 ≤3 步内更准确快速完成 | 退回标准前端 UI / 确定性工作流，**不包装为 Agent** |
| **Gate 2** | **法务与防幻觉门禁** | 场景要求 LLM 直接裸算薪资/税费、无人工复核直接执行淘汰/降权/扣款/封号、无授权输出赔付承诺、或依赖人脸唯一考勤 | 强制改造为**“确定性计算工具 + `拟议动作` HITL 审批 + 显式 AI 标识”**后重评 |
| **Gate 3** | **Wings 自包含闭环门禁** | 核心 ROI 强依赖真实外部语音外呼线路、企微/微信/短信推送通道、真实银行打款或税局直连接口 | 仅保留可在单库三端门户内闭环的认知切片，剥离重外部通道部分 |

### 第二阶段：六维度加权量化评分卡（满分 30 分）

通过三道门禁的场景，按以下 6 个可量化维度（每项 0–5 分）加权计算综合得分（$\text{总分} = \sum (\text{单维得分} \times \text{权重}) \times 6$，满分 30 分）：

| 维度 | 权重 | 5 分标准（标杆级） | 3 分标准（中等） | 1 分标准（偏弱） |
| :--- | :---: | :--- | :--- | :--- |
| **D1. 非结构化与多模态认知杠杆** | 20% | 高频处理口语/截图/证件/异构表格等脏输入，传统规则完全无法写死 | 以半结构化文本为主，规则能解一半 | 几乎全结构化输入 |
| **D2. 跨源推理与多步规划深度** | 20% | 需动态跨 3+ 类台账/法规/附件交叉印证并按中间发现调整路径 | 固定 2 步检索 + 汇总解释 | 单表查询或纯模板回复 |
| **D3. 三端协同与 Wings 底座复用度** | 20% | 天然串联两至三端，高度复用 `domain_ledger`、`WorkItemPlugin`、Phase 2/3 检索与多模态底座 | 复用大部分底座，但仅限单端闭环 | 需重造独立业务引擎（如重型排班运筹/招聘 ATS） |
| **D4. 单位经济 ROI 与离线可测性** | 15% | 直击低毛利平台最高频人工瓶颈（AHT/合规漏检），且能 100% 在离线黄金评测集量化 | 有明显提效，但部分业务转化指标需代理评估 | ROI 模糊或难以离线验收 |
| **D5. 幻觉容错与合规/资金风险可控度** | 15% | 只读查证 + 结构化 `拟议动作` HITL，即便模型降级也有确定性护栏兜底，不踩红线 | 需较强护栏与人工抽检方可受控 | 触及自动化决策/资金/隐私高压区，容错极低 |
| **D6. 自包含闭环度（无外部通道依赖）** | 10% | 在系统内三端门户 + 单 PostgreSQL 内即可呈现 100% 完整真实体验 | 80% 可闭环，少量外部通知可站内替代 | 核心体验强依赖实时电话/微信/银行外部网络 |

---

### 候选池（5 大场景簇 + 2 个盲区）客观基准评分矩阵

> **使用说明**：下表评分严格基于一手事实与 Wings `ADR-0001`–`0017` 约束测算，供下游决策工单 `#75` 作为客观基准输入，最终组合拍板与范围裁剪由 `#75` 讨论定案。

| 候选场景 | 三道门禁检验 | D1 多模态/非标 (20%) | D2 跨源推理 (20%) | D3 三端复用 (20%) | D4 ROI/可测 (15%) | D5 风险可控 (15%) | D6 自包含 (10%) | **加权总分 (/30)** | **客观基准判定** |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **簇 3：C 端自助核薪、多模态考勤举证与争议前置化解** | **通过**（须禁 LLM 裸算薪 & 强制 AI 标识） | 4.5 | 4.5 | 4.5 | 4.5 | 3.5 | 5.0 | **26.40** | **第一梯队（强烈推荐）** |
| **盲区 A：考勤/扣款异议“C 端举证 → B 端核认 → 内部冲正”三端接力闭环** | **通过**（须严格跨端零信任隔离） | 4.5 | 4.5 | 5.0 | 4.5 | 3.5 | 4.0 | **26.40** | **第一梯队（建议与簇 3 合体设计）** |
| **簇 5：内部主动式风险巡检（Proactive）与复杂争议全链路取证** | **通过**（须确定性粗筛 + HITL 审批） | 4.0 | 5.0 | 4.5 | 4.0 | 4.0 | 4.5 | **26.10** | **第一梯队（强烈推荐）** |
| **簇 1：B 端用工需求拆解与全流程用工合规陪跑（防假外包）** | **通过**（须剥离重型排班运筹求解） | 4.0 | 4.0 | 4.5 | 4.0 | 4.0 | 4.0 | **24.60** | **第一/二梯队（强 B 端抓手）** |
| **簇 4：B 端关账对账陪跑与“四流合一”风控体检** | **通过**（须禁开放式裸 SQL & 禁避税建议） | 4.0 | 4.5 | 4.5 | 4.0 | 3.5 | 3.5 | **24.45** | **第一/二梯队（与 Phase 2 核销天然互补）** |
| **盲区 B：法规/参数变更驱动的存量在途影响面主动巡检** | **通过**（事件驱动 + 只产出整改建议） | 2.5 | 4.5 | 4.5 | 3.5 | 4.5 | 5.0 | **24.00** | **第二梯队（可作为簇 5 子能力吸收）** |
| **簇 2：C 端智能接单匹配、多模态资质核验与突发爽约补位** | **部分拦截**（Gate 2/3：自动淘汰踩 PIPL 24 条；补位强依赖外呼/企微） | 4.0 | 3.0 | 2.5 | 3.5 | 2.0 | 2.0 | **17.55** | **不建议整包入选；仅建议拆分吸收“多模态资质核验 + 工时红线预检”** |

### 给下游决策工单 `#75` 的组合观察提示
- **避免“五个孤岛机器人”陷阱**：若将 **簇 3 + 盲区 A** 合并为一条完整的**“C 端核薪举证 ↔ B 端站点核认 ↔ 内部审裁调账”跨端异议闭环**，将 **盲区 B** 吸收进 **簇 5（主动式风险与合规变更巡检 + 争议全链路取证）**，再结合 **簇 1（B 端需求拆解与防假外包合规陪跑）** 或 **簇 4（B 端关账对账与四流合一体检）**，即可自然收敛出 **3 个高协同、共享 `domain_ledger` 与 `WorkItem` 内核的旗舰场景**，完美避开伪需求与外部基础设施泥潭。

---

## 五、一手参考资料索引表

### 1. Agent 工程方法论与交互反模式
| 来源机构 | 文献/发布标题 | 核心支撑要点 | 一手链接 |
| :--- | :--- | :--- | :--- |
| **Anthropic** | *Building Effective Agents* | 区分 Workflow（代码控流）与 Agent（模型控流）；优先简单可预测方案 | https://www.anthropic.com/engineering/building-effective-agents |
| **OpenAI** | *A Practical Guide to Building AI Agents* | Agent 适用边界（非结构化、复杂决策、不可靠规则）与护栏设计 | https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/ |
| **Gartner** | *Predicts Over 40% of Agentic AI Projects Will Be Canceled by End of 2027* (2025-06-25) | 40%+ 取消率预测与“Agent Washing”（仅约 130 家真 Agent 厂商） | https://www.gartner.com/en/newsroom/press-releases/2025-06-25-gartner-predicts-over-40-percent-of-agentic-ai-projects-will-be-canceled-by-end-of-2027 |
| **Nielsen Norman Group** | *Less Chat, More Answer* & *The 6 Types of Conversations with Generative AI* | 对话式 UI 滥用反模式；倡导 Hybrid UI（结构化交互收敛） | https://www.nngroup.com/articles/less-chat-more-answer/ <br> https://www.nngroup.com/articles/types-conversations-generative-ai/ |

### 2. 国内外灵活用工与人力服务 AI 标杆产品/披露
| 平台/机构 | 产品/公告主题 | 核心事实与指标 | 一手链接 |
| :--- | :--- | :--- | :--- |
| **Instawork** | Instawork AI / Staffing Comparison / Dispatch Engineering Blog | AI 筛选与匹配、~90% fill rate、~3% no-show、动态调薪与派单引擎 | https://www.instawork.com/ai <br> https://www.instawork.com/compared-to/local-staffing-agencies <br> https://engineering.instawork.com/migrating-to-a-new-dispatch-algorithm-with-zero-downtime-c2576d002554 |
| **Fountain** | Fountain Shift & Orchestra Agent Builder | 高频一线资质合规核验、空班自动补位与自定义 Agent | https://www.fountain.com/shift <br> https://www.fountain.com/news/fountain-launches-orchestra-the-ai-agent-builder-for-frontline-workforce-teams |
| **Workday** | Illuminate Next-Gen Agents & Frontline Agent (2025-05 / 2025-09) | Frontline Agent 一线排班/缺勤/表格时间语义映射与审批协同 | https://newsroom.workday.com/2025-05-19-Workday-Unveils-Next-Generation-of-Illuminate-Agents-to-Transform-HR-and-Finance-Operations <br> https://investor.workday.com/news-and-events/press-releases/news-details/2025/Workday-Illuminate-Expands-with-New-AI-Agents-for-HR-Finance-and-Industry-09-16-2025/default.aspx <br> https://community-content.workday.com/en-us/public/learn/resources/get-to-know-workday-ai/workday-s-ai-agents/agents-for-hr/frontline.html |
| **ADP** | ADP Assist Payroll Anomaly Detection (2025-09) | 发薪前自动异常扫描与修正建议，每账期节省最高 30 分钟 | https://mediacenter.adp.com/2025-09-03-ADP-Unveils-AI-Features-Built-for-HRs-Biggest-Challenges-at-Innovation-Day-2025 <br> https://in.adp.com/about-adp/press-centre/adp-integrates-new-ai-agent--to-elevate-global-payroll-accuracy-and-efficiency.aspx |
| **Deel** | AI Workforce (Payroll Detective) & Compliance Hub | 主动合规监控、法规变动规则化与发薪异常实时侦测 | https://www.deel.com/blog/deel-launches-ai-workforce/ <br> https://www.deel.com/blog/regulatory-compliance-management-software-for-companies/ |
| **Indeed** | Efficient Hiring / Smart Sourcing | LLM 职位生成与基于行为反馈的候选人智能召回 | https://www.indeed.com/employers/efficient-hiring |
| **科锐国际** | 禾蛙 AI 2.0 & CRE MatchSystem / 2024 披露 | 人岗匹配准确率 +60%、发单接单转化 +3 倍、灵工毛利率 ~6% | https://www.careerintlinc.com/media/766.html <br> https://www.careerintlinc.com/news/759.html |
| **人瑞人才** | 2024 年度业绩报告（HKEX） | 综合灵工毛利率 8.8%、在岗 41,868 人、月流失率 6.8% | https://www.hkexnews.hk/listedco/listconews/sehk/2025/0430/2025043001046_c.pdf |
| **北森 / 金柚网 / 易路 / 盖雅工场** | AI 面试官 / 梧桐数字员工 / iBuilder / 智能排班与工时 | 初面降本 90%、7×24 自助查薪、运筹排班与工时对账痛点 | https://www.beisen.com/customer/ai/277.html <br> https://www.beisen.com/res/3002.html <br> https://m.joyowo.com/jjfa/gpt <br> https://eroad.ai/ <br> https://www.gaiaworks.cn/solution/smart-schedulers.html <br> https://www.gaiaworks.cn/Labor-Hours-and-Cost.html |

### 3. 全球 AI 事故判例与海外参照法规
| 案例/法规 | 核心要点 | 一手链接 |
| :--- | :--- | :--- |
| ***Moffatt v. Air Canada* (2024 BCCRT 149)** | 企业对客服 AI 幻觉输出承担法律赔偿责任 | https://blog.canlii.org/2024/03/ |
| **Klarna AI 客服回调 (2025-05)** | 过度追求 AI 降本导致复杂争议质量下滑，回归人机混合模式 | https://www.customerexperiencedive.com/news/klarna-reinvests-human-talent-customer-service-AI-chatbot/747586/ |
| ***Mobley v. Workday, Inc.* (N.D. Cal.)** | AI 招聘筛选算法歧视诉讼允许以代理理论追究平台/供应商责任 | https://law.justia.com/cases/federal/district-courts/california/candce/3:2023cv00770/411239/ <br> https://www.akingump.com/en/insights/ai-law-and-regulation-tracker/court-allows-discrimination-claims-against-ai-hiring-tool-to-proceed-or-mobley-v-workday-inc |
| **McDonald's / Paradox McHire 泄露 (2025)** | 外部 AI 招聘后台弱口令 + IDOR 致 6,400 万求职者记录泄露 | https://www.darkreading.com/application-security/lessons-learned-mcdonalds-ai-flub |
| **EU AI Act (Reg 2024/1689) & NYC Local Law 144** | 附件三将招聘/用工管理列为高风险 AI；纽约强制 AEDT 年度偏见审计 | https://eur-lex.europa.eu/eli/reg/2024/1689/oj/eng <br> https://www.nyc.gov/site/dca/consumers/automated-employment-decision-tools.page |

### 4. 中国灵活用工、数据隐私、财税与 AI 官方法规原文
| 法规/司法文件 | 关键红线条文 | 官方出处链接 |
| :--- | :--- | :--- |
| **最高法 第 42 批指导性案例（237—240 号）** | “支配性劳动管理”五要素实质穿透认定，严打“假外包”与逼迫注册个体户 | http://gongbao.court.gov.cn/Details/e5f46511d36d24889d0e423f178fea.html <br> http://gongbao.court.gov.cn/Details/cc5ae5792c86f6988bead4c81940b3.html <br> http://gongbao.court.gov.cn/Details/12c8e86d2ccf8c17ffe51a9423b0fe.html <br> http://bgsfy.ahcourt.gov.cn/article/detail/2025/03/id/8744998.shtml |
| **人社部发〔2021〕56 号 & 人社厅发〔2023〕50 号“两指引一指南”** | 用工三分法、工时台账与防疲劳停单、小时最低工资、规则提前 7 日公示、内部调解 | https://hrss.sz.gov.cn/ztfw/xjyxtfwbzzt/xjyxtldzzcwj/content/post_10413997.html <br> https://rsj.taizhou.gov.cn/zfxxgk/fdzdgknr/bmwj/bmwj/art/2024/art_cafb8795372940d8ae7a184df5939aa3.html <br> https://www.fuzhou.gov.cn/zgfzzt/srsj/fzrs/ldgx/202403/t20240329_4801185.htm |
| **《劳动合同法》/《劳务派遣暂行规定》/《网络招聘服务管理规定》** | 非全日制 4h/日 & 24h/周 & 15 日结算；派遣 10% 上限；反就业歧视与禁收押金 | https://gzw.wuhan.gov.cn/zwgk/zcwj/zcfg/202004/t20200428_1182068.shtml <br> https://www.qzlc.gov.cn/wsbs/ztfw/jycy/zcwj/202211/t20221129_2809931.htm <br> https://www.12371.cn/2020/12/25/ARTI1608871659112793.shtml |
| **《个人信息保护法》（PIPL）& 国务院令第 790 号** | 第 24 条自动化决策解释权与拒绝权；第 28—30 条健康证/轨迹敏感信息单独同意 | https://www.cac.gov.cn/2021-08/20/c_1631050028355286.htm <br> https://www.mee.gov.cn/zcwj/gwywj/202410/t20241003_1087417.shtml |
| **《人脸识别技术应用安全管理办法》（2025-06-01 施行）** | 第 10 条严禁将人脸识别作为考勤唯一验证方式 | https://www.cac.gov.cn/2025-03/21/c_1744174262156096.htm |
| **《人工智能生成合成内容标识办法》（2025-09-01 施行）& 算法推荐/生成式 AI 办法** | C/B 端 AI 回复须添加显式与隐式标识；派单与奖惩算法合规 | https://www.cac.gov.cn/2025-03/14/c_1743654685899683.htm <br> https://www.cac.gov.cn/2023-07/13/c_1690898327029107.htm <br> https://www.cac.gov.cn/2022-01/04/c_1642894606364259.htm |
| **国务院令第 810 号 & 税务总局 2025 年 15/16 号公告 & 合众易薪案** | 灵工平台季度涉税报送、累计预扣法、500 万红线、“四流合一”防虚开与在册员工重叠排查 | https://shanghai.chinatax.gov.cn/zcfw/zcfgk/swzsgl/202507/t476882.html <br> http://ningxia.chinatax.gov.cn/art/2025/6/26/art_14172_367233.html <br> https://jiangsu.chinatax.gov.cn/art/2025/6/30/art_8349_509969.html <br> https://xinjiang.chinatax.gov.cn/xwdt/ssyw/202512/t20251217_153769.htm |
