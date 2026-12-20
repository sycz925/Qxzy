# -*- coding: utf-8 -*-
"""
通达信（pytdx）数据源 —— 日线获取 + 前复权

严格照搬自 YuQuant/app/data/sources/pytdx_source.py：
- 连接池 / 握手 / 重试逻辑：_tdx_handshake、_make_api、_get_connection、_return_connection、
  _retry_with_new_connection、_is_alive
- 日线获取：get_stock_daily（get_security_bars 分页拉取 + 按日期排序去重）
- 前复权：_adjust_xdxr_events、apply_forward_adjust（xdxr 事件 + 跳空反推）
- 板块文件：_download_block_file、_parse_block_file、_fetch_block_file、
  get_concept_blocks / get_industry_blocks / get_style_blocks（block_gn/zs/fg.dat 二进制解析）
- 板块指数日线：_fetch_index_daily、get_tdx_index_daily（get_index_bars 分页拉取）
- 股票基础信息：clean_stock_name、_fetch_stock_basics、get_stock_basics（get_security_list 遍历两市）

差异说明（桌面端 SQLite 替代 MongoDB）：
- 服务器列表原从 MongoDB tdx_servers 集合读取，现改为从 SQLite tdx_servers 表读取；
  表为空时回退到内置的官方主站列表（与 YuQuant .venv/mootdx/consts.py 同源）。
"""

import hashlib
import json
import struct
import sys
import threading
import time
from datetime import datetime
from queue import Empty, Full, Queue
from typing import Dict, List, Optional, Tuple

try:
    import pandas as pd
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

try:
    from pytdx.hq import TdxHq_API
    HAS_PYTDX = True
except ImportError:
    try:
        sys.path.insert(0, '_vendor/pytdx')
        from pytdx.hq import TdxHq_API
        HAS_PYTDX = True
    except ImportError:
        HAS_PYTDX = False

MARKET_SH = 1
MARKET_SZ = 0

# 内置通达信官方主站（与 YuQuant venv/mootdx/consts.py 同源，节选常用主站）
DEFAULT_TDX_SERVERS: List[Tuple[str, int]] = [
    ('110.41.147.114', 7709), ('8.129.13.54', 7709), ('120.24.149.49', 7709),
    ('47.113.94.204', 7709), ('8.129.174.169', 7709), ('110.41.154.219', 7709),
    ('124.70.176.52', 7709), ('47.100.236.28', 7709), ('101.133.214.242', 7709),
    ('47.116.21.80', 7709), ('47.116.105.28', 7709), ('124.70.199.56', 7709),
    ('121.36.54.217', 7709), ('121.36.81.195', 7709), ('123.249.15.60', 7709),
    ('124.71.85.110', 7709), ('139.9.51.18', 7709), ('139.159.239.163', 7709),
    ('106.14.201.131', 7709), ('106.14.190.242', 7709), ('121.36.225.169', 7709),
    ('123.60.70.228', 7709), ('123.60.73.44', 7709), ('124.70.133.119', 7709),
    ('124.71.187.72', 7709), ('124.71.187.122', 7709), ('119.97.185.59', 7709),
    ('47.107.64.168', 7709), ('124.70.75.113', 7709),
]

CONNECTION_TIMEOUT = 5
CONNECTION_POOL_SIZE = 16
CONNECTION_TTL = 900
MAX_RETRIES = 3

# 该模块的服务器列表（由 init_servers 从 SQLite 填充）
TDX_SERVERS: List[Tuple[str, int]] = []


def init_servers(db_path: str = None) -> int:
    """从 SQLite tdx_servers 表加载服务器列表；表空/不可用时回退内置列表。

    对应原项目 _load_servers_from_db() + reload_servers()，差异仅为存储介质。
    """
    global TDX_SERVERS
    servers: List[Tuple[str, int]] = []
    if db_path:
        try:
            import sqlite3
            conn = sqlite3.connect(db_path)
            try:
                rows = conn.execute(
                    "SELECT host, port FROM tdx_servers "
                    "ORDER BY is_primary DESC, name ASC"
                ).fetchall()
                servers = [(r[0], int(r[1])) for r in rows if r[0] and r[1]]
            finally:
                conn.close()
        except Exception:
            servers = []
    if not servers:
        servers = list(DEFAULT_TDX_SERVERS)
    TDX_SERVERS.clear()
    TDX_SERVERS.extend(servers)
    return len(TDX_SERVERS)


