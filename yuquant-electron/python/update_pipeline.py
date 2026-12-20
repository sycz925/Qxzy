"""统一 6 步数据更新管线（一键更新 / 单日重算 / 月度重算 / 数据恢复共用）。

来源：YuQuant tag `1.0.1`（commit `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`）
      `app/server/services/update_pipeline.py`（623 行，只读 git show 抽取）。
本文件 1:1 照搬上游算法/步骤顺序/并行结构/进度与耗时语义，仅做以下桌面适配：
1. 函数内 import 从 `app.server.*` / `app.data.*` / `app.engine.*` 改为桌面平级模块：
   data_gap_service / data_manager / factor_engine / market_data_service /
   stock_status_service / list_pages / strong_stock_service /
   stock_alert / watchlist_alert / ene_alert。
2. 上游 `app.server.factories` 在桌面无对应模块，按实际可用依赖做显式适配：
   - `get_market_aggregator().precompute_base_data(...)` →
     `market_data_service.precompute_market_daily(trade_date)`（真实计算+落库）；
   - `get_index_factory().sync_pe(...)` 桌面尚未移植任何 PE 写入实现，
     显式抛 NotImplementedError，绝不 mock 成功、不伪造统计。
3. 桌面 `stock_alert.scan_alerts` / `watchlist_alert.scan_alerts` 缺上游 `dates` 形参：
   有 dates 形参时照搬上游按日扫描；无 dates 形参时仅对「最新交易日」用
   `max_dates=1` 等价降级，历史日期显式抛 NotImplementedError，不冒充历史结果。
4. 桌面 `stock_status_service.refresh` 无 `collect_stats` / `progress_callback` 形参：
   先按上游调用点传参，捕获「unexpected keyword argument」TypeError 后降级为
   桌面签名；降级时不伪造 by_kind_stats/by_kind_seconds，只记录真实墙钟耗时。
5. `calendar_db` / `task_repository_adapter` / `calendar_repos` / `holidays` /
   `pipeline_timing_service` 由编排层使用（本文件仅经 ThrottledStepProgress 的
   `repo.update_step_progress` 写进度，调用点与上游一致）。

步骤顺序：
1. 同步数据（指数、板块、个股、ETF）
2. 计算涨跌幅（板块、个股、ETF）
3. 计算RPS（板块、个股、ETF）
4. 计算数据（更新指数PE（仅最新交易日）、板块/个股/ETF 基础数据、预计算基础数据）
5. 同步状态（板块、个股日/周/月三线状态）
6. 计算强势和预警（强势板块、强势股票、股票预警、ETF预警、关注预警）

步内并行：
- 各步骤内部相互独立的市场 / 子项用线程池并行执行（结果全部完成后才返回，再进入下一步）；
- 第 4 步中「ETF 均线」与「ETF 派生字段」写同一集合，串行放在同一子任务里；
  预计算依赖个股基础数据，等个股均线完成后再启动（与板块/ETF/PE 并行）。

一键更新只跑最新交易日；单日/月度重算只跑第 3~6 步（第 1~2 步沿用现有数据）；
数据恢复对缺失的多天完整跑 6 步。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from types import SimpleNamespace
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

STEP_KEYS = ['sync_data', 'calc_chg', 'calc_rps', 'calc_data', 'sync_status', 'calc_strong_alert']
STEP_NAMES = ['同步数据', '计算涨跌幅', '计算RPS', '计算数据', '同步状态', '计算强势和预警']
STEP_INDEX = {k: i for i, k in enumerate(STEP_KEYS)}

# 重算模式（单日重算 / 月度重算 / 重算日期）只跑第 3~6 步
RECALC_STEP_KEYS = ['calc_rps', 'calc_data', 'sync_status', 'calc_strong_alert']
RECALC_STEP_NAMES = [STEP_NAMES[STEP_INDEX[k]] for k in RECALC_STEP_KEYS]

# 失败不阻塞整体任务的步骤（沿用原语义）
NON_BLOCKING_STEPS = ('sync_status', 'calc_strong_alert')

# 计算涨跌幅 / RPS / 基础数据的市场类别
MARKET_TYPES = ('stock', 'sector', 'etf')
MARKET_LABELS = {'stock': '个股', 'sector': '板块', 'etf': 'ETF'}


def latest_trade_date() -> str:
    """今天及之前最近的交易日（YYYYMMDD）"""
    from data_gap_service import latest_trade_date as _latest
    return _latest()


def _emit(progress_callback, percent, step_name: str, detail: str = None):
    """统一的步骤进度回调：callback(percent, message)"""
    if not progress_callback:
        return
    pct = max(0, min(100, int(percent)))
    msg = f'{step_name}中，进度 {pct}%'
    if detail:
        msg = f'{msg}（{detail}）'
    try:
        progress_callback(pct, msg)
    except Exception:
        logger.debug('[更新管线] 进度回调异常', exc_info=True)


class _ProgressAggregator:
    """线程安全的子任务进度聚合器。

    phases: 子阶段 -> 相对权重；各子阶段通过 set() 报告 0~1 的完成比例，
    聚合器按权重求和得到整体百分比（单调递增），并做简单节流，避免频繁写库拖慢执行。
    """

    def __init__(self, step_name: str, progress_callback=None,
                 weights: Dict[str, float] = None, min_interval: float = 0.3):
        self._step_name = step_name
        self._cb = progress_callback
        self._weights = dict(weights or {})
        self._total_w = float(sum(self._weights.values())) or 1.0
        self._done = {k: 0.0 for k in self._weights}
        self._lock = threading.Lock()
        self._last_pct = -1
        self._last_ts = 0.0
        self._min_interval = min_interval

    def set(self, phase: str, fraction, detail: str = None, force: bool = False):
        if phase not in self._done:
            return
        try:
            frac = max(0.0, min(1.0, float(fraction)))
        except Exception:
            frac = 0.0
        with self._lock:
            prev = self._done[phase]
            if frac < prev:
                return
            if frac == prev and not force:
                return
            self._done[phase] = frac
            pct = int(round(sum(
                self._weights[k] * v for k, v in self._done.items()) / self._total_w * 100.0))
            pct = max(0, min(100, pct))
            if pct < self._last_pct:
                pct = self._last_pct
            now = time.monotonic()
            if pct <= self._last_pct and not force:
                return
            if (not force and self._last_pct >= 0
                    and now - self._last_ts < self._min_interval
                    and pct - self._last_pct < 2):
                return
            self._last_pct = max(self._last_pct, pct)
            self._last_ts = now
            out_pct = self._last_pct
        _emit(self._cb, out_pct, self._step_name, detail)

    def done(self, detail: str = '完成'):
        with self._lock:
            for k in self._done:
                self._done[k] = 1.0
            self._last_pct = 100
            self._last_ts = time.monotonic()
        _emit(self._cb, 100, self._step_name, detail)


class StepTimings:
    """步骤内子任务耗时收集器（线程安全）。

    用于分析性能瓶颈：记录每个步骤内各子线程（市场 / 子项）的耗时与成败，
    由编排器写入任务步骤文档（steps[i].timings）与持久化统计集合（pipeline_timings）。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = []

    def record(self, name: str, seconds: float, ok: bool = True, detail: str = None,
               metrics: Dict[str, Any] = None):
        item: Dict[str, Any] = {
            'name': str(name),
            'seconds': round(float(seconds), 3),
            'ok': bool(ok),
        }
        if detail:
            item['detail'] = str(detail)[:200]
        if metrics:
            clean = {k: v for k, v in metrics.items() if v is not None}
            if clean:
                item['metrics'] = clean
        with self._lock:
            self._items.append(item)

    def as_list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(i) for i in self._items]

    def summary(self) -> str:
        return ' · '.join(
            f"{i['name']} {i['seconds']:.1f}s" + ('' if i['ok'] else '（失败）')
            for i in self._items)

    def timed(self, name: str, detail: str = None) -> '_TimedCall':
        return _TimedCall(self, name, detail)

    def merge(self, other: 'StepTimings', prefix: str = ''):
        items = other.as_list()
        if prefix:
            for i in items:
                i['name'] = f'{prefix} {i["name"]}'
        with self._lock:
            self._items.extend(items)


