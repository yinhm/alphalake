---
name: alphalake-valuation
description: 研究沪深非金融公司的生意与经营前景，拆解收入、利润、现金和资本投入的变化，判断竞争优势及增长持续性，并用AlphaLake既有引擎交付有经营依据的条件估值。用于单家公司经营研判、首次覆盖、财报更新及已有估值比较。多家公司逐家交付由 alphalake-coverage 编排。数据刷新用alphalake，独立DCF校验用alphalake-dcf。
---

# AlphaLake 公司研究与估值

先确定读者要做的判断。只读当前步骤的材料，写作、计算、登记分开执行。使用 AlphaLake 数据或命令时先查[运行指南](references/runtime.md)。已有材料足够解答时直接作答。

| 用户要什么 | 从哪里开始，交到哪里 |
| --- | --- |
| 解释旧值、比较版本 | [定位原稿](references/updates-and-comparison.md#找到已有结果)，核对实际请求和结果。只解释已发生的变化，不重算、不登记 |
| 认识生意、分析业绩或竞争 | 做下文第 1、2 步，交经营结论、证据、反证和下一次验证。无需强做估值 |
| 深挖某个参数 | [核对假设](references/assumptions.md)，给采用依据、可比范围和替代解释。按授权计算对照 |
| 首次覆盖、重新独立研究 | 顺序完成下文四步，用[首次覆盖模板](assets/report-template.md)。干净首覆先隔离旧稿、旧值与他稿，独立写完并保存完整报告后再对读 |
| 新财报、预告或其他证据更新 | 先锁定前版主张和检验条件，按[季度更新模板](assets/quarterly-update.md)逐项判定。仅修订受影响的环节，条件未变可只更新判断 |

多公司逐家交付由 `alphalake-coverage` 编排。受委派时只做指定阶段，向协调者交稿、证据位置和未决项，等实际计算结果再复核，不重复运行或发布。独立 DCF 用 `alphalake-dcf`，市场季度综述用 `alphalake-quarterly-review`，数据刷新另用 `alphalake`。

## 1. 先写出公司如何赚钱

独立研究共用可复核的事实版本，隔离前稿判断和估值。查清哪条新证据最可能推翻原解释，按[补证与改判](references/research-and-thesis.md#补证与改判)重新衡量。财报、经营日历和跨季底稿可纠错，留下更正前后版本。

用[原文入口](references/runtime.md#原文与前版)找年报、最新中季报和重要更新，[核对事实基期](references/research-and-thesis.md#先核对数据与证据)。区分财务期、信息截止、股本日和报价日。标明哪些材料只改变研判，哪些已进入计算。已看过旧值就说明。

按[生意与证据](references/business.md)写一段可直接刊出的正文。讲清谁付钱、买什么、为何选择它、公司靠什么留住利润、扩张要付出什么。以一条足以改变预测的公司判断开篇。用陈述句，区分事实、管理层解释、研究判断和预测条件，删掉假想场景和留给读者回答的问题。

## 2. 从增量判断竞争优势能否延续

- 先查[经营日历](references/operating-analysis.md#经营日历与可比窗口)。按[同口径增量](references/operating-analysis.md#把经营分歧落到可以核对的增量)解释最新实际业绩，复核[扣除最大贡献后剩多少](references/operating-analysis.md#扣除最大贡献后剩多少)，追到费用和现金。核对研发、营运资本、建设投入与融资能力。单季错位不能直接外推年度增长。
- 以贡献最大的业务为主，取[客户及替代证据](references/industry.md#从客户的决定核到预测量级)，用[真实交易对照](references/competitive-proof.md)检验最强反例。案例只覆盖局部就限制结论。追踪[优势的维持成本和接续](references/competitive-advantage.md)，分清老业务留存、新生意替代和净新增回报。把证据缺口落到受影响的判断，不能靠高毛利断言有护城河。

## 3. 写明预测要求，再看模型给出多少价值

1. 更新或常规重写有前版先做[修订复核](references/updates-and-comparison.md#修订复核)，交代继承、改判或失效的依据。干净首覆按[对读约定](references/editorial-review.md#两份独立首覆的对读)隔离旧稿，若要替换正式版本，再单独复核。沿[上行证据和持续期](references/assumptions.md#经营上行与持续期)比较下行解释，逐家公司写出首年增量、过渡期和稳态。能核实价格、销量就把预测折成须多卖多少，与历史及产能对照。
2. 把增长、利润率、投入及反证落实到[实际年度输入](references/assumptions.md#从主张落到实际年度输入)，[跨期核对](references/assumptions.md#跨期一致性复核)资金、研发、税务和终值。计算前保存原稿、完整条件及选择理由。保留用户显式输入和真实零值，区分事实、代理、研究判断与初值。
3. 按[执行与读取](references/delivery-and-explanation.md#执行与读取)调用冻结引擎，保存请求、响应、运行 ID 和复核。追踪现金低点、超额回报、终值和权益桥。异常先查输入，严禁按股价选条件。条件可算而依据不足时列为诊断，缺输入写明具体原因，不能补零或换成默认估值。

## 4. 交付可读、可复验的研究

首页说清最值得相信的经营变化、当前还不能计价的好处、条件每股值和最早能改判的证据。正文遮住估值表仍能解释业绩和前景。按[图表指南](references/charts.md)优先展示实际经营，图文和计算同源。把增长、利润率、投入各自写成[下期可检验的主张](references/runtime.md#下期观察项)，已有披露当期查清。[审稿](references/editorial-review.md)后再[登记并核验页面](references/runtime.md#单股交付)。重写、重算和切换选股结果分别报告。

默认沪深非金融。金融单列，历史不足保留缺口，不擅自扩源或估计。方法核对达摩达兰原始资料与实际分支，保持引擎、接口与网页默认冻结。研究流程借鉴 Anthropic financial-services，见[来源记录](UPSTREAM.md)和[许可证](LICENSE.txt)，无需安装上游技能。
