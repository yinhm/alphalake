# 当前项目状态

产品主线是**沪深非金融企业的自动化条件估值**。TDX → DuckDB标准事实／参考 → SQLite消费快照 → valuation网页／API。沿用8080和手工刷新，独立生产部署目标待明确。

**数据接入与计算链已接通，经济假设仍是主要缺口。** 模型可计算、研究条件已交付、公司依据充分和预测准确分别判断。官方参考、公式复算或贴近股价都不能认证估值准确。

业务证券代码统一使用六位代码加 `.SH` 或 `.SZ`、五位代码加 `.HK`，如 `688099.SH`、`300866.SZ`、`00700.HK`。保留前导零。API、研究名单、财务导出、选股与持仓共用该格式。数据源标识、交易所字段和已签名的原始附件保留原值。旧研究验签后再转换阅读内容，旧个股深链接需更新。

默认首页为个股（`/stock`），估值输入表位于 `/input`。全站共用单行顶部导航，窄屏保留六个栏目文字，估值工作表及已配置的数据源管理入口位于右侧菜单。六个栏目的普通列表遵循[全站 UI 规范](ui-spec.md)，分屏时按容器宽度调整列或分组展示，保留详情入口。网页统一使用[三份 SQLite](decisions/027-application-storage.md)。估值、Stock 两份快照独立发布，研究登记和文本、Screen、KB、宏观期次及显式估值运行共用 `workspace/alphalake.sqlite`。二进制附件只登记元数据。[私有组合页](portfolio-design.md)支持 HTTPS 远程和本机访问，独立密钥首次解锁，同一浏览器可保持登录 30 天。每个账户只属于一个组合，可更名、确认内地或香港开户地区和停用。持有渠道由账户地区和证券市场匹配，沪深股票和场内基金分别按股和份录入券商摊薄单价，场内基金和研究池外获批沪深股票分别追踪日线与公司行动，分红单列实扣税额和费用。会话摘要、账户确认、交易流水与观察线存入用户库。选股默认打开[我的自选](valuation/valuation-results-page-spec.md)，沪深、港股、基金混排，分组和备注由用户维护，与组合及估值覆盖批次独立。用户库 v12 按篇无损压缩研究正文，保存当前持仓和分币现金，历史按日回放。编辑持仓与现金直接保存，按已录入余额计价。开始记账后手工余额仅用于对账。组合各栏目可直达，日期切换只读重放。支持个股档案、两地全收益基准、分派核对、决策后损益、穿透经营和独立多配置模拟。支持持仓目标、决策档案、收益归因、回撤、相关性、压力亏损贡献及持仓经营与估值对照。[组合体检](../skills/alphalake-portfolio/SKILL.md)在所有者本机留存私有报告。

六个 Skill 各自携带方法和模板，安装见[项目入口](../README.md)。取证、核算、批次检查及交付通过 `./alphalake` 的具名命令调用既有程序，保留参数、输出和退出码。`research doctor` 只检查环境与文件存在性，`base_ready` 表示 Python 版本、Pydantic 和命令文件齐备。仍须按任务检查可选包、快照与实际运行收据。

