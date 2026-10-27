# 历史设计、研究与验收

这些文档保留已完成的迁移、样本审计、边界、失败和发布证据；文中命令与“当前”状态属于当时版本。日常使用从[文档索引](../README.md)进入，最新结果见[项目状态](../implementation-status.md)。

2026-09-29整理：解释性Markdown按主题归档，机器收据和冻结研究/测试资料未改字节。旧路径可用`git show c9e6070:docs/文件名.md`查看；本目录保留原文件名以便定位。归档不代表所有历史方法仍获批准，也不意味着删除了未闭合问题。

## 最近主线证据

- [2026-10-27三项生产Review BUG](production-major-fixes-20261027.md)：公开资源预算／会话回收、CIQ零值及期间、完整分部风险，Python full及实际8080前后验收。
- [2026-10-25个股财务阅读](stock-pages-20261025.md)：完整证券范围、季度／累计／TTM、只读API与八组图、紧凑投影、等值检查和限速性能验收。
- [2026-10-25项目盘点与清理](project-cleanup-20261025.md)：状态及旧融合说明整合、10个研究叶子CLI退役、224份重复候选清理及附件去重，释放2.634GiB并验证现行数据／网页保持。
- [2026-10-25其余风险参考修订](reference-scope-corrections-20261025.md)：扫描3,399套研究、实审45项；36个风险值及4项用途更新，完整5,227行发布、42份报告／160图及CSV核验。
- [2026-10-25业务风险参考对齐](business-risk-alignment-20261025.md)：汽车零部件、燃气分销和有线网络六家公司显式修订；全5,227行仅六行变化，经营路径保持，失败恢复与真实网页验收。
- [2026-10-23估值异常检查与风险参考修订](valuation-anomaly-corrections-20261023.md)：3,399份模型检查、17个条件值修订及1项用途纠偏，完整5,227行原子发布，其余5,209行不变。
- [2026-10-23手工数据刷新](data-maintenance-20261023.md)：预告新增六家公司、16条观测及离线重放；财务占位包拒绝与独立来源状态。
- [2026-10-21公司故事重建与输入纠偏](company-story-recoverage-20261021.md)：72家实际研究、44套公司条件；完整5,227家仍未研究完成，原生基线不再计作故事交付。
- [2026-10-21网页加载与跨版本发布](web-delivery-performance-20261021.md)：入口拆分、文本压缩、旧资源保留，限速研究首页7.07→1.38秒及完整数据不变核验。
- [2026-10-21选股结果表](screen-delivery-20261021.md)：冻结研究摘要、完整5,227行实际HTTP对账、范围筛选、毫秒级查询及桌面／手机验收。
- [2026-10-21覆盖总览与单行表格](screen-overviews-20261021.md)：8份总览、13个独立批次，估值及分层价差、历史显式转换与28,975条实际HTTP对账。
- [2026-10-21研究目录性能修复](research-catalog-performance-20261021.md)：同5,773份登记，常规首页65—118毫秒、搜索45—47毫秒，完整目录响应与失效边界核验。
- [2026-10-21全部沪深公司初次覆盖](all-company-initial-coverage-20261021.md)：5,227家公司页、4,974个原生条件值、19,896图、完整状态与真实网页验收。
- [2026-10-21个股缺项与完整财务发布](partial-financial-publication-20261021.md)：按规范ID保留个股、完整5,227家验收切换及同截止重放。
- [2026-10-21项目文档与研究整理](project-cleanup-20261021.md)：当前说明收敛、39组冻结研究导航、过期响应退役及引用核验。
- [冻结研究索引](../../valuation/research/README.md)：仍用回归证据、已结束方法试验与历史数据分开阅读。

- [2026-10-21宏观到投资研究](macro-investment-20261021.md)：发布变化比较、六条传导链、11组图表、52处引用与研究双向入口。

- [2026-10-21宏观概览及历史阅读](macro-pages-20261021.md)：主库只读导出、点评证据绑定、七组图表、不可变历史期次及实际网页验收。

- [2026-10-21官方宏观接入](macro-data-20261021.md)：官方17组、版本化系列／观测、主库升级及财务不变核验。

- [2026-10-20新增520家独立初次覆盖](initial-coverage-520-20261020.md)：行业代表性名单、公司经营资料、2,600图、条件重放及只读研究链接修复。

- [2026-10-20全范围条件估值与经营故事](all-market-valuation-20261020.md)：完整发布范围、故事条件与基线并列，原文及正式交付在workspace。

- [2026-10-17项目盘点与五项改进收口](project-audit-closeout-20261017.md)。

- [2026-10-17整合前状态汇总](implementation-status-before-consolidation-20261017.md)：多个历史时点与旧阶段结论，不作当前状态。
- [2026-10-17产品范围准入](product-scope-v13-20261017.md)、[预告期间及离线解释](guidance-period-v3-20261017.md)。

