# 富途 REST 与港股通百股追踪

在项目根目录运行 `./alphalake futu permissions`。命令用 Go 标准库按[富途 AppKey 规则](https://open.futunn.com/zh-cn/api/overview/getting-started)签名，向 `webapi.futunn.com` 发送一次只读请求，无需启动 OpenD。只查[行情权限](https://open.futunn.com/zh-cn/api/quote/basic-data/permissions)，不访问持仓、资金或交易接口，不写数据库。

## 本机配置

在[开发者控制台](https://open.futunn.com/zh-cn/dashboard)的 AppKey 管理中选择 Ed25519，配对公钥并授权行情读取。仅需 `quote:read`。配置放在 Git 忽略的 `config/` 下。

| 文件 | 内容 |
|---|---|
| `config/futu.json` | `{"app_key":"控制台中的 AppKey ID"}` |
| `config/futu.key` | 对应的 PKCS#8 PEM 私钥，保留原始换行 |

私钥只留本机，勿粘贴到聊天、命令行、JSON 或日志中。两个文件准备好后检查权限和忽略规则。

```bash
chmod 700 config
chmod 600 config/futu.json config/futu.key
git check-ignore config/futu.json config/futu.key
./alphalake futu permissions
```

## 解读结果

- 请求成功表示签名通过。另看 `open_api_granted` 判断 OpenAPI 是否授权，`hk_stock_level` 表示港股证券实时行情档位，`NONE` 表示无实时权限。
- `quotas.sub_limit` 和 `quotas.history_kline_limit` 分别为订阅、历史 K 线的总额度上限。缺失保留 `null`。可用余额、历史财务覆盖和公司行动质量须单独核验。
- 失败时只报告本地错误或 HTTP 状态和业务码。遇到 `-12006` 先核对 AppKey 配对及[服务器时间](https://webapi.futunn.com/api/v1.0/server-time)，默认容许偏差 5 秒。遇到限流请稍后重试。详见[官方排查说明](https://open.futunn.com/zh-cn/api/qa/common)。

## 固定范围

[港交所互联互通目录](https://www.hkex.com.hk/Mutual-Market/Stock-Connect/Eligible-Stocks/View-All-Eligible-Securities?sc_lang=zh-cn)列出[沪港通](https://www.sse.com.cn/services/hkexsc/disclo/eligible/)与[深港通](https://www.szse.cn/szhk/hkbussiness/underlylist/)的港股通标的。2026-12-29 两份买卖名单的 708 个代码一致，剔除 41 只 ETF 后有 667 只股票。按平台、硬件、汽车、品牌、食品、医药、金融、资源、公用事业、综合地产运输十组各选十只，兼顾港股特有公司和 A/H 两地上市公司。[固定名单](../../internal/source/futu/hk100.txt)由人工分组，便于跨行业观察，无市值权重或排名含义。

资格以入选日为准。后续调出、停牌或财报较少不自动替换。入选日沪市响应、深市名单及日期元数据按来源归档，摘要见 `workspace/derived/hk-tracking/selection.json`。迁移工作区时带上这些原件、富途归档与采集收据。刷新时先核对沪市文件摘要、日期、可买卖股票标识和 100 个唯一五位代码。名单调整需重做跨所核验并显式变更范围。

## 手工刷新

在[受限独立服务](fundamental-memory-20260919.md)中串行执行。例中日期为日线截止日，香港时间 17 点以后才能使用当日，休市选上一个完成交易日。

```bash
./alphalake futu quota
./alphalake futu sync-hk workspace/alphalake.duckdb 2026-12-28
```

- [富途历史 K 线](https://open.futunn.com/zh-cn/api/qa/quote)的标准池与实时订阅分开。命令只报总量、已用、预留和可用数量，不输出账户和明细。按未成功股票数保守预检可用余额，未抵扣可能已占额度的代码。财报限频另行退避。
- 首轮从 2016 年开始，次轮日线从上次截止日重叠一天，财报及复权事件重新核对。收据以起止日命名。中断后同日期重跑只补未完成证券。已完成的同日批次会验证全部原件、请求摘要与分页链，不再联网或增加数据版本。此时输出的额度是原收据值。另查实时余额用 `futu quota`。
- 取数完整后一次事务写入。缺页、坏包、首次入库缺整类报表等报错不推进截止日。异常 OHLC 留原件及 `meta.validation_result` 记录，不写异常日。查新鲜度用实际交易日及各表期末，不能只看命令成功或请求截止日。
- 沪深例行维护不请求港股。未开启行情订阅、定时任务、持仓、交易、港股估值和网页发布。

## 数据与查询

```sql
SELECT * FROM market.hk_tracking_status ORDER BY research_group,code;

SELECT code,trade_date,open,high,low,close,volume,amount
FROM core.hk_tracking JOIN market.ohlcv_daily USING(instrument_id)
WHERE code='00700' AND source='futu' ORDER BY trade_date DESC LIMIT 10;

SELECT code,report_period,period_text,currency,item.display_name,item.data
FROM (SELECT code,report_period,period_text,currency,unnest(items) item
      FROM core.hk_tracking JOIN fundamental.futu_statement USING(instrument_id)
      WHERE code='00700' AND statement_type='income' AND period_type=7)
WHERE item.display_name='Total Revenue' ORDER BY report_period;
```

- 证券按 XHKG、HKD 和富途 `HK.五位代码` 独立登记。日线为 `ktype=2, autype=0`，成交量为股、成交额为港元。不得把 A 股价格用于港股。日线价格版本与采集凭据复用[共用日线契约](valuation-quote-window.md)。
- `market.futu_rehab` 保存已生效的除权日、行动类型、说明、每股现金与累计前后复权系数。未来事件只在原件保留。没有事件记录不证明没有分派。因子是富途当前版本，不能直接当作历史时点复权价或账户实际到账。
- [富途接口规范](https://open.futunn.com/zh-cn/openapi.yaml)中 `financial_type=11` 取累计系列，返回 1、5、6、7 分别为 Q1、半年、九个月及财年。利润和现金流看累计，资产负债表看期末。财年未必等于自然年。三张表按原币种和原项目顺序存放，保留空值，期末按香港时区转换。每张表每个期间计一份。富途当前值可能包含重列，不代表首次发布时点，未单列研发不补零。不进入 A 股标准事实。
- `meta.artifact` 记录响应原文的 SHA-256、相对路径和取得时间。原件以 gzip 保存。重取同一报告保留最新值，先前响应仍可按收据核验。需逐项核查币种、项目标签及期间后才作跨公司比较。

## 升级

schema61 先停写并确认无 WAL，运行 `./alphalake upgrade-hk-tracking workspace/alphalake.duckdb workspace/derived/hk-tracking/candidate.duckdb`，目标须为新路径。脚本或服务显式传入绝对路径 `ALPHALAKE_WORKSPACE` 指向原工作区，避免从副本目录查找证据。在候选库同步，核对 100 只身份、实际日线/三表期间、原表行数和内容、重放、重开以及库体积，再协调切换程序和主库。写连接沿用压实库的 16,384 行分组，避免只增加元数据就重写宽表。
