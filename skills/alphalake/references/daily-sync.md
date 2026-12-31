# 日常手工同步

本文是入口与核验指引；参数和语义用命令帮助和本次收据核对。所有命令从已定位的项目根目录运行，重型命令必须在Skill所述独立限额服务内执行，不能直接在交互终端启动。

## 状态与参数

先核对本地发布及最近维护收据；必要时用`./alphalake status workspace/alphalake.duckdb`查询主库。网页财务范围及运行版本来自`workspace/derived/system-delivery/valuation.sqlite.delivery.json`指向的`run.json`、`codes.txt`和`freshness.json`；来源未请求、旧缓存及报价滞后分别保留。

从现有配置设置变量，不把历史示例当默认：`ALPHALAKE_DB`为主库，`ALPHALAKE_WORKSPACE`为配套归档根，`ALPHALAKE_PYTHON`为已安装后端依赖的解释器，`ALPHALAKE_RECEIPTS`为本轮新收据目录。报告期、窗口、范围及网页地址按对应任务核对；创建收据父目录，保留前后查询和版本，不向workspace顶层散放哈希与日志。

在隔离服务中执行只读健康检查。维护前后分别留存 JSON，核对错误、警告、采集／发布差异、预告关联及研究版本。不要复用旧健康结果，也不要用本地检查替代上游收据。只查状态时不自动刷新。

```bash
./alphalake delivery health > "$ALPHALAKE_RECEIPTS/health.json"
```

## 监控与续跑

从各来源最近一次完整收据还原窗口。财务发布、预告、参考和宏观可能在不同批次完成。将本次范围、来源窗口、目标交易日、原发布版本、服务名和分阶段日志放进同一新收据目录。先查是否已有运行中的维护，避免重复启动或并发写主库。

```bash
systemctl show "$UNIT" -p ControlGroup -p MemoryMax -p MemorySwapMax \
  -p ActiveState -p SubState -p Result -p ExecMainStatus \
  -p MemoryCurrent -p MemoryPeak -p CPUUsageNSec
journalctl -u "$UNIT" -n 20 --no-pager
```

若输出已重定向，另读阶段日志及来源收据。多次采样比较 CPU、内存和实际传输／写入，判断是否仍有活动。代码分区、清单、整包下载和写库分别观察，日志暂时不增长不触发重启。行情完整收据在批次结束后核对，不能用网络字节、WAL 大小或连接数猜成功家数。写库期间不要另开进程抢读主库。`--remain-after-exit` 的 `active/exited` 表示进程已结束，须再核实退出码和收据。

中断后先查最后一次成功提交和失败阶段。财务与行情的部分失败由 `./alphalake delivery native` 分别 按本轮冻结范围、实际退出码及原始收据判定。校验不通过不得跳过。已验收来源可从缺失的阶段继续，复用前核对范围、日期和版本，保留原始失败记录。更新主库后若需发布，走 `local` 验收并关联本轮收据，不重复在线拉取。单独失败的预告或宏观不冒充财务发布失败。

## 业绩预告刷新

健康检查分列网页基期与下一季末的本地预告。普通刷新沿用已确认的报告期与上次完整公告窗口起点，结束日延至本次中国日期。下列三条命令默认在锁内取 `coverage_500` 与 `derived/earnings-guidance/scope.json` 分类名单的交集。显式指定其他范围时才统一加 `--scope-file`。保留不符合预告范围的家数，不能把无预告观测解释为公司未披露。

```bash
./alphalake earnings-guidance "$ALPHALAKE_DB" \
  --workspace "$ALPHALAKE_WORKSPACE" --period "$GUIDANCE_PERIOD" > "$ALPHALAKE_RECEIPTS/before-query.json"

./alphalake sync-earnings-guidance "$ALPHALAKE_DB" \
  --workspace "$ALPHALAKE_WORKSPACE" --period "$GUIDANCE_PERIOD" \
  --start "$NOTICE_START" --end "$NOTICE_END" > "$ALPHALAKE_RECEIPTS/sync.json"

./alphalake earnings-guidance "$ALPHALAKE_DB" \
  --workspace "$ALPHALAKE_WORKSPACE" --period "$GUIDANCE_PERIOD" > "$ALPHALAKE_RECEIPTS/after-query.json"
```

各命令顺序执行、分别检查退出及stderr。返回契约是`earnings-guidance-ingest-v1`和`earnings-guidance-context-v1`。源目录按期间完整归档，写入和查询分母按本轮清单核对。范围缺失、交集为空或校验失败时不得退回全市场。

