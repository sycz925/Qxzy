#!/usr/bin/env python3
"""设置页后端服务（照搬 YuQuant 上游 tag 1.0.0 的实际实现语义）

对应上游：
- app/server/api/factors.py：实体列表/启禁用/创建/DeepSeek 配置
- app/server/api/tdx_servers.py：通达信服务器增删改/设主/健康检查
- app/server/services/quotes_service.py：语录（存 system_config key='quotes'）
- app/server/services/system_config_repository.py：系统配置读写

所有数据走 db 层（SQLite），不改上游业务语义；未移植的功能（数据对比/个股诊断）
由调用方显示“暂不可用”，本模块不提供 mock 成功。
"""
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import uuid4

import db as db_module

logger = logging.getLogger(__name__)

# ===== 语录（照搬 quotes_service.py）=====
MAX_QUOTE_LEN = 150
QUOTE_TAGS = ('名言', '策略', '其他')
DEFAULT_TAG = '名言'
CONFIG_KEY = 'quotes'


class QuoteError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _config_get(key: str, default=None):
    rows = db_module.query('SELECT value FROM system_config WHERE key=?', (key,))
    if not rows or rows[0].get('value') is None:
        return default
    raw = rows[0]['value']
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        # 兼容历史版本以 str(bool) 写入的 'True'/'False'（上游 Mongo 原生 bool）
        if raw in ('True', 'False'):
            return raw == 'True'
        return raw


def _config_set(key: str, value):
    # system_config 无主键（上游无唯一索引），先删后插保证不累积重复行
    now = datetime.now().isoformat(timespec='seconds')
    val = (json.dumps(value, ensure_ascii=False)
           if isinstance(value, (list, dict, bool)) else str(value))
    db_module.execute('DELETE FROM system_config WHERE key=?', (key,))
    db_module.execute(
        'INSERT INTO system_config (key, value, update_time) VALUES (?,?,?)', (key, val, now))


def _normalize_tag(tag) -> str:
    t = (str(tag).strip() if tag is not None else '')
    if not t:
        return DEFAULT_TAG
    if t not in QUOTE_TAGS:
        raise QuoteError(f"标签只能是 {' / '.join(QUOTE_TAGS)}")
    return t


def _normalize_text(text: str) -> str:
    t = (text or '').strip()
    if not t:
        raise QuoteError('语录内容不能为空')
    if len(t) > MAX_QUOTE_LEN:
        raise QuoteError(f'语录不能超过 {MAX_QUOTE_LEN} 字（当前 {len(t)} 字）')
    return t


def _quote_load() -> List[Dict]:
    """读取语录列表（兼容旧数据：纯字符串或缺少字段的文档）。"""
    raw = _config_get(CONFIG_KEY, [])
    if not isinstance(raw, list):
        return []
    items = []
    for q in raw:
        if isinstance(q, dict) and q.get('text'):
            items.append({
                'id': q.get('id') or uuid4().hex[:12],
                'text': str(q.get('text')),
                'tag': q.get('tag') if q.get('tag') in QUOTE_TAGS else DEFAULT_TAG,
                'created_at': q.get('created_at') or '',
            })
        elif isinstance(q, str) and q.strip():
            items.append({'id': uuid4().hex[:12], 'text': q.strip(),
                          'tag': DEFAULT_TAG, 'created_at': ''})
    return items


def _quote_save(items):
    _config_set(CONFIG_KEY, items)


def quotes_list() -> Dict:
    return {'success': True, 'data': _quote_load()}


def quotes_add(text: str, tag=None) -> Dict:
    t = _normalize_text(text)
    tg = _normalize_tag(tag)
    items = _quote_load()
    if any(q['text'] == t for q in items):
        raise QuoteError('这条语录已经存在')
    items.append({'id': uuid4().hex[:12], 'text': t, 'tag': tg,
                  'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')})
    _quote_save(items)
    return {'success': True, 'data': items}


def quotes_update(quote_id: str, text: str, tag=None) -> Dict:
    t = _normalize_text(text)
    tg = _normalize_tag(tag)
    items = _quote_load()
    found = False
    for q in items:
        if q['id'] == quote_id:
            q['text'] = t
            q['tag'] = tg
            found = True
            break
    if not found:
        raise QuoteError('语录不存在')
    _quote_save(items)
    return {'success': True, 'data': items}


