"""pytdx 数据源接口契约测试（不联网，仅验证结构签名与纯函数）"""
import inspect
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / 'python'))

passed = failed = 0


def check(name, cond, detail=''):
    global passed, failed
    if cond:
        passed += 1
        print(f'  ✅ {name}')
    else:
        failed += 1
        print(f'  ❌ {name} {detail}')


print('=== pytdx_source 接口契约测试 ===')
try:
    import pytdx_source
    check('模块可导入', True)
except Exception as e:
    check('模块可导入', False, str(e))
    print(f'\n结果: {passed} 通过, {failed} 失败')
    sys.exit(1)

# ---- 1. 函数签名（防止 get_etf_daily 返回值数量与调用方不一致这类 bug）----
check('get_etf_daily 存在', hasattr(pytdx_source, 'get_etf_daily'))
check('get_stock_daily 存在', hasattr(pytdx_source, 'get_stock_daily'))
check('apply_forward_adjust 存在', hasattr(pytdx_source, 'apply_forward_adjust'))
check('init_servers 存在', hasattr(pytdx_source, 'init_servers'))
check('_adjust_xdxr_events 存在', hasattr(pytdx_source, '_adjust_xdxr_events'))
check('DEFAULT_TDX_SERVERS 非空', len(pytdx_source.DEFAULT_TDX_SERVERS) > 0,
      f'实际 {len(pytdx_source.DEFAULT_TDX_SERVERS)}')
check('服务器端口均为 7709', all(p == 7709 for _, p in pytdx_source.DEFAULT_TDX_SERVERS))
check('官方主站数量 >= 25', len(pytdx_source.DEFAULT_TDX_SERVERS) >= 25,
      f'实际 {len(pytdx_source.DEFAULT_TDX_SERVERS)}')

# ---- 2. 市场判断（ETF 5xx 归沪市，1xx 归深市）----
check('MARKET_SH == 1', pytdx_source.MARKET_SH == 1)
check('MARKET_SZ == 0', pytdx_source.MARKET_SZ == 0)

# ---- 3. 前复权纯函数（不联网）----
try:
    import pandas as pd
    df = pd.DataFrame({
        'trade_date': ['20250101', '20250102', '20250103'],
        'open': [10.0, 9.0, 9.1], 'high': [10.2, 9.2, 9.3],
        'low': [9.8, 8.9, 9.0], 'close': [10.0, 9.0, 9.1],
        'vol': [100, 100, 100], 'amount': [1, 1, 1],
    })
    # 每10股送10股 → 因子 0.5，历史价格减半
    evts = [{'date': '20250102', 'fenhong': 0, 'songzhuangu': 10,
             'peigu': 0, 'peigujia': 0, 'infer': False}]
    adj = pytdx_source.apply_forward_adjust(df.copy(), evts)
    check('前复权：除权日前收盘被调整', abs(adj['close'].iloc[0] - 5.0) < 1e-6,
          f"实际 {adj['close'].iloc[0]}")
    check('前复权：除权日及之后不变', abs(adj['close'].iloc[2] - 9.1) < 1e-6,
          f"实际 {adj['close'].iloc[2]}")

    # 无事件时不应改变数据
    adj2 = pytdx_source.apply_forward_adjust(df.copy(), [])
    check('前复权：空事件保持原值', abs(adj2['close'].iloc[0] - 10.0) < 1e-6)
except ImportError:
    check('pandas 可用', False, 'pandas 未安装')

# ---- 4. xdxr 事件过滤 ----
evts_raw = [
    {'category': 1, 'year': 2025, 'month': 6, 'day': 20,
     'fenhong': 2.5, 'songzhuangu': 0, 'peigu': 0, 'peigujia': 0},
    {'category': 3, 'year': 2025, 'month': 7, 'day': 1},   # 非流通股上市，应排除
    {'category': 10, 'year': 2025, 'month': 8, 'day': 1},  # 可转债上市，应排除
]
out = pytdx_source._adjust_xdxr_events(evts_raw)
check('xdxr：只保留 category=1', len(out) == 1, f'实际 {len(out)}')
check('xdxr：日期格式 YYYYMMDD', out and out[0]['date'] == '20250620', str(out))
check('xdxr：分红字段保留', out and out[0]['fenhong'] == 2.5)

# include_infer 时纳入无因子股本变动，但仍排除 3/10
out2 = pytdx_source._adjust_xdxr_events(evts_raw, include_infer=True)
check('xdxr(infer)：排除 3/10 后共 1 条', len(out2) == 1, f'实际 {len(out2)}')

# ---- 5. init_servers 回退逻辑 ----
n = pytdx_source.init_servers(None)
check('init_servers(None) 回退内置列表', n == len(pytdx_source.DEFAULT_TDX_SERVERS),
      f'实际 {n}')
check('init_servers 填充 TDX_SERVERS', len(pytdx_source.TDX_SERVERS) == n)

n2 = pytdx_source.init_servers('/nonexistent/path/x.db')
check('init_servers(坏路径) 仍回退内置列表', n2 == len(pytdx_source.DEFAULT_TDX_SERVERS),
      f'实际 {n2}')

# ---- 6. is_available ----
check('is_available() 为布尔', isinstance(pytdx_source.is_available(), bool))

print(f'\n结果: {passed} 通过, {failed} 失败')
sys.exit(0 if failed == 0 else 1)
