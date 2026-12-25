# 研究报告交付与阅读契约

2026-10-18用户批准新增研究阅读页，并将今后研究结果统一放入`workspace/research`。该授权只增加报告整理和只读阅读，不改变估值引擎、原生估值流程或默认参数。

## 目录与生命周期

每份正式交付使用稳定ID，小写字母、数字及连字符，最多80字符，例如`anker-initial-20261017`；显示标题可调整，计算run ID另行记录，不与报告ID混用。更新研究另建ID，可用`previous_id`关联前版，旧运行不覆盖。用户明确授权退役时，可清理旧报告及运行：同步撤除前版关系、失效链接和选股登记，保留后续交付直接依赖的事实证据并记录迁移与哈希；不为保留旧URL继续保存完整旧报告，也不承诺已退役运行可重放。

```text
workspace/research/<id>/
  report.md             # 中文主报告
  assumptions.md        # 按需附文
  model.xlsx            # 按需交付的模型
  charts/               # PNG、精确绘图数据及来源清单
  research.json         # 最后原子写入的登记，不是财务数据库
```

研究正文、图表、模型及最终计算结果不提交Git。仓库只维护接口、页面、工具、测试及本规范；`workspace/derived`继续放临时计算、内部验收、同步收据和已有冻结运行。源PDF只引用规范来源归档，不复制进报告。已有冻结计算可继续原地保存，由报告显式登记引用；新研究优先将最终交付组织在本目录。

目录中出现有效`research.json`才进入列表。写正文／附件、准备元数据、校验后执行发布；HTTP接口只读，没有上传、编辑、重新计算或自动行情刷新。

## 原文定位与版本核对

```bash
./alphalake research report sources SHSE:688018 SZSE:300866
./alphalake research report history SHSE:688018 SZSE:300866
```

两条命令只读，按规范证券 ID 一次查一组。默认取当前 Screen，可加 `--dataset <选股批次ID>`。`sources` 给出已关联的财报定位与核实的经营日历，不带前版的预测与估值。单家公司可改用 `--filing-id <原文登记ID>`。核对登记附件、官方 URL、归档路径、哈希与登记页码范围。仍须打开原文查公司、期间、合并范围和实际页码。未关联不代表无披露。首次研究先写经营判断，再查前版。

经营日历只收录经人工核对的公开事件，按证券、市场、渠道和年度事件名唯一。先核对来源、当地日期和关联范围，再用 `./alphalake research report record-event 事件.json --source 原始公告.html` 登记已有公告网页。JSON 只有以下字段，示例为合成格式。

```json
{"ticker":"SZSE:000001","event":"summer-sale","venue":"store","market":"US","start":"2025-07-08","end":"2025-07-11","url":"https://example.org/sale","published_at":"2025-06-17T04:00:00Z","fetched_at":"2025-06-18T10:00:00Z","quote":"July 8 to July 11"}
```

原始网页按内容去重，记录按摘要存于 `workspace/operating-evidence/`，重放幂等，同键冲突拒绝覆盖。同年度多场次用不同事件名。使用原始出处，禁止把分析、金额推断和前稿归档为事实。程序校验原文片段、摘要与时序，不能代替语义审核。日历只展示信息截止已公布且截至财务基期已结束的事件，晚取证单列 `acquired_later`，不主张严格历史可得。

`./alphalake research evidence 证券ID` 提供同版 Stock 单季、相邻两季合计和累计同比，附 `operating_calendar`。合计用完整单季金额重算比率，缺项、冲突不填零。两入口核对日历摘要，存下原文定位、经营底稿和 `basis_sha256` 后再分发。独立作者共享这份资料，不共享旧报告、结论或参数。已核实事件可以解释比较窗口的选择，不能据此估计移季销售额。空日历仅表示尚无符合条件的记录。

写作前运行 `./alphalake research report freeze 证券ID [证券ID ...]`，锁定原文登记可加 `--dataset` 或单家公司用 `--filing-id`。按公司返回 `path` 和文件 `sha256`。正式批次把该摘要记为 `decision.json` 的 `packet_sha256`。快照的 `documents` 只给出已核验的原文定位，`operating` 给出财务底稿、TTM 收入、日历与取数时点。与单独经营底稿的 `basis_sha256` 分开。优先分发快照文件，禁止混入 `history` 输出。原文与经营期不合、来源变动或哈希异常时逐家报错，保持其他公司可用。新材料重冻新版本并告知所有作者。

