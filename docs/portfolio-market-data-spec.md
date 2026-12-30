# 沪深与港股组合的行情、汇率与公司行动

**本阶段不新增数据表。** 主库已统一[证券、股票池、原币行情与复权](decisions/026-cross-market-facts.md)。按指定日期提供每股人民币参考价、交易日、发行人关联与价格基准，并核验已公告分派。账户交易、税费、实收对账和港股估值留在范围外。

多账户确认、用户库、按发行人汇总和研究复核见[投资组合](portfolio-design.md)。

## 1. 真实样本暴露的缺口

2026-12-29 只读核对 schema66 主库。按 `market.tracking_status` 的当前名单、证券和来源关联 `history_synced` 日线，按每只证券首末历史日限定行动。现金行以普通或特别股息为正计一次。分母包括没有行动的证券。名单仅代表本次追踪范围，不能还原历年港股通资格或投资者持仓。

| 范围 | 实际日线跨度 | 日线行数 | 区间内行动行数 | 其中现金行数 / 涉及证券 | 已知分派币种的现金行数 |
|---|---|---:|---:|---:|---:|
| 沪深 500，TDX | 1998-02-18 至 2026-12-29 | 1,094,371 | 17,022 | 4,723 / 492 | 0 |
| 港股通 100，富途 | 2016-01-04 至 2026-12-28 | 230,183 | 1,276 | 1,264 / 84 | 1,264 |

