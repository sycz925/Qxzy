"""ETF 份额数据源：上交所 / 深交所官方披露的日频基金规模（份额）。

【移植来源】上游 YuQuant tag 1.0.0 / commit 4625565 实际源码
app/data/sources/etf_share_source.py（工作区文件，被 tag 内 etf_share_service.py
第 18 行 import 引用；git 状态 untracked，但属于上游实际运行代码）。
本文件 1:1 照搬其逻辑，仅做路径/注释适配，不改动任何业务口径：
数值单位换算（万份→份）、代理绕过、重试、深市按代码区间+翻页、沪市按日期查询、深市请求间隔。

两个交易所都没有「一只 ETF 的历史份额」这种直观接口，实际的接口形态是：

* 上交所：按**日期**查询当日全市场 ETF 的规模（`STAT_DATE`），一天一次请求。
* 深交所：按**代码 + 日期区间**查询单只基金规模（`CATALOGID=fund_jjgm`），
  单次跨度约一个季度，每页 20 条需要翻页。

两者的数值单位都是**万份**，本模块统一换算成**份**返回。

注意：本机系统代理可能不可用，交易所接口必须显式绕过代理（`proxies={'http': None}`），
否则会抛 `ProxyError`。
"""

import logging
import time
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import requests

logger = logging.getLogger(__name__)

_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
)
# 交易所接口直连；系统代理在本机经常失效，必须绕过
_NO_PROXY = {'http': None, 'https': None}
_TIMEOUT = 20
_MAX_RETRIES = 3

SSE_URL = 'https://query.sse.com.cn/commonQuery.do'
SSE_SQL_ID = 'COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L'
# 深交所对 https 的突发请求会直接 RST（ConnectionError: RemoteDisconnected），
# 实测 http 通道可用，因此保留两个候选地址并按顺序回退。
SZSE_URLS = (
    'https://www.szse.cn/api/report/ShowReport/data',
    'http://www.szse.cn/api/report/ShowReport/data',
)
SZSE_REPORT_ID = 'fund_jjgm'
# 记住本次进程内可用的地址，避免每次都先撞失败的那个
_szse_url_state = {'index': 0}
# 深交所请求间隔（秒），过快会被限流
SZSE_REQUEST_INTERVAL = 0.4

# 四大宽基：代码 -> (交易所, 默认名称)
BROAD_BASE_CODES = {
    '510300': ('SH', '沪深300ETF华泰柏瑞'),
    '510500': ('SH', '中证500ETF南方'),
    '588000': ('SH', '科创50ETF华夏'),
    '159915': ('SZ', '创业板ETF易方达'),
}

# 深交所单次查询跨度上限（实测超过约一个季度会返回 0 条）
_SZSE_CHUNK_DAYS = 90


