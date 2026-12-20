#!/usr/bin/env python3
"""同步时间窗口工具 —— 照搬 YuQuant tag 1.0.1 app/server/utils/sync_window.py。

来源（只读取证，未改上游）：git show 1.0.1:app/server/utils/sync_window.py

import / 配置适配（仅适配，不改业务规则）：
  上游 `from app.data.holidays import is_workday` → 桌面 `from holidays import is_workday`；
  上游 `from app.server.config import get_settings` 的 pydantic Settings
    → 桌面 system_config 表按同名 key 读取（settings.py::_config_get 同款 SQLite 读取），
      缺失/不可用时回退上游默认值。默认值与上游 app/server/config.py:29-31 一致：
      SYNC_WINDOW_LUNCH_START=690 / SYNC_WINDOW_LUNCH_END=780 / SYNC_WINDOW_AFTER_MARKET_START=960。

业务规则与返回文案逐字保持上游：非交易日全天；交易日盘中 11:30-13:00、盘后 16:00-23:59。
"""
from datetime import datetime
from typing import Tuple

# 上游 app/server/config.py:29-31 的默认值（桌面无 pydantic Settings，作为 system_config 缺失时的回退）
_SYNC_WINDOW_DEFAULTS = {
    'SYNC_WINDOW_LUNCH_START': 690,
    'SYNC_WINDOW_LUNCH_END': 780,
    'SYNC_WINDOW_AFTER_MARKET_START': 960,
}


def _sync_window_value(key: str) -> int:
    """读取桌面 system_config 同名 key；缺失或异常时回退上游 config.py 默认值。"""
    default = _SYNC_WINDOW_DEFAULTS[key]
    try:
        import db as db_module
        rows = db_module.query('SELECT value FROM system_config WHERE key=?', (key,))
        if rows and rows[0].get('value') is not None:
            return int(rows[0]['value'])
    except Exception:
        pass
    return default


def check_sync_time() -> Tuple[bool, str]:
    """
    检查当前是否在允许同步的时间窗口内（规则与文案照搬上游 1.0.1）

    规则：
    - 非交易日：全天可同步
    - 交易日：盘中 11:30-13:00，盘后 16:00-23:59

    Returns:
        (allowed: bool, message: str)
    """
    from holidays import is_workday

    now = datetime.now()
    today_str = now.strftime('%Y%m%d')

    # 非交易日全天可同步
    if not is_workday(today_str):
        return True, ""

    hour, minute = now.hour, now.minute
    t = hour * 60 + minute  # 转为分钟数

    # 盘中窗口：11:30(690) - 13:00(780)
    if _sync_window_value('SYNC_WINDOW_LUNCH_START') <= t < _sync_window_value('SYNC_WINDOW_LUNCH_END'):
        return True, ""

    # 盘后窗口：16:00(960) - 23:59(1439)
    if _sync_window_value('SYNC_WINDOW_AFTER_MARKET_START') <= t <= 1439:
        return True, ""

    # 不在允许时段
    return False, f"当前 {now.strftime('%H:%M')}，同步开放时间为 11:30-13:00 或 16:00-24:00"