- [Statistics与Valuation原课中文讲义、测验及KB发布](kb-statistics-valuation-20261013.md)

- [业绩预告宽表、真实分页修复及主库入库](earnings-guidance-ingest-20261009.md)

- [沪深300经营材料、故事修订及条件估值](csi300-company-narratives-20261008.md)
- [沪深300前版故事、显式条件及完整价差表](csi300-narrative-valuation-20261007.md)
- [故事输入链路、真实API与修订核验](narrative-valuation-delivery-20261007.md)
- [周期资本宽行核算、历史来源缺项归因及映射补链](cyclical-capital-inputs-20261006.md)
- [周期行业框架、全发布范围及资本组成边界](cyclical-framework-delivery-20261006.md)
- [周期七公司显式条件与源证据](cyclical-validation-20261006.md)

- [全量沪深数据、原生API与现有网页发布](full-data-publication-20261005.md)

- [有来源的可编辑初值、稳态覆盖及Excel会话快照](source-defaults-20261005.md)

- [LTM用途、同窗同比及页面/Excel实际基期](ltm-usage-audit-20261005.md)
- [研发预测税基桥、具名条件及同输入影响](research-tax-bridge-20261004.md)
- [测试耗时审核、历史研究清理与全局分层](test-suite-audit-20261003.md)
- [9月30日后端测试优化基线](backend-test-performance-20260930.md)

- [已撤销的两公司账面接通政策](valuation-book-proxies.md)（仅历史依据；当前统一标准输入）

- [近期债务、计息范围及资本倍率采用决策](capital-scope-review-20260929.md)

- [公司与行业资本核对、债务源零发布](native-capital-proxy-review.md)
- [资本效率过渡](native-capital-transition.md)
- [EBIT与投资范围审计](ebit-investment-scope-audit.md)
- [原生系统交付与恢复验收](system-delivery-20260927.md)
- [财务存储切换](financial-storage-cutover-20260925.md)

- [10月14日日常刷新及昨日预告观察](data-maintenance-20261014.md)

## 按文件名查阅