`history` 按证券精确列出单公司报告和 `screen` 引用，排除组合及季度综述，不替用户选版本。季度更新先定位当时的主张、检验条件与输入。`registered_hashes` 只列已登记的 `main-request` 和 `main-result` 哈希，选定版本后按下文 `validate` 实核附件，再比真实输入和结果。同一运行改写正文不能计作重算。退出非零时读取 `errors` 或 `catalog_issues` 及标准错误，保留可核验公司的结果。

## 登记格式

固定契约`alphalake-research-v1`。必需`contract/id/title/summary/kind/files`；`report_file`默认`report`。种类为`initial_coverage/thesis/independent_dcf/narrative_batch/research_note/quarterly_review`；状态`complete/partial/archived`只表示研究交付状态，不是参数批准或预测认证。

`quarterly_review`专用于市场或具名组合的季度业绩综述，中文为“季度业绩回顾”，与公司初始覆盖、论点及一般研究专题分开。在`/research?kind=quarterly_review`筛选，详情仍使用`/research/<id>`。内容沿[季度回顾Skill](../../skills/alphalake-quarterly-review/SKILL.md)，只用已有TDX标准财务及本地资料，说明证券分母、同期可比覆盖及分类版本；无估值时`share_date=null`、`run_ids=[]`，市场综述不把数千只证券塞入`tickers`，完整范围作为登记附件。原稿没有公开定义或本地不具备的预期、主题及行情模块单列缺项，不新增数据渠道凑版式。