class _TimedCall:
    """with timings.timed('名称'): ... 计时上下文"""

    def __init__(self, timings: StepTimings, name: str, detail: str = None):
        self._timings = timings
        self._name = name
        self._detail = detail
        self._start = 0.0

    def __enter__(self):
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb):
        ok = exc_type is None
        detail = self._detail
        if not ok and detail is None:
            detail = str(exc)[:200]
        self._timings.record(
            self._name, time.perf_counter() - self._start, ok=ok, detail=detail)
        return False


class ThrottledStepProgress:
    """步骤进度写库节流器（线程安全）。

    进度只做「大致」展示：百分比不倒退、相同百分比不重复写，
    非 100% 时两次写库至少间隔 min_interval 秒，避免高频回调拖慢计算。
    长时间没有真实回调时，后台心跳会逐步自动增长（封顶 95%），
    真实回调到来或步骤 100% 完成时立即以真实值为准。
    """

    AUTO_MAX_PCT = 95
    HEARTBEAT_INTERVAL = 1.2

    def __init__(self, repo, task_id: str, step_idx: int, step_name: str,
                 min_interval: float = 0.3, auto_grow: bool = True,
                 heartbeat_interval: float = HEARTBEAT_INTERVAL):
        self._repo = repo
        self._task_id = task_id
        self._step_idx = step_idx
        self._step_name = step_name
        self._min_interval = min_interval
        self._heartbeat_interval = heartbeat_interval
        self._lock = threading.Lock()
        self._last_pct = 0
        self._last_ts = 0.0
        self._last_message = None
        self._stopped = not auto_grow
        self._thread = None
        if auto_grow:
            self._thread = threading.Thread(
                target=self._heartbeat_loop,
                name=f'progress-hb-{step_idx}', daemon=True)
            self._thread.start()

    def _heartbeat_loop(self):
        while not self._stopped:
            time.sleep(self._heartbeat_interval)
            if self._stopped:
                return
            with self._lock:
                now = time.monotonic()
                pct = self._last_pct
                if pct >= 100 or pct >= self.AUTO_MAX_PCT:
                    continue
                # 刚有真实回调时不要插入假进度
                if now - self._last_ts < self._heartbeat_interval * 0.9:
                    continue
                pct = min(self.AUTO_MAX_PCT, pct + 1)
                self._last_pct = pct
                self._last_ts = now
            self._write(pct, f'{self._step_name}中，进度 {pct}%')

    def _write(self, pct: int, message: str = None):
        try:
            self._repo.update_step_progress(
                self._task_id, self._step_idx,
                completed_count=pct, total_count=100,
                message=message or f'{self._step_name}中，进度 {pct}%')
        except Exception as e:  # noqa: BLE001
            logger.debug(f'[进度] 写入失败（忽略）: {e}')

    def __call__(self, percent, message: str = None):
        try:
            pct = int(max(0, min(100, int(percent))))
        except Exception:
            pct = 0
        with self._lock:
            now = time.monotonic()
            if pct < self._last_pct and pct < 100:
                pct = self._last_pct
            if pct == self._last_pct and pct < 100:
                # 百分比被假增长/同值吸收时，仍允许刷新有变化的细节文案
                if not message or message == self._last_message:
                    return
            if pct < 100 and now - self._last_ts < self._min_interval:
                return
            self._last_pct = pct
            self._last_ts = now
            self._last_message = message
            if pct >= 100:
                self._stopped = True
        self._write(pct, message)

    def stop(self):
        """步骤结束（成功/失败/取消）时调用，停止后台自动增长。"""
        self._stopped = True