def quotes_delete(quote_id: str) -> Dict:
    items = _quote_load()
    new = [q for q in items if q['id'] != quote_id]
    if len(new) == len(items):
        raise QuoteError('语录不存在')
    _quote_save(new)
    return {'success': True, 'data': new}


# ===== DeepSeek 时间窗口配置（照搬 factors.py:831-854）=====
def deepseek_get() -> Dict:
    """GET /factors/config/deepseek-time-limit → {success, enabled, available, message}"""
    try:
        from deepseek_analyst import is_deepseek_available
        v = _config_get('deepseek_time_limit', True)
        available, msg = is_deepseek_available()
        return {'success': True, 'enabled': v, 'available': available, 'message': msg}
    except Exception as e:
        return {'success': True, 'enabled': True, 'available': False, 'message': str(e)}


def deepseek_set(enabled: bool) -> Dict:
    """POST /factors/config/deepseek-time-limit"""
    try:
        from deepseek_analyst import is_deepseek_available
        _config_set('deepseek_time_limit', bool(enabled))
        available, msg = is_deepseek_available()
        return {'success': True, 'enabled': bool(enabled), 'available': available, 'message': msg}
    except Exception as e:
        return {'success': False, 'message': str(e)}


# ===== 实体管理列表（照搬 factors.py 的 indices/sectors/stocks + etf）=====
def _rows(sql, params=None):
    return db_module.query(sql, params or ())


def _filter_mode_sql(filter_mode, alias: str = '') -> tuple:
    """照上游 filter_mode 语义：enabled=未禁用（含 NULL）、disabled=明确禁用。
    index_factory: is_disable False / True；stock_factory: $ne True / True。"""
    col = f'{alias}is_disable' if alias else 'is_disable'
    if filter_mode == 'enabled':
        return f'({col} IS NULL OR {col} != 1)', []
    if filter_mode == 'disabled':
        return f'{col} = 1', []
    return '', []


def _latest_daily_date(table: str):
    r = _rows(f'SELECT MAX(trade_date) AS d FROM {table}')
    return (r[0] or {}).get('d') if r else None


def _stage2_map(daily_table: str) -> Dict:
    """最新交易日 daily 表的 {代码: is_stage2}（照上游工厂按当日标记合并进列表项）。"""
    d = _latest_daily_date(daily_table)
    if not d:
        return {}
    rows = _rows(f'SELECT stock_code AS c, is_stage2 AS s FROM {daily_table} WHERE trade_date=?', [d])
    return {r['c']: bool(r['s']) for r in rows}


def list_indices(keyword: str = '', filter_mode: str = None) -> Dict:
    conds, args = [], []
    fm, fargs = _filter_mode_sql(filter_mode)
    if fm:
        conds.append(fm); args += fargs
    if keyword:
        conds.append('(code LIKE ? OR name LIKE ?)')
        args += [f'%{keyword}%', f'%{keyword}%']
    w = f' WHERE {" AND ".join(conds)}' if conds else ''
    rows = _rows('SELECT code, name, market, tdx_code, is_disable, pe_ttm, update_time '
                 f'FROM index_basics{w} ORDER BY code', args)
    return {'success': True, 'data': rows, 'total': len(rows)}


def list_stocks(keyword: str = '', page: int = 1, page_size: int = 50,
                filter_mode: str = None, stage2: str = None) -> Dict:
    conds, args = [], []
    fm, fargs = _filter_mode_sql(filter_mode)
    if fm:
        conds.append(fm); args += fargs
    if keyword:
        conds.append('(stock_code LIKE ? OR stock_name LIKE ?)')
        args += [f'%{keyword}%', f'%{keyword}%']
    w = f' WHERE {" AND ".join(conds)}' if conds else ''
    rows = _rows(f'SELECT * FROM stock_basics{w} ORDER BY stock_code', args)
    s2map = _stage2_map('stock_daily')
    for r in rows:
        r['is_stage2'] = s2map.get(r.get('stock_code'))
    if stage2 in ('yes', 'no'):
        rows = [r for r in rows
                if (r.get('is_stage2') is True) == (stage2 == 'yes')]
    total = len(rows)
    off = (page - 1) * page_size
    rows = rows[off:off + page_size]
    return {'success': True, 'data': rows, 'total': total}