TDX源标识关闭不缩减既有范围：唯一历史身份可保留为范围成员，但每条公告仍按日期严格解析；关闭后无有效身份的公告保持pending。未知、未来、多身份歧义或重叠区间仍拒绝，不能为继续刷新而重开标识或剔除公司。

窗口全部完成后仍要确认关联步骤成功。来源已完整但关联报错时，修复后使用原窗口离线重放，不重复下载。核对每来源／窗口run ID、`status`、`source_rows`、`observations`、`inserted`、`documents`及`document_failures`。东财按报告期返回取得时的当前预告，巨潮窗口按公告日期，不能称二者共享历史截止。默认同时归档PDF；只有用户明确只要目录时才用`--metadata-only`。分页数量变化由既有有限窗口拆分处理，拆分后仍失败就保留失败，不能去重拼接不完整页冒充完成。

用同一命令追加`--offline`并另存收据，再重开查询；检查未变化输入新增观测／关系为0、查询逐字节一致，归档损坏必须失败。离线仅证明归档可重建，不认证此时上游最新。

比较前后查询：新公司、新公告、同事件内容修订、仅公告身份关联分别报告。`linked`只说明唯一身份关联，不表示金额核验；有PDF但无东财区间仍只有公告证据。`no_observation_stored`不是预测为零。预告不得填正式报表／TTM、不自动取区间中点、不用净利润替代EBIT、不自动修订故事或网页默认；本任务不重导SQLite。

## TDX财务刷新

历史窗口沿既有配置设置`FINANCIAL_LATEST`；用户要求当前／最新财报时，须实时核对上游清单及非空整包，再明确本轮`FINANCIAL_PERIOD`。当前网页基期只是比较基线，不能据此判断上游未更新或继续截断新季度；清单有条目也不证明包中有记录。避免未来占位包或为凑齐历史扩采早年。

专业财务按报告期全量导入沪深记录，保留混合原包及现有范围检查点，不能按股票池裁剪。只更新指定一期时，将下方的范围参数替换为 `--from "$FINANCIAL_PERIOD" --through "$FINANCIAL_PERIOD" --latest 1`。仅设上界可能选到更早的包。核实收据中的实际包名、报告期及有效记录数，指定期为空时说明缺口，不改用上一期。用户只要下载时先核对命令是否写库，`sync-financial`包含入库操作，不能当成纯下载命令。

换发布基期时明确未披露公司的处理：保留证券和真实缺项，不用旧期冒充本期；尚未明确切换时先完成来源同步和候选核验。上游历史包也会修订，大小／MD5失配先复查本次清单与文件版本，不能沿过时清单反复下载或用本地哈希改写预期值。

```bash
./alphalake sync-financial "$ALPHALAKE_DB" \
  --through "$FINANCIAL_PERIOD" --latest "$FINANCIAL_LATEST" \
  --report "$ALPHALAKE_RECEIPTS/financial-source.json"
./alphalake materialize-fundamentals "$ALPHALAKE_DB"
```

升级 SDK 后用 `go version -m ./alphalake` 对照 `go.mod`，确认使用 `github.com/injoyai/tdx/v2`。沪深股票／ETF 日线成交量已是股／份，核对时不再乘 100。港股扩展行情不在日常刷新范围。

健康检查 `alphalake-health-v2` 从 `database.latest_financial` 读取已入库期间。标准查询及导出只读库内事实，不提前检查缓存或挂载原包。需要验证参考原件时单独执行 `./alphalake audit-native-references <db> --as-of <RFC3339>`。

财务同步在线优先校验`tdx-cache/gpcw.txt`及本地ZIP；清单未变不重复下载。专业财务使用已批准的计算服务器独立连接，行情／分类仍按上游`tdx.Hosts`顺序；各请求最多三台，专业财务仅用 calc.tdx.com.cn 和 calc2.tdx.com.cn，不足三台不循环。禁止另找HTTP后备、重启或分段重组。上游失败可以明确使用可信缓存，不称最新；显式离线加`--offline`，不触网。只有确实要处理全部缓存时才用`--all`。

源维护收据`alphalake-financial-sync-v1`列运行、缓存回退和错误；partial时先核对哪些范围实际提交，不凭非零退出把全部成功事务丢弃，也不把旧事实冒称本轮完成。标准物化后重开检查增改删及缺项。公告日期／CNINFO关联不足不阻断有效当前数值，单位、身份、期间及语义冲突仍拒绝。单纯财务刷新不代表网页更新。

