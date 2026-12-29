# 当前项目状态

产品主线是**沪深非金融企业的自动化条件估值**。TDX → DuckDB标准事实／参考 → SQLite消费快照 → valuation网页／API。沿用8080和手工刷新，独立生产部署目标待明确。

**数据接入与计算链已接通，经济假设仍是主要缺口。** 模型可计算、研究条件已交付、公司依据充分和预测准确分别判断。官方参考、公式复算或贴近股价都不能认证估值准确。

五个 Skill 各自携带方法和模板，安装见[项目入口](../README.md)。取证、核算、批次检查及交付通过 `./alphalake` 的具名命令调用既有程序，保留参数、输出和退出码。`research doctor` 只检查环境与文件存在性，`base_ready` 表示 Python 版本、Pydantic 和命令文件齐备。仍须按任务检查可选包、快照与实际运行收据。

单公司 [alphalake-valuation](../skills/alphalake-valuation/SKILL.md) 让读者判断生意质量、可信的经营前景和对应的每股价值。可只研究经营、解释旧结果，或交付[首次覆盖](../skills/alphalake-valuation/assets/report-template.md)与[季度更新](../skills/alphalake-valuation/assets/quarterly-update.md)。首覆正文按七张标准表展示经营与估值，季报更新对照原判断，图表优先呈现关键变化，详见[交付规范](guides/research-delivery.md#完整公司研究与图表)。

- 先[冻结共同事实](guides/research-delivery.md#原文定位与版本核对)，作者用能区分竞争性解释的证据[形成独立判断](../skills/alphalake-valuation/references/business.md#形成独立判断)。把收益追到公司留利，以同阶段旧事件和外部对照限制预测，明示主故事的取舍。独立对照先保存两份全文再对读。更新时分别核对结果是否兑现、原来的解释是否成立。
- 用[年度条件](../skills/alphalake-valuation/references/assumptions.md)表达经营判断，核对现金、终值和每股结果。首覆和批次复核[倒算关键经营要求](../skills/alphalake-valuation/references/assumptions.md#从预测倒算经营要求)，核查其余业务须改善多少、同批成交的利润与回款。季更分开旧预测尚需兑现的金额和新滚动年的判断。登记前后均可用 `research contrast --returns` [核对末段与稳态](../skills/alphalake-valuation/references/steady-state.md)，区分增长限幅、利润变化、投入切换和过渡现金税。两案与替换候选可[拆分终值差额](../skills/alphalake-valuation/references/delivery-and-explanation.md#经营判断与每股差额)，区分期末规模、首步增长、正常盈利和新增投资溢价。逐年 [cash_sources](../skills/alphalake-valuation/references/forecast-checks.md#让增长利润和投入服从同一件事) 同时从利润和投入中扣回净研发，沿用原现金税，无显式研发路径时留空。用 `--budget` [复核经营资产与独立稳态预算](../skills/alphalake-valuation/references/forecast-checks.md#复算预算底稿)。工具不能认定维持性支出、优势期限或自动采纳新预测。
- 依据[后续披露](guides/research-feedback.md#正式披露跟踪)复核原判断和观察清单。替换正式估值前[重放两套输入并核对证据](guides/research-delivery.md#替换正式估值)。[选股页](valuation/valuation-results-page-spec.md)区分原文研究、已计算、故事主值与可比较价差，保留未计算公司的研究链接。

多家公司逐家研究由独立的[批次研究Skill](../skills/alphalake-coverage/SKILL.md)编排，委派多个子Agent使用单公司Skill，冻结范围并协调重型计算、断点续作和汇总交付；研究可并行，重型数据／计算仍串行隔离。查询进度或比较已有结果只读。每次交接按[批次验收命令](../skills/alphalake-coverage/references/execution.md#批次验收命令)核对冻结名单、待办队列、个股收据及汇总版本。命令本身不调度，执行中的父 Agent 负责继续派发和复核。取消后须明确指定批次才能恢复。不自动更新选股默认或重估已交报告。

市场季度财报综述使用独立的[季度回顾Skill](../skills/alphalake-quarterly-review/SKILL.md)：已有TDX标准宽行和申万父链只读导出，复用Stock的累计／单季／TTM转换，准备同公司增长、行业贡献、杜邦及现金统计，由Agent完成解释与图文核验。报告以`quarterly_review`进入研究筛选与详情；样稿逐页/33图拆解、统计契约和打印模板随Skill维护。不新增来源、修改公司故事或估值引擎；缺一致预期、研究分组等模块分别说明，不声称逐项复现Wind。

2026-10-29用户将公司研究主线收敛为固定500家（核心400＋拓展100），另100家备选；首轮逐公司经营研究报告已全部交付，完整条件、已计算诊断及未计算分别保留，不等于全部形成可采纳估值。正式名单、选样依据、执行队列及首轮审核基线从`workspace/derived/coverage-universe/current.json`所指冻结交付读取。研究范围不改变完整沪深数据同步及网页财务范围。2026-10-22之前的报告及公司故事按授权退役，该日及之后交付与必要事实证据保留，原始数据不随报告清理。历史工作量不计作本轮新标准完成，财务／参考缺项也不反向删除研究对象。

## 当前发布与范围

| 项目 | 实际状态 | 限制 |
|---|---|---|
| 完整证券范围 | 5,227家沪深证券 | 北交所不纳入；固定100家仅为回归样本 |
| 已分类非金融 | 4,989家；另有金融120家范围外、分类待定118家 | 准入按本次财报期读取原生发布收据，不缩分母 |
| 原生API | 全范围验收并保留可计算、缺财务、缺参考、范围待审及范围外状态；当前数量见发布收据 | 财务齐备与模型准入分别统计，不把上一基期成功数作为新季度门槛 |
| 主DuckDB | `workspace/alphalake.duckdb`，schema61；346标准字段、500映射区间；体积及财务值数量见财务维护收据 | 无源BLOB／源字段长表；三表源位置280/283，余三处为期间／金融同名语义边界 |
| 未复权日线 | 历史和[估值窗口](guides/valuation-quote-window.md)共用 `market.ohlcv_daily`，重复取数只增加采集凭据 | 只有历史同步覆盖的日期参与续传和复权，估值另核收盘及取得时点 |
| 网页SQLite | `workspace/valuation.sqlite`，v13、参考v4；财报期、体积及实际范围见发布收据 | 年度／季度宽表及TTM只交付消费投影；股本基期与报价日分别保留 |
| 个股财务阅读 | `/stock`及个股页覆盖5,227只；48源字段、独立只读投影；报告行及缺源状态见个股收据 | 实际报告期因公司可得记录而异；8项概览、8组趋势、核心三表，12／20／40季及10年度；有数据不等于所有字段齐全或可估值 |
| 公司研究 | 固定500家首轮经营研究报告已交付；名单沿覆盖范围收据，最新经营研究版本与缺口读选股索引 | 报告交付不等于估值可采纳；历史4,392家检查、3,399套条件不计作本轮完成 |
| 选股页面 | `/screen`默认[固定池公司故事索引](valuation/valuation-results-page-spec.md)，按证券选择已登记修订，区分待复核、需重研、诊断与未计算；当前版本沿估值结果登记读取，历史批次保留 | 完整500家分母不缩小；旧收盘不作当前价差，原生基线、公司条件和诊断分开，查询不重估 |
| 研究平台 | `/research`及逐公司详情，正文、模型、图表与前版登记在workspace | 原5,227家公司资料页及4,974个默认值不算完整公司研究；修订不增加唯一公司数 |
| 知识库 | `/knowledge`，公司财务与价值投资自学体系、五门中文课程、估值七课及研究实练 | 发布版与数量查 `/api/knowledge/index`，仅读会话已有结果 |
| 宏观阅读 | `/macro`、历史与固定期次，当前版本读 `workspace/macro/index.json` | 点评逐项绑定原始观测；网页不读主库、不改估值参数 |

个股缺数、无价或源标识关闭不阻断其他证券发布；保留该股、旧有效数据及缺项。10月21日已按完整范围恢复财务发布，同截止重放不替换网页，见[发布验收](history/partial-financial-publication-20261021.md)。

## 数据时点与新鲜度

采集、标准物化及网页发布分别核验。财报期、股本基期、信息截止和来源取得分别读取当前收据；旧缓存或现行网页基期不证明上游未更新。财务刷新不等于刷新行情、参考或研究条件。例行数量和新鲜度读实时收据，本页不维护逐日镜像：

- 原生发布：`workspace/derived/system-delivery/valuation.sqlite.delivery.json`及其引用的`run.json`，区分信息截止、来源失败／缓存回退、行情日期及参考版本。
- 财务维护：`workspace/derived/financial-maintenance/current.json`所指运行，核对本次源包版本、标准事实变化及各发布域结果；执行中的任务读同目录`active.json`，不能当作已发布。
- [整库压实](guides/financial-storage-redesign-20260925.md)已在1 GiB服务内完成全库复制与摘要核对，副本更大时保留原候选。与日常物化、消费发布分别验收。
- 个股阅读：`workspace/derived/stock/current.json`、`coverage.json`及`api-validation.json`；主库变更须经独立投影发布后才进入Stock。
- [通达信数据源](guides/tdx-failover.md)使用上游 v2.3.0，已撤销 v1 本地补丁。沪深行情、申万和专业财务沿用既有入口。港股仅做上游只读验证。
- [理杏仁](guides/lixinger.md)已接入港股公司、行业、指数及汇率的按需只读查询。凭据仅存本机 `config/lixinger.json`。尚未接入主库标准事实、组合记账或估值发布。
- [富途 REST](guides/futu.md)支持 Ed25519 签名和只读行情授权自检，可查看港股证券档位与总额度。未接入日常同步、估值或交易。
- 财务历史：普通官方一致定义扩至2015年，已接通批量补源、旧值比较、压实及主库／双SQLite发布；零值与语义限制保留。实际期间、失败包、冲突及网页验收见`workspace/derived/financial-history-fill/current.json`所指运行，不将历史跨度等同于逐期齐全。专业财务沿获批计算服务器同步，节点与文件预算见[连接规则](guides/tdx-failover.md)；新缓存不等于主库或网页更新，旧包与新清单的版本差异须分别核验。十年度／四十季度是显示窗口，上市前／缺源仍留空，不是估值门槛。
- 历史补齐与资源验收：共享运行血缘及历史映射重建保留在`workspace/derived/financial-history-20261028/`，补包、压实与协调发布收据沿上述当前运行查询；保留来源失败、旧值逐项比较及文件整理结果。这些是数据能力验收，不是新增公司研究。

## 估值能力与经济边界

- **已实现**：累计三项直接形成TTM、原生网页／API、具名条件、显式年度经营路径、研发税务、债务／转债索偿、现金流审阅、运行追踪与比较。架构及全部引擎改动见[台账](valuation/engine-change-ledger.md)，实际输入转换见[数据契约](valuation/data-contract.md)。
- **引擎冻结**：仅允许有复现／回归的明确BUG修复。10月20日的16项已修BUG见[计算审计](valuation/calculation-audit.md)和[验收](history/valuation-calculation-fixes-20261020.md)。新方法、默认算法、输入扩展及经济参数自动选择器均按[TODO](../valuation/TODO.md)延期／审批；期权新方案没有恢复。
- **来源初值不是预测**：原生增长、调整后利润率及行业资本倍率可编辑，用户覆盖优先。4,743家原生输入缺未来研发税务路径、1,960家含资本释放、4,973家需终值资本过渡依据；这是原生基线经济限制，不是新增源缺项，也不套用为公司研究的最新统计。来源见[初值审阅](history/assumption-sources-20261020.md)和[现金流闭合](history/cashflow-bridge-20261020.md)。
- **公司研究**：证据→经营判断／反证→完整年度条件→同版原生API→报告。已有原生默认加经营文字不算公司故事；历史均值／周期观察展开也不自动认证经济合理。当前研究沿固定500家队列读取实际报告版本，历史冻结条件不作当前主结论或目标价。要求及历史验收见[公司研究契约](valuation/company-research-coverage.md)和[研究记录](history/company-story-recoverage-20261021.md)。
- **风险参考修订**：10月23日17个值修订及1项用途纠偏，10月25日先六家业务对齐，再处理36项风险输入与4项混业用途。后轮36个值11升25降，其余5,187行及前轮六家结果保持。年度经营、税、研发、净投入及股权桥不变，初始／稳态WACC和ROIC关系联动，不能全称纯折现影响。扫描3,399套、重点审阅45项，不代表其余公司均已通过经济审核。规则及实际结果见[参考适用性](valuation/reference-applicability.md)和[扩展验收](history/reference-scope-corrections-20261025.md)。
- **保留的限制**：短历史研发、上年同期及当期整期源记录缺失按本次报告期统计；不把原包未收录直接认定为公司未披露，不补零或缩短寿命。混业价值权重、利润／资本同范围、周期／亏损恢复、有限权利及融资缺口分别审阅。金融专项、多市场、退市链、新分类关联、历史不足估计与扩大早年回测暂缓。

## 下一步优先级

公开计算已执行[服务预算](valuation/data-contract.md#公开计算服务预算)及会话回收；CIQ缺项／期间和多分部风险覆盖BUG已按原R1–R3关闭，见[修复验收](history/production-major-fixes-20261027.md)。原生经营公式及默认选择未改，不以测试通过认证经济假设；其余维护问题见[未闭合清单](review-minor-backlog.md)。下一轮回到下列产品主线。

个股财务栏目已按[契约](stock-page-spec.md)交付既有8080，查询不计算估值、不读主库。全范围ASGI验收通过；20股HTTP样本p95约10毫秒，最终空缓存限速桌面样本p95约2.46秒。源库、原生SQLite及六个旧接口保持，细节和测量边界见[首版验收](history/stock-pages-20261025.md)。后续数据维护分别刷新原生估值与个股阅读投影，不安装定时调度。

1. **公司研究质量**。优先检验固定池内的报告能否让读者看懂公司如何赚钱、增长要付出什么代价、哪些证据会推翻估值。扩张决定价值时，查[过去类似投资的结果](../skills/alphalake-valuation/references/business.md#核对一笔过去的投资)。按[原观察期复核](guides/research-feedback.md)兑现程度与修订依据，不用覆盖率或出值数量衡量质量。历史不足、输入扩展与经济参数自动选择仍遵循冻结约定。单股和批次定稿前可[对照两套经营初稿](../skills/alphalake-valuation/references/delivery-and-explanation.md#经营判断与每股差额)，核对补交、资金回收和终值现值差额。正式选股摘要仍只展示既有情景类型。
2. **日常数据完整性**。沿[只读健康检查](guides/system-delivery.md#只读健康检查)复核数据、参考和消费版本。对照来源收据区分上游延迟、缺项和网页未刷新。
3. **同步与交付**。按实际缺口手工刷新，宏观正文按证据独立发布。选股按已登记故事构建，缺项和诊断不作为主估值。可按[故事持续复核](valuation/valuation-results-page-spec.md#已登记故事的持续复核)核对原条件、单利率敏感性、人民币债务成本与终值联动、期后分派条款和逐笔股本变动。按公司列首要任务及并存问题。显式生成[分级候选](valuation/valuation-results-page-spec.md#融资更新与分级)，经验收后切换，B 级仅用于参考价差筛选，不改原经营判断。

## 操作、验证与留存

操作从[文档索引](README.md)进入：[同步与发布](guides/system-delivery.md)、[公司估值](guides/company-valuation-entry.md)、[研究登记](guides/research-delivery.md)、[workspace布局](guides/workspace-layout.md)。Agent分别用[数据维护](../skills/alphalake/SKILL.md)、[研究估值](../skills/alphalake-valuation/SKILL.md)与[独立DCF](../skills/alphalake-dcf/SKILL.md)，后者只复用数据。

历史全范围研究已核验真实API、完整5,227行、前版关系及附件。固定500家首轮沿逐公司审阅和桌面／手机验收交付，最终集中核对全部登记、附件哈希及既有年度计算路径，再验收主总览／诊断的500行分页和网页后切换默认；收据由当前覆盖总览引用。中国移动早期冻结前工作稿原件未完整保留，原哈希及证据缺口明确保留；条件、判断、来源和已登记附件一致，不宣称全部原稿可恢复。本轮未修改估值引擎、生产默认或源快照，未执行独立DCF或重新验证预测准确性，也未重跑代码全局测试。历史默认回归数量属于当时提交；实际执行范围沿[测试约定](guides/testing.md)，大任务串行隔离至1GiB。网页性能及跨发布资源保留见[性能验收](history/web-delivery-performance-20261021.md)，不在状态页复制旧测试日志。

本轮整理、删除清单、实际释放及复验范围见[项目清理](history/project-cleanup-20261025.md)。源归档、正式报告及其登记附件保留；已退役的中间候选不能继续按原路径使用，恢复方式及不可重放范围以收据为准。更早阶段见[历史索引](history/README.md)，冻结研究按原提交复验。
