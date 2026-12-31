# 估值行情窗口同步

`sync-valuation-quotes`只取得原生估值实际消费的近期行情窗口。在线`publish_native_valuation`已改用此入口；完整日线由`sync-daily`/`sync-daily-all`负责。

## 行情范围契约

日常历史维护按[同步指南](../../skills/alphalake/references/daily-sync.md)读取当前自选，显式传 `--symbols`。下表为底层命令语义，省略范围会恢复正式池同步。

| 入口 | 无范围参数的行为 | 明确指定 |
|---|---|---|
| `sync-daily-all` | 正式池逐股取最近十年可得历史，已有历史按证券续传 | `--symbols` 或 `--all-market` |
| `sync-actions` | 正式池逐股替换完整 GBBQ 和可识别股本 | 同上，`--force` 仅用于已核实的快照缩短 |
| `calc-adjustments` | 正式池按内容变化离线更新前后复权区间 | 同上，不联网 |
| `sync-valuation-quotes` | 正式池按指定截止日取短窗 | `--symbols` |

日线、公司行动和复权默认另含组合专用的沪深增补股票与场内基金。名单独立于研究池，不进入估值短窗。

明确批准增补沪深股票后，将代码登记于 `workspace/portfolio/equities.json`，例如 `{"date":"2026-12-30","symbols":["sh688825"]}`。使用 `./alphalake import-portfolio-equities "$ALPHALAKE_DB"` 在候选库登记 `portfolio_equities`，与正式研究池重叠时拒绝。对新增代码逐项执行下述三个命令，加 `--symbols sh688825`。

在已核实沪深人民币场内基金身份并明确批准后，使用 `workspace/portfolio/funds.json`，格式为 `{"date":"2026-12-30","symbols":["sz161130","sh511880"]}`。用 `./alphalake import-portfolio-funds "$ALPHALAKE_DB"` 登记固定名单，按 `market.tracking_status` 核验。注册后名单丢失或与库内哈希和身份不符时停止默认批次，不自动扩容。定向补采可对三个命令分别用 `--symbols sz161130,sh511880`。

研究池默认名单取 `classification.watchlist` 的 `coverage_500`，核对冻结指针、清单哈希、分层和身份。名单未登记或不一致则失败。单股 `sync-daily <db> <symbol>` 等同于日线命令显式指定一股。指定代码须已登记，重复去重，缺失单列失败。只有显式全市场日线和行动批次刷新全目录，全市场首次取该来源全部可得历史。保留池外旧记录。专业财务独立按报告期全量导入。港股通用[富途固定池](futu.md)，不混用复权系数。

`calc-adjustments` 每批最多 32 只，按证券分别汇总完整日线和公司行动，再比对上次签名。仅输入变化或首次计算的证券加载明细并逐股提交。无完整日线也会跳过，核对覆盖时须另查历史范围。

## 样本核验

```sql
SELECT list_code,provider,count(*) AS members,count(history_through) AS with_history,
       sum(history_rows) AS bars,min(history_from),max(history_through),
       count(capital_date) AS with_capital,sum(actions_after_history) AS beyond_history
FROM market.tracking_status GROUP BY ALL;
```

`last_trade_date` 包含短窗。`history_through` 只看已同步的原价历史，用作股本生效上界。股本和公司行动源表可含未来事项，不能直接取全表最后一行。复权区间只连接同来源、同证券的历史行情，前复权按最新行情定基，后复权按首日定基。累计减去现金分红后，早期前复权价可能为负。不能据此计算比例收益、对数或投资组合盈亏。原价、股份变动和实际现金流须分别记账。

## 指定短窗示例

```bash
mkdir -p workspace/derived/quote-review
alphalake sync-valuation-quotes workspace/alphalake.duckdb \
  --symbols sh600004,sh600006,sh600008,sh600009,sh600010 \
  --date 2026-09-29 --report workspace/derived/quote-review/source.json
```

本机须在已核验MemoryMax的独立systemd服务中运行，与其他主库写入、大导出及全套测试串行。输出JSON包含运行号、公司数、写入观测数、整份清单是否已处理及失败清单；可用`--report`另存不覆盖的结构化收据，绑定日期、完整symbols清单和落库运行状态（先创建其父目录）。存在失败时退出非零，正常公司可以保留为partial运行，不伪造整批成功。

## 数据边界

