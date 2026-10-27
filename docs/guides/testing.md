# 开发测试与全局验收

默认测试只承担当前运行时的日常回归；重型真实来源和跨语言验收在明确全局测试或CI中执行。已结束研究的结果对账按原提交复验，不将冻结历史强行迁到当前契约。

## 运行入口

在项目根目录执行以下命令；本机全套命令须按[资源隔离](fundamental-memory-20260919.md)串行放到独立1GiB服务，不直接并行启动。

| 范围 | Go | Python后端 |
|---|---|---|
| 日常默认 | `go test -timeout 30m ./...` | `PYTHONPATH=valuation/backend .venv/bin/python -m pytest -q valuation/backend/tests` |
| 修改对应文件/功能 | 加`-run`或限定包 | 限定测试文件或`-k` |
| 显式全局 | `go test -tags=full -timeout 30m ./...` | 上述pytest命令加`--full --durations=30` |
| 重型链路局部验收 | `go test -tags=full ./internal/ingest -run '^TestRealValuationStandardChain$' -count=1` | `pytest --full tests/test_alphalake_integration.py`（在backend目录） |

Go的`full`构建标签才包含重型测试；`-run`不代替标签，遗漏标签可能找不到测试却退出0。Python的`full`标记在默认收集后明确列为deselected，不执行夹具；`--full`或`CI=true/1`纳入。CI两边都显式使用全局命令，并在安装Python依赖后运行Go，避免首次skip后逐组重复执行。无新增测试依赖。

测试取消`ALPHALAKE_WORKSPACE`覆盖；显式设置`GOPATH/GOCACHE`，跨语言验收设置`ALPHALAKE_TEST_PYTHON`。本地默认测试勿继承`CI=true`。结果区分通过、跳过和未选择，不把默认组称全局通过。

跨语言夹具把数据库及ZIP证据复制到临时输出根后，后续Python／CLI消费必须在子进程环境显式设置`ALPHALAKE_WORKSPACE`为该输出根；Go测试内的`t.Setenv`不会回传给父进程。现金核对回归故意设置无关的空外层工作区，验证基线估值、`--cash-check`及来源回读均使用夹具归档，且不写入外层目录，避免本机真实缓存偶然掩盖隔离缺陷。

研究阅读链的轻量回归为`pytest valuation/backend/tests/test_research_reports.py`及前端`npx playwright test tests/research.spec.ts`；后者覆盖无需公司加载、表格／公式、附件、搜索筛选与移动端。现有`npm run test:knowledge`执行全部前端浏览器测试，包含research与原估值页面回归。新增`remark-gfm`只为研究Markdown正确呈现表格，不变更KB或估值计算。

选股链的轻量回归为`pytest valuation/backend/tests/test_valuation_results.py`及前端`npx playwright test tests/screen.spec.ts`，覆盖冻结研究投影、零／负值／未知、范围与分母、数值筛选单位、稳定分页、ETag、篡改拒绝及发布失败保留指针。浏览器检查URL还原、报告返回、关键假设、手机与键盘；无需财务数据库或重估。实际发布再逐页核对选定完整批次的API结果及性能，不能以合成测试替代真实全范围验收。

选股导入另以1,000份独立公司元数据验证全部访问后可及时释放，防止附件目录随证券数无限驻留；该断言检查对象存活数量，不将合成测试耗时当成全市场性能。实际5,227行恢复导入及失败过程见[研究交付记录](../history/company-story-recoverage-20261021.md)。

研究图表回归为`pytest valuation/backend/tests/test_research_charts.py`，除真实PNG与来源/桥接校验外，验证连续独立报告不会积累已关闭图形。批量制图在每份报告开始时回收先前图形的循环引用；未改变图形数据、样式或估值计算。