def list_sectors(keyword: str = '', page: int = 1, page_size: int = 50,
                 filter_mode: str = None, stage2: str = None) -> Dict:
    conds, args = [], []
    fm, fargs = _filter_mode_sql(filter_mode)
    if fm:
        conds.append(fm); args += fargs
    if keyword:
        conds.append('(code LIKE ? OR name LIKE ?)')
        args += [f'%{keyword}%', f'%{keyword}%']
    w = f' WHERE {" AND ".join(conds)}' if conds else ''
    rows = _rows(f'SELECT * FROM sector_basics{w} ORDER BY code', args)
    s2map = _stage2_map('sector_daily')
    for r in rows:
        r['is_stage2'] = s2map.get(r.get('code'))
    if stage2 in ('yes', 'no'):
        rows = [r for r in rows
                if (r.get('is_stage2') is True) == (stage2 == 'yes')]
    total = len(rows)
    off = (page - 1) * page_size
    rows = rows[off:off + page_size]
    return {'success': True, 'data': rows, 'total': total}


def list_etfs(keyword: str = '') -> Dict:
    where, args = '', []
    if keyword:
        where = 'WHERE b.code LIKE ? OR b.name LIKE ?'
        args = [f'%{keyword}%', f'%{keyword}%']
    rows = _rows(
        'SELECT b.code, b.name, b.ene_backfilled, '
        '(SELECT COUNT(*) FROM etf_daily e WHERE e.stock_code=b.code) AS daily_count '
        f'FROM etf_basics b {where} ORDER BY b.code', args)
    return {'success': True, 'data': rows, 'total': len(rows)}


def search_indices(keyword: str) -> Dict:
    rows = _rows('SELECT code, name, tdx_code FROM index_basics '
                 'WHERE code LIKE ? OR name LIKE ? ORDER BY code LIMIT 50',
                 [f'%{keyword}%', f'%{keyword}%'])
    return {'success': True, 'data': rows}


# 启禁用字段映射（照搬 factors.py:461-489 update_disable_status）
_DISABLE_TABLES = {
    'index': ('index_basics', 'code'),
    'stock': ('stock_basics', 'stock_code'),
    'sector': ('sector_basics', 'code'),
    'etf': ('etf_basics', 'code'),
}


def update_disable(category: str, items: List[Dict]) -> Dict:
    if category not in _DISABLE_TABLES:
        raise ValueError(f'未知类别: {category}')
    table, keycol = _DISABLE_TABLES[category]
    n = 0
    for it in items:
        k = it.get(keycol) or it.get('code') or it.get('stock_code')
        flag = it.get('is_disable')
        if k is None or flag is None:
            continue
        db_module.execute(f'UPDATE {table} SET is_disable=? WHERE {keycol}=?',
                          (int(bool(flag)), k))
        n += 1
    return {'success': True, 'updated': n}


def create_item(category: str, item: Dict) -> Dict:
    """照搬 factors.py:490-536 create_item：按类别插入基础表（字段与默认值照上游）。"""
    if category not in _DISABLE_TABLES:
        raise ValueError(f'未知类别: {category}')
    code = (item.get('code') or '').strip()
    name = (item.get('name') or '').strip()
    tdx_code = (item.get('tdx_code') or '').strip()
    if not code or not name:
        raise ValueError('缺少必要参数')
    table, keycol = _DISABLE_TABLES[category]
    if _rows(f'SELECT 1 AS x FROM {table} WHERE {keycol}=?', [code]):
        return {'success': False, 'message': f'{category} {code} 已存在'}
    if category == 'index':
        doc = {'code': code, 'name': name, 'tdx_code': tdx_code or code, 'is_disable': 0}
    elif category == 'sector':
        doc = {'code': code, 'name': name, 'tdx_code': tdx_code or code,
               'stock_codes': '[]', 'is_disable': 0,
               'source': item.get('source') or '手动新增', 'stock_count': 0}
    elif category == 'stock':
        doc = {'stock_code': code, 'stock_name': name, 'is_disable': 0}
    else:  # etf
        if len(code) != 6 or not code.isdigit():
            raise ValueError('ETF 代码应为 6 位数字')
        doc = {'code': code, 'name': name}
    cols = [k for k in doc if k in _table_columns(table)]
    vals = [doc[c] for c in cols]
    ph = ','.join('?' * len(cols))
    db_module.execute(f'INSERT INTO {table} ({",".join(cols)}) VALUES ({ph})', vals)
    return {'success': True, 'message': f'已创建 {category} {code}'}


def _table_columns(table):
    return [r[1] for r in db_module.query(f'PRAGMA table_info({table})')]