- 窗口为指定行情截止日前14个自然日至截止日，含两端。当前估值按信息截止时中国最近已结束收盘竞价的日期选择，15:00之前最多取前一日；实际交易日期由TDX返回，不猜节假日。财报期末和股本基期不截断当前价格。
- 必须已有沪深人民币股票身份，分别核对行情截止日、当前和每根行情所属日；代码复用或身份不明拒绝。此入口不刷新全量证券主数据，身份缺项须另行补链。
- 复用上游SDK分页与既有hosts轮询、每次请求最多三节点。翻页到窗口下界即停止；SDK传输页可能仍包含窗口外及截止日后的行，入库前过滤。不是声称服务端只传输窗口内数据。
- 运行数据集为 `valuation_quote_window`。有效窗口和完整历史同步都写 `market.ohlcv_daily`，每个证券每个交易日只有一条当前未复权日线，跨来源冲突拒绝整笔写入。窗口按批将通过校验的行情和运行终态一起提交。个别失败保留其余证券，运行取消或事务失败整批不写入行情。
- `history_synced` 只由 `daily_ohlcv` 置为真，表示该日经过历史同步，不能证明整个区间没有缺口。复权、内容签名、历史续传和状态中的历史日期只看这些行。窗口不修改历史标记或隔离重试检查点。
- `meta.daily_receipt` 只保留观测编号、价格版本编号、运行编号和记录时间。相同价格跨运行复用版本，同次运行原样重放不新增记录。数值发生变化才将旧版本转入 `market.ohlcv_archive`。旧库中只有取消等无效运行的价格也留在归档，不能进入当前日线。
- `market.quote_evidence` 是按价格版本关联采集凭据的视图，包含历史审计记录。按时点取价须关联 `meta.ingest_run` 核对以下条件，不能直接对视图取最新行。
- 沪深收盘竞价于15:00结束（[上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)、[深交所规则说明](https://investor.szse.cn/knowledge/stock/deal/t20191204_572383.html)）。取得运行须在对应交易日15:00或之后开始；盘中取得不因后来等待而变成收盘证据。仅使用未复权收盘价；市值沿用已批准的价格×报告期总股本代理，明确保留股本基期，不声称股类价格和当前股本已完整。
- 原生导出和精确日期行情查询接受完成/部分完成的窗口运行，并保留原有取得时间、运行结束时间及信息截止条件。失败、取消和未结束运行不作为可用报价。
- 上游空响应或返回的行情全部早于窗口起点，按既有`tdx.Hosts`轮询规则最多尝试三台服务器，再记录窗口失败；不能把空响应直接当作成功、停牌或退市。已提交的其他证券观测及原有有效报价保留，不用零价格填补。
- 空窗口、非法价格、重复日期、身份或来源不一致显式失败并记录诊断；不补前期价格、不填零。重复在线取得是新的观测证据，不宣称零写入重放。

历史样本数值、运行标识及测试收据见[验收记录](../history/valuation-quote-window.md)；当前交付数量统一见[项目状态](../implementation-status.md)。

回归覆盖窗口过滤、时点、身份与来源拒绝、历史同步标记与检查点隔离；五家、20家、40家在线采集均为限定范围验收，不等于全市场最新或完整在线发布周期。后续按[发布手册](system-delivery.md)执行候选核对，不重复全市场DCF。

## 日线存储维护

当前价与归档价使用 `DECIMAL(18,6)`，单价绝对值须小于一万亿，成交额保持 `DECIMAL(30,6)`。同一证券、交易日、不同来源不得自动决定胜者。切换来源需另行核实覆盖时段、原价、复权与修订证据。

普通同步只排序本次写入。历史大量补采或单股扫描明显放大时，才在独立受限服务内运行下列命令。使用新的候选路径，暂停写入并确认无 WAL。压实会重写全库，需预留副本和临时空间。

```bash
# 旧库 schema61–65 先升级。已是当前版本可直接以主库作压实输入。
./alphalake upgrade-market-model "$source_db" "$upgraded_db"
./alphalake compact-database "$upgraded_db" "$candidate_db"
./alphalake status "$candidate_db" --json
```

压实按 `instrument_id, trade_date` 重排日线，核对各表行数和内容摘要、序列位置，只生成候选。新旧库对比日线和归档逐值、采集凭据、来源、历史标记、复权和估值导出。用 `EXPLAIN ANALYZE` 比较单股历史、跨证券单日、续传边界，记录实际文件大小、首轮及预热耗时。确认收益并留可回滚的库和程序后才切换，重开复验。

## 旧库迁移

从 schema60 升级时，暂停写入并确认源库已正常关闭且无 WAL。在受限独立服务中执行，候选文件必须尚不存在。

```bash
mkdir -p workspace/derived/daily-migration
./alphalake upgrade-daily-bars workspace/alphalake.duckdb workspace/derived/daily-migration/candidate.duckdb
./alphalake status workspace/derived/daily-migration/candidate.duckdb
```

转换只处理候选副本。核对旧历史行的来源和值，保留原观测编号、运行、时间和价格版本，检查覆盖及证据摘要后删除旧表、索引和序列。其他表保持原样，释放的块留给 DuckDB 再用。正常入口不自动升级。发布前核对历史日期与价格、全部采集凭据、估值窗口结果及其他表，保留原库与程序供回滚。切换后重开复验，按[工作区规则](project-rules.md#工作区归档与清理)清理临时副本并留收据。
