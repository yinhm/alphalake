---
name: alphalake-valuation
description: 为沪深非金融企业做商业研究（business-research）与估值。从客户选择、竞争优势、利润归属和新增投资回报研判经营前景，形成年度假设并用 AlphaLake 既有引擎估值。支持只研究生意和护城河、首次覆盖、财报更新及已有估值比较。多家公司逐家交付由 alphalake-coverage 编排。
---

# AlphaLake 公司研究与估值

**商业研究是估值的核心。** 首覆先把生意研究透，写成能独立阅读的[经营正文](references/business.md#从取证到成稿)。用这份正文决定预测，再用计算结果反查故事。全程沿用同一份底稿。只读当前步骤的材料，使用 AlphaLake 数据或命令时先查[运行指南](references/runtime.md)。

| 用户要什么 | 从哪里开始，交到哪里 |
| --- | --- |
| 解释旧值、比较版本 | [定位原稿](references/updates-and-comparison.md#找到已有结果)，核对实际请求和结果。只解释已发生的变化，不重算、不登记 |
| 商业研究、业绩或竞争分析 | 按问题取用第 1、2 步，直接交经营判断、依据、反证和下一次验证。只研究生意时到此为止，已有资料足够就直接回答 |
| 深挖某个参数 | [核对假设](references/assumptions.md)，给采用依据、可比范围和替代解释。按授权计算对照 |
| 首次覆盖、重新独立研究 | 顺序完成下文四步，用[首次覆盖模板](assets/report-template.md)。干净首覆先隔离旧稿、旧值与他稿，独立写完并保存完整报告后再对读 |
| 新财报、预告或其他证据更新 | 先锁定前版主张和检验条件，按[季度更新模板](assets/quarterly-update.md)逐项判定。仅修订受影响的环节，条件未变可只更新判断 |

多公司逐家交付由 `alphalake-coverage` 编排。受委派时只做指定阶段，向协调者交稿、证据位置和未决项，等实际计算结果再复核，不重复运行或发布。独立 DCF 用 `alphalake-dcf`，市场季度综述用 `alphalake-quarterly-review`，数据刷新另用 `alphalake`。

## 1. 找到决定利润和未来投资的生意

独立研究共用可复核的事实版本，隔离前稿判断和估值。查清哪条新证据最可能推翻原解释，按[补证与改判](references/research-and-thesis.md#补证与改判)重新衡量。财报、经营日历和跨季底稿可纠错，留下更正前后版本。

用[原文入口](references/runtime.md#原文与前版)找年报、最新中季报和重要更新，[核对事实基期](references/research-and-thesis.md#先核对数据与证据)。区分财务期、信息截止、股本日和报价日。标明哪些材料只改变研判，哪些已进入计算。已看过旧值就说明。

先找出今天贡献利润的业务和明天消耗资本的业务。两者不同时分别追踪。沿真实交易写清客户为何购买、还能选谁、节省的成本或新增收益由谁取得。用陈述句，区分事实、管理层解释和研究判断。

## 2. 从增量判断竞争优势能否延续

- 先查[经营日历](references/operating-analysis.md#经营日历与可比窗口)。按[同口径增量](references/operating-analysis.md#把经营分歧落到可以核对的增量)解释最新实际业绩，复核[扣除最大贡献后剩多少](references/operating-analysis.md#扣除最大贡献后剩多少)，追到费用和现金。核对研发、营运资本、建设投入与融资能力。单季错位不能直接外推年度增长。
- 沿[同一批业务核实下一笔订单](references/competitive-proof.md#核实下一笔订单)，查[客户真实重选及反证](references/competitive-proof.md#先找能区分两种解释的事实)，查清[谁能在何时改写分配](references/competitive-advantage.md#谁能在何时改写分配)，区分交付、重定价、为留住业务再次投入的时间。追一笔[相同用途的投资](references/business.md#核对一笔过去的投资)，用[投与不投的差额](references/business.md#投与不投的差额)核实下一笔钱能新增或保住多少经营收益。
- **先写完经营判断，再定年度条件。** 按[从生意到预测](references/business.md#从生意到预测)明确最有把握的判断、最可能推翻它的事实和还不能计入的好处。即使无法计算，也把已有经营研究交给读者。

## 3. 写明预测要求，再看模型给出多少价值

1. 更新或常规重写有前版先做[修订复核](references/updates-and-comparison.md#修订复核)，交代继承、改判或失效的依据。干净首覆按[对读约定](references/editorial-review.md#两份独立首覆的对读)隔离旧稿，若要替换正式版本，再单独复核。沿[上行证据和持续期](references/assumptions.md#经营上行与持续期)比较下行解释，逐家公司写出首年增量、过渡期和稳态。能核实价格、销量就把预测折成须多卖多少，与历史及产能对照。
2. 按可单独推翻的主张分列[年份和参数](references/assumptions.md#从主张落到实际年度输入)，检验[远期扩张要付出的代价](references/assumptions.md#远期增长的代价)，沿[同一经营变化](references/assumptions.md#让增长利润和投入服从同一件事)联查销量、售价、成本和付款，给出[本公司失败情景](references/assumptions.md#公司经营压力)，[跨期核对](references/assumptions.md#跨期一致性复核)资金、研发、税务和终值。计算前保存原稿、完整条件及选择理由。保留用户显式输入和真实零值，区分事实、代理、研究判断与初值。
3. 按[执行与读取](references/delivery-and-explanation.md#执行与读取)调用冻结引擎，保存请求、响应、运行 ID 和复核。追踪现金低点、超额回报、终值和权益桥。先[分开存量提效与新增投资](references/competitive-advantage.md#分开存量提效与新增投资)，把[远期多赚与少投](references/competitive-advantage.md#复核远期现金来源)、[主稿与下行共同依赖的利润](references/competitive-advantage.md#终值保留了多少既有利润)及证据缺口写入结论。异常先查输入，严禁按股价选条件。条件可算而依据不足时列为诊断，缺输入写明具体原因，不能补零或换成默认估值。

## 4. 交付可读、可复验的研究

首页说清最值得相信的经营变化、当前还不能计价的好处、条件每股值和最早能改判的证据。正文遮住估值表仍能解释业绩和前景。按[图表指南](references/charts.md)优先展示实际经营，图文和计算同源。把增长、利润率、投入各自写成[下期可检验的主张](references/runtime.md#下期观察项)，先用已披露的明细试判，排除其他业务和交付错期引起的误判。[审稿](references/editorial-review.md)后再[登记并核验页面](references/runtime.md#单股交付)。重写、重算和切换选股结果分别报告。

默认沪深非金融。金融单列，历史不足保留缺口，不擅自扩源或估计。方法核对达摩达兰原始资料与实际分支，保持引擎、接口与网页默认冻结。研究流程借鉴 Anthropic financial-services，见[来源记录](UPSTREAM.md)和[许可证](LICENSE.txt)，无需安装上游技能。
