# 027 网页数据与用户持久库

**已确定存储方向，尚未迁移。** 用户指定 `workspace/alphalake.sqlite` 统一保存多账户投资组合、研究等需要长期保留的用户数据。下文区分当前读取路径和目标设计。路径默认相对于 `workspace/`。网页通过 FastAPI 取数，浏览器不打开 SQLite 或 DuckDB。

## 1. 当前网页从哪里读

| 功能 | 实际数据及读取入口 | 生命周期 |
|---|---|---|
| 公司搜索、估值表、WACC、参考数据 | [原生接口](../../valuation/backend/api/database.py)和[估值接口](../../valuation/backend/api/routes.py)读 `valuation.sqlite` 的公司、年度、季度、TTM、分类、参考和输入上下文。地区选项还用随代码发布的参考配置 | 财务发布整库切换。临时会话绑定原参考版本 |
| 个股 `/stock` | [个股查询](../../valuation/backend/data_sources/stock/pages.py)读 `stock/stock.sqlite`，包括证券、历史指标及缺项状态 | 从 DuckDB 独立导出，按发布版本读取 |
| 词条及课程 `/knowledge` | [词条查询](../../valuation/backend/knowledge/store.py)读 `knowledge/knowledge.sqlite`，[插图](../../valuation/backend/api/knowledge.py)读 `knowledge/assets/` | 阅读库按版本重建。编辑稿 `knowledge/content.json`、课程材料和图片另行保护 |
| 研究 `/research` | [报告读取器](../../valuation/backend/data_sources/research_reports.py)逐目录检查 `research/<id>/research.json`，进程缓存解析结果。详情读登记的 Markdown，下载走登记路径与摘要 | 人工报告、版本关系及附件只能从原稿和备份恢复。引用可能跨到来源目录或 `derived/` |
| 选股 `/screen` | [结果查询](../../valuation/backend/data_sources/valuation_results.py)读 `derived/valuation-results/current.json` 和各批次 `<id>/index.json`。报告、模型等链接仍回 Research | 冻结批次有单独版本。选中的批次、故事依据和引用要保护，不能以最新财务重算冒充旧版 |
| 宏观 `/macro`、历史、对比 | [宏观读取器](../../valuation/backend/data_sources/macro_pages.py)读 `macro/index.json` 和 `macro/publications/<id>.json` | 官方事实在 DuckDB。人工点评 `macro/editorial/`、已发表期次和对应证据分别保留 |
| 估值编辑、敏感性、工作簿下载 | [后端会话](../../valuation/backend/api/session_store.py)保存输入和结果，工作簿按会话生成。浏览器保留当前交互状态 | 进程内最多 128 个会话，空闲一小时过期，重启丢失。未保存的参数不具备历史档案语义 |
| 显式估值 API | [from-alphalake](../../valuation/backend/api/alphalake.py)接收请求，默认写 `derived/valuation-runs/<run_id>.json` | 与原生临时会话分开。已被报告引用的版本不可按临时文件清理 |
| 可选导入、管理与浏览器设置 | [CIQ 模板与上传](../../valuation/backend/api/routes.py)、[管理入口](../../valuation/backend/api/admin.py)涉及 `capital_iq/`、`damodaran/` 和上传临时文件。浏览器 localStorage 存划词偏好及可选管理令牌 | 管理入口须显式启用。令牌不进入业务表或备份。没有浏览器持仓库 |

**三个容易混淆之处。**

- `alphalake.duckdb` 是同步与核验主库。网页没有在线查询它。港股行情可从数据侧取得，不能靠估值表中的沪深公司清单判定是否有港股持仓。
- [发布器](../../valuation/backend/tools/publish_native_valuation.py)以候选库替换 `valuation.sqlite`，[Screen 构建](../../valuation/backend/tools/story_screen.py)和[健康检查](../../valuation/backend/tools/data_health.py)还核对整文件摘要。将账户写进估值库，会同时引入刷新丢账和用户操作改变估值版本两个问题。Stock 与 KB 也有独立发布周期。
- 仓库内 `valuation/backend/data/valuation_seed.sqlite` 是上游遗留示例。[当前数据库选择器](../../valuation/backend/data_sources/us_cn_hk_db.py)不回退到它。旧管理页还提供重建示例库的操作，状态接口引用已不存在的 `db.SEED_DB_PATH`。在清理按钮、接口和脚本并回归前，维持管理入口关闭，沿[现有发布流程](../guides/system-delivery.md)更新数据。不要用示例库恢复用户数据。

## 2. 按能否重建划分责任

| 数据 | 唯一负责的存储 | 更新方式 |
|---|---|---|
| 结构化财务、行情、行动、汇率、宏观事实和参考 | `alphalake.duckdb` 与各来源原件 | 现有数据同步和治理，网页只消费发布结果 |
| 账户、持仓确认、研究正文、版本、用户选择及关联 | **`alphalake.sqlite`** | 显式业务操作提交事务，升级用有编号的原地迁移，禁止导出覆盖 |
| PDF、图表、工作簿、冻结计算等大文件 | 原归档或现有报告目录 | 内容按摘要登记一次，按引用留存。数据库保存标识、受限相对路径、类型、摘要和归属 |
| 可重建的阅读与计算数据 | `valuation.sqlite`、`stock/stock.sqlite`、`knowledge/knowledge.sqlite` 和已有只读发布文件 | 各自验收、原子切换、独立回滚。不能回滚用户提交 |
| 临时交互 | 会话、浏览器偏好、临时工作文件 | 短期存续。未来只持久化用户主动保存的估值方案，凭据单独管理 |