## 人民币中间价

仅在要求维护外管局汇率时执行。港元、美元同一响应，标准值为每单位外币折合人民币元，等于原值除以 100。用 `YYYY-MM-DD` 指定 `FROM`、`TO`，含首尾，跨年自动分窗。增量从上次成功收据的 `last` 重叠一天到本次截止日。只查询时仅执行第二条命令。

```bash
./alphalake sync-fx "$ALPHALAKE_DB" --from "$FROM" --to "$TO" --python "$ALPHALAKE_PYTHON" > "$ALPHALAKE_RECEIPTS/fx-sync.json"
./alphalake fx-rates "$ALPHALAKE_DB" --from "$FROM" --to "$TO"
```

核对每窗实际起止、两币金额与 `no_fixing_dates`，不可把漏窗或无报价当作零。失败按收据的 `from`、`to` 单独重试，离线复验给同步命令加 `--offline` 并另存收据。历史可用性查询加 `--as-of`。中间价只作参考，不代替结算价格，不用未来价格填缺日。

组合查询按币种优先同日，缺报用最近前值。核对 `day`、`fixing_date`、`age_days` 和 `status`，分别报告 `same_day`、`carried_forward`、`missing`。无前值不补，不把延用计为新观测。固定版本估值汇率仍需同日。

## 组合市场数据

仅明确要求刷新跨市场基础数据时，使用候选库，`TO` 取两地已收盘日期，香港时间 17 点后才用当日。只查询时仅执行末条，`TO` 为目标自然日。命令使用港交所年历、腾讯指数和东方财富代码对，无需密钥，不读取理杏仁或账户。个股行情与外管局中间价分开维护。

```bash
./alphalake sync-portfolio-market "$ALPHALAKE_DB" --through "$TO" > "$ALPHALAKE_RECEIPTS/market.json"
./alphalake sync-portfolio-market "$ALPHALAKE_DB" --through "$TO" --offline > "$ALPHALAKE_RECEIPTS/market-replay.json"
cmp "$ALPHALAKE_RECEIPTS/market.json" "$ALPHALAKE_RECEIPTS/market-replay.json"
./alphalake portfolio-prices "$ALPHALAKE_DB" --date "$TO"
```

如东方财富断连且当前任务允许继续使用已发布对照，可显式加 `--reuse-pairs` 重新执行第一条，报告 `pairs_fetched_at` 和名单沿用，不能声称本轮更新了对应关系。

明确刷新组合行情时，沪深按下文历史日线范围同步。香港时间 17 点后运行 `./alphalake futu sync-prices "$ALPHALAKE_DB" "$TO"`，覆盖港股通 100 只及独立登记的 `portfolio_hk`（HK.00668、HK.02400、HK.09658），不刷新财务。先执行个股，再同步上面的指数、日历和 A/H 关联，按组合折算需要核对当日外管局汇率。仅查询时不触发同步。

核对收据的两条指数、日历跨度及 A/H 配对变化。收据不一致或交易日不符先核原件及交易所公告。按各追踪名单分别报告当日收盘、前价估算、无可用历史、报价日和汇率日。`last_available` 只算可展示，不算当日同步。休市沿用须对应最近开市日，港股通关闭不能代替香港休市。缺日不能自行解释为停牌。指数为价格点位，不计入股票和人民币金额。重开核对后按主库切换约定发布，保持网页与研究范围不变。

## 分派补证

只在指定补证时运行。按范围执行对应一条，日常沪深行情不触发港股请求。

```bash
./alphalake futu sync-dividends "$ALPHALAKE_DB" coverage_500
./alphalake futu sync-dividends "$ALPHALAKE_DB" southbound_100
```

同日按收据续采并验原件。对照每批的证券数、现金行动、匹配、登记日和支付日。分开汇报全历史与日线区间，来源冲突查看 `market.corporate_action.dividend_match`。按收据分列精度差和异币关联。多笔数 `Combined` 可与精度项重叠。展开 `dividend_components` 逐笔看原币、财年及来源，不累加复权金额和分派金额。异币不推定换汇价，支付日不同不合并。港股 `reported_record_date` 不能推定资格，`record_date` 仅用已复核公告，支付日不等于到账。刷新行情时自动用已有证据重验，无需重新联网取派息。

## 行情、参考与公告