**汇率。** 本轮接入前，主库 `market.fx_rate` 与 `market.trading_calendar` 均为空。用[外管局历史表](https://www.safe.gov.cn/safe/2020/1218/17833.html)逐年对照[区间查询](https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do)，2016 至 2025 年 2,431 日的港元、美元共 4,862 个值全部相符。两份材料同源。接续至 2026-12-29 共 2,671 日、5,342 个值，作为入库验收基线。

| 港股实际有行情的日期 | 日期数 | 日线行数 | 对人民币参考市值的影响 |
|---|---:|---:|---|
| 有同日港元中间价 | 2,591 | 220,556 | 95.82% 的日线可按同日参考价折算 |
| 缺同日港元中间价 | 112 | 9,627 | 严格同日口径下留空，原币行情仍可用 |

2026-02-23 有 100 只港股行情，最近一期中间价在 10 天前。反过来，2024-02-09 沪深样本没有日线，外管局有报价，港股有 96 行。行情日、交易所开市日、港股通可交易日和中间价发布日须分别判断。

**行动。** 100 份富途复权原件共 2,462 条。两条除权日在本次截止日后，其余 2,460 条逐行与主库核对一致，含首根行情前的 1,184 条。核对范围包括普通和特别股息、送转、配股价与比例、拆并股比例。补证前两市行动表均无登记日、支付日。沪深 30 条、港股 1 条区间内现金事件当日没有该股日线，不能内连接行情后再统计分派。

本轮本地收据位于 `workspace/derived/market-phase2-audit/20261229T115112Z/receipt.json`。其中记录主库和原件摘要，同目录的 `market.json`、`crosscheck.json`、`reconciliation.json` 保留取数 SQL、缺日清单和条款核对。以上为本次审计基线，运行时不读取这些文件。

## 2. 双币中间价已接入

复用[参考版本与汇率表](decisions/016-multi-market-wacc-data.md)。手工指定起止日，含首尾，按自然年拆窗。增量从上次核验通过的最后一个报价日开始，保留一个重叠日。范围以实际请求为准，以下为示例。

```bash
./alphalake sync-fx workspace/alphalake.duckdb --from 2026-12-28 --to 2026-12-29
./alphalake sync-fx workspace/alphalake.duckdb --from 2026-12-28 --to 2026-12-29 --offline
./alphalake fx-rates workspace/alphalake.duckdb --from 2026-12-28 --to 2026-12-29
```

- **采集**使用[外管局区间查询](https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do)的 `startDate`、`endDate` 和 `queryYN=true`。校验响应回显范围、表头、日期倒序唯一性和两币金额。默认十行页、空响应、整窗无报价、连续至少 14 个自然日缺报、漏掉已发布日期或金额冲突都会使该窗口失败。两周是本地截断检查阈值，不能据此认定较短缺口都是休市日。失败保留原件和诊断，不替换历史，其他窗口继续。
- **发布**每窗一份原件、一个参考版本。按[外管局标价说明](https://www.safe.gov.cn/safe/rmbhlzjj/index.html)，港元和美元原值各除以 100，写入每一外币的人民币金额，保留原值、单位、单元格、`cfets_central_parity_safe` 和 `midpoint`。批量入库，上海零点只承载报价日期。归档按来源与内容去重，消费不回读源文件。
- **收据**逐窗返回请求范围、实际首末日、观测数、原件与版本 ID、未见报价的自然日和失败原因。失败窗口以 `error` 为准。任一窗口失败，命令返回非零。按失败窗口重试。离线用相同起止日逐窗核验已发布的原件，每个窗口必须精确匹配，不能只重放最后一窗。`--local 文件` 导入单窗原始 HTML，按首次入库取得时间记录，不回填历史可用时间。
- **读取**按自然日和币种各返回一行。同日优先，缺报时向前取最近合格报价，允许早于查询起点。无前值时状态为 `missing`，数值和日期为空。同值重叠选最早的合格版本，遇到冲突拒绝。加 `--as-of RFC3339` 同时限制可用时间、入库及原发布运行完成时间。已发布版本的精确值由原有固定版本市值导出读取。
- **切换**使用 `sync-fx` 和 `fx-cny-central-parity-v2`，替代旧港元入口。原始历史见[原港元单币契约](history/fx-sync.md)，旧版按原提交复验。现行[市值输入](../valuation/backend/data_sources/alphalake_market.py)仍要求指定版本、同一市场日的港元价，美元不能代入。

### 按日匹配与未来持仓折算

人民币参考市值按 **持仓股数 × 未复权收盘价 × 每单位报价币种的人民币中间价** 计算。人民币资产按原币值计，港元报价用港元汇率。美元只用于明确美元计价的金额。账户股数由未来的持仓记录提供，不用发行股本替代。

组合查询返回 `day`、`fixing_date`、相隔自然日 `age_days`、`status` 及原版本与定位。按币种分别匹配，不使用未来报价或插值，不设额外天数上限。延用不会新增观测，也不能证明当日休市或数据源仍然新鲜。使用者应展示报价日和时滞。行情或历史报价缺失时保留缺项，不计算完整组合总值。现有固定版本估值输入继续要求同日价。

```sql
SELECT day,base_currency,value,fixing_date,age_days,status
FROM market.fx_rates_for_dates('2026-02-23','2026-02-24')
ORDER BY day,base_currency;
```

`value` 以十进制字符串返回，运算时转为 `DECIMAL(38,12)`。追溯查询传入第三参数 `known_at := ...`，先过滤截止时不可知的版本，再匹配报价。

[港股通参考汇率和结算汇兑比率](https://www.sse.com.cn/services/hkexsc/disclo/ratios/)按实际交易渠道区分。中间价只作组合展示参考，不能替代成交、换汇或红利实收汇率。

## 3. 现金分派及其他公司行动

保留 `market.corporate_action` 的来源条款和 `market.adjustment_segment` 的价格变换。**同一分派只计一次。** 持仓按未复权价和独立权益处理，禁止把复权收益再加股息。股本变动不能直接增加账户持股。

| 业务阶段 | 必需证据 | 缺失或冲突时 |
|---|---|---|
| 展示行动 | 证券、来源、行动类型、事件日、条款及版本 | 未知类型保留，未来事件不提前生效 |
| 估算税前现金 | 已实施条款、明确分派币种、每股金额、经核实的权益条件和合资格股数 | 缺持仓时仅列每股条款，登记日冲突时暂停资格判断 |
| 展示预计派付 | 已核实的发行人支付日及金额 | 未知日期留空，除息日不得代填 |
| 认定实收 | 账户渠道、到账日、净额及币种、税费与换汇凭证 | 保持未核销，不自动增加现金 |

[港交所港股通投资者指南](https://www.hkex.com.hk/-/media/HKEX-Market/Mutual-Market/Stock-Connect/Getting-Started/Information-Booklet-and-FAQ/Information-Book-for-Investors/Southbound-Education-Booklet-20261202.pdf#page=44)说明换汇、清算会影响到账时间。港股通样本身份不能证明某笔交易的实际渠道。

### 取证与关联

- TDX 和富途复权继续提供原有条款。优先利用已有分派原件。[富途分红派息接口](https://open.futunn.com/zh-cn/api/quote/fundamentals/dividends)可提供日期候选，按支付日左闭右开筛选。上限 100 条，无游标，触顶拆窗，单日仍触顶则标记不完整。用不设日期的响应核对缺支付日记录，不能证明完整时明确留缺。A 股结构化金额可能固定返回零，禁止据此覆盖 TDX。理杏仁现存 11 份分红样本有支付日、未见登记日。
- 先验证额度和少量样本。公告只对典型条款和冲突定向核验，不做全市场逐份 PDF 数值重采。明确来源币种后才可采用，不能把交易币种或报表币种写成分派事实。
- 配股须区分持有权利、实际认购及缴款，拆并股保留精确股数比和碎股规则。实物分派须有目标证券和比例。证据不足时只展示原条款，不推算到账股数。

### 补证如何落库

[按名单手工补证](guides/futu.md#现金分派补证)沿用 `market.corporate_action`，增加可空的公告日、登记日、来源支付日、状态和补证原件定位。TDX [按证券替换快照](decisions/002-gbbq-and-adjustment-segments.md)与富途刷新均会重建行号。同步时从来源证据重新匹配并在同一事务写入完整事件，禁止依赖事后手工改行。消费只查询已核定结果。

| 内容 | 核对与使用 |
|---|---|
| 原件 | `dividend_components` 每项对应派息原件一行，按 `artifact_id`、`source_index` 排序。后者从 1 开始。`dividend_artifact_id` 和 `dividend_index` 定位首项。证券与来源代码绑定到 `meta.checkpoint`，保留未关联及历史原件 |
| 条款 | 同一证券、来源及除息日只允许一条现金行动。逐笔核对实施状态、财年和日期顺序。明细中的 `fiscal_year` 和 `announcement_date` 保留各自披露，只有各行一致时才在行动上填写共同值。原行情无财年时，补证财年不能独立确认分派期间 |
| 同日多笔 | 登记日、支付日须齐全且各自一致，币种一致，原件定位不同，每个财年的普通、特别分派各最多一次。用全组核对金额，禁止挑选某一行。不同财年的同额分派可以并存。日期不同、疑似重复或多条现金行动保留 `ambiguous` |
| 沪深 | 从每十股税前 CNY 文本取数，分别保留普通与特别金额，再按合计核对 TDX。源精度相符为 `source_precision`，原金额按两位小数相符为 `rounded_statement`。仅当文本金额减 0.005 元能重现 TDX 原始 float32 且原值与库内金额一致时，接受向上舍入的 `float_boundary`。不放宽一般容差，不用文本覆盖 TDX |
| 港股同币 | 普通与特别金额各自与 HKD 复权条款完全相符。每行结构化每股合计与文本相同时为 `exact`。合计仅低 0.00001 港元时可标 `statement_precision`，同一行含两种股息时还允许低 0.00002。保留合计原值。超出、反向或分项错配仍拒绝 |
| 港股异币 | `cross_currency` 仅限唯一已实施披露，登记与支付日期齐全。USD 或 CNY 文本、结构化币种及原币合计必须相符，普通与特别股息的有无与 HKD 行动一致。仅关联事件，不验证跨币金额等价，不从中间价反推换汇 |
| 日期 | `announcement_date` 是来源公告日，`reported_record_date` 保存来源登记日。沪深采用通过检查的登记日。港股 `record_date` 及 `transfer_deadline` 仅取已核对的发行人公告，`record_evidence_id` 指向公告。来源 `payable_date` 可为未来日期，未逐份核验，不代表到账 |
| 退出 | `dividend_status` 只接纳 `Implementation`。无法区分的多候选、非实施、无匹配、条款或日期冲突在 `dividend_match` 与 `meta.validation_result` 留痕。匹配失败撤下旧补证。未匹配的公告、方案和实物分派只保留在原件，不另造事件 |

按需维护人工核对清单 `workspace/hkex/dividend-records.json`。每项记录 `Symbol`、公告 `URL`、PDF 的 `SHA256`、`Retrieved`、`FiscalYear`、`Ex`、`PerShare`、`Deadline`（含 +08:00）、`Record` 和 `Pay`。仅支持港交所第一页明确的普通现金分派。审核人须核对原文，程序验证文件摘要、代码、日期、财年及金额。撤销时移除该项后重跑港股补证，全部撤销写空数组。首次未建清单时登记日留空，已有证据后不得丢失清单。

```sql
SELECT w.symbol,c.action_date,c.dividend_match,c.dividend_status,c.dividend_fiscal_year,
       c.cash_dividend_per_10,c.special_dividend_per_10,c.distribution_currency,
       c.announcement_date,c.reported_record_date,c.transfer_deadline,c.record_date,c.payable_date,
       c.dividend_components,c.record_evidence_id
FROM market.corporate_action c JOIN classification.watchlist w
  ON c.instrument_id=w.instrument_id AND c.source=w.provider
WHERE w.symbol IN ('HK.00700','sh600519') AND c.action_date<=DATE '2026-12-29'
  AND (c.cash_dividend_per_10>0 OR c.special_dividend_per_10>0)
ORDER BY w.symbol,c.action_date DESC;
```

`cash_dividend_per_10`、`special_dividend_per_10` 和 `distribution_currency` 保持行动口径。明细中 `ordinary_per_10` 和 `special_per_10` 取派息文本，`currency` 为该文本币种，`reported_total_per_10` 为结构化合计换算到每十股，沪深占位零留空。原件定位可用于复核每一笔。

例如同一行动显示每股 0.91792 港元，另有每股 0.117 美元的派息披露。前者保留作复权条款，后者的明细为每十股 1.17 美元。不能把两笔金额相加，也不能把原币金额视为账户实收。合计与组成项不能重复相加。若源端没有稳定事件 ID，用源记录定位做版本内核对，金额或日期修订后不得自动认作另一次分派。

## 4. 组合交易日与指定日期价格

```bash
./alphalake sync-portfolio-market workspace/alphalake.duckdb --through 2026-12-29
./alphalake sync-portfolio-market workspace/alphalake.duckdb --through 2026-12-29 --offline
./alphalake portfolio-prices workspace/alphalake.duckdb --date 2026-12-28
```

**全收益日线独立同步**。先完成对应交易日历，再执行以下命令。该模式不改 A/H 映射或原价格指数。

```sh
./alphalake sync-portfolio-market workspace/alphalake.duckdb --returns-from 2026-11-02 --through 2026-12-30
```

按已完成日期取中证 H00300 和恒生 hstri 日报中的港元总股息累计行（本地代码 HSIGTR）。窗口最多 91 个自然日，受恒生官网滚动目录约束，宜在目录过期前分批手工更新。复用日线版本及原件归档，两地开市日齐备才一起提交。只填收盘点数，不虚构开高低和成交量。休市日按日历过滤，区间历史查询含全收益及价格指数，缺全收益时不回填价格收益。来源和比较口径见[组合设计](portfolio-design.md#基准核验与延期范围)。

香港时间 17 点后可同步当日。首次从 2016 年开始，日历取至截止年年末，指数取至指定日。已有的完整历史窗读已发布原件，当年年历、当前指数窗和 A/H 名单在线复核。日历、两条基准、发行人关系和当前收据一起提交，失败保留前一版。离线仅重放当前收据同一截止日的原件，核对来源、数据集、网址及内容摘要。原件编号、代码对和日数见 `meta.checkpoint` 的 `public/portfolio_market/current`，历史收据随指数日线运行保留。

若东方财富临时断连，给在线命令加 `--reuse-pairs` 可以整批保留上次已发布的代码对原件，仍刷新日历和两条指数。首次无已发布名单时拒绝。收据的 `pairs_fetched_at` 是本批最早一页原件的取得时间，复用不能视为新核验。个股行情、汇率与派息各有独立刷新入口。新增来源均无需密钥，禁止用理杏仁测试接口或其缓存补数。

### 交易日和基准

- [港交所互联互通年历](https://www.hkex.com.hk/Mutual-Market/Stock-Connect/Reference-Materials/Trading-Hour%2C-Trading-and-Settlement-Calendar?sc_lang=en)分别提供香港、沪深、南向服务安排。按 `market.trading_calendar` 的市场和来源读取。三地市场用 `XSHG/XSHE/XHKG` 和 `hkex`，港股通用 `XHKG` 和 `hkex_southbound`。服务开放只说明当日有南向时段，无法证明个股当时有交易资格、具体通道或实际成交。2016 年初仅沪港通。时段为当地常规计划时间，半日收盘记 12 点，不能用于盘中成交、集合竞价、临时延迟开市或结算推断。
- 2016–2018 年逐年锁定港交所 PDF 摘要，按上交所 [2016](https://www.sse.com.cn/services/hkexsc/disclo/announ/c/c_20151228_4028866.shtml)、[2017](https://www.sse.com.cn/services/hkexsc/disclo/announ/c/c_20161222_4218752.shtml)、[2018](https://www.sse.com.cn/services/hkexsc/disclo/announ/c/c_20171222_4438523.shtml) 及 [2018 年末](https://www.sse.com.cn/services/hkexsc/disclo/announ/c/c_20181221_4697264.shtml)公告核对南向安排。2019 年起校验 CSV 表头、每个工作日、周几、假期和半日标识。2023 年南向列的 `+` 表示新增交易日。
- 香港全年安排还须扣除临时全天停市。按港交所公告核定 [2016-08-02](https://www.hkex.com.hk/News/Market-Communications/2016/1608022news?sc_lang=en)、[2016-10-21](https://www.hkex.com.hk/News/Market-Communications/2016/1610212news?sc_lang=en)、[2017-08-23](https://www.hkex.com.hk/News/Market-Communications/2017/1708232news?sc_lang=en)、[2020-10-13](https://www.hkex.com.hk/News/Market-Communications/2020/2010132news?sc_lang=en)、[2021-10-13](https://www.hkex.com.hk/News/Market-Communications/2021/2110132news?sc_lang=en)、[2023-07-17](https://www.hkex.com.hk/News/Market-Communications/2023/2307172news?sc_lang=en)、[2023-09-01](https://www.hkex.com.hk/News/Market-Communications/2023/2309012news?sc_lang=en)、[2023-09-08](https://www.hkex.com.hk/News/Market-Communications/2023/2309083news?sc_lang=en)、[2024-09-06](https://www.hkex.com.hk/News/Market-Communications/2024/2409062news?sc_lang=en)。遇到新冲突先核公告，不按日线有无自动改日历。
- [腾讯公开行情](https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hkHSI,day,2025-01-01,2026-12-29,640,)的 `day` 按日期、开、收、高、低解析，逐日核对开市集合。2020-10-13 和 2023-07-17 只有在零活动且四价均为前收时排除占位行。沪深300 复用 `tdx/sh000300` 证券，恒生指数使用 `tencent/hkHSI`。两者行情来源均为 `tencent`，不填股数、成交额和涨跌家数。基准为本币价格指数，单位是点，`close_cny` 留空。对照本币价格变化用两期点数之比，人民币视角还要乘以两期汇率之比。均不含红利再投资，不能直接当作组合总回报基准。

### 同一发行人与两地证券

[东方财富 A/H 行情对照](https://quote.eastmoney.com/center/ggsc.html)按香港代码排序分页，逐页核总量、顺序和双边市场代码。只处理已登记的港股通样本和组合增补港股命中的代码对。按 `f12/f13` 与 `f191/f192` 解析两边已有证券，以 `core.instrument.company_id` 关联到同一个 `core.company`，不猜法定名称。冲突、重码和已发布代码对消失须核实。当前对应关系不证明历史双重上市日期，不能据未配对判定没有其他股类。主库中有对应 A 股不等于已纳入 500 家。组合汇总发行人敞口时合计两笔持仓价值，股数、报价和公司行动仍各自独立。

### 查价结果

私有组合用 `--holdings-stdin` 传入 `symbols` 和行动起点 `since`。可加区间起点 `history`（含首尾，不早于 since），同一次查询返回每日两地未复权收盘、基准、港元折算率与实际汇率日。逐日核对身份、上市区间、开市日和成交量。一次最多 3,660 天，含两个基准合计不超过 120,000 个证券日。仅传证券代码和日期，不传账户、余额及流水。

`portfolio-prices` 默认读取沪深研究池、已登记的组合基金、港股通清单、组合增补港股和两条基准，按证券及其报价来源查不晚于目标日的最近历史日线。只读库内事实。返回当前持有数据的历史切面，不还原当时已知名单或系统版本。

私有计价加 `--holdings-stdin`，从标准输入一次接收 `{"symbols":["600941.SH","00941.HK"],"since":"2026-12-25"}`。只传去重后的证券代码和期间起点，不传别名、金额和股数。证券由目标日有效的主标识解析，包含两条基准。响应另有独立的港元汇率 `hkd`、起点之后至目标日的 `actions` 和日历依据。空证券列表允许现金单独计价。调用方从持仓左关联，身份缺失、歧义、变更时保留原行待核。

| 字段或状态 | 用法 |
|---|---|
| `market_open`、`southbound_open`、`expected_date` | 交易所开市、南向服务与截至当日最近开市日分别展示。即使港股通关闭，港股仍按港交所日历定价 |
| `same_day`、`closed_carried` | 当日有效收盘，或休市沿用最近开市日的有效收盘。港元按目标日参考汇率折算 |
| `last_available` | 开市日缺报价、零成交、无效价格或日历未覆盖时，持仓视图取不晚于目标日的最近有效未复权收盘。标明报价日和估算状态，不推断停牌，不补写日线。没有可用历史则不计价 |
| `no_history`、`before_listing`、`delisted` | 无历史、主数据有明确上市前或退市日期。无日期证据不推断上市状态 |
| `calendar_conflict` | 已有日历与报价日期矛盾，拒绝定价。收益序列仍用对应最近开市日的有效收盘，不能用估算价填充收益 |
| `fx_status`、`fx_date`、`fx_age_days`、`fx_cny` | 人民币为 1，港元优先同日，缺报取最近前值。无前值时港元原价仍可用，人民币折算留空 |

## 5. 验收

| 验收项 | 应得到的结果 |
|---|---|
| 双币历史与增量 | 冻结样本 5,342 个唯一观测，2026-12-29 每港元 0.85475 元、每美元 6.7002 元。离线重放不新增事实，错列、反向、漏除 100、跨日、重复和冲突均有拒绝检查 |
| 逐日匹配 | 保留 230,183 行港股日线，同日命中 220,556 行，9,627 行取最近前值，最大相隔 10 日。对每个行情日独立核对不晚于当日的最大报价日期和金额，原始汇率行数不变 |
| 沪深精度 | [安克](https://static.cninfo.com.cn/finalpage/2026-05-20/1225316090.PDF#page=1)每十股 17 元。[茅台](https://static.cninfo.com.cn/finalpage/2026-06-22/1225379934.PDF#page=1)每股 28.02423 元，按十股重编码为 float32 后与 TDX 的 280.2423095703 一致。保留来源精度，账户实收不得套用该近似数 |
| 腾讯登记日冲突 | 富途 `record_date` 分别为 2025-05-19、2026-05-18，恰与过户截止日一致。[2025 年公告](https://www1.hkexnews.hk/listedco/listconews/sehk/2025/0319/2025031900412.pdf#page=1)和[2026 年公告](https://www.hkexnews.hk/listedco/listconews/sehk/2026/0318/2026031800477_c.pdf#page=1)的登记日分别为 5 月 21 日、5 月 20 日。保留两方原值，采用经核验的公告日期，禁止对其他记录统一加两天 |
| 分派组成 | 腾讯 26 条派息明细中 22 条现金金额可对齐，另有 3 条实物分派和 1 条认购权。中银香港 2026-09-10 每股 0.29 加 0.2388 港元，100 股合资格股份税前合计 52.88 港元，只计一次 |
| 更新和隔离 | 同日多事件、停牌无行情、未来生效、修订、撤销和原件替换均可重放。失败仅影响对应日期或事件。既有行情、复权、市值和估值结果保持等价，消费只查库内事实。日常刷新仍由手工触发 |