判断准则是删除后能否从同版输入**无损重建**。目录名不能决定文件是否可清理。官方统计可以重采，研究员当时的判断、入选理由、已采纳版本和实际持仓不能从今天的行情推回。临时结果一经正式引用，按受保护材料管理。

## 3. 用户库的最小模型

表名为拟定契约。首版聚焦研究和持仓，无通用键值表、逐公司建表或大 JSON 代替关系。应用通过同一数据访问模块定位用户库，读请求不创建空库，不随导出路径重定向。

| 对象 | 关键约束 |
|---|---|
| `research_report` | 保留稳定报告 ID、类别、标题、摘要、业务日期、发布时间、状态、前版 ID、主文 ID 和原登记摘要。前版可延迟校验，拒绝自引、环和悬空版本。更新用新 ID |
| `research_security`、`research_run` | 分别关联报告与证券、报告与计算运行，保留顺序。多公司综述只存一份。证券按交易所和业务时点标识，外部 ID 不作为可重建数据库的跨库外键 |
| `research_file`、`research_document` | 报告内文件 ID 唯一。Markdown 正文和附文入库并保留字节摘要，文件登记包含标签和原路径。大附件只登记引用。历史登记原字节作为不可变证据留存，限制说明按原序保留 |
| `portfolio`、`account`、`portfolio_account` | 所有者之下分账户。组合通过成员关系选账户，区间左闭右开，同账户在同组合内不得重叠。账户可用于多个组合，跨组合汇总按账户去重 |
| `account_snapshot`、`position`、`cash_balance` | 账户、确认日、修订号唯一，记录上一版、来源摘要及股数和现金完整性。每个快照内证券和币种各自唯一。股数用整数，金额按币种定标为整数。零与未知分开 |
| `portfolio_mark`、`mark_account`、`mark_line` | 已保存的计价版本锁定成员、各账户快照、计价日、模式、价格与汇率证据、异常和规则版本。明细依账户可追溯，只存此次使用的输入，不复制整库行情。组合合计按明细计算 |
| 后续目标与研究关联 | 按[组合设计](../portfolio-design.md)管理用户设定的目标、上限与引用的具体报告。未设定不生成。研究发布不能替用户调整仓位 |

**权限边界。** 账户和组合按相同所有者做复合外键校验。公开研究读取只允许显式列及已发布文档，私有关系只能从已授权的组合侧查询。不得由报告反查并输出持有人、余额、持仓数量或本人标记。下载只接受登记 ID，拒绝数据库、备份和私有文件。现有管理令牌和全来源跨域配置不能作为账户认证。先限定本机操作，私有路由开放前须验收身份、归属、来源限制和缓存隔离。

## 4. 迁移与恢复顺序

1. **先保护。** 盘点所有登记、正文、附件、前版、运行、覆盖范围和引用。记录原字节哈希，明确缺项及无法重建的文件。先备份，创建隔离候选库。启用[外键校验](https://sqlite.org/foreignkeys.html)，按事务导入。线上库已存在时不可再用候选文件覆盖。
2. **先切研究入口。** 按报告 ID 和原摘要幂等导入，冲突拒绝。对照全部报告的搜索、排序、分页、分类、版本、摘要、正文和附件。连同发布、历史、批次、图表、Screen 构建与清理工具一起切换。新发布先校验附件再提交登记和正文。保留旧登记证据供历史摘要复验，运行时不双写、不扫目录兜底。切换前冻结写入并重核差分，未验收不切。
3. **接多账户。** 同账户不同日期分开存，账户独立更新，静态成员和持仓按目标日解析。验证重复请求、部分导入失败、缺价、并发修订、跨账户同一证券、成员退出和跨所有者访问。重发三份网页快照后，用户库中的确认记录及研究版本不变。
4. **治理剩余引用。** 优先保护 `derived/coverage-universe/` 的冻结范围、`story-bindings.json` 和经核实的 `operating-evidence/`。再将人工选择、文章与发布关系按需纳入用户库。保留 Screen、Macro、KB 的只读交付格式，避免一次改动全部页面。已发布历史版本在证明可复建前继续保护。管理页遗留入口单独退役，保留上游出处。
5. **恢复演练。** 使用 [SQLite 在线备份](https://sqlite.org/backup.html)取得一致副本，按该副本的引用清单备份正文以外的文件及历史证据。备份期间暂停附件清理。限制目录和文件权限，备份与工作副本分开保管。还原至空目录后检查完整性、外键、文件摘要、报告链接、多账户总额和历史版本。缺件列清单，演练失败不切换。发布失败只回滚相应投影，用户库升级后若已发生新写入，禁止直接覆盖回旧副本。

**首轮验收以研究和组合互不干扰为准。** 同一证券跨账户只聚合一次。归档某个报告不删除持仓依据。重建市场库、财务快照或研究检索索引均不能清空用户库。用户库缺失或版本不符时显式报错，既有独立页面仍可使用。
