"""
data_manager.py — 六步更新管线核心方法子集（桌面端 1:1 移植）

来源：上游 YuQuant tag 1.0.1 app/data/manager.py（1595 行）
     辅助查询语义取自同 tag app/data/db.py（get_collection / get_daily_data /
     get_xdxr_fingerprint / set_xdxr_fingerprint / get_stock_sync_start_date 等）

适配（仅限 import / MongoDB→SQLite / 数据源接入；业务语义、字段、口径 1:1 不变）：
  app.data.db.*                               → calendar_db.get_db + 本文件 db helper
  pymongo.UpdateOne                           → calendar_db.UpdateOne
  app.data.window_reader.parallel_range_find  → _parallel_range_find（SQLite 单次等价读，结果集一致）
  sources.pytdx_source.PyTdXSource            → pytdx_source 模块 + _PytdxSourceAdapter（单源策略）
  app.task_manager.get_task_manager           → calendar_repos.get_task_manager
  app.engine.factor_engine.FactorEngine       → factor_engine.FactorEngine（复用 port-rps-engine 成果）

差异登记（待同步；未迁移功能明确抛错，禁止 mock 成功）：
  - pytdx_source 尚无 _fetch_xdxr_events / xdxr_fingerprint：除权指纹与重拉语义属
    「正确性不可降级」，调用时抛 NotImplementedError，不伪造成功。
  - pytdx_source 尚无 load_tdx_sector_map（本地 tdxzs.cfg 名称表）：板块基础补充
    调用时抛 NotImplementedError。
  - 桌面仅 PyTdX 单源，与上游「单源策略：只用 PyTdX」一致；AkShare/BaoStock/
    yfinance 源未移植，且不参与日线同步。
"""
import logging
import socket
import threading
import time
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Callable
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd

from calendar_db import get_db, UpdateOne
from data_maintenance import bulk_upsert_daily_data
from holidays import is_workday, filter_workdays
from calendar_repos import get_task_manager
from factor_engine import FactorEngine
import pytdx_source as _pytdx
from pytdx_source import MARKET_SH, MARKET_SZ

logger = logging.getLogger(__name__)

# 北京时间时区
BJ_TZ = ZoneInfo('Asia/Shanghai')

# 时间窗口常量（分钟数，从 00:00 起算）
LUNCH_START = 11 * 60 + 30   # 11:30 盘中同步开放
LUNCH_END = 13 * 60          # 13:00 盘中同步关闭
AFTER_MARKET_START = 15 * 60 + 30  # 15:30 盘后同步开放（留30分钟缓冲，等交易所清算）

# ==================== 数据源并发与超时保护 ====================
MAX_SOURCE_CONCURRENCY = 24
_SOURCE_SEMAPHORE = threading.BoundedSemaphore(MAX_SOURCE_CONCURRENCY)
_SOCKET_TIMEOUT = 30

# 数据源熔断：连续失败达到阈值后暂停该源一段时间
BREAKER_FAIL_THRESHOLD = 10
BREAKER_COOLDOWN_SECONDS = 120

# xdxr 除权指纹缓存（进程生命周期内，按日期隔离）
_XDXR_FINGERPRINT_CACHE: Dict[str, Dict[str, Optional[str]]] = {}

# xdxr 算法入口适配：桌面 pytdx_source 待同步（None 时明确抛错，不伪造）
try:
    from pytdx_source import _fetch_xdxr_events as _xdxr_fetch
    from pytdx_source import xdxr_fingerprint as _xdxr_fingerprint
    _XDXR_SOURCE_READY = True
except ImportError:
    _xdxr_fetch = None
    _xdxr_fingerprint = None
    _XDXR_SOURCE_READY = False


class _SourceBreaker:
    """数据源熔断器：连续失败 N 次后暂停该源 cooldown 秒"""

    def __init__(self):
        self._failures: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}
        self._lock = threading.Lock()

    def record_failure(self, source_name: str) -> bool:
        """记录一次失败，返回是否触发熔断"""
        with self._lock:
            count = self._failures.get(source_name, 0) + 1
            self._failures[source_name] = count
            if count >= BREAKER_FAIL_THRESHOLD:
                self._open_until[source_name] = time.time() + BREAKER_COOLDOWN_SECONDS
                self._failures[source_name] = 0
                logger.warning(f"数据源 {source_name} 连续失败 {count} 次，熔断 {BREAKER_COOLDOWN_SECONDS}s")
                return True
            return False

    def record_success(self, source_name: str):
        with self._lock:
            self._failures[source_name] = 0
            self._open_until.pop(source_name, None)

    def is_open(self, source_name: str) -> bool:
        """是否处于熔断打开状态（应跳过该源）"""
        with self._lock:
            until = self._open_until.get(source_name)
            if until is None:
                return False
            if time.time() >= until:
                self._open_until.pop(source_name, None)
                return False
            return True


_SOURCE_BREAKER = _SourceBreaker()

# 当日无数据股票缓存（date -> set[stock_code]）
_NO_DATA_CACHE: Dict[str, set] = {}


# ==================== app.data.db → calendar_db 适配（保持上游函数语义） ====================

# 照搬上游 app/data/db.py:24-29 COLLECTION_MAP（data_type 简写 → 实际集合名）
COLLECTION_MAP = {
    'stock': 'stock_daily',
    'sector': 'sector_daily',
    'index': 'index_daily',
    'etf': 'etf_daily',
}


def get_collection(data_type: str):
    """上游 app.data.db.get_collection(data_type) → calendar_db 集合入口

    照搬上游 :44-49：data_type 是简写（stock/sector/index/etf），经 COLLECTION_MAP
    映射到实际集合名；未知类型抛 ValueError('未知数据类型: X')。桌面此前直接
    get_db()[data_type]，导致 orchestrator 传 'index' 时查表 'index' 报「未知列 index.trade_date」。
    """
    coll_name = COLLECTION_MAP.get(data_type)
    if not coll_name:
        raise ValueError(f'未知数据类型: {data_type}')
    return get_db()[coll_name]


def _parallel_range_find(coll, query, projection, start_date=None, end_date=None):
    """上游 window_reader.parallel_range_find 的 SQLite 等价读。

    上游各分段日期区间不重叠，文档集合与单次 find 完全一致；桌面 SQLite 单库
    顺序读即得相同结果集，仅去掉并发性能优化，不改变任何字段、口径或顺序语义。
    """
    _ = (start_date, end_date)  # query 已含日期范围，参数仅为保持上游调用签名
    return list(coll.find(query, projection))


def _db_get_xdxr_fingerprint(stock_code: str) -> Optional[str]:
    """照搬 app/data/db.py:241 get_xdxr_fingerprint"""
    doc = get_db()['stock_xdxr'].find_one(
        {'stock_code': stock_code},
        {'_id': 0, 'fingerprint': 1}
    )
    if not doc:
        return None
    return doc.get('fingerprint')


def _db_set_xdxr_fingerprint(stock_code: str, fingerprint: Optional[str]) -> None:
    """照搬 app/data/db.py:257 set_xdxr_fingerprint"""
    try:
        get_db()['stock_xdxr'].update_one(
            {'stock_code': stock_code},
            {'$set': {
                'stock_code': stock_code,
                'fingerprint': fingerprint,
                'update_time': datetime.utcnow(),
            }},
            upsert=True
        )
    except Exception as e:
        logger.error(f"记录xdxr指纹失败 {stock_code}: {e}")