def calc_chg_for_date(trade_date: str, progress_callback=None,
                      timings: 'StepTimings' = None) -> Dict[str, Any]:
    """第 2 步：计算板块 / 个股 / ETF 当日涨跌幅（含区间涨幅 chg_5d..250d）"""
    from data_manager import get_data_manager

    dm = get_data_manager()
    result: Dict[str, Any] = {}
    errors: Dict[str, Exception] = {}
    agg = _ProgressAggregator('计算涨跌幅', progress_callback,
                              {t: 1 for t in MARKET_TYPES})
    _emit(progress_callback, 0, '计算涨跌幅', '开始')

    def _work(data_type):
        label = f'{MARKET_LABELS.get(data_type, data_type)}涨跌幅'
        start = time.perf_counter()
        stats: Dict[str, Any] = {}
        try:
            out = dm.calculate_chg_fields(target=data_type, trade_date=trade_date, stats=stats)
            if timings is not None:
                timings.record(label, time.perf_counter() - start, ok=True, metrics=stats)
            return out
        except Exception as e:  # noqa: BLE001
            if timings is not None:
                timings.record(label, time.perf_counter() - start, ok=False,
                               detail=str(e)[:200], metrics=stats)
            raise

    with ThreadPoolExecutor(max_workers=len(MARKET_TYPES),
                            thread_name_prefix='pipeline-chg') as ex:
        futures = {ex.submit(_work, t): t for t in MARKET_TYPES}
        for fut in as_completed(futures):
            t = futures[fut]
            try:
                result[t] = fut.result()
            except Exception as e:  # noqa: BLE001
                errors[t] = e
            agg.set(t, 1.0, f'{t}完成', force=True)

    if errors:
        first_key = next(iter(errors))
        logger.error(f'[更新管线] {trade_date} 计算涨跌幅失败({first_key}): {errors[first_key]}')
        raise errors[first_key]
    _emit(progress_callback, 100, '计算涨跌幅', '完成')
    return result