def _patch_security_list_parser():
    """容错解码证券名称（GBK 截断/非法字节时用 replace），避免整批证券列表失败。

    照搬原项目：pytdx 的 GetSecurityList.parseResponse 用严格 GBK 解码，
    个别证券名称含半截汉字时会抛 UnicodeDecodeError，导致整批列表拿不到。
    """
    try:
        from collections import OrderedDict

        from pytdx.helper import get_volume
        from pytdx.parser.get_security_list import GetSecurityList

        def _parse_response(self, body_buf):
            pos = 0
            num = struct.unpack('<H', body_buf[:2])[0]
            pos += 2
            stocks = []
            for _ in range(num):
                one_bytes = body_buf[pos: pos + 29]
                if len(one_bytes) < 29:
                    break
                (code, volunit, name_bytes, _r1, decimal_point,
                 pre_close_raw, _r2) = struct.unpack('<6sH8s4sBI4s', one_bytes)
                code_str = code.decode('utf-8', errors='replace').rstrip('\x00')
                name = name_bytes.decode('gbk', errors='replace').rstrip('\x00')
                stocks.append(OrderedDict([
                    ('code', code_str),
                    ('volunit', volunit),
                    ('decimal_point', decimal_point),
                    ('name', name),
                    ('pre_close', get_volume(pre_close_raw)),
                ]))
                pos += 29
            return stocks

        GetSecurityList.parseResponse = _parse_response
    except Exception:
        pass


_patch_security_list_parser()


def _tdx_handshake(api) -> bool:
    """发送通达信握手包（msg_type=0x0d）。

    照搬原项目：pytdx 的 setup() 会发送 3 个旧版 SetupCmd，与当前通达信服务器不兼容，
    导致后续 K 线请求被拒绝。改为跳过 setup、只发送握手包。
    """
    try:
        pkt = struct.pack('<BIBHHH', 0x0c, 1, 0x01, 3, 3, 0x0d) + b'\x01'
        api.client.send(pkt)
        head = b''
        while len(head) < 16:
            chunk = api.client.recv(16 - len(head))
            if not chunk:
                return False
            head += chunk
        _, _, _, zipsize, _ = struct.unpack('<IIIHH', head)
        body = b''
        while len(body) < zipsize:
            chunk = api.client.recv(zipsize - len(body))
            if not chunk:
                break
            body += chunk
        return len(body) >= zipsize
    except Exception:
        return False


def _make_api(host: str = None, port: int = 7709, timeout: float = None):
    """创建已握手、跳过旧版 setup 的 pytdx API（host 为空时只创建未连接对象）"""
    if not HAS_PYTDX:
        return None
    api = TdxHq_API()
    api.need_setup = False
    if host is None:
        return api
    try:
        if not api.connect(host, port, time_out=timeout or CONNECTION_TIMEOUT):
            return None
    except Exception:
        return None
    if not _tdx_handshake(api):
        try:
            api.disconnect()
        except Exception:
            pass
        return None
    return api


# ============ 连接池 ============
_connection_pool = Queue(maxsize=CONNECTION_POOL_SIZE)
_pool_lock = threading.Lock()
_pool_initialized = False


def _init_connection_pool():
    """初始化连接池"""
    global _pool_initialized
    if _pool_initialized:
        return
    with _pool_lock:
        if _pool_initialized:
            return
        for _ in range(CONNECTION_POOL_SIZE):
            api = None
            for host, port in TDX_SERVERS:
                api = _make_api(host, port)
                if api:
                    break
            if api:
                try:
                    _connection_pool.put_nowait(api)
                except Full:
                    try:
                        api.disconnect()
                    except Exception:
                        pass
        _pool_initialized = True


def _is_alive(api) -> bool:
    """轻量探测连接是否有效（长驻进程下连接可能被服务器断开失效）"""
    if api is None:
        return False
    try:
        return bool(api.get_security_count(MARKET_SH))
    except Exception:
        return False


