# 设置页对话框对拍（ManagementDialog / TdxServerDialog）

- 日期：2026-12-17
- 上游基准：tag `1.0.0` @ `4625565`
- 上游文件：
  - `YuQuant/app/client/src/components/settings/ManagementDialog.jsx`（311 行）
  - `YuQuant/app/client/src/components/settings/TdxServerDialog.jsx`（212 行）
  - `YuQuant/app/server/api/factors.py:461-536`（update_disable_status / create_item）
  - `YuQuant/app/server/api/etf.py::test_etf_tdx_data`
  - `YuQuant/app/server/api/tdx_servers.py:105-156`（_check_one_server）
- 桌面文件：
  - `yuquant-electron/src/SettingsPage.tsx`（ManageModal / TdxModal）
  - `yuquant-electron/python/settings.py`、`python/backend.py`
  - `yuquant-electron/python/etf_list.py`（stage2 参数）

## 控件 1:1 清单（照上游实际代码，非文档）

### ManagementDialog（实体管理弹窗，width 900, destroyOnClose）
| 上游 | 桌面 | 语义 |
| :-- | :-- | :-- |
| 搜索 Input（SearchOutlined, w200, small, pressEnter） | 同 | keyword 传入 list RPC |
| 筛选 Select（已启用/已禁用, w100） | 同 | enabled=`is_disable IS NULL OR !=1`、disabled=`=1`（上游 `$ne/$eq True`） |
| 二阶段 Select（全部/是/否, w120，仅非 index） | 同 | stage2=最新交易日 daily.is_stage2；'no'=IS NOT True（含 NULL） |
| 刷新按钮（ReloadOutlined） | 同 | 重置到第 1 页重新拉取 |
| 新增按钮（仅 sector/index/etf） | 同 | 打开新增子弹窗 |
| 批量保存 (N)（primary，非 etf 且有改动） | 同 | `update_disable_status` items 语义 |
| 列：代码(mono)/名称/数据源(sector)/成分股数(sector)/TDX代码(index)/二阶段(非index)/禁用 Switch(非etf) | 同 | 与上游列 1:1；二阶段是=green/否=default |
| etf 分类：调 etfApi.getList({keyword, stage2})，无分页 | 同 | `etf:getList`（etf_list.py 增 stage2 过滤 + item.is_stage2 字段） |
| 新增子弹窗（w400）：code/name 必填；sector 加数据源 Select（手动新增/通达信概念/通达信行业/同花顺）；etf 加"测试通达信"按钮 | 同 | etf 测试走 `settings:testTdx`（照上游 test_etf_tdx_data：近30日 get_stock_daily） |
| 新增提交 createItem({category, code, name, source}) | `settings:createItem` | backend 拆包为 `create_item(category, item)`；重复→`{success:False,message:"{category} {code} 已存在"}`；etf 校验 6 位数字；index `tdx_code||code`；sector `stock_codes/source`（照 factors.py:461-536） |
| 打开时 loadData(1,size,'','enabled') | 同 | 默认"已启用"筛选 |

### TdxServerDialog（通达信行情服务器，width 680）
| 上游 | 桌面 | 语义 |
| :-- | :-- | :-- |
| Alert 指引（netstat -ano 获取 IP） | 同 | 文案 1:1 |
| 新增行：host(flex2)/port(InputNumber 1-65535, w100)/name(flex1)+新增按钮 loading | 同 | `settings:tdxAdd` |
| 列：服务器（主=gold Tag）/端口/备注/K线状态/操作 | 同 | K线状态四级照 `_check_one_server`：bars_ok=绿"可拉K线"、connect_ok=橙"仅连接"、失败=红"连接失败"、无=灰"-" |
| 设为主（Popconfirm）/删除（Popconfirm，带"删除/取消"） | 同 | `settings:tdxSetPrimary` / `settings:tdxRemove` |
| 底部：共 N 台服务器 + 健康检查（ThunderboltOutlined）+ 刷新 | 同 | 健康检查走 `settings:tdxHealthCheck`（照 `tdx_servers.py:105-156`：connect(time_out=5)→get_security_count(1)→get_security_bars(9,1,'600183',0,3)→bars_ok；排序 not bars_ok→not connect_ok→host；返回 ok_count/total）；消息文案"健康检查完成：ok/total 台可拉 K 线" |

## 后端语义对拍（固定输入）

`tests/test_settings.py`（20/20）+ `tests/test_python_bridge.cjs`（27/27，含新参数矩阵）：
- list* filter_mode enabled/disabled 与上游 `$ne True`/`$eq True` 等价（含 NULL 行为）
- create_item 重复创建 → success=False、消息 `index 999999 已存在`
- testTdx 对 510300 真实调用形态（bridge 层 smoke，消息含"通达信获取成功：最近交易日"）
- 前端参数矩阵：所有 RPC 收到前端多传的参数不报 `unexpected keyword`（`_settings_call` inspect 过滤 + createItem 专用拆包）

## 已知差异（登记，方案 A）
- 上游新增/批量保存走 HTTP POST；桌面为 JSON-RPC，参数语义一致。
- 数据维护三组按钮（次新股对比/板块对比/个股诊断/导入板块）上游依赖任务系统+Excel 上传，桌面未移植 → "暂不可用"（AGENTS.md 规则 7）。
- 测试基线：全量 `./run.sh test` 318 项全绿。