def calc_rps_for_date(trade_date: str, progress_callback=None,
                      timings: 'StepTimings' = None) -> Dict[str, Any]:
    """第 3 步：计算板块 / 个股 / ETF 当日 RPS（10/20/50/120/250）"""
    from factor_engine import FactorEngine

    result: Dict[str, Any] = {}
    errors: Dict[str, Exception] = {}
    agg = _ProgressAggregator('计算RPS', progress_callback,
                              {t: 1 for t in MARKET_TYPES})
    _emit(progress_callback, 0, '计算RPS', '开始')

    def _work(data_type):
        label = f'{MARKET_LABELS.get(data_type, data_type)}RPS'
        start = time.perf_counter()
        try:
            engine = FactorEngine()
            out = engine.calculate_rps(data_type=data_type, target_date=trade_date)
            if timings is not None:
                metrics = {}
                if isinstance(out, dict):
                    for k in ('dates', 'codes', 'updates', 'skipped'):
                        if isinstance(out.get(k), (int, float)):
                            metrics[k] = out[k]
                timings.record(label, time.perf_counter() - start, ok=True,
                               metrics=metrics or None)
            return out
        except Exception as e:  # noqa: BLE001
            if timings is not None:
                timings.record(label, time.perf_counter() - start, ok=False,
                               detail=str(e)[:200])
            raise

    with ThreadPoolExecutor(max_workers=len(MARKET_TYPES),
                            thread_name_prefix='pipeline-rps') as ex:
        futures = {ex.submit(_work, t): t for t in MARKET_TYPES}
        for fut in as_completed(futures):
            t = futures[fut]
            try:
                result[t] = fut.result()
            except Exception as e:  # noqa: BLE001
                errors[t] = e
            agg.set(t, 1.0, f'{t}完成', force=True)

    if errors:
        first_key = next(iter(errors))
        logger.error(f'[更新管线] {trade_date} 计算RPS失败({first_key}): {errors[first_key]}')
        raise errors[first_key]
    _emit(progress_callback, 100, '计算RPS', '完成')
    return result


def _desktop_index_factory():
    """桌面适配点：替代上游 `from app.server.factories import get_index_factory`。

    factories 工厂包已按 tag 1.0.1 移植，`IndexFactory.sync_pe` 真实写入
    index_pe_daily（akshare PE_TTM），非 mock；这里仅做平级模块 import 适配。
    """
    from factories import get_index_factory
    return get_index_factory()


def _desktop_market_aggregator():
    """桌面适配点：替代上游 `from app.server.factories import get_market_aggregator`。

    factories.MarketAggregator.precompute_base_data 已按 tag 1.0.1 移植，
    内部调用真实 `market_data_service.precompute_market_daily(trade_date)`。
    """
    from factories import get_market_aggregator
    return get_market_aggregator()