def _get_connection():
    """从连接池获取连接（带活性检测：失效连接销毁，池空时遍历所有服务器新建）"""
    _init_connection_pool()
    for _ in range(CONNECTION_POOL_SIZE):
        try:
            api = _connection_pool.get_nowait()
        except Empty:
            api = None
            break
        last_ts = getattr(api, '_last_return_ts', None)
        if last_ts is not None and time.time() - last_ts > CONNECTION_TTL:
            try:
                api.disconnect()
            except Exception:
                pass
            continue
        if _is_alive(api):
            return api
        try:
            api.disconnect()
        except Exception:
            pass
    for host, port in TDX_SERVERS:
        api = _make_api(host, port)
        if api:
            return api
    return None


def _return_connection(api):
    """归还连接到连接池（闲置超 TTL 的连接直接销毁不回流）"""
    if api is None:
        return
    now = time.time()
    last_ts = getattr(api, '_last_return_ts', now)
    if now - last_ts > CONNECTION_TTL:
        try:
            api.disconnect()
        except Exception:
            pass
        return
    try:
        api._last_return_ts = now
        _connection_pool.put_nowait(api)
    except Exception:
        try:
            api.disconnect()
        except Exception:
            pass


def _create_new_connection():
    """创建新连接，遍历所有服务器IP"""
    for host, port in TDX_SERVERS:
        api = _make_api(host, port)
        if api:
            return api
    return None


def _retry_with_new_connection(func, *args, max_retries=2, **kwargs):
    """带重试的连接执行器：超时或连接失败时自动切换 IP 重试"""
    for attempt in range(max_retries):
        api = _get_connection() or _create_new_connection()
        if not api:
            return None
        try:
            result = func(api, *args, **kwargs)
            _return_connection(api)
            return result
        except Exception:
            try:
                api.disconnect()
            except Exception:
                pass
            if attempt >= max_retries - 1:
                return None
    return None


def _fetch_xdxr_events(market: int, code: str) -> Optional[List[Dict]]:
    """获取个股/ETF的除权除息事件列表（照搬上游 PytdxSource._fetch_xdxr_events）。

    桌面适配：连接池用本地 _get_connection/_return_connection（桌面无上游的
    _request_semaphore 全局信号量，连接池已自带并发保护）。
    """
    api = _get_connection()
    if not api:
        return None
    try:
        xdxr = api.get_xdxr_info(market, code)
        return xdxr if xdxr else None
    except Exception:
        return None
    finally:
        _return_connection(api)


_FINGERPRINT_KEYS = ('date', 'fenhong', 'songzhuangu', 'peigu', 'peigujia')


