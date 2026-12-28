# 富途 REST 行情授权自检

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