def calc_data_for_date(trade_date: str, task_id: str = None, progress_callback=None,
                       timings: 'StepTimings' = None) -> Dict[str, Any]:
    """第 4 步：更新指数 PE（仅最新交易日）+ 计算板块/个股/ETF 基础数据 + 预计算基础数据。

    指数 PE 只在最新交易日更新；重算历史日期时跳过（避免把 PE 越算越旧）。
    并行安排：个股均线 / 板块均线 / ETF 均线+派生字段 / 指数PE 并行；
    预计算依赖个股基础数据，个股均线完成后立即启动（与其他子任务并行）。
    """
    from factor_engine import FactorEngine
    # 桌面适配：上游 from app.server.factories import get_index_factory, get_market_aggregator
    get_index_factory = _desktop_index_factory
    get_market_aggregator = _desktop_market_aggregator

    engine = FactorEngine()
    result: Dict[str, Any] = {}
    is_latest = trade_date == latest_trade_date()

    def _timed(name, fn, stats=None):
        start = time.perf_counter()
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001
            if timings is not None:
                timings.record(name, time.perf_counter() - start, ok=False,
                               detail=str(e)[:200], metrics=stats)
            raise
        if timings is not None:
            timings.record(name, time.perf_counter() - start, ok=True, metrics=stats)
        return out

    phases: Dict[str, float] = {}
    if is_latest:
        phases['pe'] = 5
    phases.update({
        'daily_stock': 55,
        'daily_sector': 12,
        'daily_etf': 5,
        'derived_etf': 5,
        'precompute': 18,
    })
    agg = _ProgressAggregator('计算数据', progress_callback, phases)
    _emit(progress_callback, 0, '计算数据', '开始')

    if not is_latest:
        logger.info(f'[更新管线] {trade_date} 非最新交易日，跳过更新指数PE')

    index_factory = get_index_factory() if is_latest else None
    aggregator = get_market_aggregator()

    def _factor_cb(phase, label):
        def _cb(msg, current, total, stage=''):
            rel = (current / total) if total else 0.0
            agg.set(phase, rel, msg or label)
        return _cb

    def _task_pe():
        r = _timed('指数PE', lambda: index_factory.sync_pe(trade_date))
        agg.set('pe', 1.0, '指数PE完成', force=True)
        return r

    def _task_stock():
        stats: Dict[str, Any] = {}
        return _timed('个股均线', lambda: engine.calculate_daily_factors(
            data_type='stock', trade_date=trade_date,
            progress_callback=_factor_cb('daily_stock', '个股均线'),
            stats=stats), stats=stats)

    def _task_sector():
        stats: Dict[str, Any] = {}
        return _timed('板块均线', lambda: engine.calculate_daily_factors(
            data_type='sector', trade_date=trade_date,
            progress_callback=_factor_cb('daily_sector', '板块均线'),
            stats=stats), stats=stats)

    def _task_etf():
        # ETF 均线与派生字段写同一集合（etf_daily），串行放在同一子任务内
        stats: Dict[str, Any] = {}
        r1 = _timed('ETF均线', lambda: engine.calculate_daily_factors(
            data_type='etf', trade_date=trade_date,
            progress_callback=_factor_cb('daily_etf', 'ETF均线'),
            stats=stats), stats=stats)
        agg.set('daily_etf', 1.0, 'ETF均线完成', force=True)
        r2 = _timed('ETF派生字段', lambda: engine.calculate_derived_fields(
            data_type='etf', trade_date=trade_date))
        agg.set('derived_etf', 1.0, 'ETF派生字段完成', force=True)
        return r1, r2

    def _task_precompute():
        def _do():
            if timings is not None:
                pre = aggregator.precompute_base_data(
                    trade_date, task_id=task_id, timings=timings)
            else:
                pre = aggregator.precompute_base_data(trade_date, task_id=task_id)
            if getattr(pre, 'success', True) is False:
                raise RuntimeError(getattr(pre, 'message', '') or '预计算基础数据失败')
            return pre
        pre = _timed('预计算', _do)
        agg.set('precompute', 1.0, '预计算完成', force=True)
        return pre

    errors: Dict[str, Exception] = {}
    pre_future = None
    with ThreadPoolExecutor(max_workers=5, thread_name_prefix='pipeline-data') as ex:
        futures = {}
        if is_latest:
            futures['pe'] = ex.submit(_task_pe)
        futures['daily_stock'] = ex.submit(_task_stock)
        futures['daily_sector'] = ex.submit(_task_sector)
        futures['etf_chain'] = ex.submit(_task_etf)

        # 预计算只依赖个股基础数据：个股均线一完成就启动
        try:
            result['daily_stock'] = futures['daily_stock'].result()
            agg.set('daily_stock', 1.0, '个股均线完成', force=True)
        except Exception as e:  # noqa: BLE001
            errors['daily_stock'] = e
        if 'daily_stock' not in errors:
            agg.set('precompute', 0.01, '预计算基础数据', force=True)
            pre_future = ex.submit(_task_precompute)

        for name, fut in futures.items():
            if name == 'daily_stock':
                continue
            try:
                val = fut.result()
            except Exception as e:  # noqa: BLE001
                errors[name] = e
                continue
            if name == 'etf_chain':
                result['daily_etf'], result['derived_etf'] = val
            else:
                result[name] = val
        if pre_future is not None:
            try:
                result['precompute'] = pre_future.result()
            except Exception as e:  # noqa: BLE001
                errors['precompute'] = e

    if errors:
        first_key = next(iter(errors))
        logger.error(f'[更新管线] {trade_date} 计算数据失败({first_key}): {errors[first_key]}')
        raise errors[first_key]
    if not is_latest and timings is not None:
        timings.record('指数PE', 0.0, ok=True, detail='历史日跳过')
    _emit(progress_callback, 100, '计算数据', '完成')
    return result


