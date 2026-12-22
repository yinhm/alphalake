---
name: alphalake-valuation
description: 研究沪深非金融公司的生意与经营前景，拆解收入、利润、现金和资本投入的变化，判断竞争优势及增长持续性，并用AlphaLake既有引擎交付有经营依据的条件估值。用于单家公司经营研判、首次覆盖、财报更新及已有估值比较。多家公司逐家交付由 alphalake-coverage 编排。数据刷新用alphalake，独立DCF校验用alphalake-dcf。
---

# AlphaLake 公司研究与估值

更新已有判断先按[研究反馈](../../docs/guides/research-feedback.md)复核到期指标，列原值、实际、误差和处理。未到期列剩余期间兑现要求。缺独立证据的反方意见保留为反例，不据此机械改数。

完整交付应让一个此前不了解公司的读者，读懂**卖什么、卖给谁、如何赚钱、优势与代价、财务是否健康、未来需要兑现什么，以及每股值多少**。不能只交估值接口说明、同比复述或几张论点卡。按用户问题选择工作深度；只问已有结果时不重做整篇研究。

交付两项互相连接的结论：**经营上怎么看这家公司，以及这些判断在什么条件下支持多少价值**。先解释最近业绩的驱动、质量和持续性，再给预测；不能拿一串未来增长率反向充当公司研究。读者即使遮住估值表，也应能判断公司目前在哪些方面变好或变差、为何如此、下一步看什么。

本Skill由AlphaLake改写，研究流程借鉴Anthropic financial-services；来源、版本与取舍见[来源记录](UPSTREAM.md)，许可证见[LICENSE.txt](LICENSE.txt)。不要求另装这些上游Skill或订阅外部终端。

## 从经营证据写到估值

先读[从公开证据提炼公司生意](references/business.md)。标题与正文用陈述句。根据财报、公告和可核实的研报，讲清产品用途、交易方式、利润来源及扩张代价。禁用假想案例和猜测性叙事。经营事实、来源观点、作者判断与未来估值条件分开呈现。先把这段写成可直接刊出的正文，再查模型和交付细则。已看过旧值如实说明。首页给结论和条件值，运行信息留到文末。季度更新只重写发生变化的环节。

