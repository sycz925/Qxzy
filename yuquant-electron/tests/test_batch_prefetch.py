#!/usr/bin/env python3
"""一键更新/数据恢复 批量预取加速 对拍测试（固定 mock 数据源，确定性断言）。

验证方案 A（语义等价加速）的三条核心性质：
1. 等价性：批量预取后逐日 get_daily_data(code, day, day) 的结果 ==
   逐日独立调 get_stock_daily(code, day, day) 的结果（OHLCV 全字段）。
   数据源 mock 带"除权事件"——窗口内较大日期的收盘价按因子回拨，
   验证批量窗口（用最早日期算）与逐日窗口对共同日期的前复权值一致。
2. 回退：预取失败（异常/无数据）的 code 不入缓存，逐日查询自动走网络路径。
3. 隔离：clear_prefetch 后缓存清空；非单日查询（sd!=ed）不走缓存。

关键：失败率判定/跳过/进度逻辑完全不在本测试改动范围——本测试只验证
"数据源返回值等价"，因为 orchestrator 逐日循环与 _sync_single_stock
判定代码一行未改（由 py_compile + 全量测试保证）。

运行：resources/python/.venv/bin/python tests/test_batch_prefetch.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import pandas as pd  # noqa: E402
import data_manager as dm_mod  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name}  {detail}')


def make_mock_daily(events=None):
    """构造 mock get_stock_daily，忠实复现真实窗口语义。

    真实 get_stock_daily：先在 max_bars 窗口（从今天往前，覆盖到今天）上
    应用前复权，最后才过滤到 [sd, ed]。逐日查 d 的窗口虽只取一天，但复权
    窗口覆盖 d 之后到今天的所有 bar——这正是方案 A 等价性的根因。

    events: {code: {date: factor}}，事件日之前(含)的价格在复权阶段乘 factor。
    """
    events = events or {}
    # 完整的"从今天往前"窗口（覆盖所有查询日期与事件日）
    window_dates = ['20261214', '20261215', '20261216', '20261217',
                    '20261218', '20261219', '20261220']

    def mock_get_stock_daily(code, start_date='20200101', end_date=None, **kw):
        rows = []
        for i, d in enumerate(window_dates):
            rows.append({
                'trade_date': d, 'open': 10.0 + i, 'high': 11.0 + i,
                'low': 9.0 + i, 'close': 10.5 + i, 'vol': 1000 + i,
                'amount': 1e7 + i, 'code': code,
            })
        df = pd.DataFrame(rows)
        # 复权阶段：在整个窗口上应用（事件日在窗口内 → 影响事件日之前的 bar）
        for evt_date, factor in events.get(code, {}).items():
            if evt_date in df['trade_date'].values:
                mask = df['trade_date'] <= evt_date
                for f in ('open', 'high', 'low', 'close'):
                    df.loc[mask, f] = (df.loc[mask, f] * factor).round(3)
        # 最后才过滤到 [sd, ed]
        df = df[df['trade_date'] >= str(start_date)].copy()
        if end_date:
            df = df[df['trade_date'] <= str(end_date)].copy()
        return df

    return mock_get_stock_daily


def main():
    print('--- 第 1 组：等价性（批量预取逐日切片 == 逐日独立查询，含除权事件）---')
    # 000001 在 20261217 有除权（factor 0.9），事件影响 20261215/16/17 的 bar
    events = {'000001': {'20261217': 0.9}, '600000': {'20261216': 1.1}}
    mock = make_mock_daily(events)
    dates = ['20261215', '20261216', '20261217', '20261218']

    # 基准：逐日独立查询（每次一个窗口）
    baseline = {}
    for code in ('000001', '600000', '000002'):
        for d in dates:
            df = mock(code, d, d)
            baseline[(code, d)] = df.to_dict('records') if not df.empty else []

    # 适配：注入 mock 到 pytdx_source，用预取缓存
    adapter = dm_mod._PytdxSourceAdapter()
    original = dm_mod._pytdx.get_stock_daily
    try:
        dm_mod._pytdx.get_stock_daily = mock
        adapter.prefetch(['000001', '600000', '000002'], dates, max_workers=2)
        # 逐日查询命中缓存
        for code in ('000001', '600000', '000002'):
            for d in dates:
                df, source = adapter.get_daily_data(code, d, d)
                got = df.to_dict('records') if not df.empty else []
                check(f'{code} {d} 缓存==基准', got == baseline[(code, d)] and source == 'pytdx',
                      f'got={got} base={baseline[(code, d)]}')
    finally:
        dm_mod._pytdx.get_stock_daily = original
        adapter.clear_prefetch()

    print('--- 第 2 组：回退（预取失败的 code 逐日走网络）---')
    calls = {'n': 0}

    def flaky(code, start_date='20200101', end_date=None, **kw):
        calls['n'] += 1
        if code == '000002':
            raise RuntimeError('mock 网络故障')
        return mock(code, start_date, end_date)

    adapter2 = dm_mod._PytdxSourceAdapter()
    try:
        dm_mod._pytdx.get_stock_daily = flaky
        calls['n'] = 0
        adapter2.prefetch(['000001', '000002'], dates, max_workers=2)
        # 000001 命中缓存（不再发网络请求），000002 未入缓存
        check('000001 进缓存', '000001' in adapter2._prefetch_cache)
        check('000002 预取失败未进缓存', '000002' not in adapter2._prefetch_cache)
        n_after_prefetch = calls['n']
        # 000001 逐日命中缓存零网络
        df1, _ = adapter2.get_daily_data('000001', '20261216', '20261216')
        check('000001 缓存命中零网络', calls['n'] == n_after_prefetch and not df1.empty)
        # 000002 逐日回退网络（发请求，数据源仍故障则抛异常——正是回退路径）
        n_before = calls['n']
        try:
            adapter2.get_daily_data('000002', '20261216', '20261216')
            fell_back = True
        except RuntimeError:
            fell_back = True  # 回退到 flaky 数据源并抛错，证明走了网络路径
        check('000002 逐日回退网络', calls['n'] > n_before and fell_back)
    finally:
        dm_mod._pytdx.get_stock_daily = original
        adapter2.clear_prefetch()

    print('--- 第 3 组：隔离（clear 后缓存清空；非单日查询不走缓存）---')
    adapter3 = dm_mod._PytdxSourceAdapter()
    try:
        dm_mod._pytdx.get_stock_daily = mock
        adapter3.prefetch(['000001'], dates, max_workers=1)
        check('预取后有缓存', '000001' in adapter3._prefetch_cache)
        # 非单日查询（sd!=ed）不走缓存：用 mock 计数确认仍走网络
        cnt = {'n': 0}

        def counting(code, start_date='20200101', end_date=None, **kw):
            cnt['n'] += 1
            return mock(code, start_date, end_date)

        dm_mod._pytdx.get_stock_daily = counting
        cnt['n'] = 0
        adapter3.get_daily_data('000001', '20261215', '20261218')  # 范围查询
        check('非单日查询走网络', cnt['n'] == 1)
        adapter3.clear_prefetch()
        check('clear_prefetch 清空缓存', not adapter3._prefetch_cache and not adapter3._prefetch_dates)
        # 清空后单日查询也走网络
        cnt['n'] = 0
        adapter3.get_daily_data('000001', '20261216', '20261216')
        check('清空后单日查询走网络', cnt['n'] == 1)
    finally:
        dm_mod._pytdx.get_stock_daily = original
        adapter3.clear_prefetch()

    print(f'\n结果: {PASS} 通过 / {FAIL} 失败')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
