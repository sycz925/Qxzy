"""交易日历测试（移植自 YuQuant app/data/holidays.py）

覆盖：周末判定、法定节假日判定、最近交易日回溯、filter_workdays、三级读取优先级。
"""
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'resources', 'python'))

import db as db_module  # noqa: E402
import holidays as hol  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name} {detail}')


def setup_db():
    """建一个临时库并写入 2026 年假日（取自原项目真实数据）"""
    path = os.path.join(ROOT, 'tmp', 'test-holidays.db')
    if os.path.exists(path):
        os.remove(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db_module.init_db(path)
    hol._holidays_cache.clear()
    # 2026 年真实假日（十进制 33 天，取自 YuQuant Mongo holidays）
    days_2026 = [
        '01-01', '01-02', '01-03',
        '02-15', '02-16', '02-17', '02-18', '02-19', '02-20', '02-21', '02-22',
        '04-04', '04-05', '04-06',
        '05-01', '05-02', '05-03', '05-04', '05-05',
        '06-19', '06-20', '06-21',
        '09-25', '09-26', '09-27',
        '10-01', '10-02', '10-03', '10-04', '10-05', '10-06', '10-07',
        '10-08',
    ]
    # 上游 holidays 集合结构 {year, dates:[MM-DD...]} → SQLite dates 列存 JSON 数组
    db_module.execute(
        'INSERT OR REPLACE INTO holidays(year, dates, update_time) VALUES (?,?,?)',
        [2026, json.dumps(days_2026), '2026-01-01T00:00:00'])
    hol._holidays_cache.clear()
    return path


def test_weekend():
    print('\n[1] 周末判定（无数据是正常的）')
    # 20261205 周六 / 20261206 周日 / 20261204 周五
    check('周六 20261205 非交易日', hol.is_workday('20261205') is False)
    check('周日 20261206 非交易日', hol.is_workday('20261206') is False)
    check('周五 20261204 是交易日', hol.is_workday('20261204') is True)
    check('周一 20261207 是交易日', hol.is_workday('20261207') is True)
    check('周六不算法定假日', hol.is_holiday('20261205') is False)


def test_holiday():
    print('\n[2] 法定节假日判定')
    check('元旦 20260101 非交易日', hol.is_workday('20260101') is False)
    check('元旦 20260101 是法定假日', hol.is_holiday('20260101') is True)
    check('国庆 20261001 非交易日', hol.is_workday('20261001') is False)
    check('国庆 20261001 是法定假日', hol.is_holiday('20261001') is True)
    check('普通工作日 20261215 是交易日', hol.is_workday('20261215') is True)


def test_latest_workday():
    print('\n[3] 最近交易日回溯')
    check('周一时 20261215 -> 自己', hol.latest_workday('20261215') == '20261215')
    check('周六 20261205 -> 回溯到周五', hol.latest_workday('20261205') == '20261204')
    check('周日 20261206 -> 回溯到周五', hol.latest_workday('20261206') == '20261204')
    # 20261001 国庆开始，应回溯到 20260930
    check('国庆 20261001 -> 20260930', hol.latest_workday('20261001') == '20260930')


def test_filter_workdays():
    print('\n[4] 区间交易日过滤')
    days = hol.filter_workdays('20261201', '20261210')
    check('12/1~12/10 共 8 个交易日', len(days) == 8, str(days))
    check('不含 12/5 周六', '20261205' not in days)
    check('不含 12/6 周日', '20261206' not in days)
    check('含 12/4 周五', '20261204' in days)
    # 整周国庆
    days = hol.filter_workdays('20261001', '20261008')
    check('国庆假期 0 个交易日', len(days) == 0, str(days))


def test_db_read():
    print('\n[5] 三级读取：数据库优先')
    # _load_from_db 能读到刚写入的数据
    got = hol._load_from_db(2026)
    check('从 SQLite 读到 2026 假日', got is not None and len(got) == 33, str(len(got or [])))
    # 缓存生效
    hol._get_holidays(2026)
    check('内存缓存已填充', 2026 in hol._holidays_cache)
    # 未来年份库中无记录 -> _load_from_db 返回 None（触发 API 兜底）
    check('2035 年库中无记录返回 None', hol._load_from_db(2035) is None)


def main():
    print('=' * 60)
    print('交易日历测试（对齐 YuQuant app/data/holidays.py）')
    print('=' * 60)
    setup_db()
    test_weekend()
    test_holiday()
    test_latest_workday()
    test_filter_workdays()
    test_db_read()
    print()
    print(f'结果: {PASS} 通过, {FAIL} 失败')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
