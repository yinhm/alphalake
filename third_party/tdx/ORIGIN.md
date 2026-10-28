# injoyai/tdx v1.0.0本地补丁

来源：[injoyai/tdx v1.0.0](https://github.com/injoyai/tdx/tree/v1.0.0)，作者injoyai，MIT许可见`LICENSE`。保留该版本全部非示例生产Go源码、原`go.mod`和`go.sum`，不复制示例、在线测试及其资料。上游模块校验和为`h1:nmBC5WjFh4JBOWGPgA/uuROtsHizn0yaAebXSYlV8TY=`。

仅修改`client.go`和`client_exhq.go`的请求等待及读取启动：先登记回调再发送，互斥保护回调登记／交付及超时设置，用带缓冲通道接收响应，错误或超时清除等待；两种既有连接分别保留2秒／10秒初值，AlphaLake继续显式设置行情／财务预算。连接返回前等待读取器完成初始化并进入首次读取，避免刚连接就关闭与缓冲初始化竞争，不增加请求或睡眠。报文格式、文件分块、解析和业务公式均不改。原`client.go` SHA-256为`003444d252c22328d45563c4c85115a07d7ccf1476d0dd206551bbfe7d19658b`；原`client_exhq.go`为`1aab595faa6401020f4e14372458f00c82930c4ecbf80c4370853ea1b3095bfc`。

原因：上游v1.0.0使用的`base/maps/wait v1.2.23`在登记回调和交付间有数据竞争；`SendFrame`先写后等待也有快速响应丢失空窗。真实本地协议回归已复现race，失败日志保存在工作区调查收据中。不能靠延迟响应、禁用race或修改模块缓存消除问题。

回归由主仓库`internal/source/tdx/financial_connection_test.go`与`financial_connection_full_test.go`执行，覆盖即时响应、双池隔离及慢帧；原上游模块版本及本地差异应一起审核。上游修复后核对差异、移除本地替换及该目录并复验，不长期维护另一套下载器。