单公司 [alphalake-valuation](../skills/alphalake-valuation/SKILL.md) 让读者判断生意质量、可信的经营前景和对应的每股价值。可只研究经营、解释旧结果，或交付[首次覆盖](../skills/alphalake-valuation/assets/report-template.md)与[季度更新](../skills/alphalake-valuation/assets/quarterly-update.md)。首覆正文按七张标准表展示经营与估值，季报更新对照原判断，图表优先呈现关键变化，详见[交付规范](guides/research-delivery.md#完整公司研究与图表)。

- 先[冻结共同事实](guides/research-delivery.md#原文定位与版本核对)，作者用能区分竞争性解释的证据[形成独立判断](../skills/alphalake-valuation/references/business.md#形成独立判断)。把收益追到公司留利，以同阶段旧事件和外部对照限制预测，明示主故事的取舍。独立对照先保存两份全文再对读。更新时分别核对结果是否兑现、原来的解释是否成立。
- 用[年度条件](../skills/alphalake-valuation/references/assumptions.md)表达经营判断，核对现金、终值和每股结果。首覆和批次复核[倒算关键经营要求](../skills/alphalake-valuation/references/assumptions.md#从预测倒算经营要求)，核查其余业务须改善多少、同批成交的利润与回款。季更分开旧预测尚需兑现的金额和新滚动年的判断。登记前后均可用 `research contrast --returns` [核对末段与稳态](../skills/alphalake-valuation/references/steady-state.md)，区分增长限幅、利润变化、投入切换和过渡现金税。两案与替换候选可[拆分终值差额](../skills/alphalake-valuation/references/delivery-and-explanation.md#经营判断与每股差额)，区分期末规模、首步增长、正常盈利和新增投资溢价。逐年 [cash_sources](../skills/alphalake-valuation/references/forecast-checks.md#让增长利润和投入服从同一件事) 同时从利润和投入中扣回净研发，沿用原现金税，无显式研发路径时留空。用 `--budget` [复核经营资产与独立稳态预算](../skills/alphalake-valuation/references/forecast-checks.md#复算预算底稿)。工具不能认定维持性支出、优势期限或自动采纳新预测。
- 依据[后续披露](guides/research-feedback.md#正式披露跟踪)复核原判断和观察清单。替换正式估值前[重放两套输入并核对证据](guides/research-delivery.md#替换正式估值)。[选股页](valuation/valuation-results-page-spec.md)区分原文研究、已计算、故事主值与可比较价差，保留未计算公司的研究链接。

多家公司逐家研究由独立的[批次研究Skill](../skills/alphalake-coverage/SKILL.md)编排，委派多个子Agent使用单公司Skill，冻结范围并协调重型计算、断点续作和汇总交付；研究可并行，重型数据／计算仍串行隔离。查询进度或比较已有结果只读。每次交接按[批次验收命令](../skills/alphalake-coverage/references/execution.md#批次验收命令)核对冻结名单、待办队列、个股收据及汇总版本。命令本身不调度，执行中的父 Agent 负责继续派发和复核。取消后须明确指定批次才能恢复。不自动更新选股默认或重估已交报告。

市场季度财报综述使用独立的[季度回顾Skill](../skills/alphalake-quarterly-review/SKILL.md)：已有TDX标准宽行和申万父链只读导出，复用Stock的累计／单季／TTM转换，准备同公司增长、行业贡献、杜邦及现金统计，由Agent完成解释与图文核验。报告以`quarterly_review`进入研究筛选与详情；样稿逐页/33图拆解、统计契约和打印模板随Skill维护。不新增来源、修改公司故事或估值引擎；缺一致预期、研究分组等模块分别说明，不声称逐项复现Wind。

**公司研究固定 500 家，核心 400 家、拓展 100 家，另 100 家备选。** 正式名单和选样依据读 `workspace/derived/coverage-universe/current.json`，当前研究版本读 `alphalake.sqlite` 的 `screen_selection`。首轮台账记录当时进展。池外旧报告与全市场故事批次已退役，跨公司审计和市场综述按用途保留。研究范围不改变沪深财务、行情和个股页面的范围。

## 当前发布与范围

| 项目 | 实际状态 | 限制 |
|---|---|---|
| 财务数据范围 | 5,227 家沪深证券 | 北交所默认不纳入，固定 100 家仅作回归样本 |
| 已分类非金融 | 4,989家；另有金融120家范围外、分类待定118家 | 准入按本次财报期读取原生发布收据，不缩分母 |
| 原生API | 全范围验收并保留可计算、缺财务、缺参考、范围待审及范围外状态；当前数量见发布收据 | 财务齐备与模型准入分别统计，不把上一基期成功数作为新季度门槛 |
| 主DuckDB | `workspace/alphalake.duckdb`，schema69；355标准字段、TDX 500个映射区间、富途39个映射项；体积及财务值数量见财务维护收据 | 无源BLOB／源字段长表；[估值明细 v3](valuation/data-contract.md) 与 SQLite 财务投影独立于归档；三表源位置280/283，余三处为期间／金融同名语义边界 |
| 未复权日线 | 日常历史行情、股本、公司行动与复权按自选显式同步，港股按需取已批准子集，沪深专业财务仍全量。历史和[估值窗口](guides/valuation-quote-window.md)共用 `market.ohlcv_daily`，每证券每日唯一。批量取续传边界，支持离线重排 | 只有历史同步覆盖的日期参与续传和复权，估值另核收盘及取得时点 |
| 网页SQLite | `workspace/valuation.sqlite`，v13、参考v4；财报期、体积及实际范围见发布收据 | 年度／季度宽表及TTM只交付消费投影；股本基期与报价日分别保留 |
| 个股财务阅读 | `/stock`及个股页覆盖5,227只；48源字段、独立只读投影；报告行及缺源状态见个股收据 | 实际报告期因公司可得记录而异；8项概览、8组趋势、核心三表，12／20／40季及10年度；有数据不等于所有字段齐全或可估值 |
| 公司研究 | 固定池每家公司都有独立报告，前版和修订按证券关联 | 交付、可计算和结论可采纳分别统计，保留缺项与未计算公司 |
| 选股页面 | `/screen` 默认读取[固定池公司故事索引](valuation/valuation-results-page-spec.md)，历史批次以登记为准 | 逐只核对名单，区分公司条件、原生基线与诊断。旧报价不作当前价差，查询不重估 |
| 研究平台 | `/research` 按登记展示报告、模型、图表与历史版本 | 同一公司的多次修订、总览和专题不增加覆盖公司数 |
| 知识库 | `/knowledge`，公司财务与价值投资自学体系、五门中文课程、估值七课及研究实练 | 发布版与数量查 `/api/knowledge/index`，仅读会话已有结果 |
| 宏观阅读 | `/macro`、历史与固定期次，期次读用户库 `macro_publication` | 点评逐项绑定原始观测；网页不读主库、不改估值参数 |

个股缺数、无价或源标识关闭不阻断其他证券发布，保留该股、旧有效数据及缺项。同截止重放不替换网页，见[发布验收](history/partial-financial-publication-20261021.md)。

## 数据时点与新鲜度

采集、标准物化及网页发布分别核验。财报期、股本基期、信息截止和来源取得分别读取当前收据；旧缓存或现行网页基期不证明上游未更新。财务刷新不等于刷新行情、参考或研究条件。例行数量和新鲜度读实时收据，本页不维护逐日镜像：

- 原生发布：`workspace/derived/system-delivery/valuation.sqlite.delivery.json`及其引用的`run.json`，区分信息截止、来源失败／缓存回退、行情日期及参考版本。
- 财务维护：`workspace/derived/financial-maintenance/current.json`所指运行，核对本次源包版本、标准事实变化及各发布域结果；执行中的任务读同目录`active.json`，不能当作已发布。
- [整库压实](guides/financial-storage-redesign-20260925.md)已在1 GiB服务内完成全库复制与摘要核对，副本更大时保留原候选。与日常物化、消费发布分别验收。
- 个股阅读：`workspace/derived/stock/current.json`、`coverage.json`及`api-validation.json`；主库变更须经独立投影发布后才进入Stock。
- [通达信数据源](guides/tdx-failover.md)使用上游 v2.3.0，已撤销 v1 本地补丁。沪深行情、申万和专业财务沿用既有入口。港股仅做上游只读验证。
- [理杏仁](guides/lixinger.md)仅留早期测试查询工具。当前无生产 API，不作为同步、校验或回退来源。
- [富途 REST](guides/futu.md)完整同步固定100只，组合行情模式另含经批准的增补港股，支持可用额度检查、续采、同日归档复验。证券、追踪分组、日线、公司行动、复权区间和原币财务宽表复用[跨市场模型](decisions/026-cross-market-facts.md)。组合基本面按需读取港股普通报表和发行股数，提供购建支出、净债务及税后经营资本回报代理，跨市场按人民币合计，财务来源和期间分列。按清单和来源查询 `market.tracking_status`，不进入沪深研究池、估值或交易。
- [沪深与港股组合](portfolio-market-data-spec.md)按沪深、香港市场和南向服务分别查日历。已接入公开的沪深300、恒生指数日线和样本内 A/H 发行人关联。持仓视图按所选日取最近有效收盘，漏开市日时标记估算和真实报价日，收益序列保留缺口。沿用外管局港元、美元中间价和富途现金分派补证。组合汇率缺同日值取此前最近值并返回报价日及间隔。沪深和港股按名单分别刷新派息。支持同日多笔分派、金额精度核对和港股异币关联，复权与派息金额分列。港股登记日仅采用已核对的公告。组合页已接通两地持仓、两币现金折算、发行人汇总、观察线与压力试算、与前一自然日的资产差额和研究复核。账户可由收盘余额或空账开始记账，支持买卖、实收分红、出入金、转仓、现金划转、换汇、成本盈亏与快照对账。按日计算人民币净值、TWR 和 XIRR，对照沪深300与人民币折算恒指。公告不自动认定实收，批量接口仅接收标准流水，未连接券商或下单。已提供[实盘对照与目标模拟](portfolio-design.md#8-组合对照与目标模拟)、差额归因、持仓档案、分派日历、回撤来源和滚动分析。
- 财务历史：普通官方一致定义扩至2015年，已接通批量补源、旧值比较、压实及主库／双SQLite发布；零值与语义限制保留。实际期间、失败包、冲突及网页验收见`workspace/derived/financial-history-fill/current.json`所指运行，不将历史跨度等同于逐期齐全。专业财务沿获批计算服务器同步，节点与文件预算见[连接规则](guides/tdx-failover.md)；新缓存不等于主库或网页更新，旧包与新清单的版本差异须分别核验。十年度／四十季度是显示窗口，上市前／缺源仍留空，不是估值门槛。
- 历史补齐与资源验收：共享运行血缘及历史映射重建保留在`workspace/derived/financial-history-20261028/`，补包、压实与协调发布收据沿上述当前运行查询；保留来源失败、旧值逐项比较及文件整理结果。这些是数据能力验收，不是新增公司研究。

## 估值能力与经济边界

- **已实现**：累计三项直接形成TTM、原生网页／API、具名条件、显式年度经营路径、研发税务、债务／转债索偿、现金流审阅、运行追踪与比较。架构及全部引擎改动见[台账](valuation/engine-change-ledger.md)，实际输入转换见[数据契约](valuation/data-contract.md)。
- **引擎冻结**：仅允许有复现／回归的明确BUG修复。10月20日的16项已修BUG见[计算审计](valuation/calculation-audit.md)和[验收](history/valuation-calculation-fixes-20261020.md)。新方法、默认算法、输入扩展及经济参数自动选择器均按[TODO](../valuation/TODO.md)延期／审批；期权新方案没有恢复。
- **来源初值** 仅作可编辑的起点。未来研发税务、资本释放和终值过渡需公司证据。历史测算见[初值审阅](history/assumption-sources-20261020.md)和[现金流闭合](history/cashflow-bridge-20261020.md)。
- **公司研究**：证据→经营判断／反证→完整年度条件→同版原生API→报告。已有原生默认加经营文字不算公司故事；历史均值／周期观察展开也不自动认证经济合理。当前研究沿固定500家队列读取实际报告版本，历史冻结条件不作当前主结论或目标价。要求及历史验收见[公司研究契约](valuation/company-research-coverage.md)和[研究记录](history/company-story-recoverage-20261021.md)。
- **风险参考** 逐项核对业务范围和[参考适用性](valuation/reference-applicability.md)。联动改变 WACC、ROIC 与终值必要投入时，不能把全部差额归为折现影响。见[历史验收](history/reference-scope-corrections-20261025.md)。
- **保留的限制**：短历史研发、上年同期及当期整期源记录缺失按本次报告期统计；不把原包未收录直接认定为公司未披露，不补零或缩短寿命。混业价值权重、利润／资本同范围、周期／亏损恢复、有限权利及融资缺口分别审阅。金融专项、多市场、退市链、新分类关联、历史不足估计与扩大早年回测暂缓。

## 下一步优先级

1. **公司研究质量**。优先检验固定池内的报告能否让读者看懂公司如何赚钱、增长要付出什么代价、哪些证据会推翻估值。扩张决定价值时，查[过去类似投资的结果](../skills/alphalake-valuation/references/business.md#核对一笔过去的投资)。按[原观察期复核](guides/research-feedback.md)兑现程度与修订依据，不用覆盖率或出值数量衡量质量。历史不足、输入扩展与经济参数自动选择仍遵循冻结约定。单股和批次定稿前可[对照两套经营初稿](../skills/alphalake-valuation/references/delivery-and-explanation.md#经营判断与每股差额)，核对补交、资金回收和终值现值差额。正式选股摘要仍只展示既有情景类型。
2. **日常数据完整性**。沿[只读健康检查](guides/system-delivery.md#只读健康检查)复核数据、参考和消费版本。对照来源收据区分上游延迟、缺项和网页未刷新。
3. **同步与交付**。按实际缺口手工刷新，宏观正文按证据独立发布。选股按已登记故事构建，缺项和诊断不作为主估值。可按[故事持续复核](valuation/valuation-results-page-spec.md#已登记故事的持续复核)核对原条件、单利率敏感性、人民币债务成本与终值联动、期后分派条款和逐笔股本变动。按公司列首要任务及并存问题。显式生成[分级候选](valuation/valuation-results-page-spec.md#融资更新与分级)，经验收后切换，B 级仅用于参考价差筛选，不改原经营判断。
4. **投资组合**。补核可持续的全收益指数历史来源、分派权益与派付日覆盖。在完整区间可用前，价格指数只作行情参考。

## 操作、验证与留存

操作从[文档索引](README.md)进入：[同步与发布](guides/system-delivery.md)、[公司估值](guides/company-valuation-entry.md)、[研究登记](guides/research-delivery.md)、[workspace布局](guides/workspace-layout.md)。Agent分别用[数据维护](../skills/alphalake/SKILL.md)、[研究估值](../skills/alphalake-valuation/SKILL.md)与[独立DCF](../skills/alphalake-dcf/SKILL.md)，后者只复用数据。

研究留存按[工作区规则](guides/workspace-layout.md#清理与迁移)执行，退役收据集中在 `workspace/derived/cleanup-audit/`。旧报告和批次能否访问，以现有登记为准。中国移动的早期冻结前工作稿未完整保留，原哈希及证据缺口仍在，不能声称全部原稿可恢复。

测试范围见[测试约定](guides/testing.md)，大任务串行隔离至 1 GiB。历史验收见[索引](history/README.md)、[公开服务修复](history/production-major-fixes-20261027.md)、[个股页面](history/stock-pages-20261025.md)及[网页性能](history/web-delivery-performance-20261021.md)。维护事项见[未闭合清单](review-minor-backlog.md)。
