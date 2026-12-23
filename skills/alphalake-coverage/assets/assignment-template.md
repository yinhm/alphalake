# 公司研究委派

这是父Agent通过实际子Agent工具发送的任务模板。填写本轮真实路径和范围，删除不适用项；不是CLI输入或研究正文。

请读取 `{resolved_valuation_skill_path}`，按其中的公司研究方法处理以下公司，登记、网页验收及批次协调由父Agent负责，不创建子任务；经营结论、参数与反证由你依据公司证据独立形成。

- 分配队列：`{ordered_tickers_and_names}`；只处理这些公司，不换股或扩充范围。
- 本轮批次／范围清单：`{batch_definition_path}`。
- 已核验的财务／参考输入及期间：`{input_paths_and_versions}`。
- 既有公司研究：`{previous_report_and_condition_paths_or_none}`；明确继承、修订或失效，不能自动退回原生默认。
- 实际来源目录及资料包：`{canonical_source_paths}`；较新中报／季报／预告按其实际期间进入经营判断，未重建财务不冒称新TTM。
- 唯一写目录：`{company_or_queue_work_directory}`；来源PDF只引用原归档。共享范围、进度、登记和选股指针由父Agent写。
- 计算前交 `draft.md` 和 `decision.json`（role、summary、basis）。沿单公司技能完成原文与客户核验、竞争反证、同窗增量、持续期和资金负担，附完整年度条件及来源。待核的事项具体到会改变哪项输入。冻结后不改原件。
- 计算由父 Agent 串行协调，禁止自行跑重型任务或创建子任务。收到实际请求、结果与复核文件后写 `model-review.md`，解释现金低点、超额回报、资本过渡、压力测试遗漏、反证及图注。无计算时交具体缺口。
- 每次交接只回传证券、阶段、文件、哈希和待办。收到停止要求立即停写并报断点。队列结束前列出等待重放或回交的公司。
