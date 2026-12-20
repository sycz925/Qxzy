# 照搬上游工作区实际文件 app/data/sources/tencent_source.py（未入 tag，见 docs/parity/upstream-version.md 已批准例外）
"""腾讯行情（web.ifzq.gtimg.cn）指数日线抓取。

存在的理由：部分指数（如 000922 中证红利）pytdx 的 get_index_bars 取不到、
东财接口在本机被拒（RemoteDisconnected）、新浪只给到 2019 年，
而腾讯的日线接口直连可用且与新浪/东财数值一致。

注意：本机系统代理（127.0.0.1:7890）已失效，必须显式绕过代理。
"""
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

KLINE_URL = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
NO_PROXY = {'http': None, 'https': None}
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
    'Referer': 'https://gu.qq.com/',
}
TIMEOUT = 20
WINDOW_DAYS = 900      # 一个窗口约 610 个交易日，单次请求即可覆盖
MAX_WINDOWS = 40       # 最多回溯约 100 年，足够
MAX_RETRIES = 2


def _symbol(code: str) -> str:
    """沪深指数代码 → 腾讯 symbol（399xxx 为深市，其余按沪市处理）"""
    return f'sz{code}' if str(code).startswith('399') else f'sh{code}'


def _fetch_window(symbol: str, start: str, end: str) -> List[List[str]]:
    """取一个窗口的日线；返回 [[date, open, close, high, low, volume], ...]"""
    params = f'param={symbol},day,{start},{end},640,qfq'
    last_error: Optional[Exception] = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = requests.get(f'{KLINE_URL}?{params}', proxies=NO_PROXY, timeout=TIMEOUT, headers=HEADERS)
            resp.raise_for_status()
            payload = (resp.json().get('data') or {}).get(symbol) or {}
            return payload.get('qfqday') or payload.get('day') or []
        except Exception as e:  # noqa: BLE001 - 网络异常统一重试
            last_error = e
            logger.debug(f'[tencent] {symbol} {start}~{end} 第 {attempt + 1} 次失败: {e}')
    if last_error:
        logger.warning(f'[tencent] {symbol} {start}~{end} 取数失败: {last_error}')
    return []


def fetch_index_daily(code: str, start_date: str, end_date: str) -> List[Dict]:
    """抓取指数日线（向前翻页直到覆盖 start_date）。

    返回记录已按 trade_date 升序，字段与 index_daily 对齐。
    """
    symbol = _symbol(code)
    rows: Dict[str, Dict] = {}
    cursor = datetime.strptime(end_date, '%Y%m%d')
    target = datetime.strptime(start_date, '%Y%m%d')

    for _ in range(MAX_WINDOWS):
        win_start = max(target, cursor - timedelta(days=WINDOW_DAYS))
        bars = _fetch_window(symbol, win_start.strftime('%Y-%m-%d'), cursor.strftime('%Y-%m-%d'))
        if bars:
            for bar in bars:
                try:
                    date_str = str(bar[0]).replace('-', '')
                    if not (start_date <= date_str <= end_date):
                        continue
                    close_val = float(bar[2])
                    if close_val <= 0:
                        continue
                    rows[date_str] = {
                        'stock_code': code,
                        'trade_date': date_str,
                        'open': float(bar[1]),
                        'close': close_val,
                        'high': float(bar[3]),
                        'low': float(bar[4]),
                        'volume': float(bar[5]) if len(bar) > 5 else 0.0,
                        'amount': 0.0,
                    }
                except (ValueError, IndexError, TypeError):
                    continue
            earliest = min(str(b[0]) for b in bars)
            next_cursor = datetime.strptime(earliest, '%Y-%m-%d') - timedelta(days=1)
        else:
            next_cursor = win_start - timedelta(days=1)

        # 没取到任何数据、或游标没有前进、或已覆盖目标区间 → 结束
        if next_cursor >= cursor or next_cursor <= target:
            break
        cursor = next_cursor

    return [rows[k] for k in sorted(rows)]
