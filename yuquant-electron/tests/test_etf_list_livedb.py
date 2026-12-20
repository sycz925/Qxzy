#!/usr/bin/env python3
"""ETF 列表筛选**真实库**端到端验证（应用库，只读）。

验证页面每个筛选条件在真实数据上"使用正常"：
RPS红(one/two/three) / 成交额(20/100亿) / 区间涨幅 / 单日 / 排序。
若应用库不存在则跳过（不算失败）。

运行：resources/python/.venv/bin/python tests/test_etf_list_livedb.py
"""
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import db as db_module
import etf_list

APP_DB = Path(os.path.expanduser(
    '~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db'))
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


def open_app_db_readonly():
    """只读打开真实应用库并注入 db 模块。

    桌面测试默认在 workspace 沙箱中运行，而应用库位于
    ~/Library/Application Support/...（workspace 之外），沙箱下连读都会被拒。
    此时返回 None 让本「真实库增强验证」优雅跳过（不算失败）；
    仅在显式授予完整文件访问时才会真正读到库。
    关键：使用 mode=ro，**绝不触发 init_db 的写库迁移**。
    """
    if not APP_DB.exists():
        return None
    try:
        conn = sqlite3.connect(f'file:{APP_DB}?mode=ro', uri=True, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
    except sqlite3.Error:
        return None
    db_module._db_path = str(APP_DB)
    db_module._local.conn = conn
    return conn


def main():
    if open_app_db_readonly() is None:
        print('⚠️ 应用库不可读（不存在或沙箱限制），跳过真实库验证')
        return 0
    base = etf_list.get_etf_list({})
    total = base['total']
    print(f'基准: {total} 只 ETF, 最新交易日 {base["end_date"]}')
    check('基准列表非空', total > 0)

    # RPS 红：逐级递减
    counts = {}
    for lv in ('one', 'two', 'three'):
        counts[lv] = etf_list.get_etf_list({'rps_red': lv})['total']
    check(f'RPS红逐级递减 one>=two>=three ({counts})',
          counts['one'] >= counts['two'] >= counts['three'] >= 0)

    # 成交额：阈值越高条数越少
    a20 = etf_list.get_etf_list({'min_amount': '20'})['total']
    a100 = etf_list.get_etf_list({'min_amount': '100'})['total']
    check(f'成交额>20亿({a20}) >= >100亿({a100})', a20 >= a100)

    # 区间涨幅：明确指定两个不同交易日（非区间模式只返回终点当天，无历史日期集合）
    end = base['end_date']
    if end:
        r = etf_list.get_etf_list({'start_date': '20261211', 'end_date': end})
        withval = sum(1 for x in r['data'] if x.get('range_chg_pct') is not None)
        check(f'区间 20261211~{end} 有区间涨幅 ({withval} 只)', withval > 0)
        # 单日
        r2 = etf_list.get_etf_list({'start_date': end, 'end_date': end})
        check('单日(start==end) 全部 range=None',
              all(x['range_chg_pct'] is None for x in r2['data']))
    else:
        check('有最新交易日', False, str(end))

    # 排序：涨跌幅降序首值 >= 末值
    r = etf_list.get_etf_list({'sort_by': 'change_pct', 'sort_order': 'desc'})
    vals = [x['change_pct'] for x in r['data'] if x.get('change_pct') is not None]
    check(f'涨跌幅降序生效 ({vals[:2]} ... {vals[-2:]})',
          len(vals) >= 2 and vals[0] >= vals[-1])

    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