**仅刷新用户自选**。明确要求按自选维护时，在项目根目录运行 `codes=$(PYTHONPATH=valuation/backend .venv/bin/python -m tools.watchlist --tdx-symbols) || exit 1`，确认非空，给下述三个命令分别追加 `--symbols "$codes"`。名单含沪深基金，不能用作估值分母。空名单或读取失败时停止，不回落到默认名单。港股仍须明确授权。网页和后台批量加入都是用户操作，不按持仓或研究批次回填自选。

**历史行情与公司行动**。日常维护在隔离服务中按顺序执行，默认校验冻结指针、两份文件的哈希、500 家身份及主库分组。组合增补股票按 `workspace/portfolio/equities.json` 与 `portfolio_equities` 核验，组合基金按 `workspace/portfolio/funds.json` 与主库 `portfolio_funds` 核验，三个命令均自动包含两类已登记标的。仅在明确批准时按 `docs/guides/valuation-quote-window.md` 登记名单。定向同步只用 `--symbols`，分别核验日线、行动和复权，基金份额不乘 100。首次建库先核对身份与名单，再用 `import-coverage-watchlist` 登记。正常续传不重新选样或登记。

```bash
./alphalake sync-daily-all "$ALPHALAKE_DB"
./alphalake sync-actions "$ALPHALAKE_DB"
./alphalake calc-adjustments "$ALPHALAKE_DB"
```

复权命令批量核对输入签名，按证券重算和提交。核验时分清签名未变与没有历史日线，两者都计入 `skipped`。不能用跳过数证明历史覆盖。

首轮取最近十年可得日线，后续批量读取各股最后历史日和隔离日期，逐股从较早的日期续传。跨源同股同日冲突须停下核实，不能覆盖。日常同步不重排全库，明确要求时按 `docs/guides/valuation-quote-window.md` 离线压实并验收。GBBQ 每股返回完整事件和可用股本。按来源核对 `market.ohlcv_daily` 的 `history_synced`、公司行动、股本、复权区间、首末锚点及各阶段运行状态。按 `market.tracking_status.history_through` 核对已生效股本和 `actions_after_history`，未来事项不能提前计入。短历史、无事件、未交易和失败分开报。失败只用 `--symbols sh600519,sz300866` 等指定实际失败名单重试。不能自动用 `--force`、`--all-market` 或批量刷新证券目录。

- **仅收盘报价**。用 `./alphalake sync-valuation-quotes "$ALPHALAKE_DB" --date "$QUOTE_DATE" --report "$ALPHALAKE_RECEIPTS/quote-source.json"`。默认也是正式池。明确指定子集才传 `--symbols`。选最近已完成交易日，区分目标日、较早报价、身份未决及失败，不猜停牌。短窗只写行情与采集证据，不推进历史检查点。已完成当天历史同步时先核对 `export-valuation-quote`，无需重复拉取。
- **人民币利率**：仅该来源刷新用`./alphalake sync-cny-yield "$ALPHALAKE_DB" --python "$ALPHALAKE_PYTHON"`；来源发布日、生效日和取得时间分开，不能把国债收益率叫公司WACC。
- **达摩达兰等既有参考**：获准联动交付时用 `./alphalake delivery native --sync-references` 加本轮发布参数。仅刷新来源时从已有收据核对各源同步命令和适用窗口，串行执行并逐项留收据，不复制另一份数据集／下载地址列表、不另建参考库。US／Global不互换，缺公司关联不猜映射。刷新参考不自动批准新预测参数。
- **正式公告目录／原文**：仅请求该来源或有明确核验用途时，沿`sync-filings`确定公告窗口与证券范围；预告任务用上面的独立入口。不要为日常财务可用性全量扩采PDF或建立PDF数值主源。

这些任务只更新主库。若同时要求网页交付，沿下一节发布；参考／行情已完成在线刷新时，保存真实同步日志与local发布之间的关联，不把local收据改称在线全来源刷新。

## 宏观定期统计

仅沿现有统计局、人民银行、财政部发布目录刷新；无需证券范围、财报报告期或估值重算。用户只要求宏观时不附带财务／报价同步，已有国债与汇率沿原入口，不另存宏观副本。