- [全 A 股条件估值自动化验收（2026-09-10）](a-share-automation-acceptance-20260910.md)
- [真实财务样本可重复验收](acceptance-20260905.md)
- [安克估值假设重新调研（2026-09-07）](anker-assumptions-research-20260907.md)
- [安克标准现金历史与首年估值交叉检查](anker-cash-bridge-20260911.md)
- [安克修正假设的生产重算（2026-09-09）](anker-recalculation-20260909.md)
- [安克创新验证性估值（2026-09-06）](anker-validation-valuation-20260906.md)
- [安克创新估值财务输入（2026-09-06）](anker-valuation-20260906.md)
- [最后两项资产输入：精确数据边界与代理决策](asset-closure-decision-20260926.md)
- [估值假设审核：独立历史与调整后行业参考](assumption-evidence-inputs.md)
- [A 股自动化估值](automated-valuation.md)
- [全球行业 Beta 与人民币国债收益率同步](beta-yield-sync.md)
- [北交所2025年股票代码切换来源](bse-code-transitions.md)
- [六项余额历史供给](capital-balance-history.md)
- [资本效率来源与单因素估值对照](capital-efficiency-counterfactual-20260911.md)
- [历史资本分量物化与发布](capital-history-performance.md)
- [安克现金历史主库发布](cash-main-publication-20260911.md)
- [现金流量调节字段审核与官方目录交叉核对](cashflow-reconciliation-review-20260919.md)
- [公司输入与自动重估：三项交付核对](company-input-delivery-20260917.md)
- [统一公司估值入口](company-valuation-entry.md)
- [当前契约与兼容清理](compatibility-cleanup-20260919.md)
- [数据库结构改进生产发布](core-main-publication-20260918.md)
- [core 身份域与风险参考拆分](core-risk-migration.md)
- [真实更正案例：证据缺口与保留基线](correction-evidence-20260905.md)
- [国家风险参考数据同步](country-risk-sync.md)
- [合成评级利差与借款成本桥接](credit-spread-sync.md)
- [达摩达兰方法核对：净再投资与终值](damodaran-method-audit-20260911.md)
- [AlphaLake 设计](design-v0.md)
- [处置长期资产现金正式发布（2026-09-18）](disposal-main-publication-20260918.md)
- [安克历史损益与一季度收入主库发布](earnings-main-publication-20260911.md)
- [财务存储与导出重设计：实测问题、目标与实施规格](financial-storage-redesign-20260925.md)
- [一年期利润校准政策](forecast-calibration.md)
- [全字段财务物化的内存修复](fundamental-memory-20260919.md)
- [港元兑人民币中间价](fx-sync.md)
- [历史债务源零核对](historical-debt-zero-review.md)
- [历史研发队列：补披露关联，不另建数值源](historical-research-disclosure.md)
- [历史实现与验收记录（整理前留存）](implementation-history-20260927.md)
- [市场权益权重到 WACC](market-wacc.md)
- [财务物化内存优化](materialization-memory.md)
- [贵州茅台假设复核与研究重算（2026-09-07）](moutai-assumptions-review-20260907.md)
- [茅台金融兼营口径：TDX可计算分量与估值边界](moutai-financial-scope-20260926.md)
- [贵州茅台回溯验证性估值（2026-09-06）](moutai-validation-valuation-20260906.md)
- [自动选择条件估值假设](native-assumption-selection.md)
- [原生估值的折旧与非现金营运资本口径](native-capital-definition.md)
- [原生估值的人民币政策与经营候选](native-cny-policy.md)
- [原生估值缺口基线](native-coverage.md)
- [聚焦当前预测的经济一致性](native-current-economic-checks.md)
- [增长持续期与条件估值（2026-09-28）](native-growth-persistence.md)
- [原生网页输入与政策审计](native-input-policy-audit.md)
- [原生经营候选的经济输入审阅](native-policy-economic-review.md)
- [原生参考输入：接入核对与ERP纠错](native-reference-bridge-20260927.md)
- [历史研发队列与完整利润行解耦](native-research-cohort-bridge.md)
- [原生缺口的来源核对与补链](native-source-audit.md)
- [跨公司可重复的条件估值方法](native-uniform-scenarios.md)
- [归母权益历史映射与资本输入](parent-equity-history.md)
- [两家公司已审核资产发布（2026-09-18）](reviewed-main-publication-20260918.md)
- [历史v2定制网页验收（2026-09-22，现已撤除该估值旁路）](sqlite-web-20260922.md)
- [财务消费分层收口核查（2026-09-18）](standard-fields-consumption-audit-20260918.md)
- [通用财务字段正式发布（2026-09-18）](standard-fields-publication-20260918.md)
- [标准供给扩展：下一批40家](supply-expansion-next.md)
- [标准数据供给扩展：20家串行验收](supply-expansion.md)
- [标准供给扩展：跨代码区间40家](supply-policy-expansion.md)
- [TDX现金与投资推导：账面小计和估值范围分开](tdx-asset-derivation-20260926.md)
- [TDX 财务全量源目录与解析](tdx-financial-catalog-20260919.md)
- [portfolio 财务字段词典核对](tdx-portfolio-reference-20260919.md)
- [TDX完整目录复核与补充标准指标](tdx-supplementary-fields-20260925.md)
- [100家公司市值补齐与原生估值验收](valuation-100-market-20260926.md)
- [多股类公司使用A股市值代理](valuation-a-share-market-proxy-20260927.md)
- [估值准确度推进与预测复验](valuation-accuracy.md)
- [Investment Valuation Agent 数据需求匹配调研](valuation-agent-data-fit-20260906.md)
- [已知资产组成允许用于条件估值](valuation-asset-proxy-20260926.md)
- [估值运行比较](valuation-comparison.md)
- [估值财务取值链路审计](valuation-data-path-audit-20260919.md)
- [安克原生SQLite缺项逐格追踪](valuation-export-gaps-20260925.md)
- [估值字段补齐：三个样本验收](valuation-field-completion-20260926.md)
- [原生估值数据门槛](valuation-input-gates-20260925.md)
- [原生估值字段契约与数据阻断](valuation-native-data-contract-20260924.md)
- [Investment_Valuation_Agent 原生数据适配：偏差审计与修正规格](valuation-native-integration-spec-20260924.md)
- [上市前研发：招股披露关联与TDX数值补链](valuation-prelisting-rd-20260927.md)
- [估值行情窗口同步](valuation-quote-window.md)
- [估值用未复权行情观测](valuation-quotes.md)
- [原生数据重新接入：已有值、派生值与尚未闭合范围](valuation-reconnect-20260926.md)
- [94家研发历史断链修复与原生估值复验](valuation-rnd94-filing-repair-20260926.md)
- [历史估值查询](valuation-run-query.md)
- [估值价值来自哪些预测期间](value-horizon-attribution-20260911.md)
- [市场 WACC 剩余缺口复核（2026-09-09）](wacc-gap-review-20260909.md)
- [固定参考版本到 WACC／估值桥接](wacc-valuation-bridge.md)
- [工作目录与缓存约定](workspace-layout-20260925.md)
- [零增长两批留出的共同期限复核](zero-growth-common-windows-20260911.md)
- [零增长研究到显式估值对照](zero-growth-valuation-20260911.md)