def _db_get_daily_data(stock_code: str, start_date: Optional[str] = None,
                       end_date: Optional[str] = None,
                       data_type: str = 'stock') -> pd.DataFrame:
    """照搬 app/data/db.py:450 get_daily_data（trade_date 索引 + 升序）"""
    coll = get_collection(data_type)
    query: Dict = {'stock_code': stock_code}
    if start_date:
        query['trade_date'] = {'$gte': start_date}
    if end_date:
        if 'trade_date' in query:
            query['trade_date']['$lte'] = end_date
        else:
            query['trade_date'] = {'$lte': end_date}
    cursor = coll.find(query, {'_id': 0}).sort('trade_date', 1)
    df = pd.DataFrame(list(cursor))
    if not df.empty:
        df = df.set_index('trade_date').sort_index()
    return df


def _db_get_sync_start_date(data_type: str, code: str) -> Optional[str]:
    """照搬 app/data/db.py:487 _get_sync_start_date"""
    coll = get_collection(data_type)
    latest = coll.find_one(
        {'stock_code': code},
        sort=[('trade_date', -1)],
        projection={'trade_date': 1, 'is_final': 1, '_id': 0}
    )
    if not latest:
        return None
    latest_date = latest['trade_date']
    is_final = latest.get('is_final', False)
    if is_final:
        try:
            return (datetime.strptime(latest_date, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
        except Exception:
            return None
    return latest_date


def _db_get_stock_sync_start_date(stock_code: str) -> Optional[str]:
    return _db_get_sync_start_date('stock', stock_code)


def _db_get_stock_basics(stock_code: Optional[str] = None) -> pd.DataFrame:
    """照搬 app/data/db.py:227 get_stock_basics"""
    query = {}
    if stock_code:
        query['stock_code'] = stock_code
    return pd.DataFrame(list(get_db()['stock_basics'].find(query, {'_id': 0})))


def _db_get_etf_basics(code: Optional[str] = None) -> pd.DataFrame:
    """照搬 app/data/db.py:641 get_etf_basics"""
    query = {}
    if code:
        query['code'] = code
    return pd.DataFrame(list(get_db()['etf_basics'].find(query, {'_id': 0})))


def _db_get_index_basics(code: Optional[str] = None) -> pd.DataFrame:
    """照搬 app/data/db.py:674 get_index_basics"""
    query = {}
    if code:
        query['code'] = code
    return pd.DataFrame(list(get_db()['index_basics'].find(query, {'_id': 0})))


class _PytdxSourceAdapter:
    """桌面 pytdx_source（函数式模块）→ 上游 PyTdXSource 对象接口薄适配。

    只做调用转发；日线/板块数据仍由 pytdx_source 内既有前复权逻辑产出，
    不在这里重复实现任何数据源算法。

    批量预取缓存（方案 A，语义等价加速）：
      一键更新/数据恢复的逐日循环对每个 (code, day) 调 get_daily_data，
      而 get_stock_daily 每次拉一个前复权窗口（最多 800×N 根）只为取一天。
      prefetch() 一次拉 [min(dates), max(dates)] 窗口并缓存，逐日调用按
      trade_date 切片返回——失败率/跳过/进度判定逻辑完全不变。

      等价性：批量查询用最早日期算 max_bars（窗口最大），前复权因子只由
      事件日之后的 bar 决定；两个窗口都覆盖到今天，故窗口内共同日期的
      前复权值一致。缓存未命中（预取失败/非单日查询）自动回退网络路径。
    """

    def __init__(self):
        self._prefetch_cache: Dict[str, object] = {}
        self._prefetch_dates = set()
        self._prefetch_lock = threading.Lock()

    def clear_prefetch(self):
        """清空预取缓存（每次同步步骤开始/结束调用，避免跨任务污染）"""
        with self._prefetch_lock:
            self._prefetch_cache = {}
            self._prefetch_dates = set()

    def prefetch(self, codes, dates, max_workers: int = 16, progress_cb: Callable = None):
        """批量预取 [min(dates), max(dates)] 日线到内存缓存。

        每个 code 只发一次网络请求（而非每个 date 一次），用线程池并发。
        预取失败或某日无数据的 code 不入缓存，逐日查询自动回退网络路径，
        行为与优化前完全一致（best-effort 加速，不改变正确性）。
        """
        codes = list(codes)
        dates = sorted(set(str(d) for d in dates))
        if not codes or not dates:
            return
        start, end = dates[0], dates[-1]
        with self._prefetch_lock:
            self._prefetch_cache = {}
            self._prefetch_dates = set(dates)

        def _one(code):
            try:
                with _SOURCE_SEMAPHORE:
                    old_timeout = socket.getdefaulttimeout()
                    socket.setdefaulttimeout(_SOCKET_TIMEOUT)
                    try:
                        df = _pytdx.get_stock_daily(code, start, end)
                    finally:
                        socket.setdefaulttimeout(old_timeout)
                return code, df
            except Exception as e:
                logger.warning(f"批量预取 {code} 异常: {e}")
                return code, None

        done = 0
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_one, c) for c in codes]
            for fut in as_completed(futures):
                code, df = fut.result()
                if df is not None and not getattr(df, 'empty', True):
                    with self._prefetch_lock:
                        self._prefetch_cache[code] = df
                done += 1
                if progress_cb:
                    progress_cb(done, len(codes))
        logger.info(f"批量预取完成: {len(codes)} 只 × {len(dates)} 天 → "
                    f"{len(self._prefetch_cache)} 只命中缓存 ({start}~{end})")

    def get_daily_data(self, code: str, start_date: str, end_date: str):
        # 命中预取缓存：仅单日查询（sd==ed）且该日在缓存范围内
        if (start_date and start_date == end_date
                and start_date in self._prefetch_dates):
            with self._prefetch_lock:
                cached = self._prefetch_cache.get(code)
            if cached is not None:
                sub = cached[cached['trade_date'] == start_date]
                return sub, 'pytdx'
        df = _pytdx.get_stock_daily(code, start_date, end_date)
        return df, ('pytdx' if df is not None else None)

    def get_etf_daily(self, code: str, start_date: str, end_date: str):
        df = _pytdx.get_etf_daily(code, start_date, end_date)
        return df, ('pytdx' if df is not None else None)

    def get_tdx_index_daily(self, tdx_code: str, market: int = 1,
                            start_date: str = '20200101', end_date=None,
                            max_bars: int = 2000):
        return _pytdx.get_tdx_index_daily(
            tdx_code, market=market, start_date=start_date,
            end_date=end_date, max_bars=max_bars)

    def get_concept_blocks(self):
        return _pytdx.get_concept_blocks()

    def get_style_blocks(self):
        return _pytdx.get_style_blocks()

    def get_stock_basics(self):
        return _pytdx.get_stock_basics()

    def load_tdx_sector_map(self, cache_dir: Optional[str] = None):
        raise NotImplementedError(
            '待同步：桌面 pytdx_source 缺少 load_tdx_sector_map（本地 tdxzs.cfg 名称表）；'
            '板块基础信息补充不可用，未实现前不伪造成功')


