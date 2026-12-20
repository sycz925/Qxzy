#!/usr/bin/env python3
"""ETF 预警记录查询**真实库**端到端验证（应用库，只读）。

验证上游 ene_alert.get_alerts 口径在桌面 SQLite 上逐项一致：
- 排序 trade_date DESC → created_at DESC → code ASC（全序稳定）
- 三分类 red/green/ene → reason IN
- 日期范围、分页 offset、非法分类报错
若应用库不存在则跳过（不算失败）。

运行：resources/python/.venv/bin/python tests/test_etf_alert.py
"""
import os
import sys
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import db as db_module
import etf_alert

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
    """只读打开真实应用库并注入 db 模块；沙箱下不可读则返回 None 让本验证跳过。

    关键：使用 mode=ro，绝不触发 init_db 的写库迁移。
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

    base = etf_alert.get_alerts()
    total = base['total']
    print(f'基准: {total} 条预警记录')
    check('基准 total > 0', total > 0)
    check('返回结构 1:1', set(base.keys()) == {'total', 'page', 'page_size', 'items'},
          str(base.keys()))
    check('page/page_size 默认值', base['page'] == 1 and base['page_size'] == 50)
    check('首页 items 条数 <= page_size', len(base['items']) <= 50)

    # 排序：与手写全序 SQL 逐条比对
    expected = db_module.query(
        'SELECT * FROM etf_alerts ORDER BY trade_date DESC, created_at DESC, code ASC LIMIT 50')
    got_ids = [r['code'] + '|' + r['trade_date'] + '|' + r['reason'] for r in base['items']]
    exp_ids = [r['code'] + '|' + r['trade_date'] + '|' + r['reason'] for r in expected]
    check('排序=trade_date DESC,created_at DESC,code ASC', got_ids == exp_ids,
          f'got={got_ids[:3]} exp={exp_ids[:3]}')

    # 三分类：条数与 reason 集合
    for cat, reasons in etf_alert.ALERT_CATEGORY_REASONS.items():
        res = etf_alert.get_alerts(category=cat)
        marks = ','.join('?' for _ in reasons)
        exp = db_module.query(
            f'SELECT COUNT(*) AS n FROM etf_alerts WHERE reason IN ({marks})', reasons)
        check(f'分类 {cat} total 与 SQL 一致', res['total'] == exp[0]['n'],
              f'{res["total"]} vs {exp[0]["n"]}')
        if res['items']:
            check(f'分类 {cat} items 全属该分类',
                  all(x['reason'] in reasons for x in res['items']))

    # 三分类互斥且并集=全量（上游只有这 5 种 reason）
    t_red = etf_alert.get_alerts(category='red')['total']
    t_green = etf_alert.get_alerts(category='green')['total']
    t_ene = etf_alert.get_alerts(category='ene')['total']
    check(f'三分类并集=全量 {t_red}+{t_green}+{t_ene}={total}',
          t_red + t_green + t_ene == total)

    # 日期范围
    if base['items']:
        d = base['items'][0]['trade_date']
        res = etf_alert.get_alerts(start_date=d, end_date=d)
        exp = db_module.query('SELECT COUNT(*) AS n FROM etf_alerts WHERE trade_date >= ? AND trade_date <= ?',
                              [d, d])
        check(f'日期范围 {d} 与 SQL 一致', res['total'] == exp[0]['n'],
              f'{res["total"]} vs {exp[0]["n"]}')
        check('日期范围 items 全在该日', all(x['trade_date'] == d for x in res['items']))

    # 分页：第 2 页与第 1 页不重叠
    p2 = etf_alert.get_alerts(page=2)
    s1 = {x['code'] + '|' + x['trade_date'] + '|' + x['reason'] for x in base['items']}
    s2 = {x['code'] + '|' + x['trade_date'] + '|' + x['reason'] for x in p2['items']}
    check('分页 page=1/2 不重叠', not (s1 & s2))
    check('分页 total 不变', p2['total'] == total)

    # page_size clamp（上游 le=200）
    c = etf_alert.get_alerts(page_size=1000)
    check('page_size clamp 到 200', c['page_size'] == 200)
    c0 = etf_alert.get_alerts(page=0, page_size=0)
    check('page/page_size 下限 1', c0['page'] == 1 and c0['page_size'] == 1)

    # 非法分类：与上游 ValueError 语义一致
    try:
        etf_alert.get_alerts(category='bogus')
        check('非法分类抛 ValueError', False)
    except ValueError as e:
        check('非法分类抛 ValueError', str(e) == '未知的筛选分类: bogus', str(e))

    print(f'\n结果: {PASS} 通过 / {FAIL} 失败')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
