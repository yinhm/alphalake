# 027 网页数据与用户持久库

**网页固定使用三份 SQLite。** 两份财务快照可以整体替换，应用库只允许按业务提交事务。文件位置相对于 `workspace/`，由 `ALPHALAKE_WORKSPACE` 统一定位。

| 文件 | 职责 | 写入边界 |
|---|---|---|
| `valuation.sqlite` | 原生估值输入、参考和紧凑上下文 | [原生发布器](../guides/system-delivery.md)验收后切换，禁止存用户记录 |
| `stock/stock.sqlite` | 个股财务及逐季阅读 | [Stock 发布](../stock-page-spec.md)独立切换 |
| `alphalake.sqlite` | 研究、选股、知识库、宏观期次、显式估值运行、组合、账户、持仓与流水 | [共用连接](../../valuation/backend/application/store.py)校验应用标识和版本。写事务开启外键校验，读请求只读，不扫描旧目录或创建空库 |

`alphalake.duckdb` 继续管市场事实、参考、来源和审核。同步原件、计算前冻结证据、研究底稿、编辑稿和发布收据按[工作区约定](../guides/workspace-layout.md)留存，网页不依赖它们拼装目录。临时估值会话仍在内存，重启失效。浏览器偏好、访问密钥和会话原文不写入库。已移除仓库内不再使用的上游示例库、重建脚本和旧管理页覆盖入口，历史样例按原提交查阅。

## 1. 什么进应用库

| 入口 | 在线数据 | 更新及核验 |
|---|---|---|
| [研究](../guides/research-delivery.md) | `research_report` 保存版本、前版、检索字段及原登记摘要，`research_security` 关联证券，`research_file` 保留有序文件清单，`research_document` 保存 Markdown、JSON、CSV 和纯文本 | 核对路径和原字节 SHA-256，文本按原始字节 SHA-256 共享，正文按篇使用 zlib 压缩为 BLOB。读取按登记的原始字节数限制解压，拒绝截断、尾随数据、长度及哈希不符。读取时按登记顺序重建清单并核验原摘要。修订必须使用新 ID，未登记草稿不可见 |
| [我的自选](../valuation/valuation-results-page-spec.md) | `watch_item`、`watch_group`、`watch_member` | 全部由用户维护。只保存代码、加入时间、备注及分组关系；无预设、无账户或持仓关联。升级只建空表 |
| [选股](../valuation/valuation-results-page-spec.md) | `screen_dataset`、`screen_row`、`screen_selection` | 批次内容不可覆盖，按冻结顺序重组核验哈希。登记与选择可分开，切换同一事务验证旧批次和新批次 |
| [知识库](../guides/valuation-knowledge.md) | `kb_*` 词条、关系、出处、绑定和版本，`kb_image` 只存 PNG 摘要及大小 | 仅更新知识表，校验后提交。发布令牌按词条内容生成，不随其他域写入变化 |
| [宏观](../guides/macro-pages.md) | `macro_publication` | 每期摘要、正文和哈希同事务追加。相同内容复用，相同 ID 不同内容拒绝 |
| [估值运行](../guides/valuation-run-query.md) | `valuation_run` | 正式 API 默认按运行 ID 保存，核对请求、版本和完整结果哈希。仅显式离线复验可输出隔离文件 |
| [多账户投资组合](../portfolio-design.md) | `portfolio`、`account`、`portfolio_limit` | 所有者复合外键隔离。账户只属于一个组合，名称在组合内唯一，开户地区和有效期随账户保存。观察线按生效日和修订顺序读取 |
| 收盘核对 | `reconciliation`、`reconciliation_position`、`reconciliation_cash` | 每次引用确定的前次记录，只存变动行和移除标记。保存的余额直接作为期初，交易后的对账不覆盖账面持仓 |
| 账户流水 | `account_entry` | 数量、成交价、金额、税费等独立列。按账户、来源和外部流水号去重，转仓和划款仅限组合内，两端共用一笔，撤销保留原因 |
| 当前余额 | `account_balance`、`position`、`cash_balance` | 每账户每证券或币种一行。确认、交易和撤销在同一事务内重建当前余额，历史按业务日回放 |
| 区间收益 | `portfolio_daily` | 最近请求区间的可重建结果。保存每日资产、净值、时间加权收益与外部资金流，不用作实时行情或交易依据 |
| 私有决策 | `portfolio_decision`、`decision_entry` | v9 新增目标及决策记录和成交引用，不重写旧账户、流水与研究数据 |
| 组合登录 | `portfolio_session` | 只存绑定访问密钥及站点来源的随机会话摘要和到期时间，锁定时删除当前会话 |

**二进制文件留在原目录。** 研究附件按规范工作区相对路径、字节数和哈希登记，类型由扩展名白名单确定。KB 插图固定映射到 `knowledge/assets/<sha256>.png`。不把图像、PDF、工作簿或压缩包转为 BLOB 或 Base64。下载只接受登记 ID，校验路径及摘要。不得公开工作区、数据库、备份、账户或持有人信息。清理附件前须联查所有保留版本及外部引用。

## 2. 首次迁移与恢复

1. 暂停旧写入，保留原登记、附件和证据。在项目根目录运行 `PYTHONPATH=valuation/backend .venv/bin/python -m tools.migrate_application`。仅用于仍使用旧文件布局且没有用户库的工作区。迁移使用同盘隔离候选，校验外键、完整性、发布令牌、登记和文件摘要。新建目标时拒绝覆盖，失败不改旧数据。
2. 核对研究分母、分类、搜索、前版、正文与文件清单，复算每个 Screen 摘要，复核宏观历史、知识图文、运行及两份财务快照哈希。重开已指定服务，比较切换前后 API。验收通过后将旧登记和发布文件转为受限回滚归档，原始附件及冻结来源不动。
3. 常规备份用 [SQLite 在线备份](https://sqlite.org/backup.html) 取得一致副本。WAL 模式不能只复制正在写入的主文件。另按同版引用保护二进制原件及研究证据，期间停止附件清理。恢复到隔离目录，检查摘要、`integrity_check`、`foreign_key_check` 及附件可读性后再决定切换。已有新写入时不得直接用旧副本覆盖。
4. 日常发布只回退对应模块。禁止以 KB 发布、市场刷新、选股重建或账户更新替换整个用户库。用户库 v1 至 v11 升级 v12 按[组合初始化](../portfolio-design.md#初始化与访问)执行。升级前备份并核验，按需私下归档旧计价结果。v1 至 v4 先检查账户唯一归属并迁入有效期。v8 删除持仓和现金确认标记，按已录入余额计价，清空可重建的区间结果。早期版本升级事务移除旧计价表 `portfolio_view`，核对外键，异常整批回滚。私有接口须回归本机与远程认证、会话撤销、归属校验、跨账户去重及缓存隔离。
