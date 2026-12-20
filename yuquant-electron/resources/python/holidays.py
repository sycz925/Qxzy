"""中国交易日判断 —— 移植自 YuQuant/app/data/holidays.py

三级读取：SQLite > timor.tech API > chinese_calendar 库
交易日 = 周一到周五 且 非法定节假日

存储与上游完全一致：holidays 集合 {year:int, dates:['MM-DD'...], update_time}
→ SQLite 表 holidays(year INTEGER PK, dates TEXT(JSON 数组), update_time TEXT)，
dates 列直接存 JSON 数组字符串，不做拆行。
"""
import json
import time
from datetime import datetime, timedelta
from typing import Set, List, Optional

import db as db_module

# 节假日集合缓存（内存级，按年份，避免每次 is_workday 重复查库/拉 API）
_holidays_cache: dict = {}

API_TIMEOUT = 10


def _load_from_db(year: int) -> Optional[Set[str]]:
    """从 SQLite 读取节假日；整年无记录返回 None（表示未初始化，需回源）

    上游 holidays 文档结构：{year, dates: ['MM-DD', ...], update_time}
    上游该集合**没有唯一索引**，因此同一 year 可能有多个文档。
    这里按上游语义取并集（与 Mongo 端"多文档合并"行为一致）。
    """
    rows = db_module.query(
        'SELECT dates FROM holidays WHERE year = ?', [year])
    if not rows:
        return None
    merged: Set[str] = set()
    for r in rows:
        if not r.get('dates'):
            continue
        try:
            merged.update(json.loads(r['dates']))
        except (ValueError, TypeError):
            continue
    return merged or None


def _save_to_db(year: int, holidays: Set[str]):
    """保存节假日到 SQLite（整年一行，dates 为 JSON 数组，同上游）

    上游无唯一索引，等价于「先删该年所有文档，再写一条」，保证不重复累积。
    """
    db_module.execute('DELETE FROM holidays WHERE year = ?', [year])
    db_module.execute(
        'INSERT INTO holidays(year, dates, update_time) VALUES (?,?,?)',
        [year, json.dumps(sorted(holidays), ensure_ascii=False),
         datetime.now().isoformat(timespec='seconds')])


def _fetch_from_api(year: int) -> Optional[Set[str]]:
    """从 timor.tech API 获取节假日"""
    import urllib.request
    url = f"https://timor.tech/api/holiday/year/{year}"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=API_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())

        if data.get('code') != 0:
            return None

        holidays = set()
        for date_str, info in data.get('holiday', {}).items():
            if info.get('holiday', False):
                holidays.add(date_str)

        if holidays:
            _save_to_db(year, holidays)
        return holidays
    except Exception as e:
        print(f"API获取{year}年节假日失败: {e}")
        return None


def _fetch_from_chinese_calendar(year: int) -> Optional[Set[str]]:
    """从 chinese_calendar 库获取节假日（本地离线兜底）"""
    try:
        from chinese_calendar import is_holiday as _is_holiday
        from datetime import date as _date

        holidays = set()
        d = _date(year, 1, 1)
        end = _date(year, 12, 31)
        while d <= end:
            if _is_holiday(d):
                holidays.add(d.strftime('%m-%d'))
            d += timedelta(days=1)

        if holidays:
            _save_to_db(year, holidays)
        return holidays
    except ImportError:
        print("chinese_calendar 未安装，跳过")
        return None
    except Exception as e:
        print(f"chinese_calendar获取{year}年节假日失败: {e}")
        return None


def _get_holidays(year: int) -> Set[str]:
    """获取节假日，三级读取：数据库 > API > chinese_calendar（结果内存缓存，按年份）"""
    if year in _holidays_cache:
        return _holidays_cache[year]

    holidays = _load_from_db(year)          # 1. 数据库
    if holidays is None:
        holidays = _fetch_from_api(year)     # 2. API
    if holidays is None:
        holidays = _fetch_from_chinese_calendar(year)  # 3. 本地库
    if holidays is None:
        holidays = set()                     # 兜底：仅靠周末判断

    _holidays_cache[year] = holidays
    return holidays


def is_holiday(date_str: str) -> bool:
    """判断 YYYYMMDD 格式的日期是否是法定节假日"""
    try:
        dt = datetime.strptime(date_str, '%Y%m%d')
        return dt.strftime('%m-%d') in _get_holidays(dt.year)
    except Exception:
        return False


def is_workday(date_str: str) -> bool:
    """判断 YYYYMMDD 格式的日期是否是交易日
    交易日 = 周一到周五 且 非法定节假日
    """
    try:
        dt = datetime.strptime(date_str, '%Y%m%d')
        if dt.weekday() >= 5:
            return False
        return not is_holiday(date_str)
    except Exception:
        return False


def filter_workdays(start_date: str, end_date: str) -> List[str]:
    """过滤日期范围，只返回交易日列表"""
    try:
        sd = datetime.strptime(start_date, '%Y%m%d')
        ed = datetime.strptime(end_date, '%Y%m%d')
    except Exception:
        return []

    _get_holidays(sd.year)
    if ed.year != sd.year:
        _get_holidays(ed.year)

    workdays = []
    d = sd
    while d <= ed:
        ds = d.strftime('%Y%m%d')
        if is_workday(ds):
            workdays.append(ds)
        d += timedelta(days=1)
    return workdays


def latest_workday(today: str = None) -> str:
    """返回 <= today 的最近一个交易日（今天休市则往前找）"""
    d = datetime.strptime(today or datetime.now().strftime('%Y%m%d'), '%Y%m%d')
    for _ in range(30):
        ds = d.strftime('%Y%m%d')
        if is_workday(ds):
            return ds
        d -= timedelta(days=1)
    return d.strftime('%Y%m%d')


def last_trade_day_of_month(year: int, month: int) -> Optional[str]:
    """某年某月的最后一个交易日（YYYYMMDD）；判断不到返回 None

    照搬上游 app/data/holidays.py:154-166
    """
    try:
        nxt = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
        d = nxt - timedelta(days=1)
        while d.month == month:
            date_str = d.strftime('%Y%m%d')
            if is_workday(date_str):
                return date_str
            d -= timedelta(days=1)
    except Exception:
        return None
    return None


def is_last_trade_day_of_month(date_str: str) -> bool:
    """date_str（YYYYMMDD）是否为其所在月的最后一个交易日（上游 holidays.py:169-175）"""
    try:
        dt = datetime.strptime(date_str, '%Y%m%d')
    except Exception:
        return False
    return last_trade_day_of_month(dt.year, dt.month) == dt.strftime('%Y%m%d')


def prev_month_last_trade_day(date_str: str) -> Optional[str]:
    """date_str 上一个自然月的最后一个交易日（YYYYMMDD）（上游 holidays.py:178-189）"""
    try:
        dt = datetime.strptime(date_str, '%Y%m%d')
    except Exception:
        return None
    year, month = dt.year, dt.month
    if month == 1:
        year, month = year - 1, 12
    else:
        month -= 1
    return last_trade_day_of_month(year, month)


def sync_holidays_to_db(years: List[int] = None):
    """手动同步节假日数据到数据库（默认今年+明年）"""
    if years is None:
        y = datetime.now().year
        years = [y, y + 1]
    for year in years:
        n = len(_get_holidays(year))
        print(f"{year}年节假日: {n} 天")
    print("节假日同步完成")
