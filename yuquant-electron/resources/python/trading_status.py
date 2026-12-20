#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/trading_status.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""通达信状态文本的轻量解析（无副作用，便于单测）。

「日红周蓝月绿」→ ('红', '蓝', '绿')。
口径来自 `app.engine.watchlist_alert`：日/周/月三档各自 红(=上行)/绿(=下行)/蓝(=震荡)。
"""
import re
from typing import Optional, Tuple

STATUS_PATTERN = re.compile(r'日([红绿蓝])周([红绿蓝])月([红绿蓝])')

TONES = ('红', '绿', '蓝')


def parse_status_text(status_text: Optional[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """解析「日X周X月X」；格式不符或缺失时返回 (None, None, None)。"""
    m = STATUS_PATTERN.search(status_text or '')
    if not m:
        return (None, None, None)
    return (m.group(1), m.group(2), m.group(3))


def weekly_tone(status_text: Optional[str]) -> str:
    """只取周线档位，缺失时按「蓝（震荡）」处理（徽标永远有个颜色）。"""
    _, week, _ = parse_status_text(status_text)
    return week if week in TONES else '蓝'
