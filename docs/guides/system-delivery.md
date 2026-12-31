# 数据更新、验收与网页发布

用户已授权生产发布及全量沪深数据同步，仍手工执行刷新与验收，不自动安装定时任务。本页是数据操作契约；当前分母、版本及缺口统一见[项目状态](../implementation-status.md)，旧性能、故障及发布记录见[历史验收](../history/system-delivery-20260927.md)。网页保留原流程，SQLite为可重建快照，不能把显式政策CLI成功当成网页已发布。

## 原生网页交付入口

`tools.publish_native_valuation`复用现有同步、导出、API和共享引擎。它不改变原前端，不使用显式政策CLI替代原生API验收。模型默认与参考消费边界见[原生输入政策审计](../history/native-input-policy-audit.md)。

输入必须明确：主库、发布目标、报告期、证券范围、来源模式，以及读取该发布目标的本地网页地址。优先使用`--published-scope`在排他锁内读取当前SQLite的完整范围，保留缺项、金融范围外和分类待定；它不自动发现未发布的新证券。首次建立或主动改变范围用`--codes-file`（每行一个六位代码）或重复`--code`，重复代码拒绝；不能以成功公司反推清单。每轮先冻结`codes.txt`及其SHA-256，再执行采集。`--risk-free-rate`可选：省略时验收同发布的人民币来源初值，显式提供时属于用户条件；两者都不能称公司市场WACC。

当前发布的财报期不代表上游最新期；维护当前财报时，先核验实时清单及真实非空包，不能照抄历史基期而永久排除新季度。原生快照目前采用统一基期，切换前明确未披露公司的缺项状态；不补零、不从旧SQLite拼接，也不把旧期改标为新期。

完整在线手工交付示例（先确认8080读取目标SQLite、没有其他大任务在运行；`QUOTE_DATE`须经交易所日历核对为最近已完成交易日，`FINANCIAL_PERIOD`按本轮请求和实时源核验明确）：

```bash
ALPHALAKE_REPO="$PWD"  # 在项目根目录执行
systemd-run --unit=alphalake-native-publish \
  --property=WorkingDirectory="$ALPHALAKE_REPO" \
  --property=MemoryMax=1G --property=MemoryHigh=960M \
  --property=MemorySwapMax=0 --property=OOMPolicy=stop \
  --setenv=PYTHONPATH="$ALPHALAKE_REPO/valuation/backend" \
  --setenv=ALPHALAKE_WORKSPACE="$ALPHALAKE_REPO/workspace" \
  --setenv=ALPHALAKE_DUCKDB_MEMORY_LIMIT=512MiB \
  --setenv=ALPHALAKE_DUCKDB_THREADS=1 \
  --setenv=DUCKDB_JE_MALLOC_CONF=dirty_decay_ms:0,muzzy_decay_ms:0 \
  --setenv=GOMEMLIMIT=512MiB --setenv=GOMAXPROCS=1 \
  --setenv=GOPATH="$(go env GOPATH)" --setenv=GOCACHE="$(go env GOCACHE)" \
  "$ALPHALAKE_REPO/.venv/bin/python" -m tools.publish_native_valuation \
  --database workspace/alphalake.duckdb \
  --output workspace/valuation.sqlite \
  --period "$FINANCIAL_PERIOD" \
  --published-scope \
  --source-mode online --latest 6 --sync-references \
  --quote-date "$QUOTE_DATE" \
  --web-url http://127.0.0.1:8080
systemctl show alphalake-native-publish -p ActiveState -p ExecMainStatus -p MemoryMax
journalctl -u alphalake-native-publish --no-pager
```

证券范围由操作者明确选择；`--published-scope`复用已验收的完整发布范围，不读取旧样本清单。固定100家加26家关联及缺口证券是回归范围，首次建立或扩大生产范围须从主库身份另外固定。扩大或缩小范围须单独验收，不能按成功结果筛清单。只消费现有数据时改用`--source-mode local`并去掉`--sync-references`、`--quote-date`；缓存财务及参考重放用`--source-mode offline --sync-references`，同样去掉`--quote-date`，不刷新行情。源码新增不等于该命令全部模式均已在线验收，当前验收边界见文末。

### 复用与证据保留

发布收据使用`alphalake-native-delivery-v2`。完整代码指纹继续留作追溯；缓存分别绑定导出及API／方法审阅的实际依赖。只读知识库、个股、宏观、研究和选股接口不参与估值计算。研究经营日历及只读页面数据模块共用导出和计算排除清单，文件变动仍记录完整源码摘要。清单本身改变后首次导出按新转换签名重建。引擎读取的分部别名文件也纳入计算签名。无关研究工具或测试变化不使发布失效；转换、引擎、参考消费或审阅规则变化仍按对应阶段重验。旧收据先保存，再完整重验建立新基线，不保留旧契约运行时分支。