开篇集中回答一个会改变预测的经营分歧。先写一句能让读者复述的判断，再用[增量核算与原文复核](references/operating-analysis.md#把经营分歧落到可以核对的增量)区分竞争解释。首页给判断，正文给证据，预测段给兑现条件。不要将已能从本期报告查到的答案列为下期观察项。

写竞争判断前，先核对**谁贡献最多增量、客户案例覆盖了其中哪一段**。两者错位时，用分部增量决定正文重点，案例只说明适用边界。已有同类收入和销量时，把首年增收按历史均价折成所需数量，与历史销量并列，注明条件和不可比处。只有均价、没有检验预测量级时，回到[客户证据](references/industry.md#从客户的决定核到预测量级)补做。

## 选择工作方式

| 用户意图 | 工作范围 | 按需读取 |
| --- | --- | --- |
| 首次研究／完整估值 | 先写经营正文，再完成七步。按所处阶段读右栏，勿一次铺开全部模板 | [研究与论点](references/research-and-thesis.md)、[经营研判](references/operating-analysis.md)、[假设论证](references/assumptions.md)、[交付与解释](references/delivery-and-explanation.md)、[图表](references/charts.md) |
| 竞争优势、护城河与持续期 | 分清客户价值、竞争者复制难度、公司留存收益和新增投资回报。单项研究不强制估值 | [竞争优势](references/competitive-advantage.md)、[产业证据](references/industry.md) |
| 认识公司／研判经营或业绩 | 解释生意、最新业绩驱动、竞争、现金及资本配置，给近端前景和反证；未要求估值时不强行计算DCF | [研究与论点](references/research-and-thesis.md)、[经营研判](references/operating-analysis.md) |
| 解释一个已有结果 | 找到保存的运行，核对原时点及实际输入，回答价值驱动 | [交付与解释](references/delivery-and-explanation.md)；无ID再读[更新与比较](references/updates-and-comparison.md) |
| 深挖增长／利润率／WACC等单项 | 查该项输入、依据、相关约束和反例；仅获授权时计算条件对照 | [假设论证](references/assumptions.md) |
| 新财报／预告／宏观经营证据更新 | 先分析发生了什么、为何变化、是否可持续，再比较论点与条件；没改变输入可只更新判断 | [经营研判](references/operating-analysis.md)、[更新与比较](references/updates-and-comparison.md)、[宏观研究链](references/research-and-thesis.md#宏观证据按经营暴露选取) |
| 两次估值为何不同 | 先比真实输入，再区分事实、预测、折现与股权桥；不凭标签猜原因 | [更新与比较](references/updates-and-comparison.md) |

作为批次作者时，仅处理分配的证券和阶段，向父Agent交回证据、条件、正文及复核结果。共享计算、登记和网页验收由父Agent协调，避免重复工作。

完整任务已获授权时连续完成，不逐阶段重复确认。缺必要身份、文件或用户选择时，只问真正阻塞的问题；同时推进其他独立部分。没有经济依据时保留条件或拒绝，不以询问代替研究，也不伪造确定性。

研究深度取决于问题，而非可调用工具的数量。先定位已有报告／论点和冻结计算，明确本轮是**解释旧条件、提出新研究条件，还是更新已有条件**；把最影响判断的经营分歧写成研究问题。已知数据足以回答就交付，不默认再跑全市场、独立DCF或完整敏感性矩阵。

**全量公司研究不能由原生基线加经营说明代替。** 每家公司先形成有来源的故事、参数选择理由和完整年度条件，再计算；引用原生数值只能标为基线。已有研究须逐项判断继承、修订或失效，不因较新的批处理日期退回默认。历史锚点或周期均值展开的旧路径也须审阅公司依据，不按“有显式路径”自动算研究完成。缺依据保留研究待补状态及可用基线，不以模板、图数或HTTP成功凑完成率。

## 开始前核对

1. 定位仓库：会话已知路径或`ALPHALAKE_ROOT`优先，否则检查当前目录及父目录的`valuation/backend/tools/company_valuation.py`。安装Skill目录不等于仓库目录。读取根`AGENTS.md`、[当前状态](../../docs/implementation-status.md)与[统一入口](../../docs/guides/company-valuation-entry.md)；涉及取数或转换再查[数据契约](../../docs/valuation/data-contract.md)。
2. 默认主库`workspace/alphalake.duckdb`，原生消费`workspace/valuation.sqlite`；从现行发布收据及[数据契约](../../docs/valuation/data-contract.md)确认版本、范围、哈希、报告期、信息截止、收盘日、股本基期与参考版本。分别判断数据能否消费、证据是否够解释假设；全市场的部分缺项不阻断其他公司的研究。未知留空，不能把旧运行说成今日最新。SQLite不是第二事实／审核库，也不是严格历史PIT认证。
3. 复用已确认的Python环境、数据与用户覆盖。原生准备只需合格SQLite与证券，**不普遍要求BatchPolicy**；只有专项／行业入口要求相应政策。准备输入中的`user_explicit`只是基线名，不代表全部由用户提供。
4. 正式报告、论点、模型及最终结果写入`workspace/research/<id>`，不提交项目仓库；按[研究交付契约](../../docs/guides/research-delivery.md)最后登记`research.json`，校验后交付`/research/<id>`链接。临时计算／内部验收留derived，已有冻结运行显式引用；引用规范源文件，不复制PDF。真实批量重放依项目资源规则串行隔离，不随估值请求升级主库、刷新全市场、发布或安装调度。

仅当用户请求多家公司逐家研究时，由[批次研究](../alphalake-coverage/SKILL.md)确定名单和分工。单家公司无需加载整个研究池。

## 决定增长路径前

每次首次覆盖、更新和批次重估都先做[经营日历与可比窗口](references/operating-analysis.md#经营日历与可比窗口)检查，再按[增长与资金需求](references/assumptions.md#增长与资金需求)解释首年增量、中期持续性及对应投入。单季增速不能单独决定年度起点或多年回落速度。已有研究先按[修订复核](references/updates-and-comparison.md#修订复核)说明改判依据，同一财报基期重新撰稿也适用。

## 首次覆盖与季度更新分稿

首次覆盖按[首次覆盖模板](assets/report-template.md)建立可供下一季检验的经营基线。季度更新按[公司季度更新模板](assets/quarterly-update.md)和[版本比较](references/updates-and-comparison.md)交代新增信息、判断及价值变化。组合或市场财报综述另用 alphalake-quarterly-review。两类公司报告都按[成稿复核](references/editorial-review.md)迭代，先查数字和证据，再以读者视角删改，达到对应交付要求再登记。

## 完整研究的七步

1. **冻结起点**：证券身份、数据与方法版本、财务／信息／价格／股本时点；记录准入与缺项，并核对最新已取得的定期报告／预告是否只进了正文还是已进入计算。按[数据与证据核对](references/research-and-thesis.md#先核对数据与证据)区分有效来源、过时结果与真正缺项。已有结果可作为基线，不能把继承初值当已认可预测。
2. **理解生意并拆解业绩**：阅读已有年报、最近正式中／季报及重要更新，沿[经营研判](references/operating-analysis.md)选择符合业务的经营指标，核对分部增量、毛利到经营利润、利润到现金及资本负担。按[产业与竞争研究](references/industry.md)核实一项下游采用或替代方案，拆解公司实际留住的毛利，复核管理层计划进度。证据不足时收窄结论。
3. **给经营判断与可证伪论点**：把[竞争优势与持续期](references/competitive-advantage.md)放在故事中心。用[真实交易对照](references/competitive-proof.md)检验最强的另一种解释，沿[优势接续](references/competitive-advantage.md#追踪优势的消退与接续)核对旧业务流失、新投入、客户采用与净增量，用[扩张代价](references/competitive-advantage.md#从存量优势检验扩张代价)检验新增订单会否替代旧生意、客户为何继续选择以及企业最终能留下多少现金。只展开能改变预测的计算。区分已确认、倾向性判断和仍无法判断的部分；指出何种证据会让自己改变看法，不能只说“存在风险”。
4. **形成成套假设**：先按[经营上行与持续期](references/assumptions.md#经营上行与持续期)审查主条件遗漏的有利证据，与下行风险分别判断。先记录研究条件及采用依据，再计算；用[证据到参数的对应表](references/assumptions.md#从主张落到实际年度输入)写明为什么是这条路径及持续期、替代路径为何不同。联动收入、利润、研发／税务、资本、融资及终值。已看过旧值如实说明，不声称盲选；不得把规则候选称为合理参数自动选择器。
5. **计算并核验**：调用下表既有入口，保存完整请求／响应、运行ID与证据。按[执行与读取](references/delivery-and-explanation.md#执行与读取)核对真实输出位置、状态、拒绝及经济审阅；不在报告或Skill中重写估值公式。数值异常先追踪输入，不因结果难看反向改故事。
6. **把经营研判与估值合成报告**：首页并列经营判断和主条件每股值；正文先把业务及业绩讲透，再说明其如何进入现金流、终值和股权桥。模型表、图及自动拼装报告只是材料，须由研究者完成独立可读的综合正文。通常选4—8幅关键图，优先解释实际经营，再展示预测；数据不足用表或说明原因，不凑图。复用`tools.research_charts`及既有发布入口，按所选稿型、[交付规范](references/delivery-and-explanation.md)和[图表契约](references/charts.md)交付。
7. **保存与修订**：将增长、利润率、投入三项判断各自写成下次可核对的指标，注明期间、来源、推翻条件及影响。修订先原样重放，再分步归因；已有工具按其契约生成ID与修订关系。新证据未改变条件时也可只记录论点变化，不强行重算。见[更新与比较](references/updates-and-comparison.md)。

## 复用现有入口

下表列出入口和关键选项。默认从仓库根目录用 `PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.…` 调用，完整命令见[执行与读取](references/delivery-and-explanation.md#执行与读取)；参数与产物以链接spec及当前`--help`为准，不照抄历史样例。不要为本Skill另写计算器、假设选择器或兼容入口。

| 任务 | 入口与权威说明 |
| --- | --- |
| 筛选已发布估值／发现研究候选 | 所有估值覆盖总览统一到网页`/screen`；总览交付须一并发布当前契约摘要，原生基线、故事及诊断条件分批，不混日期或选优。先`GET /api/valuation-results/datasets`确定批次，再以`GET /api/valuation-results/{dataset_id}`搜索／筛选并读取当前页，沿报告和run ID追溯。[选股契约](../../docs/valuation/valuation-results-page-spec.md)；历史格式显式转换导入，价差沿比较边界，查询不触发重估，未知不当0 |
| 从SQLite准备原生条件、完整显式请求交付 | `tools.evaluate_native_policy --prepare-inputs --ticker …`，可加已确认`--overrides`；已有请求用互斥的`--explicit-input`。[具名交付](../../docs/guides/company-valuation-entry.md#原生具名条件自动交付) |
| 主张／证据到年度故事 | `tools.narrative_valuation prepare/run/verify/compare`；prepare需同版`alphalake-native-coverage-v1`收据。[叙事契约](../../docs/valuation/narrative-valuation-plan.md) |
| 既有专项／行业政策 | `tools.company_valuation`，消费BatchPolicy；检查`alphalake-company-valuation-v1`及selection，不从候选自行选价。[统一入口](../../docs/guides/company-valuation-entry.md#使用) |
| 最新业绩同比拆解 | `tools.operating_bridge SZSE:300866`，用实际证券替换示例。可用重复的 `--peer 证券ID` 做[同业检验](references/operating-analysis.md#同业检验)。用 `--report-id` 检查利润率靠什么兑现、现金最紧在哪一年，见[原模型利润率与投入](references/assumptions.md#检验利润率需要什么经营变化)。先看[单季与累计底稿](references/operating-analysis.md#单季与累计底稿)，再核对改变判断的差额。 |
| 标准经营依据与经济审阅 | `tools.review_operating_evidence`、`tools.review_native_policy`；来源金额元与估值百万元分开。[经营事实](../../docs/guides/company-valuation-entry.md#从标准库取得经营事实依据) |
| 研究图表 | `tools.research_charts --input … --output …`，仅绘制已核对数据和现有引擎输出，写新研究目录；不改事实、参数或页面。[图表输入与交付](references/charts.md) |
| 经营证据与预测约束 | `tools.review_operating_constraints`；保留公司分母，核对单位／期间、分部增长贡献及显式条件；区分历史归因、条件关系和未建立，半年结构不套入TTM。[约束契约](../../docs/valuation/narrative-valuation-plan.md#经营证据到预测约束) |
| [历史盈利与同业差距](references/competitive-advantage.md#核实盈利水平能否持续) | `tools.story_contrast 报告ID --history`，可追加多个 `--peer 同业报告ID`。区分完整财年、TTM 和预测要求。 |
| 竞争优势与资本回报 | `tools.story_contrast 报告ID --returns --base main`，核对[年度整体回报与稳态新增回报](references/competitive-advantage.md#复核模型实际保留的优势)，按[回报差变动](references/competitive-advantage.md#从模型反查经营证据)反查利润、资本周转与折现率。 |
| 同稿经营与风险对照 | `tools.story_contrast 报告ID 对照前缀 --base main`，核对[经营判断与每股差额](references/delivery-and-explanation.md#经营判断与每股差额)，区分已测试和遗漏的风险。 |
| 运行发现／旧政策运行比较 | `tools.list_valuation_runs`、`tools.compare_valuations`；故事与具名交付ID另有命名空间。[更新与比较](references/updates-and-comparison.md) |
| 已有跨公司／周期／资本效率条件 | 只在问题涉及时读取[统一情景](../../docs/valuation/native-uniform-scenarios.md)、[周期框架](../../docs/valuation/cyclical-valuation.md)、[资本效率](../../docs/valuation/capital-efficiency.md)，复用现有工具，保留全部拒绝与条件 |

原生具名交付读`native-conditional-delivery-v2`的`summary_file`；故事读`narrative-valuation-v2`摘要及其报告，再展开实际请求／响应。不将计算成功、`ready`或重放一致当经济认证；`selected_scenario=null`不需要选胜出者。专项入口退出0成功、2业务阻断、1运行失败；其余入口按各自契约读状态，非零仍读JSON和stderr。专项受阻不能偷偷换行业候选，失败不等于估值0。

## 交付前用读者视角检查

- 不依赖旧报告也能说清公司的生意、规模、主要业务贡献、竞争和现金约束；重要数字有期间与来源。管理层讲决策及结果，不堆履历；行业讲公司真正能服务的需求，不把大市场等同收入机会。
- 基本面分析至少解释收入质量、利润可持续性、利润与经营现金差异、研发／资本投入及融资能力。证据不足时写明能确认的变化和缺失的分项，删去无依据的原因。
- 最近一期有可比业绩表及公司特有的驱动解释：谁贡献增量、哪项影响利润、现金与投入有何约束；未披露组成明确留白，不拿预测表代替实际业绩分析。按[经营研判的读者验收](references/operating-analysis.md#交付前的读者验收)检查倾向、反方、持续性及观察指标，而非只检查标题和篇幅。
- 能明确找到每股点值、币种、资本基期、实际条件与输入，以及读者最需要判断的分歧。主条件是研究判断，不是自动选择器、最可能情景或全项目新默认。证据不足仍给已有可计算条件，说明改变哪项证据会改变路径，不隐去数字或包装成当前目标价。
- 图与正文、表格、已保存结果一致，事实／预测分开；每图有一句洞见及来源，历史不足不补零，未计算敏感性不画矩阵。登记后实际打开`/research/<id>`，核对图片、附件与窄屏阅读。

## 不能跨越的边界

- 默认沪深非金融；金融标范围外，多市场及历史不足估计仍延期。现成条件能计算时缺历史单列，不泛称公司无法估值，不扩采早年凑队列。
- 财务／参考、政策代理、研究判断与用户覆盖分层记录；来源初值不是公司预测。用户完整输入优先，显式0不当缺项。事实通过现有数据边界获取，不在取数层按公司覆盖EBIT。
- 标准累计三项可形成TTM，季度缺项不等于TTM缺项；prepared的`quarters_since_10k=0`是关闭重复轮转。公告日期或CNINFO关联缺失不阻断有效当前财务；未知日期不伪造。
- 方法核对达摩达兰原始资料与项目方法契约；Anthropic只提供研究组织借鉴。引擎、默认及新输入接口仍冻结；改进提案记入[valuation TODO](../../valuation/TODO.md)，不从假设生成器绕过。条件研究不自动改网页默认或发布。
- 冻结前核对本公司实际终值增长分支：普通稳定增长不超过同版无风险利率，不用永续覆盖绕上限。研究声明超过上限须明确修订、保留原稿并重新冻结；终值收入和研发费用按同一有效增长展开，不把末个显式年度增速当终值增速。按[跨期一致性复核](references/assumptions.md#跨期一致性复核)检查资金余额、税务、研发队列与权益桥。主稿沿达摩达兰资本化口径，费用明细仅解释调整，不另报一套经济利润或估值。
- 业绩预告仍为独立数据，不写财报／TTM、不取中点当事实、不把净利润等同EBIT。自动预告→故事绑定未实现，不能新增不存在的证据类型；当前可独立引用、解释对论点的影响，数值条件须按现有契约显式给定。
- 经济信息不足时指出缺什么、影响哪项决策，并交付已有条件及限制；不要无止境追PDF、把详细未来资本预算设为所有公司的新门槛，或用贴近股价证明假设正确。
- 日常同步用[alphalake](../alphalake/SKILL.md)；独立、只复用数据的DCF校验用[alphalake-dcf](../alphalake-dcf/SKILL.md)。普通完整研究不强制运行独立模型，也不把原生重放称独立验证。只有Excel为交付目标时再读取可用的xlsx Skill。

## 公司故事索引

固定池单股交付中，拟替代当前选股行且已通过修订复核的计算版本注册 `screen-story`，明确故事主条件或仅诊断，绑定年度请求、结果、复核和运行收据。已有三期原文研究时关联登记 ID 和哈希。确需以未计算状态替换当前行时按契约注册 `screen-pending`。仅供对照的报告不注册这两项声明。按[选股契约](../../docs/valuation/valuation-results-page-spec.md)在交付结束后用独立 1 GiB 服务串行运行 `PYTHONPATH=valuation/backend .venv/bin/python -m tools.valuation_results stories`。保留当前默认，按选股契约用 `tools.story_maintenance --dataset <基础索引ID>` 输出窗口，再以同一 ID 和实核事件生成融资候选。核对全分母、原运行、诊断、报价和逐行变化，获准切换时才激活已验收的候选 ID，复验 API 和数据健康，失败退回旧 ID。仅汇总已登记条件，不恢复批量研究，不以原生基线覆盖故事，不切到其它组合。