def test_tdx(code: str) -> Dict:
    """照搬 etf.py::test_etf_tdx_data：新增 ETF 前验证代码能否从通达信取日线（不落库）。"""
    code = (code or '').strip()
    if len(code) != 6 or not code.isdigit():
        raise ValueError('ETF 代码应为 6 位数字')
    try:
        from datetime import datetime, timedelta
        import pytdx_source
        start = (datetime.now() - timedelta(days=30)).strftime('%Y%m%d')
        df = pytdx_source.get_stock_daily(code, start_date=start, max_bars=10)
        if df is None or df.empty:
            return {'success': False, 'message': f'通达信未获取到 {code} 的日线数据'}
        last = df.iloc[-1]
        trade_date = str(last.get('trade_date') or '')
        close = float(last.get('close') or 0)
        return {
            'success': True,
            'message': f'通达信获取成功：最近交易日 {trade_date} 收盘 {close:.4f}（共 {len(df)} 根）',
            'data': {
                'trade_date': trade_date,
                'close': close,
                'high': float(last.get('high') or 0),
                'low': float(last.get('low') or 0),
                'open': float(last.get('open') or 0),
                'bar_count': int(len(df)),
            },
        }
    except Exception as e:
        logger.warning(f'通达信测试 ETF {code} 失败: {e}')
        return {'success': False, 'message': f'通达信获取失败: {e}'}


# ===== 通达信服务器（照搬 tdx_servers.py）=====
def tdx_list() -> Dict:
    rows = _rows('SELECT host, port, name, is_primary, created_at FROM tdx_servers '
                 'ORDER BY is_primary DESC, name ASC')
    return {'success': True, 'data': rows}


def tdx_add(host: str, port: int = 7709, name: str = '') -> Dict:
    host = (host or '').strip()
    if not host:
        raise ValueError('host 不能为空')
    exists = _rows('SELECT 1 FROM tdx_servers WHERE host=? AND port=? LIMIT 1', (host, int(port)))
    if not exists:
        db_module.execute(
            'INSERT INTO tdx_servers (host, port, name, is_primary, created_at) VALUES (?,?,?,0,?)',
            (host, int(port), name or host, datetime.now().isoformat(timespec='seconds')))
    return tdx_list()


def tdx_remove(host: str, port: int = 7709) -> Dict:
    db_module.execute('DELETE FROM tdx_servers WHERE host=? AND port=?', (host, int(port)))
    return tdx_list()


def tdx_set_primary(host: str, port: int = 7709) -> Dict:
    db_module.execute('UPDATE tdx_servers SET is_primary=0')
    db_module.execute('UPDATE tdx_servers SET is_primary=1 WHERE host=? AND port=?', (host, int(port)))
    return tdx_list()


def tdx_health_check() -> Dict:
    """照搬 tdx_servers.py:105-156：单台测 连接→证券总数→拉K线(600183)。"""
    try:
        from pytdx.hq import TdxHq_API
    except ImportError:
        return {'success': False, 'message': 'pytdx 不可用'}
    import time as _time
    servers = _rows('SELECT host, port FROM tdx_servers ORDER BY is_primary DESC, name ASC')

    def _check_one(host: str, port: int) -> Dict:
        result = {'host': host, 'port': port, 'connect_ok': False,
                  'security_count': 0, 'bars_ok': False,
                  'latency_ms': None, 'error': ''}
        api = TdxHq_API()
        t0 = _time.time()
        try:
            if not api.connect(host, int(port), time_out=5):
                result['error'] = '连接失败'
                return result
            result['connect_ok'] = True
            result['security_count'] = api.get_security_count(1) or 0
            bars = api.get_security_bars(9, 1, '600183', 0, 3)
            result['bars_ok'] = bool(bars)
            result['latency_ms'] = int((_time.time() - t0) * 1000)
            if not bars:
                result['error'] = 'K线返回空（服务器在线但拉不到数据）'
        except Exception as e:
            result['error'] = str(e)[:100]
        finally:
            try:
                api.disconnect()
            except Exception:
                pass
        return result

    results = [_check_one(s['host'], s['port']) for s in servers]
    # 照上游排序：可拉K线 > 仅连接 > 失败，再按 host
    results.sort(key=lambda r: (not r['bars_ok'], not r['connect_ok'], r['host']))
    ok = sum(1 for r in results if r['bars_ok'])
    return {'success': True, 'data': results, 'ok_count': ok, 'total': len(results)}
