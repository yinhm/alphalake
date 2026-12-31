# 富途 REST 与港股通百股追踪

在项目根目录运行 `./alphalake futu permissions`。命令用 Go 标准库按[富途 AppKey 规则](https://open.futunn.com/zh-cn/api/overview/getting-started)签名，向 `webapi.futunn.com` 发送一次只读请求，无需启动 OpenD。只查[行情权限](https://open.futunn.com/zh-cn/api/quote/basic-data/permissions)，不访问持仓、资金或交易接口，不写数据库。

## 本机配置

在[开发者控制台](https://open.futunn.com/zh-cn/dashboard)的 AppKey 管理中选择 Ed25519，配对公钥并授权行情读取。仅需 `quote:read`。配置放在 Git 忽略的 `config/` 下。

| 文件 | 内容 |
|---|---|
| `config/futu.json` | `{"app_key":"控制台中的 AppKey ID"}` |
| `config/futu.key` | 对应的 PKCS#8 PEM 私钥，保留原始换行 |

私钥只留本机，勿粘贴到聊天、命令行、JSON 或日志中。两个文件准备好后检查权限和忽略规则。

```bash
chmod 700 config
chmod 600 config/futu.json config/futu.key
git check-ignore config/futu.json config/futu.key
./alphalake futu permissions
```

## 解读结果

- 请求成功表示签名通过。另看 `open_api_granted` 判断 OpenAPI 是否授权，`hk_stock_level` 表示港股证券实时行情档位，`NONE` 表示无实时权限。
- `quotas.sub_limit` 和 `quotas.history_kline_limit` 分别为订阅、历史 K 线的总额度上限。缺失保留 `null`。可用余额、历史财务覆盖和公司行动质量须单独核验。
- 失败时只报告本地错误或 HTTP 状态和业务码。遇到 `-12006` 先核对 AppKey 配对及[服务器时间](https://webapi.futunn.com/api/v1.0/server-time)，默认容许偏差 5 秒。遇到限流请稍后重试。详见[官方排查说明](https://open.futunn.com/zh-cn/api/qa/common)。

## 固定范围

[港交所互联互通目录](https://www.hkex.com.hk/Mutual-Market/Stock-Connect/Eligible-Stocks/View-All-Eligible-Securities?sc_lang=zh-cn)列出[沪港通](https://www.sse.com.cn/services/hkexsc/disclo/eligible/)与[深港通](https://www.szse.cn/szhk/hkbussiness/underlylist/)的港股通标的。2026-12-29 两份买卖名单的 708 个代码一致，剔除 41 只 ETF 后有 667 只股票。按平台、硬件、汽车、品牌、食品、医药、金融、资源、公用事业、综合地产运输十组各选十只，兼顾港股特有公司和 A/H 两地上市公司。[固定名单](../../internal/source/futu/hk100.txt)由人工分组，便于跨行业观察，无市值权重或排名含义。

资格以入选日为准。后续调出、停牌或财报较少不自动替换。入选日沪市响应、深市名单及日期元数据按来源归档，摘要见 `workspace/derived/hk-tracking/selection.json`。迁移工作区时带上这些原件、富途归档与采集收据。刷新时先核对沪市文件摘要、日期、可买卖股票标识和 100 个唯一五位代码。名单调整需重做跨所核验并显式变更范围。

## 手工刷新

在[受限独立服务](fundamental-memory-20260919.md)中串行执行。例中日期为日线截止日，香港时间 17 点以后才能使用当日，休市选上一个完成交易日。

```bash
./alphalake futu quota
./alphalake futu sync-hk workspace/alphalake.duckdb 2026-12-28
```

港股自选日线用 `PYTHONPATH=valuation/backend .venv/bin/python -m tools.watchlist --hk-symbols` 取得非空代码串，传给下述命令的 `--symbols`。仅限已登记的获批名单，按名单独立续传和重放，缺历史的证券单独回补。

明确更新全部获批组合价格时，用 `./alphalake futu sync-prices workspace/alphalake.duckdb YYYY-MM-DD`。按同一冻结名单核实固定 100 只和单独获批的 `portfolio_hk`（HK.00668、HK.02400、HK.09658），仅采日线与公司行动。首轮固定池从最早的已有行情截止日重叠，每只增补股首次加入时从 2016 年开始取可用历史，后续增量刷新。同日增补只允许追加已批准的新代码，去掉新增部分后的旧收据摘要须与已发布批次一致。按两个名单分别核对 `market.tracking_status.history_through` 和实际收盘价。用 [组合市场同步](../portfolio-market-data-spec.md#4-组合交易日与指定日期价格)核对 A/H 关联。两种同步独立留收据，共享行情和事件，禁止回退截止日。统计中的报表数含库内既有记录。

- [富途历史 K 线](https://open.futunn.com/zh-cn/api/qa/quote)的标准池与实时订阅分开。命令只报总量、已用、预留和可用数量，不输出账户和明细。按未成功股票数保守预检可用余额，未抵扣可能已占额度的代码。财报限频另行退避。
- 首轮从 2016 年开始，次轮日线从上次截止日重叠一天，财报及复权事件重新核对。收据以起止日命名。中断后同日期重跑只补未完成证券。已完成的同日批次会验证全部原件、请求摘要与分页链，不再联网或增加数据版本。此时输出的额度是原收据值。另查实时余额用 `futu quota`。
- 取数完整后一次事务写入。缺页、坏包、首次入库缺整类报表等报错不推进截止日。异常 OHLC 留原件及 `meta.validation_result` 记录，不写异常日。查新鲜度用实际交易日及各表期末，不能只看命令成功或请求截止日。
- 沪深例行维护不请求港股。未开启行情订阅、定时任务、持仓、交易、港股估值和网页发布。

## 组合基本面

明确维护港股基本面时，在已同步追踪范围的主库副本运行 `./alphalake futu sync-fundamentals <db> YYYY-MM-DD`，日期取香港今天。固定池三表由 `sync-hk` 更新，归母和资本分项在三表同步或升级时物化。此命令只联网取组合增补股的三表及两组合计 103 只的[富途快照](https://open.futunn.com/api/quote/realtime/market-snapshot.md)，不请求历史 K 线。快照使用 `issued_shares`，记录取得日，不能倒填早期股本。返回有效股本数。重跑会重新查询，原始版本留在归档中。核对三表、股本日期、原有数据及组合读数后再切换。

组合按需从主库读取，遵循[组合口径](../portfolio-design.md)。不把财报取得日期当成公告日期，不启用港股 DCF。

## 数据与查询

[跨市场模型](../decisions/026-cross-market-facts.md)统一证券、分组、日线、公司行动和报表。查询时保留来源、财年及币种。下例读取当前版本，通达信同一证券同一期末多次采集只取最新一份，富途重列按财年、期间和分表区分。

```sql
SELECT * FROM market.tracking_status
WHERE list_code='southbound_100' AND provider='futu' ORDER BY group_name,symbol;

SELECT w.symbol,d.trade_date,d.open,d.high,d.low,d.close,d.volume,d.amount,w.quote_currency
FROM classification.watchlist w JOIN market.ohlcv_daily d
  ON d.instrument_id=w.instrument_id AND d.source=w.provider
WHERE w.list_code='southbound_100' AND w.symbol='HK.00700'
ORDER BY d.trade_date DESC LIMIT 10;

SELECT w.symbol,r.fiscal_year,r.report_period,r.currency,r.total_operating_revenue
FROM classification.watchlist w JOIN fundamental.report r
  ON r.instrument_id=w.instrument_id AND r.source=w.provider
WHERE w.symbol IN ('HK.00700','sz300866') AND r.fiscal_period='FY'
  AND r.statement_type IN ('income','combined')
ORDER BY w.symbol,r.fiscal_year,r.source_record_id;
```

- 日线为未复权的港元价格，成交量为股、成交额为港元。股份交易币种不能用于推断财务报表币种。
- `market.corporate_action` 保留已生效事件。富途每股普通和特别股息分别乘十写 `cash_dividend_per_10`、`special_dividend_per_10`。明确的港元分派或配股记 `distribution_currency`。送转合计与配股数分别写 `bonus_or_split_per_10`、`rights_per_10`，按配发数除以基数再乘十。`rights_price` 为每股认购价，`scale_factor` 为拆并后每旧股对应新股数。循环小数按列精度舍入，分拆及精确分子分母查原件。未来事件仅留原件。原累计系数在归档中，`market.adjustment_segment` 的 `provider_cumulative` 按首末交易日重新定基。若原变换为 `a × 价格 + b`，锚点系数为 `a₀、b₀`，则区间系数为 `a/a₀、(b−b₀)/a₀`。没有事件记录不证明没有分派。系数对应源快照，不代表历史可见值或实际到账。
- [富途接口规范](https://open.futunn.com/zh-cn/openapi.yaml)的累计系列返回 1、5、6、7，依次对应 Q1、H1、9M、FY。期末按香港时间转换。利润和现金流为累计，资产负债表为期末。每张分表每个财务期间计一份。最新重列值没有可靠公告时间，不纳入沪深时点查询。未列研发不补零。
- 查询完整原始项目用 `./alphalake export-financial-source workspace/alphalake.duckdb HK.00700 --period 2025-12-31`。输出该期末所有当前分表的原始报告对象、表种、原页 SHA-256 和从 1 开始的行号。归档损坏或找不到报告时失败。历史版本沿采集收据与 `meta.artifact` 查原页。

## 现金分派补证

单独按指定名单运行。只访问[历史分红派息](https://open.futunn.com/zh-cn/api/quote/fundamentals/dividends)，无需请求历史日线、刷新财报或发布网页。先登记名单和对应行情源的行动，再按需执行对应的一条。

```bash
./alphalake futu sync-dividends workspace/alphalake.duckdb coverage_500
./alphalake futu sync-dividends workspace/alphalake.duckdb southbound_100
```

按北京时间在 `workspace/derived/dividends/` 留当日收据，原件按内容归档到 `workspace/futu/`。同日重跑校验并复用已完成请求，跨日重新查询。触顶按支付日拆窗，单日触顶或分窗与无过滤结果不一致时停止该批发布。完整性以已取得的记录为限，特别注意无支付日的记录可能不在分窗内。失败可同日续采，坏原件需查明原因后恢复。

`Stocks` 为证券数，`Pages` 含分窗，`SplitWindows` 为触顶证券数。`CashActions`、`Matched`、`Records`、`PayDates` 依次为当前行动快照全历史的现金行、补证关联行、采用的登记日行及有支付日的行，可能含首根日线前或未来事项。匹配中 `CrossCurrency` 只确认异币关联，`StatementPrecision` 保留港币分项与结构化合计的精度差，`FloatBoundary` 表示沪深原始浮点数可由半分边界重现。`Combined` 表示同一行动关联多行披露，会和精度项重叠。配合[按日查询与证据约束](../portfolio-market-data-spec.md#补证如何落库)复核，勿据此入账。

## 升级

schema61 至 68 先停写，确认无 WAL。在受限服务内使用新程序和未占用的候选路径。升级到 schema69 会按已登记原件校验哈希并重建现行富途财报，新增九个跨市场分项列，复用五个既有字段。购建现金流保留原始正负号。此前 schema67 升到 schema68 时在公司行动表增加分派明细列，按现行名单和已绑定原件离线重验，保留原采集日期。原件损坏或既有匹配缺少明细时回滚。schema66 及更早版本还安装汇率查询宏及补证列，首次补证用上面的命令。schema65 及更早版本还更新[财务查询](financial-storage-redesign-20260925.md#历史补齐与共享血缘)和版本记录。schema64 及更早版本还会升级[日线存储](valuation-quote-window.md#日线存储维护)。schema63 及更早版本已有港股时必须带上原始归档，程序逐页验证原件。

```bash
export ALPHALAKE_WORKSPACE="$PWD/workspace"
candidate=workspace/derived/market-candidate.duckdb
./alphalake upgrade-market-model workspace/alphalake.duckdb "$candidate"
./alphalake import-coverage-watchlist "$candidate"
```

从 schema63 升级时，公司行动表增加特别股息与分派币种两列，追踪视图区分历史日线与报价窗口并取已生效股本。升级时按归档路径、哈希、证券、日期及原有条款复核，补回已生效的公司行动细项。已有正式池不用重新登记。第二条命令仅用于首次按冻结指针校验并登记沪深正式池，需要原工作区的范围与分层文件。仅做港股追踪无需导入沪深名单。已有港股批次用上次完整截止日重放，其他日期会申请新采集。核对证券与分组、原表内容、分表及原件、公司行动和除权日前后系数、沪深导出、重开与体积，切换前保留可回滚的旧库和旧程序，协调切换程序与主库。重开验收后按工作区约定清理备份并记录路径、哈希和原因。写连接沿用 16,384 行分组。
