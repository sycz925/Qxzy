"""
重点关注列表 API 适配层

照搬上游 tag 1.0.0 app/server/api/watchlist.py（工作区实际文件，tag 未跟踪）的
路由处理逻辑，转为 Electron JSON-RPC 入口。HTTPException → calendar_repos.HTTPException
（保留 status_code/detail 语义；RPC 层统一转成 {'success': False, 'message': detail, ...}）。
"""
import logging
from typing import Optional, Dict

from calendar_repos import HTTPException
from watchlist_repository import get_watchlist_repo
from watchlist_alert import check_latest, get_alerts, delete_alerts, backfill_alerts
from stock_status_repository import get_stock_status_repo

logger = logging.getLogger(__name__)


def _err(detail: str, status: int = 400) -> Dict:
    return {'success': False, 'status_code': status, 'message': detail}


def get_watchlist(keyword: Optional[str] = None, sort_by: Optional[str] = None,
                  sort_order: str = 'desc', rps_red: Optional[str] = None,
                  tdx_status: Optional[str] = None) -> Dict:
    """获取重点关注列表（含最新行情）——照搬上游 get_watchlist"""
    repo = get_watchlist_repo()
    items = [dict(e) for e in (repo.resolve_entry(e) for e in repo.list_entries())]

    # 状态一律以落库的 stock_status_daily 为准（与 /stocks、/positions 同源）
    status_maps = {}
    for item in items:
        kind = item.get('type') or 'stock'
        if kind not in status_maps:
            try:
                status_maps[kind] = get_stock_status_repo().get_map(kind=kind)
            except Exception as e:  # noqa: BLE001
                logger.warning(f'[关注] 读取状态表失败 {kind}: {e}')
                status_maps[kind] = {}
        row = status_maps[kind].get(item.get('code'))
        if row:
            item['tdx_status'] = row.get('tdx_status') or item.get('tdx_status')

    # 搜索过滤
    if keyword:
        kw = keyword.lower()
        items = [i for i in items
                 if kw in str(i.get('code') or '').lower() or kw in str(i.get('name') or '').lower()]

    # RPS红筛选（阈值87，与 /etf 一致）
    if rps_red in ('one', 'two', 'three'):
        threshold = 87
        filtered = []
        for item in items:
            vals = [v for v in (item.get('rps_10'), item.get('rps_50'), item.get('rps_120')) if v is not None]
            red = sum(1 for v in vals if v > threshold)
            if (rps_red == 'one' and red >= 1) or (rps_red == 'two' and red >= 2) or (rps_red == 'three' and red >= 3):
                filtered.append(item)
        items = filtered

    # 通达信状态筛选（包含匹配：日红、周绿等）
    if tdx_status in ('红', '绿', '蓝'):
        items = [i for i in items if i.get('tdx_status') and tdx_status in i['tdx_status']]

    # 排序
    if sort_by == 'mark':
        marked = [i for i in items if (i.get('mark') or '').strip()]
        blank = [i for i in items if not (i.get('mark') or '').strip()]
        marked.sort(key=lambda x: (x.get('mark') or ''), reverse=(sort_order != 'asc'))
        items = marked + blank
    elif sort_by and sort_by in ('change_pct', 'chg_5d', 'chg_10d', 'chg_20d', 'chg_50d', 'chg_120d',
                                 'close', 'rps_10', 'rps_50', 'rps_120'):
        reverse = sort_order != 'asc'
        items.sort(key=lambda x: x.get(sort_by) or 0, reverse=reverse)

    return {'total': len(items), 'data': items}


def add_watchlist(code: str) -> Dict:
    """添加代码到重点关注（自动识别个股/ETF/板块）"""
    code = (code or '').strip()
    if not code:
        return _err('代码不能为空', 400)
    repo = get_watchlist_repo()
    typ = repo.find_type(code)
    if not typ:
        return _err('未找到该代码', 400)
    try:
        repo.add(code, typ)
    except Exception as e:  # noqa: BLE001 - DuplicateKeyError 来自 calendar_db
        if 'unique' in str(e).lower() or type(e).__name__ == 'DuplicateKeyError':
            return _err('已在列表中', 409)
        raise
    return {'success': True, 'code': code, 'type': typ}


def remove_watchlist(code: str) -> Dict:
    """从重点关注删除（同步清理该代码的均线预警记录）"""
    repo = get_watchlist_repo()
    if not repo.remove(code):
        return _err('不在列表中', 404)
    delete_alerts(code)
    return {'success': True, 'code': code}


def batch_set_watchlist_marks(items) -> Dict:
    """批量给重点关注打标记（照搬上游批量标记）"""
    repo = get_watchlist_repo()
    existing = {e['code'] for e in repo.list_entries()}
    pairs, skipped = [], []
    for item in (items or []):
        code = str((item or {}).get('code') or '').strip()
        mark = str((item or {}).get('mark') or '').strip()[:12]
        if not code or not mark:
            skipped.append({'code': code, 'reason': '空标记'})
        elif code not in existing:
            skipped.append({'code': code, 'reason': '不在关注列表'})
        else:
            pairs.append((code, mark))
    updated = repo.bulk_set_marks(pairs)
    return {'success': True, 'updated': updated, 'skipped': skipped, 'total': len(items or [])}


def set_watchlist_mark(code: str, mark: str) -> Dict:
    """设置/清除自定义标记（≤12 字，空串＝清除）"""
    mark = (mark or '').strip()
    if len(mark) > 12:
        return _err('标记最多 12 个字', 400)
    if not get_watchlist_repo().set_mark(code, mark):
        return _err('不在列表中', 404)
    return {'success': True, 'code': code, 'mark': mark or None}


def trigger_alerts_check() -> Dict:
    """扫描关注列表最新交易日，生成均线预警记录"""
    return check_latest()


def trigger_alerts_backfill(days: int = 20) -> Dict:
    """回补最近 N 个交易日的关注预警（幂等）"""
    if days < 1 or days > 120:
        return _err(f'回补交易日数量需在 1-120 之间，收到 {days}', 400)
    return backfill_alerts(max_dates=days)


def list_alerts(start_date: Optional[str] = None, end_date: Optional[str] = None,
                page: int = 1, page_size: int = 50, category: Optional[str] = None) -> Dict:
    """分页查询关注列表预警记录"""
    if category and category not in ('red', 'green', 'ene', 'ma'):
        return _err(f'未知的筛选分类: {category}', 400)
    return get_alerts(start_date, end_date, page, page_size, category)


# ============ JSON-RPC 入口（与 src/api/watchlistApi.ts 方法名一致）============
def rpc_get_list(p):
    return get_watchlist(p.get('keyword'), p.get('sort_by'), p.get('sort_order') or 'desc',
                        p.get('rps_red'), p.get('tdx_status'))


def rpc_add(p):
    return add_watchlist(p.get('code'))


def rpc_remove(p):
    return remove_watchlist(p.get('code'))


def rpc_set_mark(p):
    return set_watchlist_mark(p.get('code'), p.get('mark'))


def rpc_batch_set_marks(p):
    return batch_set_watchlist_marks(p.get('items'))


def rpc_check_alerts(p):
    return trigger_alerts_check()


def rpc_backfill_alerts(p):
    return trigger_alerts_backfill(int(p.get('days') or 20))


def rpc_get_alerts(p):
    return list_alerts(p.get('start_date'), p.get('end_date'),
                       int(p.get('page') or 1), int(p.get('page_size') or 50), p.get('category') or None)