作者负责[经营判断与内容复核](#完整公司研究与图表)。只有资料、图表或自动拼装笔记时，按 `partial` 登记并在 `limitations` 写明缺口。保留原稿，补充研究另建 ID 并关联前版。复用旧计算须标明原时点和未重估。

`published_at`由发布工具记录真实登记时点；`research_date`保留原研究日期，未知为空。财务期`financial_period`、带时区`information_as_of`及股本日`share_date`分别记录，不能借文件时间或登记时间补造。`tickers`、`run_ids`、`limitations`、`previous_id`按实际给定。

针对最新财报的经营复核可附[单季与累计底稿](../../skills/alphalake-valuation/references/operating-analysis.md#单季与累计底稿)。正文说明关键差额、竞争解释、与原假设的关系和下一次可证伪的观察，单独登记复核时用 `research_note` 和 `previous_id`，未重估不创建新运行。

每个文件登记稳定`id`、中文`label`、**workspace相对**`path`和`sha256`。主报告及附文是UTF-8 Markdown；图片、PDF、CSV、JSON、Excel和ZIP等可作为明确登记的附件。文件可引用本包或已有workspace证据；不允许绝对路径、`..`、反斜杠、逃出workspace的软链接、数据库或可执行网页。未登记文件不能经HTTP读取。

元数据草稿无需手填哈希及`published_at`，例如：

```json
{
  "contract": "alphalake-research-v1",
  "id": "anker-initial-20261017",
  "title": "安克创新初始覆盖",
  "summary": "增长、利润正常化与资本投入的三套条件；每股值沿6月末资本结构。",
  "kind": "initial_coverage",
  "tickers": ["SZSE:300866"],
  "research_date": "2026-10-17",
  "financial_period": "2026-06-30",
  "information_as_of": "2026-10-17T04:07:50.458857+00:00",
  "share_date": "2026-06-30",
  "limitations": ["期后融资现金及股本尚未成套重建，不是当前目标价。"],
  "files": [
    {"id": "report", "label": "研究正文", "path": "research/anker-initial-20261017/report.md"},
    {"id": "assumptions", "label": "年度假设", "path": "research/anker-initial-20261017/assumptions.md"}
  ]
}
```

从仓库根目录、已配置后端环境执行：

```bash
./alphalake research report publish \
  workspace/research/anker-initial-20261017 \
  --metadata workspace/derived/research-publish/anker-initial.json

./alphalake research report validate \
  workspace/research/anker-initial-20261017
```

工具核对全部登记文件、填充哈希，最后原子写`research.json`；已有登记不覆盖。新版本使用新ID；新文件应先写好再登记。正文可用相对链接指向附件，浏览器按当前文档路径与登记清单解析；Markdown附文在同页阅读，PDF及模型通过文件入口查看／下载。项目操作指南不自动开放给浏览器；确需作为研究依据时附一份有来源的文本快照，或链接知识库／官方原始方法。

## 完整公司研究与图表

[首次覆盖](../../skills/alphalake-valuation/assets/report-template.md)先解释公司如何赚钱、竞争与投入怎样影响前景，再给出条件价值、关键反证和改判依据。按[原图及附注](../../skills/alphalake-valuation/references/research-and-thesis.md#核读图表和附注)核实重要证据，按[经营研判](../../skills/alphalake-valuation/references/operating-analysis.md#交付前的读者验收)复核正文。批次逐家检查，单纯更新估值不新增首次覆盖数。

正文按首覆模板交付七张标准表，保留关键年份的现金流和从经营价值到每股值的调整。估值稿在表五、表六交代[成熟期的经营条件及现金变化](../../skills/alphalake-valuation/references/steady-state.md)，标出存量与新增回报各自的证据边界。完整[年度条件与实际输入](../../skills/alphalake-valuation/references/assumptions.md#从主张落到实际年度输入)留在附件。[财报更新](../../skills/alphalake-valuation/assets/quarterly-update.md)列本期业绩对照、原判断复核，重算时另列估值变化。只解释旧值时不重做报告。

研究制图使用可选`research`依赖中的Matplotlib，Linux须有中文字体；`tools.research_charts`生成PNG、精确数据、来源哈希及图注，拒绝覆盖已发布报告。支持趋势、横／纵柱、总值与调整分面的价值桥、带显式基准的敏感性点图及已有矩阵；统一报告版式，不用斜线纹理或倾斜小字。只展示给定数值、不选择参数或计算DCF。图表来源文件的哈希核对不能替代口径和经济解释审核。

正文用`![中文图名](charts/revenue.png)`在相关分析处嵌图，每图写读图结论、期间、单位和来源。将PNG、`chart-data.json`、必要来源和可选画廊附文登记到同一`files`清单；PNG本来就在页面白名单，不新增前端、图片接口或报告数据库。既有报告只增加解释时另建版本并注明旧计算时点，不能冒称新重估。

在正文优先用[图表](../../skills/alphalake-valuation/references/charts.md)呈现经营变化和估值依据。精简重复说明，保留数据比较与关键图。整表不适用或无法制图时，说明原因及对判断的影响。缺项不补零，不混画不同期间和角色，未计算的矩阵不插值。发布后核对真实页面的图像加载、来源链接和窄屏显示。

批量初次覆盖应先冻结证券名单和选择标准，再逐公司登记独立研究，最后由总览连接全部报告；数量按唯一证券计，修订前版不重复计。当前`tools.initial_coverage`编排已冻结研究材料的经营资料采集、标准事实核对、原有请求重放及报告交付，不提供新的预测参数选择器；模板与[批量研究边界](../../skills/alphalake-valuation/references/delivery-and-explanation.md#批量初次覆盖)一致。全量队列与测试串行置于独立1GiB服务，主库、网页财务快照与研究源版本分别留痕。新增公司经营汇编只作研究，不能自动进入财务事实／TTM或改写原生默认。

公司经营资料按实际取得的信息截止筛选，不以估值财务基期截掉已取得的更新披露；较新经营说明进入观察与反证，未重建财务与条件时不能冒称已更新TTM或重估。站内研究目录及`/research/<合法ID>`可直接互链，目标仍由只读API核对登记；附件、原始文件与图片继续按当前报告的文件清单放行，不开放任意workspace路径。

### 完整发布范围的初次覆盖

**2026-10-21纠偏：以下`initial_coverage`流程仅完成资料整理、基线计算与条件解释，不满足逐公司故事研究的交付要求。** 旧4,974个原生值与报告保留为基线；旧217套显式条件中，145套历史锚点路径、69套周期均值路径仍需公司依据复审，不能全部直接升级为成熟研究。公司研究须在计算前完成证据→经营判断→逐年增长／利润／资本及研发税务→融资／终值的明确对应，引用当前事实和参考，保留实际请求、运行与反证。完整范围包含待补研究、范围外及财务缺项，不用默认路径冒充公司条件。

研究输入冻结及显式公司计算使用[公司研究入口](../valuation/company-research-coverage.md)，其范围与原生准入分别核对。以下命令只作资料与基线准备；新输出登记为`partial`资料笔记，不再称公司研究完成。

已有研究先明确继承、修订或失效；新财务／参考与旧经营判断按各自来源重建，不混接旧请求，也不能据此删除已有故事并退回原生初值。研究输入的结构核验、算术通过、经济依据及未来预测有效性分别统计，登记`complete`不代表全部假设已认证。报告及`/screen`须区分基线与公司研究，不按估值高低、股价接近程度或批处理日期选研究结论。

当前编排契约为`initial-coverage-protocol-v2`，先绑定实际SQLite发布、规范证券ID、参考及计算依赖，再冻结完整证券名单。全部公司沿同版已验收的原生请求；旧专项研究仅通过前版关联，不把旧预测、旧行情及新参考拼接成一次更新。可计算、缺财务、范围待审和金融范围外分别交付；后几类仍有独立局部研究页，不能填0凑估值。主库存在但未发布的身份可凭证据列附录，不混入已发布准入率。

准备新的`ALPHALAKE_COVERAGE_WORK`（位于实际workspace的derived内）、已确认的Python环境，以及已有公司概况、研究问句和公告目录清单。下列清单变量指向选定来源文件，不把某个历史日期目录写成通用运行配置。需要预告时，先沿[查询入口](earnings-guidance.md#范围与运行)把本地主库的只读查询保存为本工作目录的`guidance.json`；它不更新财报或假设。已知期后资本等解释边界可用`--research-context`绑定有证据的报告上下文，不能夹带估值参数。

在项目根目录、按[隔离约定](fundamental-memory-20260919.md)逐阶段串行运行；每阶段先核对退出状态与收据，不能只见文件存在就进入下一步：

```bash
PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.initial_coverage freeze \
  --protocol "$ALPHALAKE_COVERAGE_WORK/protocol.json" \
  --profile-inventory "$ALPHALAKE_PROFILE_INVENTORY" \
  --questions-file "$ALPHALAKE_MECHANISM_QUESTIONS" \
  --filing-inventory "$ALPHALAKE_FILING_INVENTORY"

PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.initial_coverage collect --protocol "$ALPHALAKE_COVERAGE_WORK/protocol.json"
PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.initial_coverage facts --protocol "$ALPHALAKE_COVERAGE_WORK/protocol.json"
PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.initial_coverage calculate --protocol "$ALPHALAKE_COVERAGE_WORK/protocol.json"
PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.initial_coverage build --protocol "$ALPHALAKE_COVERAGE_WORK/protocol.json"
PYTHONPATH=valuation/backend "$ALPHALAKE_PYTHON" -m tools.initial_coverage catalogue --protocol "$ALPHALAKE_COVERAGE_WORK/protocol.json"
```

先用`calculate/build --ticker …`验小批及边界；回到不带ticker的命令完成同一完整名单，复用前须验证协议及内容。经营资料复用健康缓存，失败保留；事实按规范ID一次批量导出，`financial-facts.json`只保存紧凑清单及JSONL定位，制图按公司读取，不驻留全市场事实。每家本地完整API重放一次并释放会话；没有执行实际网页HTTP就不标作逐公司网页验收，不为凑图数生成敏感性。

原始请求严格匹配冻结内容签名；API响应的输入按现有`CompanyValuationInput`类型核对，允许`0/0.0`及同一UTC瞬间的`Z/+00:00`表示差异，实际参数或时点变化仍拒绝。研究JSON使用紧凑序列化，金额精度、真实零与未知不变；没有计算估值的报告不填写估值股本基期。

零收入期间的增长率或利润率可能未定义；正文与总览保留未知，不能填0，也不能对未知值做数值比较。若正文失败发生在图表完成之后，先核对未登记草稿及其来源、保存哈希和退役原因，再重建；已登记报告只核验复用，不覆盖。

正式公司报告与总览仍放research；总览用分页附文、CSV及JSON保存全部分母，登记的`tickers`可为空，不提高现有1000证券、256附件或正文大小限制。登记之前核对完整证券集合、快照、每家公司状态／数值／日期及附件哈希，再验实际页面、搜索、分页与图片。原文语义、计算一致、经济依据及预测有效性分别报告；结构化初次覆盖不称逐公司独立全文深研或合理参数认证。

## 页面与API

**估值覆盖总览统一交付到`/screen`**，按明确发布的覆盖批次搜索、筛选数值范围、排序并跳转原报告；原生基线、故事及诊断条件分别发布，不混合日期或选优。从该入口进入的报告可返回原筛选列表。生成总览后须一并发布当前契约的紧凑摘要；历史格式显式转换导入，不给HTTP增加历史解析路径。查询不重新估值、不随财务库更新而自动改旧结果；构建、导入、切换与API见[选股页面契约](../valuation/valuation-results-page-spec.md)。`/research`保留公司详报、专题及历史方法说明的阅读，现有卡片目录及报告阅读继续沿以下接口。

研究正文可直接链接`/screen?dataset=<批次ID>`，在现有页面内切换到该批次；`/screen`的子文件路径及伪装路由不进入阅读白名单。

- `/research`无需先加载估值公司，按研究日期排序（未知日期列后，不借登记时间充当研究日），支持标题、公司代码、摘要搜索、类型筛选与分页；缺目录和空目录明确显示暂无报告。目录卡片与详情的证券超过5只时默认折叠，完整列表仍可展开；搜索继续匹配全部证券。内部测试报告不冒充正式公司研究。
- 搜索输入保留输入法组合过程；中文、日文、韩文等选字结束后才更新URL及查询，组合中和取消选字不发送临时关键词。普通输入和清空仍即时搜索，提交新关键词回到第一页；前进／后退还原URL中的关键词、分类和页码。
- `/research/:id`可直接访问和刷新；显示类型、研究日、财务期、信息截止、股本日、限制、Markdown正文、附文及附件。表格独立横向滚动，窄屏可读；不重新计算价值或改写情景。
- `GET /api/research?q=&kind=&offset=0&limit=20`返回轻量列表、总数和无效登记诊断，不把坏登记静默隐藏。
- `GET /api/research/{id}?document=report`返回登记、文件清单及所选Markdown；未指定附文时读取主报告。
- `GET /api/research/{id}/files/{file_id}`只返回已登记、路径合格且哈希一致的文件；PDF／安全位图可内联，其余下载。没有任意路径接口，不开放workspace静态目录。

接口不创建目录或数据库。列表不读取全量正文和附件；详情只核对本次正文，下载时流式核对对应文件。附件缺失可单独显示不可用；正文缺失、登记错误及哈希冲突明确拒绝。正文禁用任意HTML／脚本，公式沿用现有KaTeX安全设置；未登记的本地链接不可跳转，危险协议与未登记图片不加载。

目录使用有界进程缓存（最多16,384条轻量元数据），首次或登记变化时完整校验，按页生成独立响应；不缓存正文、附件及其校验结果。每次请求仍扫描实际目录，并按规范路径、设备／inode、大小、纳秒mtime／ctime检查登记，新增、删除、原子替换或原地修改在下一次请求生效，无TTL或人工重建步骤。根目录、公司目录及登记文件的软链接继续拒绝，不把坏登记隐藏为旧缓存。缓存按实际workspace路径隔离，不产生磁盘索引；服务重启后首次建立缓存仍有全量登记校验成本，后续搜索／分页复用已校验条目。详情和下载始终按实际文件执行原有路径及哈希检查。

## 迁移与验收

整理报告时先扫描全部登记、共享附件、正文链接及`previous_id`；文件可能引用其他研究、来源目录或derived，不能只清点报告自身目录。相同的不可变附件可按[workspace规则](workspace-layout.md#清理与迁移)合并为硬链接，保留路径、权限、哈希及前后版本；不为节省空间原地改写已发布JSON或压缩替换下载文件。冻结方法研究另查[研究索引](../../valuation/research/README.md)，不混入正式覆盖数量。

迁移只整理仍有意义、实际面向用户的研究交付，不移动或改写已冻结运行。旧报告转入新目录时一次性重定位相对链接；保留迁移前文本压缩件、原／新路径、哈希和原因。旧冻结验收按原提交及迁移收据复验，不加旧路径别名或兼容端点。PDF不复制。

验收覆盖列表／搜索／分页、详情直接刷新、附文与PDF／模型链接、表格和公式、移动端、空目录／坏登记／缺文件、哈希篡改、越界路径及脚本拒绝；再用真实报告在既有8080服务验收。主库、财务SQLite与KB不因本功能改变。

## 定稿前核对经营分歧

执行 `./alphalake research contrast "$MODEL_DIR" --draft "$OTHER_PREFIX" --base main`，对同一目录两套完整的请求、结果和复核文件重放核对，检查与冻结收据一致。登记后改用 `./alphalake research contrast "$REPORT_ID" "$OTHER_PREFIX" --base main`，只读同一报告的已登记附件。用[现金流与终值差额](../../skills/alphalake-valuation/references/delivery-and-explanation.md#经营判断与每股差额)核对延期订单是否补回、资金是否回收、哪些分歧进入稳态。对照不替换主值，不按金额大小选情景。

同期限两案和下述替换候选均附只读 `terminal_drivers`，按两端均值分摊终值现值变化。与逐项替换的 `terminal_bridge` 择一解释，不改变修订收据 `binding`。以百万元列示，分开末年收入和进入稳态的第一步增长。新增投资恰好赚回资本成本时仍查存量超额收益。两版股数不同沿用各自每股桥。

## 替换正式估值

初次独立稿交付完再对照。已有故事被新报告替换时，使用 Screen 指向的模型报告为基准。先冻结本期事实，核对主条件目录的 `main-request.json`、`main-result.json`、`main-review.json`。原文换期或前版无明确原文登记时指定本期 `--filing-id`。

```bash
./alphalake research contrast "$BASE_REPORT" --candidate "$MODEL_DIR" --filing-id "$FILING_ID"
```

命令复用当前引擎重放两版，核对证券、期间、截止与 TTM 收入。逐路径查看 `inputs_changed`，以 `effective` 核实终值实际参数，输入变更可能未传导。每股差额 `delta_per_share` 按两版各自股数分别计算预测期现值、终值现值和剩余项，后者含股权桥及其他调整。这是联合结果，不能解释为单项参数的因果贡献。若页面另有融资复核，基准数字来自登记原稿，另列融资复核到页面的差额。

拟采用变更时，报告 `previous_id` 指向基准，登记 JSON 附件 `story-revision`。原样保存对比返回的 `binding`，绑定前后结果、事实快照及比较摘要。`grounds` 的键须覆盖全部且仅覆盖输出的 `groups`，每组提供以下三项。

|字段|内容|
|---|---|
|`reason`|`new_evidence` 新证据或 `correction` 可核实的旧错|
|`source`|快照中非空的经营指标路径（如 `two_quarters.revenue_growth`、`ytd.current.operating_profit`、`ttm_revenue`）、事件 ID 或该公司原文 `文件SHA256#p页号`|
|`explanation`|明确变化的事实或旧错、影响年份、参数推导及未受影响部分，说明终值影响是否成立|

切换时在发布锁内重验基准、模型与证据。无新事实或可验证错误时保留原条件，不因重写自动改估值。前版有冻结资料时，同期同值、同事件或同原文页不能重复作为新增证据。旧版缺摘要时 `previous_packet_sha256` 为空，需人工核对其实际采纳证据，不倒填历史。收据验证来源可定位性，证据是否足以支持假设仍须审稿人裁决。仅供对照的报告不声明替换。缺期、诊断与待补记录保留，不沿用旧值填空。

## 公司故事索引

固定池单股交付注册 `screen-story`，明确故事主条件或仅诊断，绑定年度请求、结果、复核和运行收据。已有三期原文研究时关联其登记 ID 和哈希。完成研究但无法计算的公司单独注册 `screen-pending`，保留原因，不沿用旧运行。按[选股契约](../valuation/valuation-results-page-spec.md)在交付结束后用独立 1 GiB 服务串行运行 `PYTHONPATH=valuation/backend .venv/bin/python -m tools.valuation_results stories`。保留当前默认，按选股契约用 `tools.story_maintenance --dataset <基础索引ID>` 输出窗口，再以同一 ID 和实核事件生成融资候选。核对全分母、原运行、诊断、报价和逐行变化，获准切换时才激活已验收的候选 ID，复验 API 和数据健康，失败退回旧 ID。仅汇总已登记条件，不恢复批量研究，不以原生基线覆盖故事，不切到其它组合。
