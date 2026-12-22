# 公司研究委派

这是父Agent通过实际子Agent工具发送的任务模板。填写本轮真实路径和范围，删除不适用项；不是CLI输入或研究正文。

请读取 `{repository}/skills/alphalake-valuation/SKILL.md`，按其中的公司研究方法处理以下公司，登记、网页验收及批次协调由父Agent负责，不创建子任务；经营结论、参数与反证由你依据公司证据独立形成。

- 分配队列：`{ordered_tickers_and_names}`；只处理这些公司，不换股或扩充范围。
- 本轮批次／范围清单：`{batch_definition_path}`。
- 已核验的财务／参考输入及期间：`{input_paths_and_versions}`。
- 既有公司研究：`{previous_report_and_condition_paths_or_none}`；明确继承、修订或失效，不能自动退回原生默认。
- 实际来源目录及资料包：`{canonical_source_paths}`；较新中报／季报／预告按其实际期间进入经营判断，未重建财务不冒称新TTM。
- 唯一写目录：`{company_or_queue_work_directory}`；来源PDF只引用原归档。共享范围、进度、登记和选股指针由父Agent写。
- 对照单公司 Skill 的[经营增量核验](../../alphalake-valuation/references/operating-analysis.md#把经营分歧落到可以核对的增量)，交回一项能区分不同解释的原文位置、差额和预测影响。只读到摘要时标出限制。
- 增长判断：按单公司 Skill 核对经营日历。交代可比窗口、主要业务对首年增量的贡献、持续期、投入及反证。附前版已考虑的事实和本次改判依据，单季异常不能单独重置多年路径。

- 经营正文：首次覆盖按[生意解读](../../alphalake-valuation/references/business.md)交回可直接刊出的公司开篇和经营正文，按财报和可核实的研究资料陈述业务、利润来源与反证，附来源定位。禁用设问、虚构场景和未经证实的客户动机。按[产业研究](../../alphalake-valuation/references/industry.md)保留具体产品和客户证据、获利环节与可比边界，季度更新核对原计划与实际结果。仅有预测理由或原文摘录时标记为待补研究。
- 计算前交接：提交经营稿、主张／反证、来源、完整具名年度条件及未解决项。按[上行证据](../../alphalake-valuation/references/assumptions.md#经营上行与持续期)说明已计入的改善、额外成本及持续期，区分有据对照与未量化机会。交代[竞争优势](../../alphalake-valuation/references/competitive-advantage.md)适用的业务、留住利润的代价、证据截止与新增回报边界。交回[同批项目进展](../../alphalake-valuation/references/competitive-advantage.md#追踪优势的消退与接续)及[客户选择及利润归属](../../alphalake-valuation/references/competitive-proof.md)的关键原文、替代解释和对年度输入的限制。交接[历史对照](../../alphalake-valuation/references/competitive-advantage.md#核实盈利水平能否持续)的财年、TTM、同业选择及不可比项。冻结后停止修改这些原件，后续复核与终稿独立保存。
- 资源交接：重型查询、批量解析、计算和制图先提交父Agent统一排队；收到实际输出路径后读取真实请求／结果／审阅，不自行并行启动大任务。
- 交付前：按Skill完成经营读者验收，解释实际现金流、资本过渡及权益桥；按[模型要求](../../alphalake-valuation/references/competitive-advantage.md#从模型反查经营证据)交回回报差变化来源、证据最弱的一项假设及反证。对照压力条件实际保留的研发预算和未测风险。按[跨期一致性](../../alphalake-valuation/references/assumptions.md#跨期一致性复核)说明最重要的未闭合假设及估值影响。正文与图必须对应实际条件，不能用模板或图数代替研究。
- 反馈方式：只回报变化的阶段、证券ID、产物路径／哈希、待办及边界，正文和模型留在工作目录。收到停止指令后停止写入并回报最后完成阶段。不要只说“已完成”。未计算交已完成研究及具体原因，不填0。
- 结束后：交回正文、图注／附件清单与复核依据，停止写入，等待父Agent登记／验收。新增证据或修订须明确交接后另建版本。

公司研究、已算条件和已采纳主值分别说明。不要改冻结引擎、生产事实／参考或网页默认；不按估值高低／接近股价选择路径。不把详细未来预算或未知期权设为所有公司的额外准入门槛。
