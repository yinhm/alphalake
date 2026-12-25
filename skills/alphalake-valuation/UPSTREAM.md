# 来源、致谢与改写范围

本Skill的程序调用与数据边界来自AlphaLake；公司研究、论点跟踪、假设说明和完整交付流程参考并改写自[Anthropic financial-services](https://github.com/anthropics/financial-services)。感谢Anthropic及原贡献者。

经营摘要另对照 [OpenAI 首次覆盖工作流](https://github.com/openai/plugins/blob/main/plugins/public-equity-investing/skills/initiating-coverage/SKILL.md)的投资分歧与证伪要求，以及 [WorkBuddy 社区实测](https://cloud.tencent.com/developer/tutorial/practice/1190)展示的摘要组织。后者仅见持仓周策略局部样张。对照公开的 OpenAI 首覆流程时，采用其先呈现关键分歧和改判证据的写法。双向逐段复核与同引擎输入归因是本地验收方法，公开工作流不代表产品内置默认行为。保留本地原文取证、公司条件和报告发布规则，不推断市场共识或移植交易建议。

固定参考提交：`574ed3624aebd0418c7e96cd101262f30210ab26`；核对日期：2026-10-21，未宣称这是上游最新提交。此目录是**中文适配及重组版本**，不是上游原件：入口、references及报告模板均由AlphaLake改写，未复制上游计算器或模板实现。相关改写沿[Apache-2.0](LICENSE.txt)许可保留；许可证与该提交根LICENSE逐字节一致，SHA-256为`cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`。该提交文件树无NOTICE文件。

既有图文交付参考同提交的[公司研究细则](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/initiating-coverage/references/task1-company-research.md)及[制图细则](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/initiating-coverage/references/task4-chart-generation.md)：借鉴业务／客户／竞争／治理的覆盖和先有研究、财务、估值再制图的依赖；改为中文网页研究，优先画能解释公司判断的图，不继承6,000—8,000词、管理层履历配额、25—35图或分五次请求的强制流程。现金与估值图直接消费AlphaLake已保存输出；`./alphalake research charts`是既有本地展示工具，不是上游代码或第二套估值模型。

10月21日复核同提交的公司研究、`dcf-model`、`model-update`及`ic-memo`，借鉴证据到假设的对应、更新前后对照及结论与反方证据并列。2026-10-29进一步实读`initiating-coverage`的公司研究细则、`earnings-analysis`的[分析流程](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/earnings-analysis/references/workflow.md)与[写作／质量细则](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/earnings-analysis/references/best-practices.md)、竞争分析、单位经济及论点跟踪，结合本地实际报告中参数说明挤压经营分析的问题，改写为[经营研判](references/operating-analysis.md)及相应模板／交付复核。

本次侧重分业务增量、利润驱动与持续性、现金及投入负担、真实同行对照、经营结论与反证，而非扩充远期数表。未采纳固定篇幅／图数／管理层履历配额、统一90天材料门槛、必须共识／评级、预测变化5%即调目标价、SaaS优秀阈值／总分、固定情景概率或付费数据依赖。公司缺披露时保留未归因项，不能因研究清单反向阻断有效事实或已有条件估值。

2026-10-29通过GitHub接口核对到`main`为[`60565064557ca77b12f62aa7877f365d111c129d`](https://github.com/anthropics/financial-services/commit/60565064557ca77b12f62aa7877f365d111c129d)，其父提交就是上述固定版本；差异仅financial-analysis插件元数据及MCP JSON，所读研究Skill未变。因此继续沿原固定提交及许可证，不把接口配置更新当研究能力升级。

本地适配重点是当前原生条件与经济依据分开、正式财务与较新中报／预告分开、经营特征决定取证重点、按实际字段核验年度路径，以及个股缺项不泛化为整批阻断。调用参数与运行位置核对现有实现，研究登记与计算ID分别保留。它们是研究流程约定，不构成新的参数选择算法、引擎方法或数据已完成核验的声明。

## 核心流程来源

| 固定版本源文件 | 借鉴内容 | AlphaLake适配 |
| --- | --- | --- |
| [initiating-coverage](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/initiating-coverage/SKILL.md) | 从公司研究、财务到估值和研究交付 | 按任务选取证据、研判、核算和交付步骤。完整任务连续完成，不继承逐阶段确认、固定页数／图表数 |
| [competitive-analysis](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/financial-analysis/skills/competitive-analysis/SKILL.md) | 行业经济、竞争、公司特征与综合判断 | 用会改变估值的量价、成本、市场和资本问题组织研究，不强制演示文稿 |
| [thesis-tracker](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/thesis-tracker/SKILL.md) | 论点、支持／反证、观察指标与修订 | 连接经营主张与显式条件，不附带仓位、止损或多空交易建议 |
| [unit-economics](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/private-equity/skills/unit-economics/SKILL.md) | 按商业模式选择经营指标、收入质量及单位毛利／履约负担 | 用于认识真实经营机制，披露才做客户／队列分析；不强求LTV/CAC，不采纳统一优秀阈值或机械评分 |
| [dcf-model](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/financial-analysis/skills/dcf-model/SKILL.md) | 假设出处、现金流、WACC、终值、价值桥和敏感性 | 只调用现有引擎；不继承固定增长／税率、终值占比要求或新增退出倍数分支；Excel按需 |
| [comps-analysis](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/financial-analysis/skills/comps-analysis/SKILL.md) | 可比公司选择、期间及财务口径核对 | 同业用于解释机制和量级，不按股价选参数，不将倍数估值设为必需 |
| [earnings-analysis](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/earnings-analysis/SKILL.md) | 财报变化、驱动及原论点更新 | 与已有事实／本研究旧预测比较；无共识不造beat/miss，不要求固定篇幅或订阅终端 |
| [model-update](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/model-update/SKILL.md) | 旧输入、新证据、新预测及估值差异 | “更新”指条件／证据版本，不能借此改冻结公式；复用既有ID和重放 |
| [audit-xls](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/financial-analysis/skills/audit-xls/SKILL.md) | 单位、公式、期间及模型一致性检查 | 优先用现有API／审阅器；原生重放与独立模型校验分开，非Excel任务不强制生成表格 |
| [ic-memo](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/private-equity/skills/ic-memo/SKILL.md) | 结论、依据、风险、条件与行动信息的表达 | 用于中文研究报告结构，不引入收购交易、LBO或IRR建议 |

## 按需借鉴的专题

| 固定版本源文件 | 使用场景与边界 |
| --- | --- |
| [sector-overview](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/sector-overview/SKILL.md) | 需要产业背景时解释需求与竞争，不扩大当前分类／多市场采集 |
| [catalyst-calendar](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/catalyst-calendar/SKILL.md) | 记录已知观察事件；未知日期留空，不创建自动调度 |
| [earnings-preview](https://github.com/anthropics/financial-services/blob/574ed3624aebd0418c7e96cd101262f30210ab26/plugins/vertical-plugins/equity-research/skills/earnings-preview/SKILL.md) | 财报前的研究问题清单；并非中国正式“业绩预告”的数据采集器，不替代预告契约 |

## 方法与执行的归属

Anthropic流程不是达摩达兰方法证明。估值定义、适用条件和原始出处核对达摩达兰原始资料和实际计算版本；公司事实沿既有数据源，研究判断单列。未引入外部数据订阅、额外Skill依赖、新估值引擎或默认选择器。

主Skill继续使用原生计算；独立、只复用数据的建模交叉校验仍由 `alphalake-dcf` 承担。改写不解除引擎冻结、不授权同步／发布，也不把行业代理、管理层计划或研究情景认证为事实或合理价格。

## 公司研究的公开流程对照

[OpenAI Public Equity Investing](https://openai.com/business/plugins/public-equity-investing/)强调影响判断的分歧、证伪证据和未知项。[中信建投在 WorkBuddy 的公开案例](https://www.group.citic/html/2026/News_1009/3351.html)展示了业务构成和同业盈利对照。另按 [OpenAI 公开首次覆盖流程](https://github.com/openai/plugins/blob/7c2121373f1000ac735b246de91e5301d6f8a565/plugins/public-equity-investing/skills/initiating-coverage/SKILL.md)对读独立完整报告，吸收了用可观察经营单位讲清投资取舍的写法。公开流程可复验，不能据此推断普通聊天的内部提示、WorkBuddy 的通用流程或各产品的实际报告质量。AlphaLake 用本地资料和获准来源完成[生意解读](references/business.md)，未引入外部插件依赖、评级或自动参数选择。

### 从经营量形成预测

2026-12-25 对照公开文件。以下为 GitHub 文件摘要前缀，用于识别所读版本。仅借鉴研究方法，不引入第三方执行代码。

- OpenAI [首次覆盖](https://github.com/openai/plugins/blob/main/plugins/public-equity-investing/skills/initiating-coverage/SKILL.md)（e9b89884）、[情景](https://github.com/openai/plugins/blob/main/plugins/public-equity-investing/skills/scenario-sensitivity-generator/SKILL.md)（b9d0109c）与[论点跟踪](https://github.com/openai/plugins/blob/main/plugins/public-equity-investing/skills/thesis-tracker/SKILL.md)（72f8aae6）重视分歧、先失效的条件和可观察触发项。本地以可比经营延续为对照，保留原判断，不推定市场共识。
- Anthropic [建模细则](https://github.com/anthropics/financial-services/blob/main/plugins/vertical-plugins/equity-research/skills/initiating-coverage/references/task2-financial-modeling.md)（9100e2be）和[论点跟踪](https://github.com/anthropics/financial-services/blob/main/plugins/vertical-plugins/equity-research/skills/thesis-tracker/SKILL.md)（f9a3ce91）将量价、组合、成本与可更新假设关联。本地由一笔交易同步解释销售、利润和资金，不强制三情景或交易指令。
- 社区 [HoneClaw](https://github.com/B-M-Capital-Research/honeclaw/blob/main/skills/stock_research/SKILL.md)（8c34cfc2）从需求、供给约束到可得收入。[Damodaran Valuation](https://github.com/pgurazada/skills/blob/main/damodaran-valuation/SKILL.md)（2d7fc4a6）区分事实、行业参照和判断。[Dexter](https://github.com/virattt/dexter/blob/main/src/skills/dcf/SKILL.md)（918131eb）提供输入核查示例。保留独立约束和来源，不按市价偏离幅度或固定倍数调整预测。
- 进一步参考 pgurazada 的[增长、再投资与敏感性设计](https://github.com/pgurazada/skills/blob/5982db6c422991fc5ebf7743fd18443b591a4451/damodaran-valuation/references/growth-reinvestment.md#sensitivity-design)。将存量效率与新投资产出分开，成组核对增长、单位收益、资金占用与持续时间。结合上述情景和论点跟踪方法，用最早能区分解释的披露复核。营运资金的逐笔处理、两稿现值拆分和选股边界是本地做法。

### 复核预测与更新

- OpenAI 的[模型审计](https://github.com/openai/plugins/blob/e9ae26d8afef9899c8e7cf6b3d50b1755d337cf3/plugins/public-equity-investing/skills/model-audit-tieout/SKILL.md)区分算术与依据，[模型更新](https://github.com/openai/plugins/blob/e9ae26d8afef9899c8e7cf6b3d50b1755d337cf3/plugins/public-equity-investing/skills/equity-model-update/SKILL.md)追踪哪些估计改变。Anthropic 的[模型更新](https://github.com/anthropics/financial-services/blob/18162e3e891fc005e5e44523e392e73a1a202da8/plugins/vertical-plugins/equity-research/skills/model-update/SKILL.md)分开旧预测、实绩和新假设。本地先核旧窗口余下月份的任务，另列新滚动年的起点。
- [seasalt6 的建模规范](https://github.com/seasalt6/skills/blob/d738fc1c61a5aa003c05691d3346a5d8920f8e88/sell-side-equity-research/references/financial-modeling-standard.md)要求分部预测有披露支持，[pgurazada 的出稿复核](https://github.com/pgurazada/skills/blob/5982db6c422991fc5ebf7743fd18443b591a4451/damodaran-valuation/references/output-and-audit.md)按经济影响排假设。本地[倒算最重要的一项](references/assumptions.md#从预测倒算经营要求)，连同其余业务的历史表现、替代后的留利和回款一起查。如何核算剩余业务及何时改判由本项目定义。