class DataManager:
    def __init__(self):
        # 上游按优先级 PyTdX > AkShare > BaoStock > yfinance 初始化四个源；
        # 桌面端按上游「单源策略：只用 PyTdX」仅接入 PyTdX（其余源桌面不存在，
        # 且不参与任何日线同步）。差异已在文件头与交付报告登记。
        self.pytdx = _PytdxSourceAdapter()

    @staticmethod
    def _now_bj() -> datetime:
        """获取当前北京时间"""
        return datetime.now(BJ_TZ)

    @staticmethod
    def _time_minutes() -> int:
        """获取当前北京时间的分钟数（从 00:00 起算）"""
        now = datetime.now(BJ_TZ)
        return now.hour * 60 + now.minute

    @staticmethod
    def _today_str() -> str:
        """获取当前北京时间的今天日期字符串 YYYYMMDD"""
        return datetime.now(BJ_TZ).strftime('%Y%m%d')

    @staticmethod
    def _should_full_reload(stored_fp: Optional[str], current_fp: Optional[str]) -> bool:
        """判断是否需要触发该股全量重拉

        语义（指纹约定：None=从未记录/拉取失败/无事件，''=无事件，其他=事件指纹）：
        - stored_fp is None（从未记录）→ 不重拉（首次同步本身就是全量回溯）
        - 归一化后相等（None 与 '' 视为「无除权事件」）→ 不重拉
        - 其他情况（确有事件变化）→ 触发全量重拉
        """
        if stored_fp is None or current_fp is None:
            return False
        # '' 与 None 都表示「无除权事件」，不应互相判定为漂移
        return (stored_fp or '') != (current_fp or '')

    def _sync_code_history(self, code: str, asset_type: str,
                           start_date: str, end_date: str) -> int:
        """拉取并写入单个标的在 [start_date, end_date] 的日线，返回写入条数

        与 sync_etf_daily 的区别：那个只按「单日」补最新交易日，
        持仓补齐需要一次性拿到足够长的历史（ATR 14 + MTR 20 需要连续 K 线）。
        """
        if start_date and end_date and start_date > end_date:
            return 0
        df, source = None, ''
        try:
            df, source = self.pytdx.get_daily_data(code, start_date, end_date)
        except Exception as e:
            logger.warning(f"{code} 日线拉取异常(pytdx): {e}")
        if df is None or getattr(df, 'empty', True):
            logger.warning(f"{code} 日线拉取无数据 ({start_date}~{end_date})")
            return 0
        records = df.to_dict('records')
        records = [r for r in records
                   if start_date <= str(r.get('trade_date', '')) <= end_date]
        if not records:
            return 0
        bulk_upsert_daily_data(code, records, source or 'pytdx', data_type=asset_type)
        logger.info(f"{code}({asset_type}) 日线补齐 {len(records)} 条 ({start_date}~{end_date}, {source})")
        return len(records)

    def sync_codes_daily(self, codes: List[str], asset_type: str = 'stock',
                         end_date: Optional[str] = None, full: bool = False,
                         history_days: int = 3650) -> dict:
        """按需补齐少量标的的日线基础数据（持仓「刷新监控」前调用）

        Args:
            codes: 标的代码列表
            asset_type: 'stock' | 'etf'
            end_date: 截止日期，默认今天
            full: True=从 history_days 天前拉全量（标的无任何历史时使用）；
                  False=从该标的已有最新日的次日增量拉取
            history_days: full=True 时回溯的自然日数
        Returns:
            {'synced': [...], 'skipped': [...], 'failed': [...], 'rows': {code: n}}
        """
        result = {'synced': [], 'skipped': [], 'failed': [], 'rows': {}}
        ordered = [c for c in dict.fromkeys(codes or []) if c]
        if not ordered:
            return result

        today = self._today_str()
        if end_date:
            end = end_date
        else:
            ref = get_collection(asset_type).find_one(
                {'close': {'$gt': 0}}, sort=[('trade_date', -1)],
                projection={'trade_date': 1, '_id': 0})
            end = min(today, ref['trade_date']) if ref else today
        deep_start = (datetime.now(BJ_TZ) - timedelta(days=history_days)).strftime('%Y%m%d')

        name_map: dict = {}
        if asset_type != 'etf':
            try:
                df = self.get_stock_list()
                if not df.empty:
                    name_map = dict(zip(df['stock_code'], df['stock_name']))
            except Exception:
                name_map = {}

        for code in ordered:
            try:
                if asset_type == 'etf':
                    start = deep_start
                    if not full:
                        latest = _db_get_daily_data(code, data_type='etf')
                        if latest is not None and not latest.empty:
                            last = str(latest.index[-1])
                            if last >= end:
                                result['skipped'].append(code)
                                continue
                            start = (datetime.strptime(last, '%Y%m%d')
                                     + timedelta(days=1)).strftime('%Y%m%d')
                    rows = self._sync_code_history(code, 'etf', start, end)
                else:
                    start = _db_get_stock_sync_start_date(code)
                    if full or start is None:
                        rows = 1 if self._full_reload_stock(code, end) else 0
                    elif start > end:
                        result['skipped'].append(code)
                        continue
                    else:
                        r = self._sync_single_stock(code, name_map.get(code, code), start, end)
                        if r.get('status') == 'skipped':
                            result['skipped'].append(code)
                            continue
                        rows = 1 if r.get('status') == 'success' else 0

                if rows:
                    result['synced'].append(code)
                    result['rows'][code] = rows
                else:
                    result['failed'].append(code)
            except Exception as e:  # noqa: BLE001 单只失败不影响其它
                logger.warning(f"{code} 日线补齐失败: {e}")
                result['failed'].append(code)

        if result['synced']:
            logger.info(f"[持仓补齐] {asset_type} 补齐 {len(result['synced'])} 只: {result['synced']}")
        return result

    def sync_etf_daily(self, etf_codes: List[str] = None, max_workers: int = 16,
                       task_id: str = None, progress_callback: Callable = None,
                       dates: List[str] = None) -> dict:
        """同步ETF日线数据 — 逐日检查，跳过已同步日期（与一键更新个股同步逻辑一致）

        :param dates: 指定要处理的交易日列表（数据恢复/一键更新传入）；None 时内部回溯最近 10 个交易日
        """
        db = get_db()
        tm = get_task_manager() if task_id else None

        df = _db_get_etf_basics()
        if df.empty:
            return {'total': 0, 'success': 0, 'fail': 0, 'skipped': 0}

        if etf_codes is not None:
            df = df[df['code'].isin(etf_codes)]

        etf_list = df.to_dict('records')
        total = len(etf_list)
        today = self._today_str()

        if dates is not None:
            dates_to_check = [d for d in sorted(set(dates)) if is_workday(d)]
        else:
            latest_doc = db['stock_daily'].find_one(
                {'close': {'$gt': 0}},
                sort=[('trade_date', -1)],
                projection={'trade_date': 1, '_id': 0}
            )
            latest_trade = latest_doc['trade_date'] if latest_doc else today
            dates_to_check = []
            if is_workday(today) and today > latest_trade:
                dates_to_check.append(today)
            day = latest_trade
            for _ in range(10):
                if is_workday(day):
                    dates_to_check.append(day)
                day = (datetime.strptime(day, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')

        dates_to_sync = []
        for date in dates_to_check:
            if not self._is_etf_synced_for_date(date, total):
                dates_to_sync.append(date)
            else:
                logger.info(f"[ETF同步] 日期 {date} 已有数据，跳过")

        if not dates_to_sync:
            logger.info(f"[ETF同步] 所有日期数据已存在，跳过")
            return {'total': total, 'success': 0, 'fail': 0, 'skipped': total}

        logger.info(f"[ETF同步] 需要同步 {len(dates_to_sync)} 个日期: {dates_to_sync}")

        success = 0
        fail = 0
        days_synced = 0

        for date in dates_to_sync:
            days_synced += 1
            logger.info(f"[ETF同步] 同步日期 {date}")

            if progress_callback:
                progress_callback(0, total, f"同步 {date}...")
            elif tm and task_id:
                tm.update_task_progress(task_id, current_stock=date,
                                        current_stock_name=f"同步 {date}...",
                                        total_count=total, completed_count=0)

            day_success = 0
            day_fail = 0

            # AkShare ETF 请求限流（上游保留；单源策略下当前不用，照搬口径）
            _etf_akshare_sem = threading.BoundedSemaphore(3)

            def _sync_one(etf: dict) -> bool:
                code = etf['code']
                # 单源策略：只用 PyTdX（与个股一致，保证复权口径统一）
                sources = [
                    (self.pytdx, 'PyTdX'),
                ]
                for source_obj, source_name in sources:
                    try:
                        if source_name == 'PyTdX':
                            df_data, src = source_obj.get_daily_data(code, date, date)
                        elif source_name == 'AkShare':
                            with _etf_akshare_sem:
                                df_data, src = source_obj.get_etf_daily(code, date, date)
                        else:
                            df_data, src = source_obj.get_daily_data(code, date, date)
                        if df_data is not None and not df_data.empty:
                            records = df_data.to_dict('records')
                            # 前复权由数据源完成：PyTdX get_stock_daily 内置 xdxr 前复权
                            bulk_upsert_daily_data(code, records, src, 'etf')
                            return True
                    except Exception as e:
                        logger.warning(f"ETF {code} {source_name} 同步失败: {e}")
                return False

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {executor.submit(_sync_one, etf): etf for etf in etf_list}
                for future in as_completed(futures):
                    if future.result():
                        day_success += 1
                    else:
                        day_fail += 1

                    done = day_success + day_fail
                    if done % 50 == 0 or done == total:
                        if progress_callback:
                            progress_callback(done, total, f"同步 {date}")
                        elif tm and task_id:
                            tm.update_task_progress(task_id, current_stock=date,
                                                    current_stock_name=f"同步 {date}",
                                                    total_count=total, completed_count=done)

            success += day_success
            fail += day_fail
            logger.info(f"[ETF同步] {date} 完成: 成功{day_success} 失败{day_fail}")

            if total > 0 and day_fail / total > 0.5:
                logger.error(f"[ETF同步] {date} 失败率 {day_fail/total:.1%} 超过阈值，停止执行")
                break

        logger.info(f"ETF日线同步完成: {days_synced}天, 成功{success}, 失败{fail}")

        # RPS 计算由调用方（_run_etf_sync Step2）负责，此处不重复计算
        return {'total': total, 'success': success, 'fail': fail, 'skipped': total * days_synced - success}

    def _is_etf_synced_for_date(self, target_date: str, expected_count: int = 0) -> bool:
        """
        检查指定日期的ETF数据是否已同步（与一键更新 _is_data_synced_for_date 逻辑一致）
        盘中（15:30前）：30分钟缓存，需要重新同步
        盘后（15:30后）：is_final=True 才跳过
        """
        db = get_db()
        now = datetime.now(BJ_TZ)
        today_str = now.strftime('%Y%m%d')

        if target_date != today_str:
            count = db['etf_daily'].count_documents({'trade_date': target_date, 'is_final': True})
            if expected_count > 0:
                return count >= expected_count
            return count > 0

        is_market_closed = now.hour > 15 or (now.hour == 15 and now.minute >= 30)

        if is_market_closed:
            count = db['etf_daily'].count_documents({'trade_date': target_date, 'is_final': True})
            if expected_count > 0:
                return count >= expected_count
            return count > 0
        else:
            latest = db['etf_daily'].find_one(
                {'trade_date': target_date},
                sort=[('update_time', -1)],
                projection={'update_time': 1, '_id': 0}
            )
            if not latest:
                return False

            update_time = latest.get('update_time')
            if not update_time:
                return False

            if isinstance(update_time, str):
                update_time = datetime.fromisoformat(update_time.replace('Z', '+00:00'))

            if update_time.tzinfo is None:
                from datetime import timezone
                update_time = update_time.replace(tzinfo=timezone.utc)

            if (now - update_time) > timedelta(minutes=30):
                return False

            if expected_count > 0:
                count = db['etf_daily'].count_documents({'trade_date': target_date})
                if count < expected_count:
                    return False

            return True

    def _get_xdxr_fingerprint(self, stock_code: str) -> Optional[str]:
        """获取个股当前 xdxr 除权事件指纹（带日内缓存）

        约定：None=拉取失败/无事件（与 db 中 None 语义一致），
        实际指纹字符串=有事件。缓存按日期隔离，当日重复调用零开销。

        差异：桌面 pytdx_source 尚无 _fetch_xdxr_events / xdxr_fingerprint，
        未同步前明确抛 NotImplementedError（不 mock、不伪造成功）。
        """
        if not _XDXR_SOURCE_READY:
            raise NotImplementedError(
                '待同步：桌面 pytdx_source 缺少 _fetch_xdxr_events / xdxr_fingerprint；'
                '除权指纹与全量重拉属正确性不可降级，未同步前不可用')

        today = self._today_str()
        cache = _XDXR_FINGERPRINT_CACHE.setdefault(today, {})
        if stock_code in cache:
            return cache[stock_code]

        fp = None
        try:
            xdxr = _xdxr_fetch(
                MARKET_SH if stock_code.startswith(('5', '6', '8', '9')) else MARKET_SZ,
                stock_code
            )
            fp = _xdxr_fingerprint(xdxr) if xdxr else ''
        except Exception as e:
            logger.warning(f"获取 {stock_code} xdxr 指纹失败: {e}")
            fp = None

        cache[stock_code] = fp
        return fp

    def _full_reload_stock(self, stock_code: str, end_date: str) -> bool:
        """除权基准变化后全量重拉该股历史并覆盖写入

        前复权基准基于最新 xdxr 事件，新除权会令全部历史价格等比缩放。
        个股同步默认增量（只写目标日），历史 is_final 记录不会随新除权
        重算，导致除权日前后价格断裂。此处拉全量历史覆盖，修复漂移。
        """
        start_date = (datetime.now(BJ_TZ) - timedelta(days=3650)).strftime('%Y%m%d')
        try:
            df, source = self.pytdx.get_daily_data(stock_code, start_date, end_date)
        except Exception as e:
            logger.warning(f"{stock_code} 全量重拉数据源异常: {e}")
            return False
        if df is None or (hasattr(df, 'empty') and df.empty):
            logger.warning(f"{stock_code} 全量重拉无数据，跳过")
            return False

        records = df.to_dict('records')
        bulk_upsert_daily_data(stock_code, records, source or 'pytdx')
        logger.info(f"{stock_code} 除权基准变化，全量重拉 {len(records)} 条 ({start_date}~{end_date})")
        return True

    def _sync_single_stock(self, stock_code: str, stock_name: str, start_date: str, end_date: str, force: bool = False) -> Dict:
        """同步单只股票数据（线程池内调用，不更新任务状态）
        数据源：仅 PyTdX（单源策略，保证复权口径一致；备源会引入口径断层）
        :param force: True 时跳过 latest_date >= end_date 检查，强制同步指定日期
        """
        result = {
            'stock_code': stock_code,
            'stock_name': stock_name,
            'status': 'pending',
            'source': '',
            'error': None
        }

        if start_date and end_date and start_date > end_date:
            result['status'] = 'skipped'
            return result

        stock_coll = get_collection('stock')

        # 一次查询：获取该股票最新交易日数据（含 is_final）
        latest = stock_coll.find_one(
            {'stock_code': stock_code, 'close': {'$gt': 0}},
            sort=[('trade_date', -1)],
            projection={'trade_date': 1, 'is_final': 1, '_id': 0}
        )
        if latest:
            latest_date = latest['trade_date']

            if latest_date >= end_date and not force:
                target_exists = stock_coll.find_one(
                    {'stock_code': stock_code, 'trade_date': end_date,
                     'close': {'$gt': 0}, 'is_final': True},
                    {'_id': 1}
                )
                if target_exists:
                    t = self._time_minutes()
                    if t >= AFTER_MARKET_START:
                        if latest.get('is_final'):
                            result['status'] = 'skipped'
                            result['error'] = f'{end_date} 已有数据'
                            return result
                    else:
                        result['status'] = 'skipped'
                        result['error'] = f'{end_date} 已有数据'
                        return result
                else:
                    logger.info(f"{stock_code} {stock_name} 缺 {end_date}（最新为 {latest_date}），补该日")

            if latest_date < end_date:
                try:
                    workdays = filter_workdays(latest_date, end_date)
                    suspend_days = len(workdays) - 1
                    if suspend_days >= 3:
                        result['status'] = 'skipped'
                        result['error'] = f'停牌中（最后交易日{latest_date}，已停牌{suspend_days}个交易日）'
                        return result
                except Exception:
                    pass

        # 数据源瀑布：daemon 线程 + join(timeout) + 全局信号量防线程爆炸
        sources = [
            (self.pytdx, 'PyTdX'),
        ]
        failure_reasons = []

        no_data_cache = _NO_DATA_CACHE.setdefault(end_date, set())
        if stock_code in no_data_cache:
            result['status'] = 'skipped'
            result['error'] = f'{end_date} 无数据（已确认）'
            return result

        breaker = _SOURCE_BREAKER

        for source_obj, source_name in sources:
            if breaker.is_open(source_name):
                failure_reasons.append(f"{source_name}: 熔断中")
                continue

            holder = []

            def _run_source(_source=source_obj, _holder=holder):
                try:
                    _holder.append(_source.get_daily_data(stock_code, start_date, end_date))
                except Exception as e:
                    _holder.append((None, f"{source_name}异常: {e}"))

            with _SOURCE_SEMAPHORE:
                old_timeout = socket.getdefaulttimeout()
                socket.setdefaulttimeout(_SOCKET_TIMEOUT)
                try:
                    t = threading.Thread(target=_run_source, daemon=True)
                    t.start()
                    t.join(timeout=30)
                finally:
                    socket.setdefaulttimeout(old_timeout)

            if t.is_alive():
                failure_reasons.append(f"{source_name}: 超时 30s")
                breaker.record_failure(source_name)
                continue

            if not holder:
                failure_reasons.append(f"{source_name}: 未返回数据")
                breaker.record_failure(source_name)
                continue

            df, source = holder[0]
            if df is not None and not df.empty:
                # 复权基准漂移检测：仅对 PyTdX 源执行（有 xdxr 事件）
                if source_name == 'PyTdX':
                    stored_fp = _db_get_xdxr_fingerprint(stock_code)
                    # 桌面适配：pytdx_source 待同步 xdxr 能力时明确 failed，
                    # 不吞异常、不伪造成功；有指纹能力时行为与上游 1:1 一致
                    try:
                        current_fp = self._get_xdxr_fingerprint(stock_code)
                    except NotImplementedError as e:
                        result['status'] = 'failed'
                        result['error'] = str(e)
                        return result
                    # current_fp 为 None 表示本次拉取失败，不触发重拉
                    if current_fp is not None and self._should_full_reload(stored_fp, current_fp):
                        reloaded = self._full_reload_stock(stock_code, end_date)
                        if reloaded:
                            _db_set_xdxr_fingerprint(stock_code, current_fp)
                            result['status'] = 'success'
                            result['source'] = source
                            result['reloaded'] = True
                            breaker.record_success(source_name)
                            return result
                        logger.warning(f"{stock_code} 全量重拉失败，回退增量写入")

                records = df.to_dict('records')
                bulk_upsert_daily_data(stock_code, records, source)
                if source_name == 'PyTdX':
                    try:
                        current_fp = self._get_xdxr_fingerprint(stock_code)
                    except NotImplementedError as e:
                        result['status'] = 'failed'
                        result['error'] = str(e)
                        return result
                    _db_set_xdxr_fingerprint(stock_code, current_fp)
                result['status'] = 'success'
                result['source'] = source
                breaker.record_success(source_name)
                return result

            failure_reasons.append(f"{source_name}: 无数据")
            no_data_cache.add(stock_code)
            result['status'] = 'skipped'
            result['error'] = f'{end_date} 无数据'
            return result

        result['status'] = 'failed'
        result['error'] = " | ".join(failure_reasons) if failure_reasons else '获取数据失败'
        return result

    @staticmethod
    def _count_final_records(data_type: str, trade_date: str) -> int:
        """统计某天 is_final=true 的收盘数据记录数"""
        coll = get_collection(data_type)
        return coll.count_documents({
            'trade_date': trade_date,
            'is_final': True,
            'close': {'$gt': 0}
        })

    def _find_sync_boundary(self, data_type: str, start_day: str, expected: int,
                            sync_fn=None, **sync_kwargs) -> Optional[str]:
        """边找边界边同步
        返回 None：数据已完整（或超过10年），停止
        返回日期：该天需要同步，sync_fn 已执行，继续检查上一天
        """
        day = start_day
        while True:
            try:
                day_dt = datetime.strptime(day, '%Y%m%d')
                if (datetime.now(BJ_TZ).date() - day_dt.date()).days > 3650:
                    return None
            except Exception:
                return None

            if not is_workday(day):
                day = (datetime.strptime(day, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
                continue

            count = self._count_final_records(data_type, day)
            threshold = int(expected * 0.95)

            if count >= threshold:
                return None

            if sync_fn:
                sync_fn(day, **sync_kwargs)

            return (datetime.strptime(day, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')

    def sync_daily_data(self, stock_codes: List[str], end_date: str = None,
                        task_id: Optional[str] = None, max_workers: int = 16, is_external: bool = False,
                        progress_callback: Callable = None, single_date: bool = False) -> dict:
        """同步个股日线数据 — 逐天回溯模式
        :param single_date: True 时只同步 end_date 这一天，不往回走
        """
        tm = get_task_manager() if task_id else None
        expected = len(stock_codes)
        today = self._today_str()

        stock_df = self.get_stock_list()
        stock_name_map = {}
        if not stock_df.empty:
            stock_name_map = dict(zip(stock_df['stock_code'], stock_df['stock_name']))

        total_success = 0
        total_fail = 0
        total_skipped = 0
        data_sources_used = {}
        days_synced = 0

        def sync_day(day, codes=None, **kwargs):
            nonlocal total_success, total_fail, total_skipped, days_synced
            day_codes = list(codes) if codes else stock_codes
            day_expected = len(day_codes)
            days_synced += 1
            logger.info(f"同步 {day}（{day_expected} 只）")

            if progress_callback:
                progress_callback(0, day_expected, f"同步 {day}...")
            elif tm and task_id:
                tm.update_task_progress(task_id, current_stock=day,
                                        current_stock_name=f"同步 {day}...",
                                        total_count=day_expected,
                                        completed_count=0)

            day_processed = 0
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                future_map = {}
                for stock_code in day_codes:
                    stock_name = stock_name_map.get(stock_code, stock_code)
                    future = executor.submit(
                        self._sync_single_stock, stock_code, stock_name, day, day,
                        force=False
                    )
                    future_map[future] = (stock_code, stock_name)

                for future in as_completed(future_map):
                    if tm and tm.is_cancelled(task_id):
                        for f in future_map:
                            f.cancel()
                        break
                    try:
                        stock_code, stock_name = future_map[future]
                        try:
                            result = future.result(timeout=60)
                        except TimeoutError:
                            logger.error(f"同步超时 60s: {stock_code} {stock_name}")
                            total_fail += 1
                            if progress_callback:
                                progress_callback(day_processed, day_expected, f"同步超时: {stock_code}")
                            elif tm and task_id:
                                tm.update_task_progress(task_id, increment_failed=1,
                                    failed_stock={'stock_code': stock_code, 'stock_name': stock_name,
                                                  'error': '同步超时 60s'})
                            day_processed += 1
                            if progress_callback:
                                progress_callback(day_processed, expected, f"同步 {day}")
                            elif tm and task_id:
                                tm.update_task_progress(task_id,
                                    current_stock=day,
                                    current_stock_name=f"同步 {day}",
                                    total_count=expected,
                                    completed_count=day_processed)
                            continue
                        result['stock_code'] = stock_code
                        result['stock_name'] = stock_name
                        if result['status'] == 'success':
                            total_success += 1
                            if result['source']:
                                data_sources_used[result['source']] = data_sources_used.get(result['source'], 0) + 1
                        elif result['status'] == 'failed':
                            total_fail += 1
                        else:
                            total_skipped += 1
                    except Exception as e:
                        logger.warning(f"任务异常: {stock_code} {stock_name} - {e}")
                        total_fail += 1

                    day_processed += 1
                    if day_processed % 500 == 0:
                        logger.info(f"  {day} 进度: {day_processed}/{expected} "
                                    f"(成功{total_success} 失败{total_fail} 跳过{total_skipped})")
                    if progress_callback:
                        progress_callback(day_processed, day_expected, f"同步 {day}")
                    elif tm and task_id:
                        tm.update_task_progress(task_id,
                            current_stock=day,
                            current_stock_name=f"同步 {day}",
                            total_count=day_expected,
                            completed_count=day_processed)

        if single_date and end_date:
            target = end_date or today
            count = self._count_final_records('stock', target)
            threshold = int(expected * 0.95)
            if count >= threshold:
                logger.info(f"[一键更新] 个股 {target} 数据已完整 ({count}>= {threshold})，跳过")
            else:
                have_codes = set(get_collection('stock').distinct(
                    'stock_code',
                    {'trade_date': target, 'is_final': True, 'close': {'$gt': 0}}))
                todo = [c for c in stock_codes if c not in have_codes]
                logger.info(f"[一键更新] 个股 {target} 已有 {len(have_codes)} 只，"
                            f"待补 {len(todo)} 只")
                if todo:
                    sync_day(target, codes=todo)
        else:
            day = today
            while True:
                result = self._find_sync_boundary('stock', day, expected, sync_fn=sync_day)
                if result is None:
                    break
                day = result

        if days_synced == 0:
            logger.info("✓ 个股数据已完整，无需同步")
            if tm and task_id and not is_external:
                tm.complete_task(task_id, "无需同步")
            return {'total': expected, 'success': 0, 'fail': 0, 'skipped': expected, 'sources': {}}

        logger.info("计算涨幅字段...")
        try:
            self.calculate_chg_fields(target='stock')
        except Exception as e:
            logger.error(f"计算涨幅字段失败: {e}")

        msg = f"同步完成: {days_synced} 天, 成功 {total_success}, 跳过 {total_skipped}, 失败 {total_fail}"
        logger.info(msg)
        if tm and task_id and not is_external:
            tm.complete_task(task_id, msg, data_sources_used)

        return {
            'total': expected, 'success': total_success, 'fail': total_fail,
            'skipped': total_skipped, 'sources': data_sources_used
        }

    @staticmethod
    def _update_sector_is_final(sector_coll):
        """更新 sector_daily 的 is_final 字段
        规则：只把今天之前的日期标为 is_final=True
        今天的 is_final 由 bulk_upsert_daily_data 在写入时设置（盘后后=True）
        """
        try:
            today_str = datetime.now(BJ_TZ).strftime('%Y%m%d')
            sector_coll.update_many(
                {'trade_date': {'$lt': today_str}, 'is_final': {'$ne': True}},
                {'$set': {'is_final': True}}
            )
        except Exception as e:
            logger.error(f"更新sector is_final失败: {e}")

    def sync_sector_indices(self, task_id=None, progress_callback=None, enabled_codes=None, is_external=False, single_date=False, target_date=None, max_workers: int = 16) -> dict:
        """同步板块指数日线 — 边找边界边同步
        :param single_date: True 时只同步 target_date 这一天，不往回走
        """
        tm = get_task_manager() if task_id else None
        db = get_db()

        if progress_callback:
            progress_callback(0, 0, "读取板块列表...")

        query = {'is_disable': {'$ne': True}}
        if enabled_codes is not None:
            query['code'] = {'$in': list(enabled_codes)}

        existing_sectors = list(db['sector_basics'].find(
            query,
            {'_id': 0, 'code': 1, 'name': 1, 'tdx_code': 1, 'source': 1}
        ))

        if not existing_sectors:
            return {'block_count': 0, 'sector_daily_count': 0, 'error': '没有可同步的板块'}

        total_sectors = len(existing_sectors)
        today = self._today_str()
        sector_coll = get_collection('sector')
        days_synced = 0

        def sync_day(day, **kwargs):
            nonlocal days_synced
            days_synced += 1
            logger.info(f"同步板块 {day}")

            if tm and task_id:
                tm.update_task_progress(task_id, current_stock=day,
                                        current_stock_name=f"同步板块 {day}...")

            try:
                prev_day = (datetime.strptime(day, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
            except Exception:
                prev_day = (datetime.now(BJ_TZ) - timedelta(days=365)).strftime('%Y%m%d')

            from threading import Lock
            progress_lock = Lock()
            day_written = 0
            day_processed = 0

            def _sync_sector_day(idx, sec):
                nonlocal day_written
                sector_code = sec['code']
                tdx_code = sec.get('tdx_code', sector_code)
                source = sec.get('source', 'unknown')

                if source == '同花顺':
                    data_source = 'ths'
                elif source == '东方财富':
                    data_source = 'eastmoney'
                elif source == '通达信概念':
                    data_source = 'tdx_concept'
                else:
                    data_source = 'pytdx'

                t = self._time_minutes()
                if t >= AFTER_MARKET_START or day < today:
                    existing = sector_coll.find_one(
                        {'stock_code': sector_code, 'trade_date': day,
                         'is_final': True, 'close': {'$gt': 0}},
                        projection={'_id': 1}
                    )
                else:
                    existing = sector_coll.find_one(
                        {'stock_code': sector_code, 'trade_date': day, 'close': {'$gt': 0}},
                        projection={'_id': 1}
                    )
                if existing:
                    return

                kline = None
                try:
                    kline = self.pytdx.get_tdx_index_daily(
                        tdx_code, market=1, start_date=prev_day, end_date=day, max_bars=5
                    )
                except Exception as e:
                    logger.warning(f"pytdx 获取板块 {sector_code}({sec.get('name', '')}) 日线失败: {e}")

                if kline is not None and len(kline) > 0:
                    new_records = []
                    for _, r in kline.iterrows():
                        if str(r['trade_date']) == day:
                            record = {
                                'trade_date': day,
                                'close': float(r['close']),
                                'open': float(r.get('open', 0)),
                                'high': float(r.get('high', 0)),
                                'low': float(r.get('low', 0)),
                                'amount': float(r.get('amount', 0)),
                                'vol': float(r.get('vol', 0) or 0),
                            }
                            new_records.append(record)
                    if new_records:
                        bulk_upsert_daily_data(sector_code, new_records, data_source, 'sector')
                        with progress_lock:
                            day_written += len(new_records)

            workers = min(max_workers, total_sectors)
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(_sync_sector_day, idx, sec): idx
                           for idx, sec in enumerate(existing_sectors)}
                for future in as_completed(futures):
                    try:
                        future.result()
                    except Exception as e:
                        logger.warning(f"板块同步异常: {e}")
                    day_processed += 1
                    if tm and task_id:
                        tm.update_task_progress(task_id,
                            current_stock=day,
                            current_stock_name=f"同步板块 {day}",
                            total_count=total_sectors,
                            completed_count=day_processed)

            logger.info(f"  {day} 写入 {day_written} 条")

        if single_date and target_date:
            count = self._count_final_records('sector', target_date)
            threshold = int(total_sectors * 0.95)
            if count >= threshold:
                logger.info(f"[一键更新] 板块 {target_date} 数据已完整 ({count}>= {threshold})，跳过")
            else:
                sync_day(target_date)
        else:
            day = today
            while True:
                result = self._find_sync_boundary('sector', day, total_sectors, sync_fn=sync_day)
                if result is None:
                    break
                day = result

        if self._time_minutes() >= AFTER_MARKET_START:
            prev_day = (datetime.strptime(today, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
            prev_count = self._count_final_records('sector', prev_day)
            if prev_count > 0:
                logger.info(f"盘后重刷前一个交易日 {prev_day}，覆盖盘中暂态值...")
                sector_coll.update_many(
                    {'trade_date': prev_day, 'is_final': True},
                    {'$set': {'is_final': False}}
                )
                sync_day(prev_day)

        self._update_sector_is_final(sector_coll)

        if days_synced == 0:
            logger.info("✓ 板块数据已完整，无需同步")
            if tm and task_id and not is_external:
                tm.complete_task(task_id, "无需同步")
        else:
            msg = f"板块同步完成: {days_synced} 天"
            logger.info(msg)
            if tm and task_id and not is_external:
                tm.complete_task(task_id, msg)

        return {'block_count': total_sectors, 'sector_daily_count': days_synced}

    # ==================== 板块基础信息补充 ====================

    # 板块简称 -> tdxzs.cfg 全称（block_gn/block_fg 里部分板块名是简称，需补全后匹配 880 代码）
    _SECTOR_NAME_ALIAS = {
        '核污防治': '核污染防治',
        '智能机器': '机器人概念',
        '幽门菌': '幽门螺杆菌',
        '毫米雷达': '毫米波雷达',
        '时空数据': '时空大数据',
        '可控核变': '可控核聚变',
        '控制变更': '控制权变更',
        '新进成份': '新进指标股',
        '科创次新': '科创板次新',
        '活跃转债': '活跃可转债',
        '科成长层': '科创成长层',
        # '融资融券' 在 tdxzs.cfg 名称表里无对应 880 代码，跳过
    }

    def sync_sector_basics_from_tdx(self, cache_dir: Optional[str] = None,
                                    dry_run: bool = False) -> dict:
        """
        从通达信补充概念/风格板块基础信息到 sector_basics（含成分股）。
        差异：桌面 pytdx_source 尚无 load_tdx_sector_map（本地 tdxzs.cfg 名称表），
        调用时由适配器明确抛 NotImplementedError，未实现前不伪造成功。
        """
        db = get_db()

        sector_map = self.pytdx.load_tdx_sector_map(cache_dir=cache_dir)
        if not sector_map:
            return {'error': '无法读取本地 tdxzs.cfg（tmp/hq_cache/tdxzs.cfg）', 'added': 0}
        name2code = {v['name']: code for code, v in sector_map.items()}

        concept_blocks = self.pytdx.get_concept_blocks() or []
        style_blocks = self.pytdx.get_style_blocks() or []

        def _match_code(block_name: str) -> Optional[str]:
            if block_name in name2code:
                return name2code[block_name]
            alias = self._SECTOR_NAME_ALIAS.get(block_name)
            if alias and alias in name2code:
                return name2code[alias]
            for suffix in ('概念', '板块', '指数'):
                if block_name.endswith(suffix) and block_name[:-len(suffix)] in name2code:
                    return name2code[block_name[:-len(suffix)]]
            if (block_name + '概念') in name2code:
                return name2code[block_name + '概念']
            cands = [code for name, code in name2code.items() if block_name in name or name in block_name]
            if len(cands) == 1:
                return cands[0]
            return None

        existing = {d['code'] for d in db['sector_basics'].find({}, {'code': 1})}
        added = skipped = matched = unmatched = 0
        unmatched_names = []
        now = datetime.utcnow()

        for source, blocks in (('通达信概念', concept_blocks), ('通达信风格', style_blocks)):
            for b in blocks:
                name = str(b.get('name', '')).strip()
                codes = b.get('stock_codes') or []
                code = _match_code(name)
                if not code:
                    unmatched += 1
                    unmatched_names.append(f'{source[:2]}:{name}')
                    continue
                matched += 1
                if code in existing:
                    skipped += 1
                    continue
                info = sector_map.get(code, {})
                doc = {
                    'code': code,
                    'tdx_code': code,
                    'name': info.get('name', name),
                    'source': source,
                    'block_type': info.get('block_type', 4),
                    'stock_codes': list(codes),
                    'stock_count': len(codes),
                    'ths_code': '',
                    'is_disable': False,
                    'update_time': now,
                }
                if not dry_run:
                    db['sector_basics'].insert_one(doc)
                added += 1

        result = {
            'added': added,
            'skipped': skipped,
            'matched': matched,
            'unmatched': unmatched,
            'unmatched_names': unmatched_names,
            'total_in_db': db['sector_basics'].count_documents({}),
        }
        logger.info(f"[板块补充] 新增 {added}, 已存在跳过 {skipped}, 匹配 {matched}, 未匹配 {unmatched}")
        return result

    def sync_sector_daily_history(self, codes: Optional[List[str]] = None,
                                  start_date: str = '20200101', min_days: int = 100,
                                  max_workers: int = 8) -> dict:
        """
        板块日线历史回填（全量），区别于 sync_sector_indices 的增量同步。
        :param codes: 指定板块代码列表，None 则自动回填 sector_daily 记录少于 min_days 的启用板块
        :param start_date: 回填起始日期 YYYYMMDD
        :param min_days: 历史记录少于该天数的板块才回填
        """
        from collections import defaultdict

        db = get_db()

        query: Dict = {'is_disable': {'$ne': True}}
        if codes:
            query['code'] = {'$in': list(codes)}
        sectors = list(db['sector_basics'].find(
            query, {'_id': 0, 'code': 1, 'tdx_code': 1}
        ))
        if not sectors:
            return {'to_fill': 0, 'filled': 0, 'failed': 0, 'failed_details': []}

        cnt = defaultdict(int)
        for d in db['sector_daily'].aggregate([
            {'$match': {'stock_code': {'$in': [s['code'] for s in sectors]}}},
            {'$group': {'_id': '$stock_code', 'n': {'$sum': 1}}},
        ]):
            cnt[d['_id']] = d['n']

        to_fill = [s for s in sectors if cnt.get(s['code'], 0) < min_days]

        def _fill_one(s):
            code = s['code']
            tdx_code = s.get('tdx_code', code)
            try:
                df = self.pytdx.get_tdx_index_daily(tdx_code, market=1,
                                                    start_date=start_date, max_bars=2000)
                if df is None or getattr(df, 'empty', True):
                    return code, 0, '无数据'
                records = []
                for _, r in df.iterrows():
                    records.append({
                        'trade_date': str(r['trade_date']),
                        'close': float(r.get('close', 0) or 0),
                        'open': float(r.get('open', 0) or 0),
                        'high': float(r.get('high', 0) or 0),
                        'low': float(r.get('low', 0) or 0),
                        'amount': float(r.get('amount', 0) or 0),
                        'vol': float(r.get('vol', 0) or 0),
                    })
                if records:
                    bulk_upsert_daily_data(code, records, 'pytdx', 'sector')
                return code, len(records), None
            except Exception as e:
                return code, 0, str(e)

        filled = failed = 0
        failed_details = []
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            for code, n, err in ex.map(_fill_one, to_fill):
                if err:
                    failed += 1
                    failed_details.append(f'{code}:{err[:80]}')
                elif n > 0:
                    filled += 1

        logger.info(f"[板块历史回填] 待回填 {len(to_fill)}, 成功 {filled}, 失败 {failed}")
        return {'to_fill': len(to_fill), 'filled': filled, 'failed': failed,
                'failed_details': failed_details[:20]}

    # ==================== RPS 计算（复用 factor_engine） ====================

    def calculate_rps(self, target: str = 'all', max_dates: Optional[int] = None) -> dict:
        """
        计算 RPS（纯转发 factor_engine，RPS 核心算法由 port-rps-engine 维护）
        Args:
            target: 'all' - 全部, 'stock' - 仅个股, 'sector' - 仅板块, 'etf' - 仅ETF
            max_dates: 仅计算最近 N 天（None 则计算所有历史）
        """
        engine = FactorEngine()
        result = {}
        if target in ('all', 'stock'):
            result['stock'] = engine.calculate_rps(data_type='stock', max_dates=max_dates)
        if target in ('all', 'sector'):
            result['sector'] = engine.calculate_rps(data_type='sector', max_dates=max_dates)
        if target in ('all', 'etf'):
            result['etf'] = engine.calculate_rps(data_type='etf', max_dates=max_dates)
        return result

    def calculate_chg_fields(self, target: str = 'all', trade_date: str = None,
                             stats: dict = None) -> dict:
        """
        计算涨幅字段 - 只计算指定日期或最新日期，不全量加载
        使用向量化 shift 替代 lambda transform，性能提升 10x+
        stats: 可选 dict，回填只读性能计数（docs_read/read_seconds/...）
        """
        result = {}
        for data_type in (['stock', 'sector', 'etf'] if target == 'all' else [target]):
            coll = get_collection(data_type)
            t0 = time.time()

            if trade_date:
                dates = [trade_date]
            else:
                latest = coll.find_one({'close': {'$gt': 0}}, sort=[('trade_date', -1)],
                                       projection={'trade_date': 1, '_id': 0})
                if not latest:
                    result[data_type] = 0
                    continue
                dates = [latest['trade_date']]

            try:
                max_date = max(dates)
                min_date = (datetime.strptime(max_date, '%Y%m%d') - timedelta(days=300)).strftime('%Y%m%d')
            except Exception:
                min_date = dates[0]

            t_read = time.time()
            rows = _parallel_range_find(
                coll,
                {'trade_date': {'$gte': min_date, '$lte': max_date}, 'close': {'$gt': 0}},
                {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'close': 1},
                start_date=min_date, end_date=max_date,
            )
            df = pd.DataFrame(rows)
            if stats is not None:
                stats['docs_read'] = int(len(df))
                stats['read_seconds'] = round(time.time() - t_read, 3)
            if df.empty:
                result[data_type] = 0
                continue

            df = df.sort_values(['stock_code', 'trade_date']).reset_index(drop=True)
            g = df.groupby('stock_code')

            df['_prev'] = g['close'].shift(1)
            df['chg_pct'] = ((df['close'] - df['_prev']) / df['_prev'] * 100).round(2)

            first_close = g['close'].transform('first')

            for p in [5, 10, 20, 50, 120, 250]:
                shifted = g['close'].shift(p)
                shifted_filled = shifted.fillna(first_close)
                df[f'chg_{p}d'] = ((df['close'] / shifted_filled - 1) * 100).round(2)

            target_df = df[df['trade_date'].isin(dates)]
            fields = ['chg_pct'] + [f'chg_{p}d' for p in [5, 10, 20, 50, 120, 250]]

            update_time = datetime.utcnow()
            ops = []
            for rec in target_df[['stock_code', 'trade_date'] + [f for f in fields if f in target_df.columns]].to_dict('records'):
                set_doc = {'update_time': update_time}
                for f in fields:
                    v = rec.get(f)
                    if v is not None and not pd.isna(v):
                        set_doc[f] = float(v)
                if len(set_doc) > 1:
                    ops.append(UpdateOne(
                        {'stock_code': rec['stock_code'], 'trade_date': rec['trade_date']},
                        {'$set': set_doc}
                    ))

            t_write = time.time()
            if ops:
                coll.bulk_write(ops, ordered=False)
            if stats is not None:
                stats['compute_seconds'] = round(t_write - t_read - (stats.get('read_seconds') or 0), 3)
                stats['write_seconds'] = round(time.time() - t_write, 3)
                stats['docs_written'] = int(len(ops))

            elapsed = time.time() - t0
            logger.info(f"[chg-{data_type}] {dates} {len(ops)} 条, {elapsed:.0f}秒")
            result[data_type] = len(ops)

        return result

    def calculate_all_derived_fields(self, target: str = 'all', trade_date: str = None, backfill: bool = False) -> dict:
        """
        计算所有冗余字段（MA、VOL_MA、CHG、涨跌幅、百分位）
        Args:
            target: 'all' - 全部, 'stock' - 仅个股, 'sector' - 仅板块
            trade_date: 指定日期，None则计算最新日期
            backfill: True则回刷所有历史数据
        """
        engine = FactorEngine()
        result = {}
        if target in ('all', 'stock'):
            result['stock'] = engine.calculate_all_derived(data_type='stock', trade_date=trade_date, backfill=backfill)
        if target in ('all', 'sector'):
            result['sector'] = engine.calculate_all_derived(data_type='sector', trade_date=trade_date, backfill=backfill)
        return result

    # ==================== 查询方法 ====================

    def get_stock_list(self) -> pd.DataFrame:
        """获取股票列表"""
        return _db_get_stock_basics()

    def get_index_list(self) -> pd.DataFrame:
        """获取指数列表"""
        return _db_get_index_basics()

    def get_etf_list(self) -> pd.DataFrame:
        """获取ETF列表"""
        return _db_get_etf_basics()

    def get_stock_daily_data(self, stock_code: str, start_date: Optional[str] = None,
                             end_date: Optional[str] = None) -> pd.DataFrame:
        """获取股票日线数据"""
        return _db_get_daily_data(stock_code, start_date, end_date)

    # ==================== 兼容旧接口 ====================

    def has_daily_data(self, stock_code: str) -> bool:
        """检查是否有日线数据"""
        df = self.get_stock_daily_data(stock_code)
        return not df.empty

    def close(self):
        """关闭（旧接口兼容）"""
        pass


# 全局单例
_data_manager_instance = None


def _ensure_tdx_servers() -> None:
    """桌面适配：上游 pytdx_source 在 import 时即装载服务器列表，桌面 TDX_SERVERS
    初始为空，须从 SQLite 的 tdx_servers 表装载（为空时回退内置列表）。
    在取用数据源之前幂等确保已装载，避免数据源调用方遗漏 init_servers 时
    `_get_connection` 遍历空列表立即返回 None，整批同步 0 成功。"""
    if _pytdx.TDX_SERVERS:
        return
    try:
        import db as _db_module
        _pytdx.init_servers(getattr(_db_module, 'get_db_path', lambda: None)())
    except Exception:
        _pytdx.init_servers()


def get_data_manager() -> DataManager:
    """获取 DataManager 单例"""
    global _data_manager_instance
    if _data_manager_instance is None:
        _ensure_tdx_servers()
        _data_manager_instance = DataManager()
    return _data_manager_instance
