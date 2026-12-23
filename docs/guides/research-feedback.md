# 研究反馈与披露复核

先保存原判断、数据版本、观察窗口、失效条件和处理方式。后续先验旧判断，再写新故事。盲测只验证经营假设，既有[估值引擎](../valuation/engine-change-ledger.md)、默认值及选股关联不变。

## 旧报告遇到新季度

从已登记的原请求取首年增长 g 和基期 TTM 营收 B。首年已过部分实际收入为 A，对应上年同期为 P。同范围、单位一致且基期复核通过时，剩余期间合计需要同比增长 (B×(1+g)−A)/(B−P)−1。用 `tools.research_feedback.remaining_growth(B,g,A,P)`，增长用小数。缺项、基期或剩余同比基数非正时留空。逐季更换 A、P 的累计范围。下方 progress 命令适用于人民币百万口径、已登记 main-request 的显式首年路径，提供第 1 至第 4 季度末日期。第四季按目标 TTM 直接评分，error_pp 为原首年增速减实际增速的百分点差。切勿拿单季增速判全年成败，或混用自然年与滚动年。

对照毛利、营业利润、经营现金与购建付款，标出原故事还要兑现的订单、验收、回款或产能。若报告发布时观察季度已结束，单列披露时序，只作诊断。报表营业利润和购建付现分别不能代替调整 EBIT 和净再投资。

## 正式披露跟踪

在仓库根目录运行，使用当前已发布 Stock 和本地业绩预告。首次使用先构建项目 CLI。使用独立的限额服务，正式复核显式指向真实 workspace。`REPORT_ID` 为原公司报告登记 ID，`PERIOD` 为原基期后第 1 至 4 个季末日期之一，`BATCH_REPORT_ID` 为综述登记 ID。输出使用新文件名。

```bash
F=workspace/derived/research-feedback
mkdir -p "$F"
./alphalake research feedback progress "$REPORT_ID" "$PERIOD" "$F/progress.json"
./alphalake research feedback watch "$BATCH_REPORT_ID" "$F/first.json"
./alphalake research feedback watch "$BATCH_REPORT_ID" "$F/reviewed.json" --reviews "$F/reviews.json"
```

跟踪当前选股组合时，从 `./alphalake delivery health` 取 `screen.id` 作为 `DATASET`，显式指定已登记的故事批次。个股换稿后的 Screen 和原综述可分别复核。

```bash
./alphalake research feedback watch "$DATASET" "$F/screen.json" --screen
```

选股模式逐行核对个股证券、链接、基期、登记时间和运行，直接取该版本的 `watch`。诊断和有据未计算也纳入。重复证券、版本不符或缺附件均拒绝整次输出。输出保留批次与清单摘要。键按证券、报告、运行及观察内容生成，其他公司换稿不改变本行键。沿用复核前按新键集筛选，另存被替代记录。旧综述仍使用其原始清单和原复核键，二者不混用。

批次登记附件 `watch` 为 UTF-8 CSV，列为证券、名称、指标、观察期、来源、验证条件、处理、本次链接。链接指向登记个股，附件 `watch` 为逐项 JSON 数组，依次核对 metric、period、source、test、consequence。新稿观察期用 YYYY-MM-DD 季末日期，在指标和验证条件中写清实际窗口及分母。既有年报、年末、第四季度、三季末滚动年及同比标签按原定义解析，未知写法显式拒绝。见[单股示例](../../skills/alphalake-valuation/references/runtime.md#下期观察项)。

整批交付时，`./alphalake coverage status "$BATCH"` 先核对每家观察项非空、字段有效且不重复，再查综述登记完整、每项与本轮公司报告逐字相符。包括诊断和未计算研究，范围外除外。串股、误引旧版、重项或漏项均不通过。披露跟踪可以只检查已登记的部分观察项，不能替代整批验收。

- 预告按公司与年度单列，只提示复读。目标期 Stock 有记录时进入披露待核。原包或相关历史版本变化，旧判断退回待复核。包级变化可能涉及其他公司，须核对具体字段。
- 复核人按原条件核对披露版本、合并范围、期间和单位，回填以输出 rows 键为索引的 JSON 对象。每次提供完整复核表，保留上一版与新输出。例子只示结构。

```json
{"原键":{"version":"原行version","decision":"推翻","actual":"0 万元","locator":"合并现金流量表第 8 页","reason":"低于原判断要求的正净额","action":"核对预付和库存，再修订现金预算","reviewer":"复核人"}}
```

支持和推翻须给实际值；不可比、未披露须给原因。工具校验证据关联和字段，不裁决语义。将复核结果随下版研究登记，推翻时保留原稿、修订稿及同版引擎差异。数据维护后手工重跑，不设置定时任务。

## 三季报匿名复验

仅在明确要求研究验证时启动。复用已发布 TDX 标准数据；后取修订、当前成分、行业和幸存偏差仍在，不能视为严格历史时点。每次新目录，保存每步打印的摘要。初次研究已揭示的公司不再用作独立留出。

```bash
D=workspace/derived/research-feedback/trial
./alphalake research feedback prepare "$D" 20261221
./alphalake research feedback freeze "$D" "$PLAN"
./alphalake research feedback dev "$D" "$LOCK"
./alphalake research feedback challenge "$D" "$DEV"
./alphalake research feedback refreeze "$D" "$RULE"
./alphalake research feedback holdout "$D" "$LOCK" "$SECOND"
```

按固定500池分核心、拓展，以种子和证券标识摘要排序取24、6家。开发16+4家、留出8+2家。三个独立作者上下文分别仅读一份 pack0 至 pack2，对应2023至2025三季末。仅展示行业、由旧到新三期三季末TTM、最新单季。每组依次为收入同比、营业利润率、经营现金率、购建付现率，单位百分数。单季已计入滚动期。作者在同目录写 draft0 至 draft2，均为 JSON 对象，每个原键给出下一年三季末TTM四个百分数及中文依据与反证，缺项用 null 并说明。禁止读其他包、身份、行情和目标实际。协调人负责上下文隔离，文件权限本身不提供盲测保证。

先封存全部初稿，再读开发组结果。challenge 固化复验准则；各作者只读对应 challenge 文件，按同格式写 revised 文件，冻结后才揭示留出。分项同格比较，收入以零增长、其余以持平为主，最近值和完整三期中位数为辅助。修订稿与原稿另比。误差单位百分点，偏差为预测减实际。平均和中位绝对误差均下降、严格胜过半、逐家公司剔除后仍改善且无额外弃答才列候选。每家公司三期相关，报告分年反例、缺项和有效公司数。停止于一次复验，不据此自动改数或宣称提升DCF准确率。