def _norm_date(value) -> str:
    """接受 20260104 / '20260104' / '2026-01-04'，输出 '2026-01-04'。"""
    s = str(value).strip()
    for fmt in ('%Y%m%d', '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(s, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    raise ValueError(f'无法识别的日期: {value!r}')


def _to_shares(raw) -> Optional[float]:
    """'5,346,345.49'（万份）-> 份。"""
    if raw is None:
        return None
    s = str(raw).replace(',', '').strip()
    if not s:
        return None
    try:
        return round(float(s) * 10000, 2)
    except (TypeError, ValueError):
        return None


def _get(url: str, params: dict, referer: str) -> Optional[requests.Response]:
    """带重试的直连 GET；代理与网络抖动都重试，最终失败返回 None。"""
    headers = {'User-Agent': _UA, 'Referer': referer, 'Accept': '*/*'}
    last_error = None
    for attempt in range(_MAX_RETRIES):
        try:
            resp = requests.get(
                url, params=params, headers=headers,
                timeout=_TIMEOUT, proxies=_NO_PROXY,
            )
            if resp.status_code == 200:
                return resp
            last_error = f'HTTP {resp.status_code}'
        except Exception as exc:  # 网络异常统一重试
            last_error = f'{type(exc).__name__}: {exc}'
        if attempt < _MAX_RETRIES - 1:
            time.sleep(0.4 * (attempt + 1))
    logger.warning('请求 %s 失败: %s', url, last_error)
    return None


def fetch_sse_shares(trade_date, codes: Optional[Iterable[str]] = None) -> Dict[str, float]:
    """上交所：按日期取当日 ETF 规模，返回 {代码: 份额(份)}。非交易日返回空 dict。"""
    d = _norm_date(trade_date)
    params = {
        'isPagination': 'true',
        'pageHelp.pageSize': '10000',
        'pageHelp.pageNo': '1',
        'pageHelp.beginPage': '1',
        'pageHelp.cacheSize': '1',
        'pageHelp.endPage': '1',
        'sqlId': SSE_SQL_ID,
        'STAT_DATE': d,
    }
    resp = _get(SSE_URL, params, 'https://www.sse.com.cn/')
    if resp is None:
        return {}
    try:
        payload = resp.json()
    except ValueError:
        logger.warning('上交所返回非 JSON: %s', resp.text[:120])
        return {}
    wanted = set(codes) if codes else None
    out: Dict[str, float] = {}
    for item in payload.get('result') or []:
        code = str(item.get('SEC_CODE') or '').strip()
        if not code or (wanted is not None and code not in wanted):
            continue
        shares = _to_shares(item.get('TOT_VOL'))
        if shares:
            out[code] = shares
    return out


def _szse_page(code: str, start: str, end: str, page_no: int) -> Tuple[List[dict], dict]:
    params = {
        'SHOWTYPE': 'JSON',
        'CATALOGID': SZSE_REPORT_ID,
        'TABKEY': 'tab1',
        'txtDm': code,
        'txtStart': start,
        'txtEnd': end,
        'PAGENO': str(page_no),
    }
    resp = None
    start_index = _szse_url_state['index']
    for offset in range(len(SZSE_URLS)):
        index = (start_index + offset) % len(SZSE_URLS)
        resp = _get(SZSE_URLS[index], params, 'https://www.szse.cn/')
        if resp is not None:
            if index != _szse_url_state['index']:
                logger.info('深交所改用可用地址: %s', SZSE_URLS[index])
                _szse_url_state['index'] = index
            break
    if SZSE_REQUEST_INTERVAL:
        time.sleep(SZSE_REQUEST_INTERVAL)
    if resp is None:
        return [], {}
    try:
        payload = resp.json()
    except ValueError:
        logger.warning('深交所返回非 JSON: %s', resp.text[:120])
        return [], {}
    if not payload:
        return [], {}
    block = payload[0]
    return block.get('data') or [], block.get('metadata') or {}


def fetch_szse_shares(code: str, start_date, end_date) -> Dict[str, float]:
    """深交所：按代码取区间内的日频规模，返回 {'YYYYMMDD': 份额(份)}。

    内部按约 90 天切块（跨度太大会返回 0 条），并逐页翻完。
    """
    start = _norm_date(start_date)
    end = _norm_date(end_date)
    out: Dict[str, float] = {}
    cursor = datetime.strptime(start, '%Y-%m-%d').date()
    end_dt = datetime.strptime(end, '%Y-%m-%d').date()
    while cursor <= end_dt:
        chunk_end = min(cursor + timedelta(days=_SZSE_CHUNK_DAYS - 1), end_dt)
        rows, meta = _szse_page(code, cursor.isoformat(), chunk_end.isoformat(), 1)
        pages = int(meta.get('pagecount') or 1)
        for row in rows:
            _collect_szse_row(row, out)
        for page_no in range(2, pages + 1):
            rows, _ = _szse_page(code, cursor.isoformat(), chunk_end.isoformat(), page_no)
            for row in rows:
                _collect_szse_row(row, out)
        cursor = chunk_end + timedelta(days=1)
    return out


def _collect_szse_row(row: dict, out: Dict[str, float]) -> None:
    trade_date = str(row.get('size_date') or '').strip().replace('-', '')
    if len(trade_date) != 8:
        return
    shares = _to_shares(row.get('current_size'))
    if shares:
        out[trade_date] = shares


def fetch_shares_for_date(trade_date, codes: Optional[Sequence[str]] = None) -> Dict[str, float]:
    """按日期取四大宽基份额（沪市一次请求覆盖多只，深市需逐只按区间查）。"""
    codes = list(codes or BROAD_BASE_CODES.keys())
    d = _norm_date(trade_date)
    out: Dict[str, float] = {}

    sh_codes = [c for c in codes if BROAD_BASE_CODES.get(c, ('', ''))[0] == 'SH']
    if sh_codes:
        out.update(fetch_sse_shares(d, sh_codes))

    for code in codes:
        exchange = BROAD_BASE_CODES.get(code, ('', ''))[0]
        if exchange != 'SZ':
            continue
        series = fetch_szse_shares(code, d, d)
        if d.replace('-', '') in series:
            out[code] = series[d.replace('-', '')]
    return out