主库物理SHA变化先触发源投影读取，不直接判定所有估值变化。导出器的`--reuse-from`只在七份实际消费投影文件、参考包、期间／截止／窗口和转换实现签名全部相同，且SQLite完整性通过时复用；未知签名重新构建。财务、身份、报价、参考或审核输入变化不得复用旧输入。复用保留原快照来源记录，本次源库SHA及核对过程写入该轮导出日志；独立预告更新不伪造成财务重导出。

`comparison.json`只保存发生变化字段的前后值，缺键与显式NULL分开；完整结果在当前验收归档中。当前发布收据、对应全范围验收、唯一来源证据和人工条件必须保留。发布成功后在原排他锁内自动执行[发布留存规则](#发布留存与迁移收尾)。

### 全量数据与生产发布

全量指本地已解析的沪深证券范围，不是只发布估值成功公司，也不要求追补上市前或更早历史。日常沿用既有历史窗口；用户明确补历史时使用`sync-financial --from ... --through ...`限定来源范围，并在副本上执行`extend-financial-history`，经`go run ./cmd/check-financial-history <previous-db> <candidate-db>`核对全部既有标准值与源记录身份不变后发布；先检查财务清单、校验已有缓存并按所选财报期同步，保留缓存回退、无效包和范围外冲突。主库参考合库，复用现有参考刷新收据；最近收盘日按交易所日历单独确定。申万部分失败保留旧有效归属及诊断，不认证分类已全部更新。

证券清单从主库全范围身份导出固定，不从准入或计算成功结果反推。先用`export-financial-snapshot`的`companies.jsonl`取得已解析身份，再一次调用`sync-valuation-quotes`刷新对应窗口；不能逐证券启动进程。所有命令仍须串行执行于独立1GiB服务。财务已取得且物化后，使用同一完整`--codes-file`及`--source-mode local`调用上述发布入口；前置实际在线来源日志和local发布收据分别保存。`tools.export_alphalake_sqlite --all`可独立构建全范围候选，`tools.audit_native_coverage`核对全部证券的财务准入、金融范围外及分类待定；采集、输入准入和DCF产出分别计数。

部署目标、运行提交、Python依赖版本、SQLite/参考版本及知识库发布版本必须明确。候选须完整性检查、原生API验收及实际服务复验；采用原子切换，失败恢复旧文件。生产网页使用只读SQLite与独立知识库，不把主DuckDB交给网页写入。原API会话保存在进程内，当前运行单worker；重启会丢失临时会话，数据快照及已保存运行证据不受影响。不能据此宣称有持久化会话或多worker支持；不自动安装调度。批量候选／真实服务验收在取得完整响应后通过`DELETE /api/valuation/{session_id}`释放本次创建的临时会话，避免按公司数永久累积；不会清理其他用户会话。客户端可显式释放自己的会话，释放后读取／修改返回404，不影响已保存的响应证据。每进程最多128个临时会话、空闲一小时后惰性回收；满额在取数／计算前503拒绝，不自动挤掉有效会话。请求、预测、工作簿与并发预算见[计算服务契约](../valuation/data-contract.md#公开计算服务预算)，客户端不能将容量错误当成财务缺项或重试风暴。

刷新同一范围时沿用相同清单、报告期及默认／显式利率选择；默认来源值可以随新参考合法变化。`online`必须提供`--quote-date`；公告目录日期范围仅在需要补充核验时传入。成功后取`workspace/derived/system-delivery/valuation.sqlite.delivery.json`所指`run.json`中的`information_as_of`，用相同`--as-of`、`--source-mode local`重放，可验证同输入不重导、不重算且网页文件不替换。仅改变显式验收利率时，SQLite可复用，但必须重新验算及真实HTTP核对，不将旧利率的结果当作新结果。

| 模式 | 实际动作 | 来源新鲜度 |
|---|---|---|
| `local` | 仅导出既有标准事实、验收和发布 | 不检查上游，不声称完成同步 |
| `offline` | 本地财务缓存源同步、物化，再导出验收发布 | ZIP核验合格不等于已确认上游最新 |
| `online` | 财务／行情同步、按需公告目录、物化、验收发布 | 须查看来源日志及缓存回退，不能用进程成功代替最新性 |

发布和条件刷新会将财务同步限定到所选报告期（`sync-financial --through YYYY-MM-DD`），随后才应用`--latest N`数量限制。它是源包报告期上限，不是公告日期/PIT门槛，不改变原始清单或既有财务值。较晚季度的无记录占位包保留证据、不解析为当前报告期、不推进检查点；不提供该参数的独立源维护仍检查已到期包并保留无效包失败。来源失败/partial命令退出前关闭数据库，使已提交事务与运行诊断正常落盘；遗留WAL应由正常重开恢复，禁止直接删除。

财务待解析记录按冻结范围核对：原码为有效六位ASCII数字且明确不在本次清单时，身份仍未知也可以保留待解析并继续，不据代码前缀猜市场或冒称采集完整。范围内原码、已解析到范围内证券ID的历史代码、无效原码及损坏／不完整来源收据继续拒绝；不删除待解析记录，不扩大证券范围。

在线模式可选`--filings-start`和`--filings-end`补采目录，默认结束日为中国当日；未请求则明确记`not_requested`，不阻断合格当前TDX金额。行情使用`sync-valuation-quotes --report`，只追加显式最近已完成交易日前14个自然日至该日的观测，价格时点与财报和股本基期独立，不更新完整日线及检查点；身份来自已有审核快照并逐日期核对，不按证券代码前缀猜市场。见[窗口同步](valuation-quote-window.md)。首次建立新范围先用local模式验证导出与身份；公告目录用于补充证据，不是当前TDX数值的准入前置；不会自动审核源零或解决真实数值冲突。

可选`--sync-references`同步既有六类参考及23份原生US/Global行业与国家税率工作簿，offline模式重放已注册归档。原生参考随SQLite v13发布，会话绑定参考内容版本；实际网页与候选结果不同会拒绝发布。全局没有安装定时器，也不新增常驻任务平台。

### 只刷新参考和行情

无需重复财务／公告采集时，先使用既有参考及行情同步命令更新主库，再以`--source-mode local`发布同一证券清单。全部参考命令由`tools.refresh_valuate_alphalake.reference_commands`集中维护；按上述独立服务预算串行执行、逐项保存日志，不另建参考库。仅刷新国债可直接运行`sync-cny-yield`；完整参考刷新复用该清单的29项命令。不要给local发布附加`--sync-references`，该组合会被明确拒绝。

日常先按[正式池](valuation-quote-window.md)刷新行情，再用 `local` 发布。只有明确请求全发布范围的行情时才用 `online --published-scope`。在线发布的行情身份从已审核SQLite读取，使用`sync-valuation-quotes --symbols ... --date YYYY-MM-DD`。`--date`应按交易所休市安排确定最近已完成交易日；不能把周末／节假日当新交易日，不能用旧信息截止冒充本次刷新。导出器的15:00日历边界没有节假日日历，`freshness.json`中的自然日年龄不等于落后交易日数；实际报价日期和交易所证据另行保留。

该两阶段操作中，local发布收据仍正确显示“本轮未同步财务／未在发布进程请求参考刷新”。另保存实际在线参考、行情日志及发布运行的关联收据，不能把local标志改成完整在线财务同步。对同文件新解析版本、新文件哈希与标准数值变化分别比较；重复取得不重写首次取得日，未核对财务清单不声称财务上游最新。完成来源与实际API验收后才清理回滚备份。[实际刷新验收](../history/reference-refresh-20261005.md)覆盖同一126家及不重导／不重算的发布重放。

### 新鲜度与经济审阅收据

每次成功交付的运行目录新增`freshness.json`，由实际候选SQLite读取，不从命令成功推断最新性：逐证券列报价日期、相对窗口末日的自然日年龄、取得运行日期及股本基期；财务单列本轮是否核对上游清单、是否使用历史缓存；参考列来源版本、SHA-256、可用日、首次取得日及观察日期。未知日期不借查询截止填充。报价仍使用既有14自然日契约；参考年龄仅报告，未设统一自动过期阈值，未运行参考同步不称本次已检查上游。固定旧`--as-of`重放描述原截止，不能当作今日新鲜度。

发布验收现在固定复用`check_native_sqlite --review-methodology`：保存每家原输入与结果的重放、五项方法审阅及聚合发现。现有默认假设、经营范围、终值衔接和代理待审均明确保留；发现不自动改参数、批准经济合理性或新增准入限制。拒绝公司仍在分母中。结果相同但审阅证据新增，应区分证据变化和估值变化。

### 按类别核对财务源缺口

先从同一主库取得现行`tools.audit_native_coverage`盘点；`--all`限定全部本地沪深身份，不以网页样本替代总体。以下命令仍须放在已核验1GiB硬限额的独立服务内串行运行，`REPORT_DIR`选择尚未使用的主题目录，`REPORT_PERIOD`与`INFORMATION_AS_OF`显式设置：

```bash
AUDIT_TMP=$(mktemp -d)
PYTHONPATH=valuation/backend .venv/bin/python -m tools.export_alphalake_sqlite \
  --database workspace/alphalake.duckdb --output "$AUDIT_TMP/all.sqlite" --all \
  --period "$REPORT_PERIOD" --as-of "$INFORMATION_AS_OF"
PYTHONPATH=valuation/backend .venv/bin/python -m tools.audit_native_coverage \
  --source-database workspace/alphalake.duckdb --database "$AUDIT_TMP/all.sqlite" \
  --output "$REPORT_DIR/coverage.json"
```

报告按实际必需/条件输入保留金融范围外及分类待定，财务准入与参考齐备分开；不运行DCF、不更改主库或网页。原生诊断包含已批准代理，准入不认证经济合理性。完成完整性检查、源库前后哈希核对及缓存根因审核后，记录临时SQLite路径/体积/哈希/清理原因并删除；失败输出保留待查，不重复保留可重建全量库。当前盘点证据见项目状态；历史盘点可用于提出待核对的单元格，但不冒称本轮重新盘点全范围。`tools.audit_data_gaps`复用导出字段、债务/投资组成与累计TTM契约，一次调用Go源审核工具，按期间批量回读缓存，不逐公司启动进程、不创建PDF数值主源：

```bash
go build -o /tmp/alphalake-tdx-cache-audit ./cmd/tdx-cache-audit
PYTHONPATH=valuation/backend .venv/bin/python -m tools.audit_data_gaps \
  --coverage "$REPORT_DIR/coverage.json" \
  --cache workspace/tdx-cache --source-database workspace/alphalake.duckdb \
  --source-auditor /tmp/alphalake-tdx-cache-audit \
  --output "$REPORT_DIR/source-gaps.json"
```

构建及审核同样放在上述独立服务中，输出须为新文件。源码解析和缓存校验复用现有实现及完整目录：匹配本地清单MD5/大小，或显式通过主库已有SHA-256/大小收据核验历史版本；两种结果分别标记，损坏文件拒绝。清单不一致不直接判损坏，也不能冒称当前上游版本。输出保留源零、非零、缺位置、无效值及全部重复行；源码编号仅在独立源证据中保留。

TTM核对的是所需分量，不是“待新增标准值”计数：已具备分量也会命中。缓存里无对应代码只证明该版本没有记录，不证明上游永远无数据；源非零还需核对标准映射、身份及组成缺口；源零不自动代表披露真零。分类无精确参考、来源冲突和其他关联歧义分别统计，不按同业多数或上市市场自动填写行业/国家。

提供主库后，审核还批量核对请求期间的轻量源记录、最新标准宽行及拒绝规则。`standard_chain_cells`区分无源记录、已有标准事实、源零拒绝、身份未解析、其他治理拒绝和未安装映射；最新版本NULL不从旧版本补值。`target_gaps`按原目标单元格列真正缺失的组成及期间，已有TTM分量不算待补金额，重复身份不裁决。缓存与主库来源哈希分别保留，不将旧包数值冒充当前标准事实；没有同身份且已可用的全部分量时不宣称已接通。查询只限定所需代码、期间和标准列后展开，并保留NULL，依据[DuckDB的UNPIVOT语法](https://duckdb.org/docs/current/sql/statements/unpivot)。该报告是只读诊断，不新增逐字段持久化源值或修改零值政策。

证券范围盘点复用源身份类型：深交所03权证/期权、07申购、08优先权代码段不属于公司普通股，依据[深交所证券代码区间表（2024年12月修订）](https://www.szse.cn/marketServices/technicalservice/doc/P020241212550140892927.pdf)从股票类型识别中排除。原始标识、名字和来源记录仍保存为待定产品类型；不当作公司缺财报、不纳入公司估值分母，也不按名字逐个特判。更新类型使用既有`sync-instruments`及实际TDX主数据，不另建公司覆盖表。

## 发布留存与迁移收尾

- 原生估值和个股各保留一个上版快照，分别在 `derived/system-delivery/valuation.sqlite.previous`、`derived/stock/previous.sqlite`。实际切换并复验通过才替换上版。失败回滚、未变化重放均不轮换。前端仍保留上一入口和在用静态资源。
- 原生发布成功或同版验收通过，读取输出及 `run.json` 的 `cleanup`，核对回收字节、批次和警告。`attention` 表示发布已完成但清理待核，不为此重跑行情。失败、在途、未登记批次不自动清理。研究冻结自动标记 `keep`，其他长期引用须在持有发布锁时先在对应运行目录创建 `keep`。见[工作区清理约定](workspace-layout.md#清理与迁移)。
- 用户库按[组合初始化](../portfolio-design.md#组合工作区)在升级前自动在线备份。重开校验成功后轮换 `derived/application-migration/previous.sqlite`。失败时保留待核的 `pending.sqlite`，核对其完整性及原库版本后再处理。独立灾备和历史手工备份不在自动清理范围。
- 只有手工切换 DuckDB 主库时，才将已关闭、无 WAL 的切换前原库置于 `derived/system-delivery/migration/pending.duckdb`。先确认无遗留 pending，保留匹配程序。完成新库重开、范围及内容核验后，在同目录写 `verified.json`，再按本地模式执行统一原生发布。收据填 `status=verified`、`published_sha256`（新主库）、`before_sha256`（pending）、`previous_sha256`（原有 previous，无则为 null）。发布器在网页验收后再次比对三方哈希，记录轮换收据，将 pending 原子替换为 `previous.duckdb`。遇到 WAL、摘要不符或来源变更时保留现场。普通同步不备份整库，也不按文件名搜索迁移副本。

## 只读参考关联审核

`tools.audit_reference_coverage`复用官方公司名单解析器及原生参考加载器，核对工作簿、SQLite参考和完整证券覆盖盘点的关联血缘；输出行业/国家缺项、分类冲突及TDX同业候选，并按待定行业列出全部成员。候选不自动写库或替换默认政策，不运行DCF，也不重新判定财务完成度。需要比较四地域Beta时，复用[类别审核入口](../valuation/industry-association.md#地域数值与复验入口)，保留错地域拒绝、缺行业及候选未审批状态。

在按[资源隔离](fundamental-memory-20260919.md)配置的独立服务中执行：

```bash
PYTHONPATH=valuation/backend .venv/bin/python -m tools.audit_reference_coverage \
  workspace/valuation.sqlite \
  workspace/derived/financial-availability/coverage.json \
  workspace/damodaran/indname-a1f4d70aa2cf.xls
```

输出保存在`workspace/derived/reference-association/`。旧盘点可复用证券分母与参考关系，但必须逐条通过现行来源版本、SHA-256、代码及定位校验；不能复用其旧财务准入数量。官方表缺精确证券条目时，重同步不能生成发行人关联；另一股类条目须另有同发行人证据，行业或国家代理须作为显式政策审核。原生国家参考范围不足与公司国家条目缺失分别处理。

### 刷新TDX申万行业

```bash
./alphalake sync-industries workspace/alphalake.duckdb
```

实际执行仍遵守上述资源隔离；优先候选副本核验后再发布。同步与显式原件审计须指定归档根，纯导出可独立使用已入库副本；导出后重开验收并清理，不将其当第二权威库。临时测试库仍使用系统临时目录。行业同步复用已有证券身份，不再强制全证券主数据刷新；需要发现新证券时单独执行`sync-instruments`。TDX原生与申万分别提交，某体系失败不阻断另一体系的有效观测；命令仍返回非零并保留partial状态，不把局部成功称完整采集。未知成员留诊断，部分快照不关闭旧归属，行业变更可能暂有并列历史，不能静默裁决。

这是国内分类来源更新，不自动切换估值默认行业、US/Global地域或国家参考；方法与版本限制见[行业关联](../valuation/industry-association.md)。分类仅改主库并不等于网页数据更新，仍经既有SQLite/API发布验收。

## 同发行人参考的默认关联

`tools.verify_issuer_reference`复验人工审核的A/港股同发行人关联。交付单位是通用规则：官方三张名单一致、原行定位及哈希有效；CNINFO目录公告对应目标证券；正文同一公司信息/股票简况明确列出中英文法人全称、股类代码及交易所。英文全称仅统一大小写、空白及独立and/&排印，不做模糊匹配；非H股港股角色及招股目录代码条件见[身份取证spec](../valuation/data-contract.md#同发行人参考的身份取证)。集团、母子公司关系不接受；已有精确沪深源条目不能覆盖。原名单仍为5,100条，不把港股原行改写成官方A股记录，不新增港股行情同步。

```bash
PYTHONPATH=valuation/backend .venv/bin/python -m tools.verify_issuer_reference \
  --manifest workspace/derived/issuer-reference/reviews.json \
  --workbook workspace/damodaran/indname-a1f4d70aa2cf.xls \
  --coverage workspace/derived/financial-availability/coverage.json \
  --workspace workspace > workspace/derived/issuer-reference/inputs.json
```

在独立限额服务中执行。审核清单声明`same_legal_issuer_different_share_class`，包含审核者、时间、说明及五类页码/原文锚点；程序检查证据是否仍成立，**不代替人工判断法人关系**。`publish`记录更新或撤销均以`supersedes`绑定上一事件内容哈希，`revoke`移出活动输出，恢复须接上撤销事件；不删除旧审核。输出锁定工作簿、完整证券盘点及审核清单内容，逐项保留原证券代码、原行和正文出处。

审核正文不限于年度报告：可转债上市公告书等正式发行人文件只要明确同一法人的中英文全称、A/H代码及交易所，仍按同一规则校验。普通年报只有A股代码时不凭其他公司的履历或集团名称补证；代码及股类并列的表需人工确认对应顺序，哈希不代替语义审核。最新审核清单须保留完整事件链；不能重新导入只含旧两项的清单。当前活动审核及实际发布见[项目状态](../implementation-status.md#估值能力与经济边界)。

审核入库命令会重新执行上述原文/来源校验，不接受已生成的覆盖请求代替证据。在独立限额服务内，先对schema56主库副本显式升级，再导入：

```bash
./alphalake upgrade-issuer-references workspace/alphalake.issuer-candidate.duckdb
./alphalake import-issuer-references workspace/alphalake.issuer-candidate.duckdb \
  --manifest workspace/derived/issuer-reference/reviews.json \
  --workbook workspace/damodaran/indname-a1f4d70aa2cf.xls \
  --coverage workspace/derived/financial-availability/coverage.json \
  --workspace workspace --python .venv/bin/python
```

schema57的`reference.issuer_industry_review`保存不可变验证包、完整事件链及证据归档关联；不是另建公司财务事实或多股类行情表。重复导入幂等，不能删去旧事件或重放旧短清单。最新审核包撤销或工作簿版本不匹配时不回退旧关联；更新官方工作簿后须按新原行重审。撤销与恢复均先导入候选、重导出及验收，再发布，不追改既有冻结会话。

默认路径为主库审核关联→SQLite `reference_issuer_association`→原生参考加载器→原会话。精确沪深来源条目优先，用户显式覆盖仍优先；来源代码、审核哈希、原文及官方工作簿版本分别保留，不把关联说成官方A股原行。原名单仍为5,100条。原工具的`request`仅为可选显式调用输出，网页使用默认关联无需上传JSON。

当前SQLite财务契约为v13（[期间转换spec](../valuation/data-contract.md)），原生参考契约为v4；旧参考须从归档显式重解析、重导出，不能改标签或运行时回退。先核对财务和身份/行情内容未变、原样本结果及新增关联，再协调主库、SQLite、匹配后端重启及真实HTTP复验；失败恢复旧数据和对应运行代码。契约升级需要重启，普通同契约数据发布按既有流程处理。

缺精确证券条目时，先查官方名单是否已有同一法人其他股类的原行；有公告法人及A/H代码证据才复用本通道，不按名称相似、集团关系或同业票数推断。人工核验关联数量、默认参考齐备和估值成功分别统计；缺行情/财务继续保留。来源行业不是公司经济适用性认证，不为符合直觉改写官方标签；TDX同业推断等政策代理仍待审批。

## 失败与重放

- 所有阶段串行；财务下载/主数据失败、参考失败、物化/导出/验收失败均返回非零，保留日志，不继续发布。行情只有收据证明整份清单已处理、运行已完成且仅部分证券失败，才可继续候选验收；失败证券的旧有效观测与缺项保留，不称本轮全部更新。整批未完成、全部证券失败、超时、错误收据或退出码矛盾均停止发布。财务源仅因待解析记录返回非零时，必须通过结构化完整收据证明没有下载/主数据错误、选中包的待解析项在报告期能唯一解析标准证券身份、与导出目标身份不相交，才允许继续；来源仍标记partial，受影响包不推进检查点。主库各来源已提交的有效事务保留，不把整轮失败误解释为主库从未更新。
- 候选SQLite在`workspace/derived/system-delivery/`创建，与发布目标须在同一文件系统。`--published-scope`冻结规范ID、ticker和名称至本轮`scope.json`，不因TDX清单缺席而缩范围；源标识关闭但历史绑定仍明确时继续导出已有标准事实，标记`inactive_source_identifier`。绑定错误／复用／已摘牌的单股保留身份行及`blocked_security_identity`，不混入数值。数值缺项、无报价、来源身份不可用及正常422均按个股保留，不阻断整批切换；完整分母仍检查漏行、重复或串股，ready却计算失败及服务内容不一致仍拒绝发布。来源身份摘要见收据及SQLite元数据`publication_quality`，行情日期沿原窗口，不凭缺席推定停牌／退市。
- 切换前记录发布日志并硬链接旧文件，原子替换后逐公司核验真实网页诊断、实际输入及最终结果。不重启网页；旧会话仍是原输入版本，新请求读取新快照。
- 网页复验失败立即恢复旧文件；切换过程中被强杀，下次同命令先恢复未提交切换，再重新执行。日志不证明后台仍在运行，应查systemd单元。
- 消费内容和输入签名均相同且需重验时，只对实际保留的在线文件完整验收一次；不同输入仍分别比较。实际执行的候选和旧快照逐证券完整响应压缩为`candidate-check.tar.gz`／`previous-check.tar.gz`，按流式读取逐文件核对原SHA-256后才删除展开副本；`summary.json`及`.archive.json`保留便于查询，失败不删除原证据。
- SQLite内容（含参考快照）、程序/依赖、冻结模型参考及请求均相同时，复用已验收结果；源库物理内容和二进制也相同时不再导出。来源日志等元数据改变可能需要重新比对，不强行跳过质量检查。
- 只有导出时间或主库物理哈希变化、有效内容未变时，不替换网页文件。信息截止不同仍属于新的输入版本，不能省略披露。
- 成功收据为`workspace/derived/system-delivery/valuation.sqlite.delivery.json`，切换日志为同目录的`valuation.sqlite.publication.json`；候选、回滚副本及锁也在该目录，逐轮日志与比较在`run-*`。后端和冻结模型参考哈希记录在每轮`runtime-inputs.json`，源参考发布/哈希随SQLite携带，不将这些动态文件提交仓库。


## 验收边界

10月5日现行完整发布范围已通过新入口的offline财务／参考组合、候选与旧快照复算、真实8080原子发布及逐家复验；证券范围由`--published-scope`冻结，不沿用旧样本文件。隔离两股真实副本另外验证同截止复用和HTTP故障回滚；行情部分／未完成／全失败边界有回归。另以10家已准入跨行业证券、独立主库及归档副本、临时原生API，完成`online --sync-references`整条交付：财务清单三节点空响应后使用合格缓存、行情和29项既有参考同步、导出、新旧计算比较、原子切换与真实HTTP检查均通过。计算值不变，真实主库及8080未切换，临时副本已清理；该新组合仍未全量重跑online模式，不能据此称财务上游已核对最新。数量、来源、性能和收据见[手工交付验收](../history/manual-delivery-workflow-20261005.md#十家公司在线组合隔离验收)。

9月30日指定102家范围的在线周期已完成真实验收：财务清单请求三台节点均为空，明确使用合格缓存；公告目录、9月30日收盘窗口、物化、候选API、原子发布与8080逐家复验完成。100成功、2项已知拒绝均保留；不称财务上游最新，未刷新参考上游。相同截止的local重放不重导、不重算、不替换网页文件；来源阶段故障保持可信网页文件，隔离副本的真实HTTP故障触发切换回滚。

9月30日DuckDB预算1GiB、Go软预算512MiB、服务硬上限1GiB的缓存刷新及重放曾完成验收，详细测量见[历史记录](../history/scoped-refresh-publication-20260930.md)；当前执行配置已改为DuckDB512MiB、MemoryHigh960MiB，仍覆盖整个1GiB服务组，见[资源隔离](fundamental-memory-20260919.md)。未安装自动定时调度；每次发布保留目标证券分母、财报期、财务/参考截止、来源新鲜度、拒绝与失败，不从成功公司反推清单。个别审核数据发布仍须候选比较、重开及真实API检查。

### 契约升级的一次性协调切换

当前v13延续v12的瘦快照结构，从主库重建自足财务宽表、TTM、参考与紧凑上下文，撤销五张事实/治理辅助表。候选先比较原完整范围的宽表、参考、准入及全部经济输入/模块；来源表示单独核对。当前运行时明确拒绝旧契约，发布须原子替换快照并重启匹配代码，失败恢复对应代码提交和旧库；禁止在线DROP或改版本标签。详细步骤和验收见[快照spec](../valuation/sqlite-input-snapshot-spec.md)。范围收据只用于数据侧验收，网页估值不依赖它或DuckDB。

以下v11转换是历史记录，不能用于当前快照结构：

v11财务升级需从主库重导出，将证据改为共享报告记录及年/季/TTM组成引用；原财务宽表、prepared TTM、当时的参考v2和主库schema57未变，参考随后已升级v4。先保存旧运行时及快照，完成候选API、精确财务值和恢复后来源证据比较，再协调原子替换SQLite与后端重启，等待健康检查后逐家真实HTTP复验；失败恢复旧快照及对应运行代码。新后端拒绝v10，不能改标签冒充重建或静默兼容。本机网页为临时systemd单元，单独stop可能使单元被回收；协调切换使用已加载单元的restart，或事先固定完整重建命令及回滚运行时，并核验实际`/health`端点。成功后清理回滚运行时、副本并留哈希；当时收据见`workspace/derived/tdx-data-fixes/publication.json`。

以下为schema56 / SQLite v9历史切换，不能当作当前命令要求：

先在未发布主库副本执行`upgrade-financial-availability`和物化，比较全部旧非空金额、日期来源及重放结果，再替换主库。SQLite v9须从新主库重导出，不能只改旧文件版本号。旧v8与新v9切换属于显式契约升级：保留旧快照备份，先完成候选原生API验收，再协调后端数据适配加载、原子替换及真实HTTP复验，失败恢复旧文件与对应实现；不得用旧运行成功记录替代验收。

在线流程仅在显式提供目录日期范围时补采CNINFO公告元数据，该可选步骤失败或超时只记录退出码与日志，不阻断合格TDX当前数值的物化及导出；证券身份、数值来源、行情与必要参考失败仍按原规则处理。

人民币数据库来源初值现为默认验收请求；`--risk-free-rate`仅在明确使用用户利率条件时提供。省略不会套4.25%。参考v3升级v4须先离线重解析WACC两表并重导SQLite，按原提交保存旧结果作差异基线，不要求当前读取旧参考。见[人民币输入](../valuation/data-contract.md#人民币数据库默认与编辑联动2026-10-05)。

### 状态与收据的机器读取

| 入口／文件 | 格式及核验 |
| --- | --- |
| `alphalake status <库> --json` | 单一`alphalake-operational-status-v1`对象；先检查`schema_supported`。未知schema不输出未测量的计数；`validation_failures`累计全部保留运行，不是本轮新增错误 |
| `sync-earnings-guidance`／`earnings-guidance` | 单一JSON对象；来源、窗口、解释版本及公司／观测分母分开，不将解释重建计为新公告 |
| `tools.publish_native_valuation` stdout | 阶段JSON行；不可将整份stdout当一个JSON对象。当前权威收据是`valuation.sqlite.delivery.json`指向的`run.json` |
| 发布的`run.json.publication.web_checks`／未替换的`run.json.web_checks` | 按`status=published`或`unchanged`读取对应位置。重新计算时有`http_status`；复用计算时为`calculation=reused_verified_inputs`及实际诊断。复用不是漏POST失败，不能强求不存在的`http_status` |

同时核对发布文件SHA-256、完整证券范围、来源收据及服务结果，沿既有发布器验收，不再临时拼一个宽松JSON读取器。需要多条命令的包装使用失败即停的执行方式（如bash `set -euo pipefail`）；前置检查失败不能因为分号继续导出／发布。合法解释变化和新增源候选单列，与来源失败、数值修订分别判断。

近期日K请求按实际日期窗口选择行数（本轮17，旧固定800），较老历史仍使用大页；每次完整窗口仍在同一节点重试预算内，按上游Hosts顺序最多三台。不是财务文件分段重组，也不改变行情历史完成检查点。实际三股正反对照仅证明取值等价和减少多余传输，不承诺全量耗时按行数同比缩短。

## 前端构建与发布

前端构建及浏览器测试同样串行置于已核验1GiB的独立服务，不与数据重建并行。`valuation/frontend`中运行`npm run build`，默认只写`workspace/derived/frontend-candidate`，包含`.vite/manifest.json`；前端没有变化的数据刷新无需构建网页。

候选通过对应回归后，从项目根目录发布到既有后端使用的`valuation/frontend/dist`：

```bash
PYTHONPATH=valuation/backend .venv/bin/python -m tools.publish_frontend
```

显式候选可用`--candidate`指定；运行环境自定义workspace时应核对候选与发布器指向。发布器验证全部静态及动态依赖、HTML入口和内容同名冲突，在发布锁内先完整落盘新增散列资源，最后原子切换HTML。缺文件、冲突或收据失败保持旧HTML；候选与正式目录不能相同或使用软链接。回滚HTML及本次软件发布收据位于`workspace/derived/frontend-publication/previous-index.html`和`current.json`。

**禁止清空正在服务的dist，或整目录替换后删除旧散列资源。** 已打开的浏览器仍可能按旧入口懒加载其他页面；完整回滚目录不能替代线上资源的持续可达。发布器不删除旧散列文件，它们按内容复用，不复制整套字体或旧报告。清理必须先核对仍需支持的前端版本及引用，不随过期研究或财务候选一起删除；回滚时只切换已保留的HTML，其依赖仍在正式资源目录。

HTML响应`Cache-Control: no-store`；散列资源为`public, max-age=31536000, immutable`，404不缓存。文本响应沿既有ASGI中间件gzip压缩并区分`Accept-Encoding`，图片、已压缩资源及范围响应保留既有处理。页面资源失败提供显式刷新入口，不自动重载丢失手工输入。

验收分开记录后端首读／暖请求、空浏览器缓存首屏、带宽与延迟、实际传输字节、页面渲染及旧标签页跨发布切页。仅本机API几十毫秒不能证明远端页面加载快；gzip后的大小不能冒充原始文件缩小。正文／附件继续执行来源验证，前端优化不改变财务快照、研究结果或估值规则。

## 只读健康检查

按[资源隔离](fundamental-memory-20260919.md)在同一项目与 workspace 中运行，先确认当前 Go 二进制已构建，输出路径为本轮新收据目录。

```bash
PYTHONPATH=valuation/backend .venv/bin/python -m tools.data_health > "$ALPHALAKE_RECEIPTS/health.json"
```

- `failed` 非零退出，查 `errors`。无法验证原生快照时，依赖其范围的检查不会产生通过结论。`attention` 表示已核验且有提示，个股缺价不阻止其他公司发布。`checked` 仅说明本地检查完成。
- 主库最新财务统计只含已解析沪深人民币普通股，按证券去重，标准宽行存在不等于每项齐全。健康检查 `alphalake-health-v2` 以 `database.latest_financial` 表示已入库期间，原包校验由同步负责，取消原包状态段；报价按实际交易日分组。主库 `latest_tdx_daily_bar` 表示日线表最大日期，`latest_tdx_quote` 检查日线与估值窗口中已完成收盘、有效运行的最新观测，均不代表全市场逐日齐全。历史诊断累计不等于当轮失败。参考日期按已发布快照列示，不自行设过期天数。
- 原生范围、验收结果、计算版本与文件哈希分别检查。Stock 对照独立 API 收据，按各股最新期间统计，单列未覆盖网页基期的家数。预告按专用范围分别查询网页基期与下一季末，下一期没有本地观测时提示核对采集窗口，不推断未披露。选股核对冻结池、计算版本、预告日期和审阅原因，按同批维护收据比较同日内容修订及公告关联，收据不匹配时保留未知。分级融资批次改按主库两期内容签名核对，列出发生变化的目标期。另列实际具有价差的公司数，不改估值。宏观比较主库和已发布期次的逐系列内容，不自动发布点评。
- 检查不触网、不重算，不证明上游最新或服务在线。完整发布仍要验证主库导出、真实网页接口和原子切换；手工操作见[日常同步](../../skills/alphalake/references/daily-sync.md)。
