#!/usr/bin/env python3
"""一键更新同步链路回归测试（固定夹具库，确定性断言）。

覆盖本次修复的 4 处根因（数据恢复复用一键更新，曾因这些导致「假成功 + 水位不推进 + 永久 locked」）：
- _as_market_int：上游 index_basics.market 是 int，桌面 SQLite 历史迁移存成字符串 '1'/'0'，
  同步入口归一化为 int（pytdx 只认 int，传 str 返回空 → 假成功）
- get_sync_config：从 DB 读出的字符串 market 被归一化
- _desktop_sync_index_pytdx：TDX_SERVERS 为空时幂等初始化（上游 import 即初始化，桌面按需）
- compute_index_ma：pymongo.UpdateOne 改为等价 SQL UPDATE（MA20/50/200 落库）
- _run_precompute_base_for_date：写 base_data_daily.is_final 水位（缺口检测 latest_complete_date 依赖）
- calendar_db.$unset 未知列：等价 Mongo 幂等 no-op（market_daily.signals 桌面无对应列）

运行：resources/python/.venv/bin/python tests/test_one_click_sync.py
"""
import sys
import tempfile
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402
import pytdx_source  # noqa: E402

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


def insert(table, **cols):
    names = ','.join(cols)
    marks = ','.join('?' * len(cols))
    db_module.execute(f'INSERT INTO {table} ({names}) VALUES ({marks})', list(cols.values()))


def build_fixture(db_path):
    db_module.init_db(db_path)
    # 指数配置：market 存成字符串（复现桌面历史迁移的类型漂移）
    insert('index_basics', code='000001', name='上证指数', tdx_code='000001', market='1', is_disable=0)
    insert('index_basics', code='399006', name='创业板指', tdx_code='399006', market='0', is_disable=0)
    # 指数日线：足够算 MA20/50/200（用 250 个自然日里的交易日）
    from datetime import date, timedelta
    d = date(2026, 1, 5)
    n = 0
    while n < 220:
        if d.weekday() < 5:
            ds = d.strftime('%Y%m%d')
            insert('index_daily', stock_code='000001', trade_date=ds,
                   close=3000.0 + n, open=3000.0 + n, high=3001.0 + n,
                   low=2999.0 + n, volume=1000, amount=1e8, is_final=1)
            n += 1
        d += timedelta(days=1)