def sync_status_for_date(trade_date: str, progress_callback=None,
                         timings: 'StepTimings' = None) -> Dict[str, Any]:
    """第 5 步：同步个股 / 板块 / ETF 日/周/月三线状态（复用原刷新通达信状态逻辑）"""
    from stock_status_service import refresh

    kwargs = {'kinds': ('stock', 'sector', 'etf')}
    if progress_callback is not None:
        def _cb(pct, msg=''):
            _emit(progress_callback, pct, '同步状态', msg)
        kwargs['progress_callback'] = _cb
    if timings is not None:
        kwargs['collect_stats'] = True
    try:
        out = refresh([trade_date], **kwargs)
    except TypeError as exc:
        # 桌面适配：桌面 refresh(trade_dates, kinds, repo) 无 progress_callback/collect_stats。
        # 只降级「签名不匹配」的 TypeError，绝不吞掉函数内部的真实 TypeError。
        msg = str(exc)
        if ('unexpected keyword argument' not in msg
                or not any(k in msg for k in ('collect_stats', 'progress_callback'))):
            raise
        if progress_callback is not None:
            _emit(progress_callback, 0, '同步状态', '开始')
        start = time.perf_counter()
        out = refresh([trade_date], kinds=kwargs['kinds'])
        elapsed = time.perf_counter() - start
        if progress_callback is not None:
            _emit(progress_callback, 100, '同步状态', '完成')
        if timings is not None:
            # 真实的墙钟耗时；桌面 refresh 不返回 by_kind_stats/by_kind_seconds，
            # 因此不伪造任何分品种统计，只登记一条真实测量。
            timings.record('状态同步', elapsed, ok=True)
    if timings is not None and isinstance(out, dict):
        kind_stats = out.get('by_kind_stats') or {}
        for kind, seconds in (out.get('by_kind_seconds') or {}).items():
            metrics = {
                'docs_read': (kind_stats.get(kind) or {}).get('docs'),
                'load_seconds': (kind_stats.get(kind) or {}).get('load_seconds'),
            }
            timings.record(f'{MARKET_LABELS.get(kind, kind)}状态', seconds,
                           ok=True, metrics=metrics or None)
    return out