def xdxr_fingerprint(xdxr_events: List[Dict]) -> Optional[str]:
    """计算除权除息事件集合的指纹（照搬上游 PytdxSource.xdxr_fingerprint）。

    用于检测复权基准是否变化；只对 _FINGERPRINT_KEYS 字段做哈希，
    内部标记字段（如 infer）不影响指纹，避免全市场误触发重拉。
    """
    adjusted = _adjust_xdxr_events(xdxr_events or [])
    if not adjusted:
        return None
    canonical = json.dumps(
        [{k: e.get(k) for k in _FINGERPRINT_KEYS} for e in adjusted],
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.md5(canonical.encode('utf-8')).hexdigest()


def _adjust_xdxr_events(xdxr_events: List[Dict], include_infer: bool = False) -> List[Dict]:
    """过滤并标准化 xdxr 事件，只保留需要复权的类别（照搬原项目）"""
    adjusted = []
    for evt in xdxr_events:
        cat = evt.get('category')
        try:
            date_str = f"{int(evt['year']):04d}{int(evt['month']):02d}{int(evt['day']):02d}"
        except Exception:
            continue
        if cat == 1:
            fenhong = evt.get('fenhong') or 0
            songzhuangu = evt.get('songzhuangu') or 0
            peigu = evt.get('peigu') or 0
            peigujia = evt.get('peigujia') or 0
            if fenhong or songzhuangu or peigu:
                adjusted.append({
                    'date': date_str, 'fenhong': fenhong,
                    'songzhuangu': songzhuangu, 'peigu': peigu,
                    'peigujia': peigujia, 'infer': False,
                })
        elif include_infer and cat not in (3, 10):
            # 无因子的股本变动（转配股上市等）：靠跳空反推因子
            adjusted.append({'date': date_str, 'infer': True})
    return sorted(adjusted, key=lambda x: x['date'])


def apply_forward_adjust(df, xdxr_events: List[Dict]):
    """对日线 DataFrame 应用前复权（照搬原项目算法）"""
    if not HAS_PANDAS or df is None or df.empty:
        return df
    df = df.sort_values('trade_date').copy()
    dates = df['trade_date'].values
    prices = {f: df[f].values.copy() for f in ['open', 'high', 'low', 'close']}

    events = sorted(xdxr_events, key=lambda x: x['date'], reverse=True)

    for evt in events:
        evt_date = evt['date']
        hit_idx, prev_close, curr_open = None, None, None
        for i, d in enumerate(dates):
            if d == evt_date and i > 0 and prices['close'][i - 1] > 0:
                hit_idx = i
                prev_close = prices['close'][i - 1]
                curr_open = prices['open'][i] if 'open' in prices else None
                break

        if hit_idx is None or prev_close is None or prev_close <= 0:
            continue

        if evt.get('infer'):
            # 无因子的股本变动：用「当日开盘 / 昨收」反推，仅对明显跳空（>10%）处理
            if not curr_open or curr_open <= 0:
                continue
            factor = curr_open / prev_close
            if factor <= 0 or abs(factor - 1) < 0.10:
                continue
        else:
            # pytdx 的 fenhong/songzhuangu/peigu 均为每10股单位，换算为每股
            fenhong_per = (evt.get('fenhong') or 0) / 10.0
            songzhuangu_per = (evt.get('songzhuangu') or 0) / 10.0
            peigu_per = (evt.get('peigu') or 0) / 10.0
            peigujia = evt.get('peigujia') or 0
            factor = ((prev_close - fenhong_per + peigu_per * peigujia)
                      / (prev_close * (1 + songzhuangu_per + peigu_per)))
            if factor <= 0 or abs(factor - 1) < 1e-8:
                continue

        for f in ['close', 'open', 'high', 'low']:
            prices[f][:hit_idx] = (prices[f][:hit_idx] * factor).round(3)

    for f in ['open', 'high', 'low', 'close']:
        df[f] = prices[f]
    return df


def get_stock_daily(stock_code: str,
                    start_date: str = '20200101',
                    end_date: Optional[str] = None,
                    adjusted: bool = True,
                    max_bars: Optional[int] = None):
    """获取日线数据（使用连接池，支持前复权）—— 照搬原项目 get_stock_daily"""
    if not HAS_PYTDX or not HAS_PANDAS:
        return None
    # ETF（5xx/1xx）与个股同规则：5/6/8/9 开头为沪市，其余深市
    market = MARKET_SH if stock_code.startswith(('5', '6', '8', '9')) else MARKET_SZ

    if max_bars is None:
        try:
            days_back = (datetime.now()
                         - datetime.strptime(str(start_date), '%Y%m%d')).days
        except Exception:
            days_back = 3650
        max_bars = max(20, int(days_back * 1.6) + 30)
    max_bars = min(int(max_bars), 10000)

    def _fetch(api, code, sd, ed, mkt, adj):
        all_bars = []
        for start in range(0, max_bars, 800):
            count = min(800, max_bars - start)
            bars = api.get_security_bars(9, mkt, code, start, count)
            if not bars:
                break
            all_bars.extend(bars)
            if len(bars) < count:
                break
        if not all_bars:
            return None

        df = api.to_df(all_bars)
        if df.empty:
            return None

        if 'datetime' in df.columns:
            df['trade_date'] = pd.to_datetime(df['datetime']).dt.strftime('%Y%m%d')
        else:
            df['trade_date'] = pd.to_datetime(
                df.apply(lambda r: (f"{int(r.get('year', 2020))}-"
                                    f"{int(r.get('month', 1)):02d}-"
                                    f"{int(r.get('day', 1)):02d}"), axis=1)
            ).dt.strftime('%Y%m%d')

        # get_security_bars 按 start 偏移分页拉取，拼接后可能乱序，需按日期升序
        df = df.sort_values('trade_date').reset_index(drop=True)
        df = df.drop_duplicates(subset=['trade_date'], keep='last').reset_index(drop=True)
        df = df[['trade_date', 'open', 'close', 'high', 'low', 'vol', 'amount']].copy()
        df['code'] = code

        if adj:
            try:
                xdxr_raw = api.get_xdxr_info(mkt, code)
                if xdxr_raw:
                    xdxr = _adjust_xdxr_events(xdxr_raw, include_infer=True)
                    if xdxr:
                        df = apply_forward_adjust(df, xdxr)
            except Exception:
                pass

        df = df[df['trade_date'] >= str(sd)].copy()
        if ed:
            df = df[df['trade_date'] <= str(ed)].copy()
        return df

    return _retry_with_new_connection(
        _fetch, stock_code, start_date, end_date, market, adjusted,
        max_retries=MAX_RETRIES,
    )


def get_etf_daily(etf_code: str, start_date: str = '20200101',
                  end_date: Optional[str] = None):
    """获取 ETF 日线（与原项目 ETF 同步一致：走 get_daily_data → get_stock_daily）"""
    return get_stock_daily(etf_code, start_date, end_date)


# ============ 股票名称清理（照搬原项目 PytdxSource.clean_stock_name） ============

def clean_stock_name(name):
    """清理股票名称中的临时前缀（除权除息标记 XD/XR/DR）

    通达信等数据源在除权除息日会在名称前加 XD(除息)/XR(除权)/DR(除权除息)，
    次日自动恢复。同步基础信息时若留存这些前缀，会导致名称永久带上脏前缀。
    仅做前缀清理，不做名称纠错。
    """
    if not name or not isinstance(name, str):
        return name
    for prefix in ('XD', 'XR', 'DR'):
        if name.startswith(prefix):
            cleaned = name[len(prefix):]
            # 仅前缀无名称时保留原名，避免产生空名称
            return cleaned if cleaned.strip() else name
    return name


# ============ 板块文件解析（照搬原项目 PytdxSource 板块文件解析） ============

def _download_block_file(api, filename: str):
    """下载板块文件"""
    try:
        meta = api.get_block_info_meta(filename)
        if not meta or meta['size'] <= 0:
            return None
        total = meta['size']
        chunk = 0x7530
        content = bytearray()
        for start in range(0, total, chunk):
            data = api.get_block_info(filename, start, min(chunk, total - start))
            if data:
                content.extend(data)
        return bytes(content)
    except Exception:
        return None


def _parse_block_file(data: bytes) -> List[Dict]:
    """
    解析通达信新版板块文件（block_gn.dat / block_zs.dat / block_fg.dat）
    返回: [{'name': '板块名称', 'stock_codes': ['000001', ...]}, ...]
    """
    if not data or len(data) < 0x200:
        return []

    blocks = []
    pos = 0x0140  # 文件头后开始

    while pos < len(data):
        # 跳过空字节
        while pos < len(data) and data[pos] == 0:
            pos += 1
        if pos >= len(data):
            break

        # 寻找板块名称开始位置
        found_name_start = -1
        for try_pos in range(pos, min(pos + 80, len(data))):
            if try_pos + 1 < len(data):
                b1 = data[try_pos]
                b2 = data[try_pos + 1]
                # GBK 中文字符: 0x8140-0xFEFE
                if 0x81 <= b1 <= 0xFE and 0x40 <= b2 <= 0xFE:
                    found_name_start = try_pos
                    break
                # 数字开头的板块名称（如 5G、3D）
                elif 0x30 <= b1 <= 0x39 and 0x81 <= b2 <= 0xFE:
                    try:
                        prefix = data[try_pos:try_pos + 2].decode('gbk', errors='ignore')
                        if prefix.startswith(('5G', '3D', '2B')):
                            found_name_start = try_pos
                            break
                    except Exception:
                        pass

        if found_name_start < 0:
            pos += 4
            continue

        # 向前回溯 ASCII 字母/数字前缀（板块名可能以 AI/HJT/3D/POE/5G/MLCC 等开头，
        # 之前只识别中文/数字开头会把这些前缀截断丢失）
        while found_name_start > 0:
            prev = data[found_name_start - 1]
            if (0x30 <= prev <= 0x39) or (0x41 <= prev <= 0x5A) or (0x61 <= prev <= 0x7A):
                found_name_start -= 1
            else:
                break

        # 从 found_name_start 读取板块名称（以 0x00 结尾）
        name_end = data.find(b'\x00', found_name_start)
        if name_end < 0 or name_end - found_name_start > 32 or name_end - found_name_start < 2:
            pos = found_name_start + 1
            continue

        try:
            block_name = data[found_name_start:name_end].decode('gbk').strip()
        except Exception:
            pos = found_name_start + 1
            continue

        if len(block_name) < 2 or len(block_name) > 16:
            pos = name_end + 1
            continue

        # 过滤：板块名称应主要包含中文字符或数字字母组合
        valid_chars = sum(1 for c in block_name if
                          '\u4e00' <= c <= '\u9fff' or c.isdigit() or c.isalpha() or c in '+-*')
        if valid_chars < 2:
            pos = name_end + 1
            continue

        # 跳过标志位：名称后 00 + 2-4 字节 + 02 00 00 00
        after_name = name_end + 1
        flag_pos = data.find(b'\x02\x00', after_name, after_name + 16)
        if flag_pos < 0:
            pos = after_name
            continue

        # 解析股票代码
        # 如果是 02 00 00 00 格式，从 +4 开始；否则从 +2 开始
        if flag_pos + 4 <= len(data) and data[flag_pos + 2:flag_pos + 4] == b'\x00\x00':
            codes_start = flag_pos + 4
        else:
            codes_start = flag_pos + 2

        stock_codes = []
        code_pos = codes_start
        moved_to_next = False
        while code_pos < len(data):
            if data[code_pos] == 0:
                # 检查是否为分隔符或大量空字节（板块分界）
                zeros_count = 0
                while code_pos + zeros_count < len(data) and data[code_pos + zeros_count] == 0:
                    zeros_count += 1
                if zeros_count > 16:
                    next_pos = code_pos + zeros_count
                    pos = next_pos
                    moved_to_next = True
                    break
                code_pos += 1
                continue

            # 尝试读取 6 位 ASCII 股票代码
            code_bytes = data[code_pos:code_pos + 6]
            try:
                code_str = code_bytes.decode('ascii')
            except Exception:
                # 可能是 GBK 中文（新板块名称开始）
                if code_pos + 1 < len(data):
                    b1 = data[code_pos]
                    b2 = data[code_pos + 1]
                    if 0x81 <= b1 <= 0xFE and 0x40 <= b2 <= 0xFE:
                        pos = code_pos
                        moved_to_next = True
                        break
                pos = code_pos + 1
                moved_to_next = True
                break

            if code_str.isdigit() and len(code_str) == 6 and \
                    code_pos + 6 < len(data) and data[code_pos + 6:code_pos + 7] == b'\x00':
                stock_codes.append(code_str)
                code_pos += 7
                continue

            # 不是股票代码
            if code_pos + 1 < len(data):
                b1 = data[code_pos]
                b2 = data[code_pos + 1]
                if 0x81 <= b1 <= 0xFE and 0x40 <= b2 <= 0xFE:
                    pos = code_pos
                    moved_to_next = True
                    break

            pos = code_pos + 1
            moved_to_next = True
            break

        if not moved_to_next:
            pos = code_pos + 1

        if stock_codes:
            blocks.append({'name': block_name, 'stock_codes': stock_codes})

    return blocks


def _fetch_block_file(api, filename: str):
    """内部函数：从指定连接获取板块文件"""
    data = _download_block_file(api, filename)
    if not data:
        return None
    return _parse_block_file(data)


def get_concept_blocks():
    """获取概念板块列表 + 成分股（照搬原项目，走连接池）"""
    if not HAS_PYTDX:
        return None
    return _retry_with_new_connection(_fetch_block_file, 'block_gn.dat', max_retries=3)


def get_industry_blocks():
    """获取行业板块列表 + 成分股（照搬原项目，走连接池）"""
    if not HAS_PYTDX:
        return None
    return _retry_with_new_connection(_fetch_block_file, 'block_zs.dat', max_retries=3)


def get_style_blocks():
    """获取风格板块列表 + 成分股（照搬原项目，走连接池）"""
    if not HAS_PYTDX:
        return None
    return _retry_with_new_connection(_fetch_block_file, 'block_fg.dat', max_retries=3)


# ============ 板块指数日线（照搬原项目 PytdxSource.get_tdx_index_daily） ============

def _fetch_index_daily(api, tdx_code, market, start_date, end_date, max_bars):
    """内部函数：从指定连接获取板块指数日线数据"""
    all_bars = []
    # 每次最多 800 条，循环获取，限制最大数量
    for start in range(0, max_bars, 800):
        bars = api.get_index_bars(9, market, tdx_code, start, 800)
        if not bars:
            break
        all_bars.extend(bars)
        if len(bars) < 800:
            break

    if not all_bars:
        return None

    df = api.to_df(all_bars)
    if df.empty:
        return None

    # 转换列名
    if 'datetime' in df.columns:
        df['trade_date'] = pd.to_datetime(df['datetime']).dt.strftime('%Y%m%d')
    else:
        df['trade_date'] = pd.to_datetime(
            df.apply(lambda r: f"{int(r.get('year', 2020))}-{int(r.get('month', 1)):02d}-{int(r.get('day', 1)):02d}",
                     axis=1)).dt.strftime('%Y%m%d')

    # 统一字段名
    rename_map = {
        'open': 'open',
        'close': 'close',
        'high': 'high',
        'low': 'low',
        'vol': 'vol',
        'amount': 'amount',
    }
    df = df.rename(columns=rename_map)

    # 筛选日期范围
    df = df[df['trade_date'] >= start_date].copy()
    if end_date:
        df = df[df['trade_date'] <= str(end_date)].copy()
    df = df[['trade_date', 'open', 'close', 'high', 'low', 'vol', 'amount']].copy()
    df['code'] = tdx_code
    return df


def get_tdx_index_daily(tdx_code: str, market: int = 1,
                        start_date: str = '20200101',
                        end_date: Optional[str] = None,
                        max_bars: int = 2000):
    """
    从通达信服务器获取板块指数日线数据（使用连接池）
    tdx_code: 通达信代码（如 880301、8811xx）
    market: 1=沪市, 0=深市（板块指数用 1）
    start_date: 起始日期 YYYYMMDD
    end_date: 截止日期 YYYYMMDD（可选，None 表示不做上限过滤）
    max_bars: 最多获取的K线数量（默认2000，增量更新可设为200）
    """
    if not HAS_PYTDX or not HAS_PANDAS:
        return None
    return _retry_with_new_connection(
        _fetch_index_daily, tdx_code, market, start_date, end_date, max_bars,
        max_retries=3,
    )


# ============ 股票基础信息（照搬原项目 PytdxSource.get_stock_basics） ============

def _fetch_stock_basics(api):
    """内部函数：从指定连接获取股票基础信息（不获取流通股本，保持快速）"""
    all_stocks = []
    for market in [MARKET_SH, MARKET_SZ]:
        count = api.get_security_count(market)
        if not count or count <= 0:
            continue
        for start in range(0, min(count, 50000), 1000):
            items = api.get_security_list(market, start)
            if not items:
                continue
            for s in items:
                code = s.get('code', '')
                name = s.get('name', '')
                if code and name and len(code) == 6 and code.isdigit():
                    name = clean_stock_name(name)
                    all_stocks.append({
                        'stock_code': code,
                        'stock_name': name,
                        'market': market,
                        'list_date': '19900101',
                        'is_st': 'ST' in name,
                        'suspend': False,
                    })
    if not all_stocks:
        return None
    return pd.DataFrame(all_stocks)


def get_stock_basics():
    """获取股票基础信息（新版 pytdx：使用 get_security_list 遍历两市，使用连接池）"""
    if not HAS_PYTDX or not HAS_PANDAS:
        return None
    # 使用重试机制，超时自动切换IP
    return _retry_with_new_connection(_fetch_stock_basics, max_retries=3)


def is_available() -> bool:
    return HAS_PYTDX and HAS_PANDAS
