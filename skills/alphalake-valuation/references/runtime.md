# 取数、核算与交付

方法研读和已有材料解读不要求安装程序。只在取数、计算或登记时定位已确认的 AlphaLake 根目录（优先 `ALPHALAKE_ROOT`，否则从当前工作目录向上找含 `alphalake` 可执行文件的目录）。进入根目录，执行 `./alphalake research doctor`。解释器默认是项目的 `.venv/bin/python`，可用 `ALPHALAKE_PYTHON` 指定。自定义 `ALPHALAKE_WORKSPACE` 取绝对路径，示例的 workspace 均替换为该目录。

`files` 表示文件存在且非空。经营同比需要 Stock，原生估值需要 valuation.sqlite，历史标准事实查询需要主库。检查实际所需命令、包和快照版本。缺图表库可以先交数据表，缺模型输入就交经营证据和未算原因。不得用环境检查代替数据验收。大库查询、制图与成套重放须串行放在核实 MemoryMax=1GiB、无交换空间的独立服务内。全程沿用当前授权。

1. 默认主库`workspace/alphalake.duckdb`，原生消费`workspace/valuation.sqlite`；从现行发布收据确认版本、范围、哈希、报告期、信息截止、收盘日、股本基期与参考版本。分别判断数据能否消费、证据是否够解释假设；全市场的部分缺项不阻断其他公司的研究。未知留空，不能把旧运行说成今日最新。SQLite不是第二事实／审核库，也不是严格历史PIT认证。
2. 复用已确认的Python环境、数据与用户覆盖。原生准备只需合格SQLite与证券，**不普遍要求BatchPolicy**；只有专项／行业入口要求相应政策。准备输入中的`user_explicit`只是基线名，不代表全部由用户提供。
3. 正式报告、论点、模型及最终结果写入`workspace/research/<id>`，不提交项目仓库；用发布命令将文本和附件元数据登记到 `workspace/alphalake.sqlite`，校验后交付`/research/<id>`链接。临时计算／内部验收留derived，已有冻结运行显式引用；引用规范源文件，不复制PDF。真实批量重放依项目资源规则串行隔离，不随估值请求升级主库、刷新全市场、发布或安装调度。

## 原文与前版

`TICKER` 取完整证券 ID，如 `SHSE:688018`。正式研究写作前冻结事实。干净首覆不查旧值，更新则先锁定前版。

```bash
./alphalake research report freeze "$TICKER"
sha256sum "$WORKSPACE/$PACKET_PATH"
```

首条命令按当前 Screen 定位资料，返回 `companies[证券ID].path` 和 `sha256`，把相对路径赋给 `PACKET_PATH`，用实际工作区根目录和第二条命令核对。协调者已提供快照时直接核对该文件，不各自重取。把文件 SHA-256 记为 `packet_sha256`。只给独立作者这份快照和其中的原始文件，不传整份旧登记目录。可用 `--dataset "$DATASET"` 锁定选股批次，或对单家公司用 `--filing-id "$FILING_ID"` 直接查已知原文登记。两者互斥。逐家看 `companies` 和 `errors`。缺关联只说明此入口没找到可核验的原文，仍检查已提供的材料、现有归档与正式财务。按已发布 Stock 的经营变动核对期间。

快照的 `operating` 包含 `quarter`、`two_quarters`、`ytd`、`ttm_revenue`（金额为元）和 `operating_calendar`，不带估值。若需单查，可分别用 `./alphalake research report sources "$TICKER"` 和 `./alphalake research evidence "$TICKER"`。缺失或冲突时分清缺档、基期与发布版本，不用旧估值填缺口。

在快照的 `documents` 读取每份报告的 `path`（相对实际 workspace）、标题、网址、哈希和页码。`pages` 只作线索，不能限制阅读范围。核实封面、实际页数和期别，全文定位产品表，再向前找所属章节。下例中 `PDF` 为归档绝对路径，`N` 为 PDF 物理页。表跨页时连看表头和续表，文本错列要回看原页。

```bash
pdfinfo "$PDF" | grep '^Pages:'
pdftotext -layout "$PDF" - | grep -nE '分产品|收入和成本|母公司财务报表'
pdftotext -layout -f "$N" -l "$N" "$PDF" -
```

