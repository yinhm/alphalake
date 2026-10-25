# 项目盘点与清理（2026-10-25）

按用户授权盘点文档、代码和workspace。整理前提交`74de589`；没有同步新数据、重算估值或切换发布。当前主线仍是沪深非金融企业的有据条件估值，经济假设比继续堆采集接口更需要完善。

## 文档与代码

- [项目状态](../implementation-status.md)由15,315压缩至8,833字节，按范围、数据时点、经济边界及下一步组织；旧测试日志和逐轮金额返回历史记录，不复制历史验收当当前结论。同步7处状态锚点。
- `valuation/CLAUDE.md`由238行缩为当前约定入口。原正文已逐字确认完整存在于`valuation/docs/upstream-development-notes.md`，保留上游来源／credit和历史说明，不再保留两份互相竞争的工作指令。
- 旧融合说明从`valuation/docs/alphalake-integration.md`移至[整理前历史说明](valuation-integration-before-20261025.md)，明确旧schema、数量和命令不作当前入口；同步UPSTREAM、验收说明及历史导航，只修相对链接，不改历史数值。
- 架构的源零描述改为现行字段级审核与例外补充，避免把逐期间PDF核验误写成所有余额零值的统一门槛；不改变解析或事实。
- 完整搜索代码、测试、CI、Skill及文档，删除下列10个已结束研究叶子CLI，共1,017行；没有当前代码／测试／CI调用，只有冻结说明引用。共享统计／源核验算法、全部当前测试、研究协议和失败结果保留；另清除10个对应的孤立字节码缓存。

```text
valuation/backend/tools/backtest_tdx_cash_proxy.py
valuation/backend/tools/backtest_tdx_equal_weight.py
valuation/backend/tools/backtest_tdx_gradual_margin.py
valuation/backend/tools/backtest_tdx_growth_calibration.py
valuation/backend/tools/backtest_tdx_half_growth.py
valuation/backend/tools/backtest_tdx_loss_recovery.py
valuation/backend/tools/backtest_tdx_rd_growth.py
valuation/backend/tools/backtest_tdx_rd_profit.py
valuation/backend/tools/backtest_tdx_revenue_selection.py
valuation/backend/tools/backtest_tdx_trade_balances.py
```

每项原SHA-256、字节数、最后修改提交及原因在`workspace/derived/cleanup-audit/project-20261025/removed-code.json`。冻结研究的旧命令／源码链接按原研究提交复验，不给当前运行时保留旧入口；[研究索引](../../valuation/research/README.md)和[测试约定](../guides/testing.md)已说明。

## workspace与任务残留

先核对10,522份研究登记、111,448项独立附件路径及正文／JSON中的传递引用；保护主库、财务发布、源目录、当前候选、全部已发布选股索引和正式研究，不按文件日期删除。

| 处理 | 结果与恢复边界 |
|---|---|
| 删除224份未引用选股候选 | 合计逻辑约1.97GB；与保留发布索引相同或仅差末个LF。保留双方哈希和精确恢复规则；旧候选路径已不存在，但可从指定索引恢复并回验原哈希 |
| 合并8,289个相同不可变附件路径 | 先核对SHA-256、大小、权限及属主，再原子替换为同文件系统硬链接；路径、登记及稳定URL不变。活动数据库和发布控制文件不参与，后续内容更新须写新版本，禁止原地改共享内容 |
| 压缩盘点收据 | 约32MB引用／去重／任务清单按gzip压缩，逐字节解压回验后删除展开副本，保留原及压缩哈希；不再把重复候选打包成永久大仓库 |
| 清理954个结束任务 | 原MainPID／ControlPID均为0；保存终态、退出码及时间，再清理已结束／失败的systemd任务。一次批处理遇已卸载单元返回5，重新核对后完成；journal及服务配置保留，未停止网页、重启服务或执行daemon-reload |

按唯一inode实际分配块，workspace **20.279→17.645GiB，净释放2.634GiB**；不重复计算已有硬链接。收据在`workspace/derived/cleanup-audit/project-20261025`，重点是`retired-candidates.json`、`hardlink-deduplication.json.gz`、`audit-compaction.json`、`systemd-cleanup.json`与`final-storage.json`。

整理前扫描还记录725个不存在的派生路径字串，含目录提及、旧运行和待从既有归档恢复的引用；未逐条追溯，也没有将其一律称失效附件。它们不是本次新增删除：本次核对的正式登记附件全部存在，原先已退役完整运行的可重放边界仍按旧收据处理。原路径基线单列压缩保留，不恢复运行时兼容。

## 验证与保留

- 主DuckDB、财务SQLite、KB发布、宏观快照及TDX缓存的保护哈希不变；全部10,522份研究登记原字节不变、111,448项附件引用存在，所有改为硬链接的文件按登记哈希核对。
- 当前`company-story-reference-scope-20261025`完整5,227行实际HTTP对账、3,399份模型哈希通过；导出／计算／审阅／交付阶段签名完全不变。旧242个发布批次索引及其URL保留，没有为节省空间撤下过往总览。
- 12个网页／API检查通过，含research、screen、KB、macro及安克兼容性；另抽核三家公司报告正文及附件可用性。没有访问主库重估或创建估值会话，未做浏览器全交互／PDF full验收。
- 默认Python：844通过、4跳过、156重型未选择，进程32.60秒；4项跳过因本地缺上游CIQ `TEST_DATA`。Go默认测试通过，173.02秒；CLI构建6.37秒。为同一1GiB隔离服务内串行单次测量，非受控冷热缓存性能对比。Go源码与依赖未改，无新gofmt／依赖差异；两项既有Python依赖弃用提示保留。

来源、workspace哈希／压缩及默认测试均串行置于已核验1GiB硬上限的独立systemd服务，MemoryHigh960MiB、无交换；测试不继承真实workspace或CI全局标记，Go缓存显式配置。完整日志、运行资源及实际HTTP结果在上述收据目录；未声明full／全浏览器通过。

后续先按类别完善经营、资本和终值依据，再继续未研究公司；已有核心CPI／PMI元数据映射缺口仍待修复。金融、多市场、历史不足估计和参数自动选择器没有因清理恢复开发，数据新鲜度仍等待手工刷新。
