# 文档索引

先读[当前项目状态](implementation-status.md)；需要了解数据职责和模型边界时读[架构](design.md)。本文只导航，不重复维护验收数量。

| 层级 | 内容 | 更新规则 |
|---|---|---|
| 项目入口 | 仓库README、本索引、当前状态、架构 | 当前能力和优先级只在状态页汇总，不追加逐轮日志 |
| [全站 UI 规范](ui-spec.md) | 导航、字号、列表、状态与分屏验收 | 所有页面共用，模块文档补充业务差异 |
| [操作手册](guides/) | 同步、资源、查询、导出、发布与审核 | 使用当前命令与契约；旧步骤移出，不保留双路径 |
| [估值方法](valuation/README.md) | 原生参考、自动候选、输入口径、资本效率 | 区分方法、公司证据和政策假设；保留适用边界 |
| [架构决策](decisions/README.md) | 已接受的设计选择及替代关系 | 不抹去决策历史；当前实现以代码和状态页为准 |
| [历史验收](history/README.md)／[冻结研究](../valuation/research/README.md) | 旧迁移、样本、已结束试验和失败记录 | 带历史边界，按原提交复验，不作为日常操作指南 |
| [机器验收收据](acceptance/) | 已冻结JSON | 原字节保留，不当成当前状态 |

## 操作手册

- **更新与发布**：[离线财务同步](guides/tdx-offline-sync.md)、[节点轮询](guides/tdx-failover.md)、[报告期行情窗口](guides/valuation-quote-window.md)、[原生发布与恢复](guides/system-delivery.md)。
- **Agent数据维护**：[AlphaLake Skill](../skills/alphalake/SKILL.md)：日常手工刷新、业绩预告入库、来源核验及网页交付；安装见[项目入口](../README.md)。
- **数据与资源**：[SQLite导出](guides/valuation-sqlite-export.md)、[workspace布局](guides/workspace-layout.md)、[内存隔离](guides/fundamental-memory-20260919.md)、[财务存储性能评估](guides/financial-storage-redesign-20260925.md)。
- **网页数据** [现有读取路径、用户持久库与恢复设计](decisions/027-application-storage.md)。
- **沪深与港股组合** [组合使用说明](portfolio-design.md)提供初始化、远程解锁、持仓确认、风险试算与复核步骤。[市场数据与查价](portfolio-market-data-spec.md)说明原价、汇率及公司行动。
- **开发测试**：[默认回归、全局验收及历史测试清理](guides/testing.md)。
- **估值数据契约**：[接入spec](valuation/data-contract.md)：累计/单季/TTM、余额、单位、研发队列、参考与会话的实际消费及转换边界。
- **消费快照调整**：[SQLite撤表与边界spec](valuation/sqlite-input-snapshot-spec.md)：数据治理归DuckDB，保留估值宽表及必要上下文；v13已发布，数据治理不复制进消费库；[撤表验收](history/sqlite-input-snapshot-v12-20261011.md)、[产品范围验收](history/product-scope-v13-20261017.md)。
- **公司业绩预告**：[数据链spec](earnings-guidance-spec.md)与[采集入库](guides/earnings-guidance.md)：来源、期间、区间、宽表、手工同步及只读查询；独立证据包及故事绑定待接入。
- **宏观定期统计**：[来源、口径及手工维护](guides/macro-data.md)：需求、物价、经营周期、信用及财政，共用主库；不自动变成公司预测。
- **宏观阅读与历史页**：[导出、点评核验及只读发布](guides/macro-pages.md)：`/macro`概览、图表与指标历史，`/macro/history`及固定期次页面；网页不连接主库。
- **宏观到投资研究**：[发布变化与六类传导链](guides/macro-investment.md)：从事实及反证定位公司经营取证与参数复核，不自动选股或预测。
- **公司研究与估值**：[Agent估值Skill](../skills/alphalake-valuation/SKILL.md)统一组织经营论点、假设论证、条件估值、完整解释与修订；[公司入口](guides/company-valuation-entry.md)、[运行查询](guides/valuation-run-query.md)、[运行比较](guides/valuation-comparison.md)维护程序契约。[独立DCF校验Skill](../skills/alphalake-dcf/SKILL.md)只复用数据，独立计算，允许定向官方PDF补证，不改变生产引擎或发布。
- **多公司批次研究**：[批次研究Skill](../skills/alphalake-coverage/SKILL.md)作为上层编排，委派单公司估值Skill并行研究，集中协调重型任务、续作及公司详报／综述／选股批次交付；不改变单公司方法或全项目默认批次。
- **研究报告平台**：[workspace交付、登记与只读阅读](guides/research-delivery.md)，入口`/research`，不依赖公司加载。
- **季度业绩回顾**：[独立Skill](../skills/alphalake-quarterly-review/SKILL.md)，附样稿逐页/33图拆解、统计契约、正文与A4模板；已有TDX及本地资料离线准备，研究平台按“季度业绩回顾”筛选。
- **公司研究范围**：[固定池与证据留存](guides/workspace-layout.md#清理与迁移)、[研究输入与冻结](valuation/company-research-coverage.md)。公司名单、报告版本和原生财务范围分别核对。
- **选股页面**：[表格、搜索、数值筛选与只读查询](valuation/valuation-results-page-spec.md)，入口`/screen`，沿冻结研究结果筛选研究候选，不重新估值。
- **个股财务阅读**：[/stock栏目与当前契约](stock-page-spec.md)，提供最新季度、累计／TTM、图表、三表核心项目及独立只读投影；[首版验收](history/stock-pages-20261025.md)。
- **网页知识库**：[划词解释、词条 API 与内容契约](guides/valuation-knowledge.md)。
- **证据治理**：[审核修订与撤销](guides/reviewed-evidence-history.md)、[三表标准契约](decisions/020-official-statements-and-snapshots.md)、[招股披露范围](decisions/021-prospectus-disclosure-coverage.md)。

## 阅读与维护边界

历史报告中的“当前”、数值、源码路径、迁移命令和待办属于当时提交，不能据此初始化新库、补零或改估值政策。`valuation/research`、测试夹具和机器收据是冻结证据，不在文档整理中批量改写；旧链接按原提交查看，现存说明可在历史索引按文件名查找。正式公司研究与宏观点评在workspace发布，代码仓库只保存工具、契约及必要冻结证据，三者不混作当前功能。

长期规范写入AGENTS，未完成维护项写入[待办](review-minor-backlog.md)，动态运行结果写入workspace/derived。新一轮工作应更新已有主题页；只有独立契约或必要的验收证据才新建文档，不再为每轮进度新开一个当前说明页。