```bash
./alphalake sync-macro "$ALPHALAKE_DB" \
  --workspace "$ALPHALAKE_WORKSPACE" --source all > "$ALPHALAKE_RECEIPTS/macro-sync.json"
./alphalake sync-macro "$ALPHALAKE_DB" \
  --workspace "$ALPHALAKE_WORKSPACE" --source all --offline > "$ALPHALAKE_RECEIPTS/macro-replay.json"
./alphalake macro-series "$ALPHALAKE_DB" > "$ALPHALAKE_RECEIPTS/macro-series.json"
./alphalake macro-data "$ALPHALAKE_DB" --latest > "$ALPHALAKE_RECEIPTS/macro-latest.json"
```

`--source`可限定`nbs`／`pbc`／`mof`。逐个核对`alphalake-macro-sync-v1`收据的请求／成功数据集、统计期、发布ID、观测与新增、未来空占位和失败；同版离线新增应为0且版本不变，首次升级解析器需要比较系列、统计期、值和元数据，并区分解释新增与上游修订。原文坏档必须失败，partial不能称全量最新。各类最新期不同，不用今天或URL日期补发布时间；百分比已规范为小数，PMI仍为指数点。金额、同比及可比口径不可混算。

宏观保留来源修订，不宣称严格历史PIT。它为经营判断提供证据，不自动把GDP／CPI／信贷变化代入公司增长、利润率、永续增长或WACC；不导出到财务SQLite，不发布网页财务库。当前库版本与迁移先查状态页，不能对旧库直接强制初始化。

用户同时要求宏观网页交付时，使用`./alphalake delivery macro publish`，从同版主库取得快照、逐条核对点评中的系列／期间／值，再发布`workspace/macro`。点评稿放其`editorial/`，明确作者、审核时间及限制；新数据与旧点评证据不符必须拒绝，不能跳过校验强发。使用新期次ID修订，相同内容重放复用原期次；`validate`及实际`/api/macro/latest`、`/macro`／历史固定链接核验成功才称页面更新。请求侧不启动Go或读DuckDB，宏观发布不走财务SQLite发布器。

现有历史曲线来自本期来源提供的旧期间，历史页面只从真实发布起积累；不为凑历史归档回造旧点评。普通`sync-macro`只更新主库，不等于阅读页已发布；只有要求宏观页面交付时才执行上述发布，不自动安装调度。

深化投资研究时：用`./alphalake delivery macro compare --before <前期ID> --after <本期ID>`区分新统计期、补历史、覆盖扩大、值修订、仅来源及口径变化。来源ID或导出时间变化不等于经济变化；缺共识不称超预期。点评按消费、制造设备、成本价格、地产、出口、信用财政选择有关经营暴露，写支持／反证、公司取证及下一观察事件，不自动改参数或发受益股排名。长专题沿已有`research_note`登记并直接引用宏观固定文件；不重复拷贝数据，新报告与宏观页面相互链接。只有点评更新时如实报告标准观测变化为0。

## SQLite与网页交付

默认分来源维护后走 `local` 发布。即使全量导入财务，也不能为日常报价把发布全名单传给行情同步。`online --published-scope` 会逐股抓取整个发布范围，仅用于明确请求全范围行情的交付。用户要求刷新并发布时，沿`./alphalake delivery native`执行，不能只复制导出的SQLite。发布目标、实际消费该目标的`WEB_URL`、财报期必须明确；沿`--published-scope`在锁内冻结现行规范证券ID、ticker和名称，首次建范围或主动扩缩时使用经核验的`--codes-file`。

个股缺数、无报价及源标识关闭不阻断其他证券发布；核对`publication_quality`的来源身份状态和例外，保留全范围及正常缺项422，不删证券、不续写标识、不从旧SQLite拼数。身份冲突／复用的个股隔离数值，范围漏行、快照损坏、ready计算失败及实际网页不一致仍拒绝或回滚；不能把放行个股缺项理解为跳过整批验收。报价保留真实日期和既有窗口，不因缺报价猜停牌／退市。

```bash
./alphalake delivery native \
  --database "$ALPHALAKE_DB" --output workspace/valuation.sqlite \
  --period "$FINANCIAL_PERIOD" --published-scope \
  --source-mode local --web-url "$WEB_URL"
```

`local`仅导出已有事实、原生API验收及原子发布，不能加`--sync-references`或报价日期。`offline`重放财务缓存，可按请求加`--sync-references`，不刷新行情；`online`必须有显式最近已完成交易日`--quote-date`，既有参考可加`--sync-references`。公告目录只按请求补采，不为此暗中扩大来源。