def main():
    tmpdir = Path(tempfile.mkdtemp(prefix='one-click-sync-test-', dir=ROOT / 'tmp'))
    old_path = getattr(db_module, '_db_path', None)
    try:
        build_fixture(str(tmpdir / 'test.db'))

        print('--- 第 1 组：_as_market_int 归一化 ---')
        from factories.index_factory import _as_market_int
        for v, exp in [('1', 1), ('0', 0), (1, 1), (0, 0), (None, 1), ('', 1), ('x', 1)]:
            got = _as_market_int(v)
            check(f'_as_market_int({v!r})=={exp}', got == exp and isinstance(got, int), f'got={got!r}')

        print('--- 第 2 组：get_sync_config 读出字符串 market 归一化为 int ---')
        from factories.index_factory import IndexFactory
        f = IndexFactory()
        cfg = {c['code']: c for c in f.get_sync_config()}
        check('000001 market int 1', cfg['000001']['market'] == 1 and isinstance(cfg['000001']['market'], int),
              f"got={cfg['000001']['market']!r}")
        check('399006 market int 0', cfg['399006']['market'] == 0 and isinstance(cfg['399006']['market'], int),
              f"got={cfg['399006']['market']!r}")

        print('--- 第 3 组：compute_index_ma SQL 等价写入 ---')
        from index_trend import compute_index_ma
        last_date = db_module.query(
            "SELECT max(trade_date) AS d FROM index_daily WHERE stock_code='000001'")[0]['d']
        res = compute_index_ma(codes=['000001'], only_dates={last_date})
        row = db_module.query(
            "SELECT ma20,ma50,ma200 FROM index_daily WHERE stock_code='000001' AND trade_date=?",
            [last_date])[0]
        check('compute_index_ma updated>0', res['updated'] > 0, f'res={res}')
        check('ma20 已写入', row.get('ma20') is not None and row['ma20'] > 0, f'row={row}')
        check('ma50 已写入', row.get('ma50') is not None and row['ma50'] > 0, f'row={row}')
        check('ma200 已写入', row.get('ma200') is not None and row['ma200'] > 0, f'row={row}')
        res2 = compute_index_ma(codes=['000001'], only_dates={last_date})
        check('compute_index_ma 幂等（updated=0）', res2['updated'] == 0, f'res2={res2}')

        print('--- 第 4 组：_run_precompute_base_for_date 写 is_final 水位 ---')
        # 补个股日线（涨跌家数/成交额聚合用）
        for d in ('20261216',):
            for code, chg in (('000001', 1.5), ('000002', -0.8), ('000003', 0.0)):
                insert('stock_daily', stock_code=code, trade_date=d, close=10.0,
                       open=10.0, high=10.1, low=9.9, chg_pct=chg, amount=1e9, is_final=1)
        from factors_service import _run_precompute_base_for_date
        _run_precompute_base_for_date('t1', '20261216', is_external=True)
        base = db_module.query("SELECT date,is_final,up_count,down_count FROM base_data_daily WHERE date='20261216'")
        check('base_data_daily 行写入', len(base) == 1, f'base={base}')
        check('base_data_daily.is_final=1', bool(base) and base[0]['is_final'] == 1, f'base={base}')
        check('up_count=1', bool(base) and base[0]['up_count'] == 1, f'base={base}')
        check('down_count=1', bool(base) and base[0]['down_count'] == 1, f'base={base}')
        from data_gap_service import latest_complete_date
        from calendar_db import get_db
        check('latest_complete_date 推进到 20261216', latest_complete_date(get_db()) == '20261216',
              f'got={latest_complete_date(get_db())}')

        print('--- 第 5 组：$unset 未知列幂等 no-op ---')
        from calendar_db import get_db
        db = get_db()
        db['market_daily'].update_one(
            {'trade_date': '20261216'},
            {'$set': {'overview': {'x': 1}}, '$unset': {'signals': ''}},
            upsert=True,
        )
        doc = db['market_daily'].find_one({'trade_date': '20261216'}, {'_id': 0})
        check('$unset 未知列不报错且其余字段写入', bool(doc) and doc.get('overview') == {'x': 1}, f'doc={doc}')

        print('--- 第 6 组：pytdx 服务器初始化幂等 ---')
        # 不依赖真实网络，只验证 init_servers 能填充 TDX_SERVERS 且重复调用幂等
        orig = list(pytdx_source.TDX_SERVERS)
        pytdx_source.TDX_SERVERS.clear()
        n1 = pytdx_source.init_servers()
        snap = list(pytdx_source.TDX_SERVERS)
        n2 = pytdx_source.init_servers()
        check('init_servers 填充服务器列表', n1 > 0 and len(snap) == n1, f'n1={n1}')
        check('init_servers 幂等（重复数量一致）', n2 == n1 and list(pytdx_source.TDX_SERVERS) == snap,
              f'n1={n1} n2={n2}')
        pytdx_source.TDX_SERVERS.clear()
        pytdx_source.TDX_SERVERS.extend(orig)

        print('--- 第 7 组：冷启动一键更新前数据源服务器已就绪（回归 sync_stocks 0 成功全跳过）---')
        # 上游 pytdx_source 在 import 时即装载服务器；桌面 TDX_SERVERS 初始为空，
        # 曾因为只有 ETF 同步 RPC 才调 init_servers，冷启动后直接一键更新时个股/ETF
        # 拿不到任何连接 → 全部 0 成功（被记为 skipped）。
        data_path = str(tmpdir / 'test.db')
        insert('tdx_servers', host='127.0.0.1', port=7709, name='fixture-db', is_primary=1)
        import data_manager
        from backend import JSONRPCServer

        orig_servers = list(pytdx_source.TDX_SERVERS)
        orig_dm = data_manager._data_manager_instance
        try:
            # (a) DataManager 入口：TDX_SERVERS 为空时按需从 SQLite 装载
            pytdx_source.TDX_SERVERS.clear()
            data_manager._data_manager_instance = None
            data_manager.get_data_manager()
            got = list(pytdx_source.TDX_SERVERS)
            check('get_data_manager 冷启动自动装载 TDX 服务器',
                  got == [('127.0.0.1', 7709)], f'got={got}')
            # (b) 后端启动 db:init：装载服务器列表（真机启动路径）
            pytdx_source.TDX_SERVERS.clear()
            JSONRPCServer().db_init({'db_path': data_path})
            got2 = list(pytdx_source.TDX_SERVERS)
            check('db:init 启动即装载 TDX 服务器（SQLite tdx_servers）',
                  got2 == [('127.0.0.1', 7709)], f'got={got2}')
            check('装载后连接入口不再空手而归（_get_connection 可拿到连接配置）',
                  bool(pytdx_source.TDX_SERVERS) and pytdx_source.TDX_SERVERS[0][1] == 7709,
                  f'servers={pytdx_source.TDX_SERVERS}')
        finally:
            pytdx_source.TDX_SERVERS.clear()
            pytdx_source.TDX_SERVERS.extend(orig_servers)
            data_manager._data_manager_instance = orig_dm

    finally:
        db_module._db_path = old_path
        shutil.rmtree(tmpdir, ignore_errors=True)

    print(f'\n结果: {PASS} 通过 / {FAIL} 失败')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