常规重写形成独立判断后，干净对照保存各自完整报告后，按需[核对旧版及选股引用](updates-and-comparison.md#找到已有结果)。更新、解释旧值时先做版本定位。原文入口只核验登记和归档，不替作者认定合并范围、数值、时点或文件是否最新。

## 按任务调用

在下列命令后加 `--help` 查当前参数。原生条件执行示例见[执行与读取](delivery-and-explanation.md#执行与读取)。命令输出保留原始状态及运行 ID。

| 任务 | 入口与权威说明 |
| --- | --- |
| 筛选已发布估值／发现研究候选 | 所有估值覆盖总览统一到网页`/screen`；总览交付须一并发布当前契约摘要，原生基线与故事分批，诊断不作主值，不混日期或选优。先`GET /api/valuation-results/datasets`确定批次，再以`GET /api/valuation-results/{dataset_id}`搜索／筛选并读取当前页，沿报告和run ID追溯；历史格式显式转换导入，价差沿比较边界，查询不触发重估，未知不当0 |
| 从SQLite准备原生条件、完整显式请求交付 | `./alphalake valuation run --prepare-inputs --ticker …`，可加已确认`--overrides`；已有请求用互斥的`--explicit-input`。 |
| 主张／证据到年度故事 | `./alphalake valuation story prepare/run/verify/compare`；prepare需同版`alphalake-native-coverage-v1`收据。 |
| 既有专项／行业政策 | `./alphalake valuation policy`，消费BatchPolicy；检查`alphalake-company-valuation-v1`及selection，不从候选自行选价。 |
| 最新业绩同比拆解 | `./alphalake research evidence SZSE:300866`，用实际证券替换示例。可用重复的 `--peer 证券ID` 做[同业检验](operating-analysis.md#同业检验)。用 `--report-id` 检查利润率靠什么兑现、现金最紧在哪一年，见[原模型利润率与投入](forecast-checks.md#检验利润率需要什么经营变化)。先看[单季与累计底稿](operating-analysis.md#单季与累计底稿)，再核对改变判断的差额。 |
| 标准经营依据与经济审阅 | `./alphalake research facts`、`./alphalake valuation review`；来源金额元与估值百万元分开。 |
| 研究图表 | `./alphalake research charts --input … --output …`，仅绘制已核对数据和现有引擎输出，写新研究目录；不改事实、参数或页面。[图表输入与交付](charts.md) |
| 经营证据与预测约束 | `./alphalake research constraints`；保留公司分母，核对单位／期间、分部增长贡献及显式条件；区分历史归因、条件关系和未建立，半年结构不套入TTM。 |
| [历史盈利与同业差距](competitive-advantage.md#核实盈利水平能否持续) | `./alphalake research contrast 报告ID --history`，可追加多个 `--peer 同业报告ID`。区分完整财年、TTM 和预测要求，核对[同年盈利与期初资本](competitive-advantage.md#用同一年的利润和资本检验)。 |
| 竞争优势与资本回报 | `./alphalake research contrast 报告ID --returns --base main`，登记前换成模型目录加 `--draft`。读 [cash_sources](forecast-checks.md#让增长利润和投入服从同一件事) 核对逐年改善来源，读 [steady_bridge](steady-state.md#从实际计算找出最需要解释的差额) 核对末年与正常年现金差，核对[年度整体回报与稳态新增回报](competitive-advantage.md#复核模型实际保留的优势)，对照[存量与新增投资的终值贡献](competitive-advantage.md#终值保留了多少既有利润)，用 [excess_pv](competitive-advantage.md#哪些价值需要更久的证据)拆出更远期的存量收益，按[回报差变动](competitive-advantage.md#从模型反查经营证据)反查利润、资本周转与折现率。 |
| [预算与经营资产](forecast-checks.md#从投入反查经营资产) | 登记前用 `./alphalake research contrast 模型目录 --draft --budget 底稿.json`，登记后用 `./alphalake research contrast 报告ID --budget 底稿.json`。同版文件的结果应一致 |
| 同稿经营与风险对照 | 初稿 `./alphalake research contrast 模型目录 --draft 对照前缀 --base main`，登记后 `./alphalake research contrast 报告ID 对照前缀 --base main`，核对[经营判断与每股差额](delivery-and-explanation.md#经营判断与每股差额)，区分已测试和遗漏的风险。 |
| 运行发现／旧政策运行比较 | `./alphalake valuation history`、`./alphalake valuation compare`；故事与具名交付ID另有命名空间。[更新与比较](updates-and-comparison.md) |
| 已有跨公司／周期／资本效率条件 | 仅复核实际给定的情景、周期正常化与投入条件，保留全部拒绝与条件 |

原生具名交付读`native-conditional-delivery-v2`的`summary_file`；故事读`narrative-valuation-v2`摘要及其报告，再展开实际请求／响应。不将计算成功、`ready`或重放一致当经济认证；`selected_scenario=null`不需要选胜出者。专项入口退出0成功、2业务阻断、1运行失败；其余入口按各自契约读状态，非零仍读JSON和stderr。专项受阻不能偷偷换行业候选，失败不等于估值0。

## 下期观察项

从预测中抽掉一条关键依据，试写改判后的数值或算式，再写观察。若撤回的交付增量为 6、单位贡献率为 30%，验证失败会少计 1.8 的贡献，已经签约的固定开支保留。若只确认推迟，列出转入的窗口及重复计入风险。金额和窗口不能确定时写清要补哪项披露；不得凭猜测精确调参。

在稿中分别留下增长、利润率、资本投入的关键检验。批次内每家有研究的公司都须登记 `watch` 附件，包括诊断和未算公司。使用 UTF-8 JSON 非空数组，每条恰有以下五个非空字符串，内容不重复。下面只示范一条的写法，实际按该公司的判断填写。

```json
[
  {
    "metric": "合并口径模组及开发套件毛利占公司毛利比例",
    "period": "2026-12-31",
    "source": "年度报告合并附注，分产品营业收入及成本与合并利润表",
    "test": "按全年同口径收入减成本复算，若占比降至一半或以下，推翻该业务仍贡献过半毛利的判断",
    "consequence": "撤回模组主导的判断，重核第1至2年产品组合与利润率。销量未证实变化，保留总收入和已签设备预算"
  }
]
```

`period` 填目标披露期末 YYYY-MM-DD，限季末。每条 test 写出可比分子分母、窗口、基准和能区分两种解释的结果，阈值来自已披露水平或原预测要求。consequence 指明撤回哪条主张、复核哪个参数的哪几年、哪些仍保留。逐条试填“达到、未达、不可比”，两边都只会得出继续观察时重写。指标缺报、口径变化或分母失效就保留未决。仅有预告不判已兑现。已披露的答案在本期查清，不能作为下期检验。

**先用已披露的一期试判。** 查附注明细，检验目标不变时，其他成分能否单独触发修订。例如预收货款减少可以和应付返利增加同时发生，合同负债合计回升仍不足以认定经销商补单。能误触就换同一业务的明细或加一项独立佐证。按交付时间选观察期，明年交货的订单今年只能查生效、取消和排期，不能用旧业务今年的收入来否决。缺可比拆分时写明暂不调整哪几年的参数。

## 单股交付

正式交付前按[成稿复核](editorial-review.md)检查原文与图表。每版使用新 ID，保留前版，研究目录和附件不提交 Git。登记用 `./alphalake research report publish "$REPORT_DIR" --metadata "$META"`，随后用 `./alphalake research report validate "$REPORT_DIR"` 核对登记和附件。元数据用 `alphalake-research-v1`，id 与目录名一致，kind 为 initial_coverage 或 research_note，含 title、summary、status、tickers、research_date、financial_period、information_as_of、share_date、run_ids、limitations，修订加 previous_id。files 各项含唯一 id、label 与 workspace 相对 path，正文用 report，登记器核对并补文件哈希。在桌面和窄屏复查实际报告、图表和附件链接，失败保留断点。

固定池单股交付中，拟替代当前选股行且已通过[两版重放和修订复核](updates-and-comparison.md#替换前的核对)的计算版本注册 `screen-story`，明确故事主条件或仅诊断，绑定年度请求、结果、复核和运行收据。已有三期原文研究时关联登记 ID 和哈希。确需以未计算状态替换当前行时按契约注册 `screen-pending`。仅供对照的报告不注册这两项声明。单股登记不自动切换选股结果。批次内交由协调者统一核验和生成索引。
