# 双公司适配器现行契约证据

本目录承接[2026-09-30证据](../agent-adapters-current-contract-20260930/README.md)。原适配输入、结果、来源CSV及9月30日证据全部保留；本轮补登记后来已存在的空契约字段，并按已批准的利润率BUG修复重建预期。不修改生产校验、估值引擎或公司预测条件。

## 本轮登记

- `valuation_assumptions`：`research_tax`、`debt_tax_shield`、`annual_net_reinvestment`均为`null`，不启用新路径。
- `methodology_choices.convertible_debt`：`face_value=0`、`annual_coupon=null`、`coupon_frequency=1`、`cashflows=[]`、`discount_rate=null`、`conversion_shares=0`；原请求的`has_convertible=false`保持，不能据此证明现实公司无转债。
- [已批准E30](../../../docs/valuation/engine-change-ledger.md#e30可转债市场索偿拆分2026-10-04用户明确批准)、既有提交`3014df4`将`book_value`／`interest_expense`默认值由`0`改为未知`null`。本轮单独登记这两项默认变化；仅当转债分支关闭且原值确为旧默认0时迁移，已启用或非零输入拒绝迁移，不清空实际转债数据。该变化不影响这些关闭分支的估值。
- [引擎台账E32](../../../docs/valuation/engine-change-ledger.md#e31e32forecast解析展示及利润率过渡修正2026-10-04)、既有提交`f85cf50`已将五年利润率过渡改为`起点+(目标−起点)×(年份−1)/4`。旧适配器独立复算仍用旧公式，本轮同步现行时间契约，仅第2至4年的利润率／FCFF及经营现值／桥接每股值变化。
- 既有财务数值及审核血缘保持；`facts.csv`、`windows.csv`沿既有审核增加20条源零、将3个缺失窗口转为明确零，相对原冻结版本的来源哈希变化在收据`source_changes`单独留痕。10月26日相对9月30日现行证据未再次变更这些来源文件及哈希。缺项、警告、收入、税率、再投资、终值及股权桥条件保持。重建器独立复算已登记算术，不调用估值引擎；两份适配器仍分别核对共享引擎实际计算。原实验桥接仅作对照，不代表当前原生E30转债处理；结果不是网页重估或当前市场目标价。

| 旧实验条件 | 原每股值（元） | E32重建后（元） |
|---|---:|---:|
| 安克中间 | 101.64374605804052 | 101.55092620503324 |
| 茅台审慎 | 733.7874568503961 | 734.8275338857716 |
| 茅台中间 | 1269.019864567976 | 1268.8949594766373 |
| 茅台扩张 | 1888.8165157077221 | 1887.8025045498127 |

## 重建与验证

在项目根目录显式写入不存在的新目录，时间填写本次实际重建时点：

```bash
PYTHONPATH=valuation/backend .venv/bin/python -m tools.rebuild_agent_adapter_evidence \
  /tmp/adapter-contract-review --recorded-at "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)"
```

重建器只应用逐项登记的字段及默认变化，完整模型往返必须相同；未知字段、未登记默认变化及已存在的新条件字段均拒绝。收据保存原文件／新文件哈希、全部新增项、E30／E32提交与四组前后值。回归限定允许差异为这些契约变化及上述E32输出，其余完整JSON必须与9月30日相同，并核对旧收据中的所有文件哈希；不只比较每股值。

两份`internal/ingest/testdata/*-agent-adapter-2026/verify.py`继续先运行真实标准来源链、PDF证据，再执行共享引擎、十年独立复算和逐字核对。完整命令及1GiB串行隔离见[测试约定](../../../docs/guides/testing.md)；Python回归文件为`valuation/backend/tests/test_agent_adapter_evidence.py`，须显式加`--full`。