原生发布收尾自动轮换上版、清理已登记的过期验收文件。核对 `cleanup` 的状态、字节数和警告；清理待核与发布失败分开报告。保留研究引用的 `keep` 标记和未完成的迁移备份。严禁按日期清空 derived。

仅在手工切换主库时，将已关闭且无 WAL 的切换前库留在 `derived/system-delivery/migration/pending.duckdb`，不得覆盖遗留 pending。新库重开复验通过后，同目录写 `verified.json`，填 `status=verified`、新主库 `published_sha256`、切换前库 `before_sha256` 和旧回滚库 `previous_sha256`（不存在填 null）。随后以 local 模式完成网页验收，核对 `cleanup.migration` 和 `previous.duckdb`。普通同步跳过此步骤。

读取发布收据及实际HTTP复验，成功才报告网页已更新；失败回滚，保留候选、来源失败、拒绝和完整分母。同信息截止的local重放应复用已验证内容；仅元数据变化不要求替换网页文件。没有明确发布目标时完成可独立验证的来源刷新，列明仍缺的部署信息，不能猜主机或把主库更新称生产发布。

季度预告必须分别看标题截止期和实际经营起始日：巨潮v4排除公告编号中的年份，东财v3与巨潮v4对无法区分累计／单季的季度标签保留`unknown`，不将其自动计为7–9月。解释版本升级沿同一窗口离线重建，新增ID先判断是否仅重解释；来源取得时间、公司数和金额需另行比较，不能称为新增上游公告。

机器检查主库用`./alphalake status workspace/alphalake.duckdb --json`，先看`schema_supported`；旧的人类文本输出不能直接`json.load`。累计validation计数不代表本轮新增失败。发布stdout为JSONL，当前结果读delivery收据指向的`run.json`；按 `status=published` 读取 `publication.web_checks`，按 `unchanged` 读取顶层 `web_checks`。计算复用的检查没有`http_status`，应核对实际`calculation=reused_verified_inputs`、完整范围及发布哈希。不要把收据格式判断错误当来源或网页失败而重复在线同步；多命令包装须前置失败即停。若先单独同步参考再 local 发布，核对来源收据与 `freshness.json` 的 `references.releases` 和 `references.wacc_releases`，发布阶段未请求采集不能推断主库未刷新。

### 显式补齐财务历史

用户授权扩大历史时，`sync-financial <db-path> --all --from YYYY-MM-DD --through YYYY-MM-DD`按上下界选择清单中的真实包；未提供`--from`不改变既有选择。先在未发布副本执行`extend-financial-history <source-db> <new-candidate-db>`，复用官方定义一致的历史映射及源归档，验收后协调替换主库与消费快照。当前普通审核映射可追溯至2015年；已有更早有效映射和后续语义版本保留，单位／期间不一致及同名歧义不自动扩展。历史缺包须单列尝试及失败收据，不把缓存缺失称为上游没有。Stock显示10年度／40季度，支撑窗口48季度；估值的必需历史仍按实际方法决定。

## 公司故事索引

维护收据在 `derived/daily-maintenance/current.json` 的 run 目录保留 completion.json、guidance-verified.json、macro-final.json，预告及宏观未核单列。获准联动更新选股时，在交付结束后用独立 1 GiB 服务串行运行 `./alphalake research screen stories`。核对范围、近期修订、诊断及报价后加 `--activate` 刷新固定池故事索引，复验当前 API。仅汇总已登记条件，不恢复批量研究，不以原生基线覆盖故事，不切到其它组合。

用户明确要求复验已交付估值时再运行故事核验。常规刷新不自动重估。只有要求核对期后资本时才运行联网的事件检查，保留未知、未观测及有事件三类。复核股本日和报价日各自最近的记录，分开列现金分派、送配股、总股本与流通量变化，以及股类代理或精度冲突；核对 `capital_review.bridge` 的逐笔股本连续性和分派明细，送转与上市不重复计股。每股派息不直接抵扣估值，不得凭无事件或股本数值接近开启价差。原条件复现、单利率敏感性和正式研究修订分别报告。需拆解人民币融资传导时加 `--financing`，分别报告债务成本和终值联动，保留公司显式输入，来源不明留待审核。按 `primary_tasks` 核对完整分母，按逐股 `tasks` 检查并存问题。注明预告覆盖期，融资复核候选不得计为已修订故事。明确交付分级选股时按同一指南使用 `--financing --events 文件 --candidate`，检查基期和下一期预告、参考价差及原版对照，验收后再切换。