def _scan_alerts_for_date(scan_alerts, trade_date: str, **kwargs):
    """桌面适配：上游 `scan_alerts(dates=[trade_date])`，桌面缺 `dates` 形参。

    桌面版只支持从 index_daily 日历取最近 max_dates 天，无法按任意历史日扫描。
    因此仅当目标日就是最新交易日时用 max_dates=1 降级（语义等价）；
    历史日显式抛 NotImplementedError，绝不用「最近一天」冒充历史结果。
    """
    try:
        return scan_alerts(dates=[trade_date], **kwargs)
    except TypeError as exc:
        msg = str(exc)
        if 'dates' not in msg or 'unexpected keyword argument' not in msg:
            raise
    if trade_date != latest_trade_date():
        raise NotImplementedError(
            f'桌面端 {getattr(scan_alerts, "__module__", "scan_alerts")}.scan_alerts '
            f'未移植 dates 参数，无法按历史日 {trade_date} 扫描'
        )
    return scan_alerts(max_dates=1, **kwargs)


def calc_strong_and_alerts(trade_date: str, progress_callback=None,
                           timings: 'StepTimings' = None) -> Dict[str, Any]:
    """第 6 步：强势板块、强势股票快照 + 股票/ETF/关注预警（5 个子项并行、互不阻塞）"""
    # 桌面适配：上游 app.engine 子模块 + app.server.services.strong_*_service → 平级 import
    import stock_alert
    import watchlist_alert
    from ene_alert import scan_alerts as ene_scan_alerts
    from list_pages import snapshot_strong_sectors
    from strong_stock_service import snapshot_strong_stocks

    result: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    tasks = [
        ('strong_sector', '强势板块', lambda: snapshot_strong_sectors(trade_date)),
        ('strong_stock', '强势股票', lambda: snapshot_strong_stocks(trade_date)),
        ('stock_alerts', '股票预警',
         lambda: _scan_alerts_for_date(stock_alert.scan_alerts, trade_date)),
        ('etf_alerts', 'ETF预警', lambda: ene_scan_alerts(dates=[trade_date])),
        # 历史日期不覆盖关注列表的「当前状态」
        ('watchlist_alerts', '关注预警',
         lambda: _scan_alerts_for_date(
             watchlist_alert.scan_alerts, trade_date,
             update_status=(trade_date == latest_trade_date()))),
    ]
    agg = _ProgressAggregator('计算强势和预警', progress_callback,
                              {name: 1 for name, _, _ in tasks})
    _emit(progress_callback, 0, '计算强势和预警', '开始')

    def _run(name, label, fn):
        start = time.perf_counter()
        try:
            result[name] = fn()
            if timings is not None:
                timings.record(label, time.perf_counter() - start, ok=True)
            agg.set(name, 1.0, f'{label}完成', force=True)
        except Exception as e:  # 子项互不阻塞
            logger.warning(f'[更新管线] {trade_date} {label} 失败: {e}')
            if timings is not None:
                timings.record(label, time.perf_counter() - start, ok=False,
                               detail=str(e)[:200])
            errors[name] = str(e)[:120]
            agg.set(name, 1.0, f'{label}失败', force=True)

    with ThreadPoolExecutor(max_workers=len(tasks),
                            thread_name_prefix='pipeline-strong') as ex:
        futures = [ex.submit(_run, name, label, fn) for name, label, fn in tasks]
        for fut in futures:
            fut.result()

    _emit(progress_callback, 100, '计算强势和预警', '完成')
    if errors:
        result['errors'] = errors
    return result


def strong_alert_summary(result: Dict[str, Any]) -> str:
    """第 6 步的简洁进度文案"""
    def _count(name, key):
        r = result.get(name)
        if isinstance(r, dict):
            return r.get(key, 0) or 0
        return 0

    parts = [
        f"强势板块 {_count('strong_sector', 'written')}",
        f"强势股票 {_count('strong_stock', 'written')}",
        f"股票预警 {_count('stock_alerts', 'new_alerts')}",
        f"ETF预警 {_count('etf_alerts', 'new_alerts') if isinstance(result.get('etf_alerts'), dict) else (result.get('etf_alerts') or 0)}",
        f"关注预警 {_count('watchlist_alerts', 'new_alerts')}",
    ]
    errors = result.get('errors') or {}
    if errors:
        parts.append(f"失败 {len(errors)} 项")
    return ' · '.join(parts)


def step_messages(trade_date: str) -> List[str]:
    """步骤的简洁提示文案（供编排器/前端任务面板使用）"""
    return [f'{trade_date} 完成']
