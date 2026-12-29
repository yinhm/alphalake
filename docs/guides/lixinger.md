# 理杏仁港股只读测试

本项目只有测试权限。以下命令保留用于显式测试，不用于生产、日常同步、组合数据、核验或缺项回退。组合数据见[公开来源与查价](../portfolio-market-data-spec.md)。

从项目根目录运行 `./alphalake lixinger <接口路径> --params '<JSON对象>'`。路径使用[官方目录](https://www.lixinger.com/api/open-api/url-doc)中 `/api/` 后的部分，支持 `hk/company`、`hk/industry`、`hk/index` 及其子路径，另支持 `macro/currency-exchange-rate`。每次只发一个请求，权限和配额由当前账户决定。

## 私有配置

唯一配置文件为 `config/lixinger.json`。首次使用在项目根目录执行下列命令。已有文件不会覆盖。

```sh
(umask 077; mkdir -p config && {
  if [ ! -e config/lixinger.json ]; then
    printf '%s\n' '{"token":""}' > config/lixinger.json
  fi
})
chmod 600 config/lixinger.json
git check-ignore config/lixinger.json
```

在本机编辑器中填写 `token`。整个 `config/` 已被 Git 忽略，禁止强制添加。不要把凭据放进命令、环境变量、聊天、报告或收据。配置文件对组或其他用户开放时命令会拒绝读取。

## 查询示例

```sh
./alphalake lixinger hk/company --params '{"stockCodes":["00700","01810"]}'

./alphalake lixinger hk/company/fs/non_financial --params '{"stockCodes":["00700"],"date":"2025-12-31","metricsList":["q.ps.toi.t_o","q.ps.rade.t_o","q.cfs.ncffoa.t_o"]}'

./alphalake lixinger hk/company/operation-revenue-constitution --params '{"stockCode":"01810","startDate":"2025-12-01","endDate":"2025-12-31"}'

./alphalake lixinger hk/company/announcement --params '{"stockCode":"00700","startDate":"2025-12-01","endDate":"2025-12-24","limit":3}'

./alphalake lixinger hk/company/split --params '{"stockCode":"00788","startDate":"2024-11-21","endDate":"2024-11-21"}'

./alphalake lixinger hk/company/candlestick --params '{"stockCode":"00700","type":"ex_rights","startDate":"2025-12-22","endDate":"2025-12-24"}'

./alphalake lixinger macro/currency-exchange-rate --params '{"fromCurrency":"HKD","toCurrency":"CNY","startDate":"2025-12-22","endDate":"2025-12-24"}'
```

成功时标准输出保留上游 JSON、原始精度及分页元数据。空数组表示本次未取到记录。上游业务失败、非 200、超时、缺少数据数组、解压后超过 32 MiB 或响应回显凭据时退出非零。不会自动翻页、重试或跟随重定向。查全市场基础信息需从 `pageIndex: 0` 起逐页核对 `total`。

## 研究边界

- [财报](https://www.lixinger.com/api/open-api/html-doc/hk/company/fs/non_financial)按原报表取数优先核对 `t_o`。腾讯 2025 年报的营业收入与经营现金流能用 `q.ps.toi.t_o`、`q.cfs.ncffoa.t_o` 对上，`t` 与原值有别，不能仅凭顶层币种直接套用。研发字段返回零仍须区别于[附注 7(b) 披露的研发开支](https://static.www.tencent.com/uploads/2026/04/09/62d786fcf3d3c8cb7e54791ee95439ac.pdf#page=199)。
- [分部](https://www.lixinger.com/api/open-api/html-doc/hk/company/operation-revenue-constitution)按项目层级和币种核对。时间戳可带 UTC 后缀，转为北京时间后再取报告日。主表、分部与[公告](https://www.lixinger.com/api/open-api/html-doc/hk/company/announcement)分别保留报告期和披露时点。
- [拆合股](https://www.lixinger.com/api/open-api/html-doc/hk/company/split)和[配股](https://www.lixinger.com/api/open-api/html-doc/hk/company/allotment)查询应覆盖原公告日 `date`，再按 `exDate` 核对生效期。中国铁塔 2025 年合股从 2024 年公告检出，中信证券 2022 年供股从 2021 年公告检出。单查生效年可能漏项。[分红](https://www.lixinger.com/api/open-api/html-doc/hk/company/dividend)的宣派金额和币种不代表券商净到账金额。
- 本命令只读，不自动保存数据，不改主库、沪深默认范围或网页快照。需留存时遵循[工作区规则](workspace-layout.md)，原始数据限授权范围内使用。
