# 配置说明

本目录只保留应用的连接默认参数。

## pytdx_servers.json

通达信（PyTdx）连接使用的默认参数：

- `connection.timeout`：连接超时（秒）
- `connection.pool_size`：连接池大小
- `connection.ttl_seconds`：连接缓存有效期（秒）
- `connection.max_retries`：最大重试次数

通达信服务器列表存储在 SQLite 的 `tdx_servers` 表中，由应用「设置 → 通达信服务」页面维护，不写在本文件里。

> 移植期使用的 `config/upstream-version.json` 已随移植期资料移动到 `docs/archive/porting/upstream-version.json`。当前项目不再使用上游 tag 开发流程。