宏观阅读链的轻量回归为`pytest valuation/backend/tests/test_macro_pages.py`及前端`npx playwright test tests/macro.spec.ts`，覆盖点评证据绑定、不可变期次、原子登记、零／负值／缺项、图表尺度、历史入口及窄屏。该Python文件加`--full`时额外串行执行17组真实原文的Go建库→消费导出→发布→API验收；临时workspace独立，不读取真实主库。宏观页面按需加载图表代码，浏览器回归同时保留原估值、KB及research检查。

个股财务轻量回归为`pytest valuation/backend/tests/test_stock_pages.py`及`npx playwright test tests/stock.spec.ts`：覆盖单季／累计／TTM／年度、零／负数／缺组成、归母与整体、金融事实阅读、同版切换、只读API、撤回及完整范围。真实主库全范围验收由`tools.publish_stock`在独立1GiB服务显式执行，逐股经Stock ASGI接口但不算估值；性能入口`node valuation/frontend/scripts/stock-performance.mjs`仅显式执行，不进入默认测试。契约及资源边界见[个股栏目](../stock-page-spec.md)。

公开计算及源输入轻量回归为`test_service_budget.py`、`test_ciq_contract.py`和`engine/test_segment_coverage.py`：实际百年预测上限、创建／PATCH拒绝及旧会话不变、并发预留／满额／时钟模拟回收、分块请求和压缩包预算；真实XLSX容器中的公式路由、逐期间日期、单季／累计边界、真实0与未知；全部分部和复合成员覆盖、合法零权重及显式整体风险。XLSX数值是明示合成夹具，不冒充CIQ终端或真实公司证据；四个缺上游工作簿的测试仍明确skip。

发布比较还覆盖新增覆盖／统计期／历史、零与未知、数值与来源修订、区间／定义变更、ID重排及Decimal精度；宏观与研究互链变化同时执行`tests/research.spec.ts`，包含非法本地链接拒绝。全负数柱图也须保留零基线。比较及阅读请求不得启动Go或估值计算。

## 保留范围

- 默认组保留引擎公式与错误输入、当前财务累计/季度/TTM及单位转换、研发队列、假设与信用边界、SQLite/API准入、发布回滚、知识接口，以及Go核心存储/同步和源解析。小型合成测试和轻量真实解析仍执行。
- 全局组保留TDX→建库→导出→HTTP→引擎的真实链、映射失效与审核撤销、真实参考发布、PDF/工作簿批量取证及现行适配证据。篡改拒绝不删减，不用模拟测试宣称真实源可用。
- 涉及财务解析、映射、导出或参考绑定的修改，除默认组外须执行相应真实链；广泛接口变更或明确全局请求执行全局。纯文档只查链接和`git diff --check`。

真实夹具须按映射版本收窄审核区间，不能将同一源字段的全部版本改成同一生效日；同时断言历史映射未变。PDF损坏负例使用独立空归档，并断言实际下载和解析器报错，不能因健康缓存复用而误判生产拒绝逻辑。双公司适配器使用[现行契约证据](../../valuation/research/agent-adapters-current-contract-20261026/README.md)：新增字段及默认变化逐项登记，已批准BUG修复列出提交与前后数值，旧冻结文件保留；完整往返及批准范围外的内容均须不变，不自动接受未来默认变化或放宽生产校验。

研究清理按“是否维护当前产品行为”审核：已完成的历史回测、旧实验模型/阈值、训练及bootstrap冻结结果、一次性旧契约转换可退出当前测试集。当前仍消费的现金诊断证据元数据、公式/缺项、研究统计小型算法及原始字段语义检查保留；不因路径含research就整批删除。

本轮删除清单、原提交、测量及失败记录见[清理验收](../history/test-suite-audit-20261003.md)。源证据、研究失败结论和工具未删除；复验冻结历史时检出其原提交，不要求当前运行时支持旧版本。

10月25日进一步撤除10个没有当前调用方／测试／CI引用的已结束研究叶子入口，保留共享算法、原协议／结果及现有回归；当前测试集没有因此缩减。出处与验证见[项目整理](../history/project-cleanup-20261025.md)，旧源码按原研究提交复验。
