"""One Click Update Orchestrator - 一键更新编排器（统一 6 步管线）

来源（只读取证，未改上游）：YuQuant tag 1.0.1 · app/server/orchestrators/one_click_orchestrator.py（600 行）
import 适配（仅改 import，业务逻辑逐行照搬）：
  - app.server.orchestrators.base → orchestrators.base
  - app.server.cache.refresh_trade_dates → cache.refresh_trade_dates
  - app.server.services.update_pipeline → update_pipeline（port-pipeline 平级模块）
  - app.data.db.get_db → calendar_db.get_db（Mongo→SQLite 适配层）
  - app.data.holidays.is_workday → holidays.is_workday
  - app.server.services.data_gap_service → data_gap_service
  - app.data.task_manager.get_task_manager → calendar_repos.get_task_manager
  - app.data.manager.get_data_manager → data_manager.get_data_manager
  - app.server.repositories.task_repository.TaskRepository → task_repository_adapter.TaskRepository
  - app.server.services.pipeline_timing_service.save_step_timings → pipeline_timing_service.save_step_timings
  - app.server.factories → factories（桌面待同步；缺失时步骤1真实报错，禁止 mock 成功）
  - app.server.services.etf_sync_service → etf_sync_service（桌面待同步）
  - app.server.services.alert_recheck_service → alert_recheck_service（缺失时按上游 try/except 降级为空操作+warning）
  - _check_xdxr_drift：calendar_db.aggregate 不支持 $sample/$project，
    改用 find(projection=...) + Python random.sample 保持「随机最多 200 条」取样语义；
    dm._get_xdxr_fingerprint / dm._should_full_reload / dm._count_final_records 照搬调用，
    正确性口径不变（xdxr 指纹数据源就绪前不伪造通过）。
上游的日期/时区语义保持：本编排器不直接调用 datetime.now，交易日由 data_gap_service
（桌面端沿用上游 BJ_TZ 口径）提供；不引入本地 naive now 替代。

核心逻辑：
1. 一键更新只处理「最新交易日」那一天（缺失的多天数据由数据恢复页处理）
2. 数据恢复（execute_recovery）复用同一多日管线：步骤 1 一次同步所有缺失日期，
   随后逐日执行第 2~6 步
3. 固定 6 个步骤：
   1 同步数据（指数、个股、板块、ETF）
   2 计算涨跌幅（板块、个股、ETF）
   3 计算RPS（板块、个股、ETF）
   4 计算数据（更新指数PE（仅最新交易日）、板块/个股/ETF 基础数据、预计算基础数据）
   5 同步状态（个股、板块、ETF 日/周/月三线状态）
   6 计算强势和预警（强势板块、强势股票快照、股票预警、ETF预警、关注预警）

失败策略（沿用原语义）：
- 步骤1：指数/个股/板块同步失败 → 任务失败；ETF 日线失败不阻塞
- 步骤2/3/4：失败 → 任务失败
- 步骤5/6：失败只标该步骤 failed，不阻塞整体
"""
import logging
import time
from typing import List, Dict, Optional
from datetime import datetime, timedelta

from orchestrators.base import BaseOrchestrator
from cache import refresh_trade_dates
from update_pipeline import (
    STEP_KEYS,
    STEP_NAMES,
    STEP_INDEX,
    NON_BLOCKING_STEPS,
    StepTimings,
    ThrottledStepProgress,
    _ProgressAggregator,
)

logger = logging.getLogger(__name__)


class OneClickUpdateOrchestrator(BaseOrchestrator):
    """
    一键更新编排器（6 步）：
    同步数据 → 计算涨跌幅 → 计算RPS → 计算数据 → 同步状态 → 计算强势和预警
    步骤索引一律走 STEP_INDEX，不要用 len(STEP_KEYS)-1。
    """

    STEP_KEYS = list(STEP_KEYS)
    STEP_NAMES = list(STEP_NAMES)
    STEP_INDEX = dict(STEP_INDEX)

    # 个股同步并发线程数（一键更新专用，覆盖 stock_factory.sync_daily 默认 16）
    # 步骤 1 四市场并行时，同步线程数合计不超过全局并发 16（个股 8 + 板块 4 + ETF 2 + 指数 1 串行）
    STOCK_SYNC_WORKERS = 8
    # 板块同步并发线程数（一键更新专用，覆盖 sector_factory.sync_daily 默认 16）
    SECTOR_SYNC_WORKERS = 4
    ETF_SYNC_WORKERS = 2

    def get_steps(self) -> List[Dict[str, str]]:
        return [{'key': k, 'name': n} for k, n in zip(self.STEP_KEYS, self.STEP_NAMES)]

    def _get_last_update_date(self) -> Optional[str]:
        """查询 base_data_daily 中最后一个"完整"更新日期（is_final=True）。"""
        from calendar_db import get_db
        db = get_db()

        latest = db['base_data_daily'].find_one(
            {'is_final': True},
            sort=[('date', -1)],
            projection={'date': 1, '_id': 0}
        )

        if latest and latest.get('date'):
            return latest['date']
        return None

    def _get_date_range(self, last_date: Optional[str], today: str) -> List[str]:
        """计算需要补算的日期范围（仅包含交易日）"""
        from holidays import is_workday

        if not last_date:
            start = datetime.strptime(today, '%Y%m%d') - timedelta(days=250)
            last_date = start.strftime('%Y%m%d')

        if last_date >= today:
            if is_workday(today):
                return [today]
            return []

        dates = []
        current = datetime.strptime(last_date, '%Y%m%d') + timedelta(days=1)
        end = datetime.strptime(today, '%Y%m%d')

        while current <= end:
            date_str = current.strftime('%Y%m%d')
            if is_workday(date_str):
                dates.append(date_str)
            current += timedelta(days=1)

        return dates

    # 覆盖度回扫参数
    COVERAGE_LOOKBACK_TRADING_DAYS = 10
    COVERAGE_MIN_RATIO = 0.95

    def _find_undercovered_dates(self, anchor: str, expected: int) -> List[str]:
        """从 anchor 起回扫最近 N 个交易日，返回个股日线覆盖不足的日期（升序）"""
        if expected <= 0 or not anchor:
            return []
        from calendar_db import get_db
        from holidays import is_workday

        db = get_db()
        threshold = int(expected * self.COVERAGE_MIN_RATIO)
        holes: List[str] = []
        day = anchor
        checked = 0
        while checked < self.COVERAGE_LOOKBACK_TRADING_DAYS:
            try:
                dt = datetime.strptime(day, '%Y%m%d')
            except Exception:
                break
            if is_workday(day):
                checked += 1
                count = db['stock_daily'].count_documents(
                    {'trade_date': day, 'is_final': True, 'close': {'$gt': 0}})
                if count < threshold:
                    holes.append(day)
                    logger.info(f"[一键更新] 回扫发现 {day} 个股日线仅 {count}/{expected}"
                                f"（<{threshold}），需重新同步")
            day = (dt - timedelta(days=1)).strftime('%Y%m%d')
        return sorted(holes)

    def _get_step_totals(self, dates: List[str]) -> Dict[str, int]:
        """查询各步骤的实际数据量（6 步）"""
        from calendar_db import get_db
        db = get_db()

        index_count = db['index_basics'].count_documents({'is_disable': False})
        stock_count = db['stock_basics'].count_documents({'is_disable': False})
        sector_count = db['sector_basics'].count_documents({'is_disable': False})
        etf_count = db['etf_basics'].count_documents({})
        trading_days_count = len(dates)

        logger.info(f"[一键更新] 数据量: 指数={index_count}, 个股={stock_count}, 板块={sector_count}, "
                    f"ETF={etf_count}, 交易天数={trading_days_count}")

        return {
            'sync_data': index_count + stock_count + sector_count + etf_count,
            'calc_chg': trading_days_count,
            'calc_rps': trading_days_count,
            'calc_data': trading_days_count,
            'sync_status': trading_days_count,
            'calc_strong_alert': trading_days_count,
        }

    def execute(self, target_date: Optional[str] = None) -> str:
        """
        执行一键更新（只更新最新交易日那一天）。

        历史缺失的多天数据不走这里，由数据恢复页（execute_recovery）处理。
        :param target_date: 指定交易日，None 表示自动取最新交易日
        :return: task_id
        """
        from data_gap_service import latest_trade_date

        target = target_date or latest_trade_date()
        dates = [target]
        logger.info(f"[一键更新] 只更新最新交易日: {dates}")
        return self._create_task(dates, name='一键更新')

    # 数据恢复可选区间：最远支持 5 年前（桌面端适配，用户明确要求可拉长补更早历史）
    RECOVERY_MAX_YEARS = 5

    def execute_recovery(self, start_date: Optional[str] = None,
                         end_date: Optional[str] = None) -> Optional[str]:
        """
        数据恢复：完整更新所有缺失交易日的指数 / 个股 / 板块 / ETF 数据。

        复用一键更新的多日管线 ``_run(task_id, dates)``；若当前没有缺失日期则返回 None。
        start_date / end_date（YYYYMMDD，可选）：指定补全区间时，区间内全部交易日
        都纳入同步（用于从 5 年前补齐更早历史）；缺省时沿用上游「最近缺失交易日」语义。
        """
        from data_gap_service import (
            expected_latest_trade_date,
            missing_trade_dates,
        )
        from calendar_db import get_db

        expected = expected_latest_trade_date()
        if start_date or end_date:
            from datetime import datetime, timedelta
            from holidays import filter_workdays

            end = end_date or expected
            if end > expected:
                end = expected
            if start_date:
                start = start_date
            else:
                start = (datetime.strptime(end, '%Y%m%d') - timedelta(days=365)).strftime('%Y%m%d')
            earliest = (datetime.strptime(expected, '%Y%m%d')
                        - timedelta(days=365 * self.RECOVERY_MAX_YEARS)).strftime('%Y%m%d')
            if start < earliest:
                start = earliest
            dates = filter_workdays(start, end)
            logger.info(f"[数据恢复] 指定区间 {start}~{end}，共 {len(dates)} 个交易日")
            if not dates:
                logger.info("[数据恢复] 指定区间内没有交易日")
                return None
            return self._create_task(dates, name='数据恢复')

        dates = list(missing_trade_dates())
        # 覆盖度回扫并入：缺失日期之外，最近交易日里覆盖不足的日期也一并补
        try:
            expected_stocks = get_db()['stock_basics'].count_documents({'is_disable': False})
            holes = self._find_undercovered_dates(expected_latest_trade_date(), expected_stocks)
            if holes:
                dates = sorted(set(dates) | set(holes))
        except Exception as e:
            logger.warning(f"[数据恢复] 覆盖度回扫失败（不影响主流程）: {e}")
        if not dates:
            logger.info("[数据恢复] 没有需要恢复的交易日")
            return None
        logger.info(f"[数据恢复] 需要恢复的日期: {dates} (共{len(dates)}天)")
        return self._create_task(dates, name='数据恢复')

    def _create_task(self, dates: List[str], name: str = '一键更新') -> str:
        """创建 6 步任务并提交后台执行，返回 task_id。"""
        step_totals = self._get_step_totals(dates)
        steps = []
        for key, step_name in zip(self.STEP_KEYS, self.STEP_NAMES):
            steps.append({
                'key': key,
                'name': step_name,
                'total_count': step_totals.get(key, 1),
                'completed_count': 0,
            })
        logger.info(f"[{name}] 步骤配置: {[(s['name'], s['total_count']) for s in steps]}")
        import uuid
        task_id = str(uuid.uuid4())
        self.task_repo.create_task(task_id, steps, name=name)
        from orchestrators.base import _executor
        _executor.submit(self._run_wrapper, task_id, dates)
        return task_id

    def _run(self, task_id: str, dates: List[str]) -> None:
        """后台执行流程：步骤 1 一次同步所有日期，随后逐日执行第 2~6 步"""
        from calendar_repos import get_task_manager
        tm = get_task_manager()

        total_dates = len(dates)
        logger.info(f"[一键更新] 开始执行，共 {total_dates} 个交易日")

        # ========== 步骤 1：同步数据（指数、个股、板块、ETF，一次同步所有日期） ==========
        if tm.is_cancelled(task_id):
            logger.info(f'任务 {task_id} 已取消，停止执行')
            return
        sync_idx = self.STEP_INDEX['sync_data']
        self.task_repo.update_step_progress(
            task_id, sync_idx, status='running', completed_count=0, total_count=100,
            message='同步数据中，进度 0%')
        self.task_repo.update_task_progress(task_id, current_step=sync_idx)
        try:
            self.execute_step('sync_data', task_id, dates, sync_idx)
        except Exception as e:
            logger.error(f'[一键更新] 同步数据 失败: {e}', exc_info=True)
            self.task_repo.update_step_progress(task_id, sync_idx, status='failed', message=str(e)[:200])
            self.task_repo.fail_task(task_id, f'同步数据失败: {str(e)[:200]}')
            return
        self.task_repo.update_step_progress(
            task_id, sync_idx, status='completed', completed_count=100, total_count=100,
            message='同步数据完成')

        # ========== 步骤 2~6：逐日重算（涨跌幅 → RPS → 计算数据 → 状态 → 强势和预警） ==========
        day_step_keys = ['calc_chg', 'calc_rps', 'calc_data', 'sync_status', 'calc_strong_alert']
        for date_idx, date in enumerate(dates):
            if tm.is_cancelled(task_id):
                logger.info(f'任务 {task_id} 已取消，停止执行')
                return
            logger.info(f"[一键更新] 日期 {date_idx+1}/{total_dates}: {date}")

            for step_key in day_step_keys:
                if tm.is_cancelled(task_id):
                    return
                step_idx = self.STEP_INDEX[step_key]
                step_name = self.STEP_NAMES[step_idx]
                self.task_repo.update_step_progress(
                    task_id, step_idx, status='running', completed_count=0, total_count=100,
                    message=f'{step_name}中，进度 0%')
                self.task_repo.update_task_progress(task_id, current_step=step_idx)
                try:
                    self.execute_step(step_key, task_id, [date], step_idx)
                except Exception as e:
                    logger.error(f'[一键更新] {date} {step_name} 失败: {e}', exc_info=True)
                    self.task_repo.update_step_progress(
                        task_id, step_idx, status='failed', message=f'{date} 失败: {str(e)[:120]}')
                    if step_key in NON_BLOCKING_STEPS:
                        logger.warning(f'[一键更新] {step_name} 失败，不阻塞整体')
                        continue
                    self.task_repo.fail_task(task_id, f'{step_name}失败: {str(e)[:200]}')
                    return
                self.task_repo.update_step_progress(
                    task_id, step_idx, status='completed', completed_count=100, total_count=100,
                    message=f'{date} {step_name}完成')

        # 收盘后收尾：用刚同步的收盘数据覆盖盘中状态，并复核当日盘中预警
        try:
            from alert_recheck_service import post_sync_refresh_and_recheck
            post_sync_refresh_and_recheck()
        except Exception as e:  # noqa: BLE001
            logger.warning(f'[一键更新] 收盘后状态/预警复核失败: {e}')

        # 全部完成
        refresh_trade_dates()
        self.task_repo.complete_task(task_id, '全部完成')
        logger.info(f'[一键更新] 全部完成，共处理 {total_dates} 个交易日')

    def _check_xdxr_drift(self, db) -> int:
        """检查有多少只股票的 xdxr 指纹发生了漂移（需全量重拉）"""
        from data_manager import get_data_manager
        dm = get_data_manager()

        drifted = 0
        # import 适配：calendar_db.aggregate 仅支持 $match/$group/$sum/$max/$min/$avg/$push/$sort/$limit，
        # 不支持 $sample/$project；改为 find(projection=...) + Python random.sample，
        # 等价保持上游「随机取样最多 200 条 stock_code/fingerprint」的覆盖面与口径。
        import random
        fps = list(db['stock_xdxr'].find(
            {}, projection={'stock_code': 1, 'fingerprint': 1, '_id': 0}))
        if len(fps) > 200:
            fps = random.sample(fps, 200)
        for fp_doc in fps:
            code = fp_doc['stock_code']
            stored_fp = fp_doc.get('fingerprint')
            try:
                current_fp = dm._get_xdxr_fingerprint(code)
                if current_fp is None:
                    continue
                # 与 manager._should_full_reload 保持同一口径：stored_fp=None 表示
                # 「从未记录」，'' 与 None 都是「无除权事件」，都不能算作漂移。
                if dm._should_full_reload(stored_fp, current_fp):
                    drifted += 1
                    logger.debug(f"[一键更新] xdxr 漂移: {code} stored={stored_fp} current={current_fp}")
            except Exception:
                continue
        return drifted

    def _execute_sync_data(self, task_id: str, dates: List[str], step_idx: int) -> None:
        """步骤 1：同步指数/个股/板块/ETF 日线（四个市场并行；ETF 失败不阻塞，其余失败抛错）"""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from calendar_repos import get_task_manager
        import etf_sync_service as svc

        tm = get_task_manager()
        stages = [
            ('sync_index', '同步指数', 10),
            ('sync_stocks', '同步个股', 60),
            ('sync_sectors', '同步板块', 20),
            ('etf', '同步ETF', 10),
        ]
        step_name = self.STEP_NAMES[self.STEP_INDEX['sync_data']]
        writer = ThrottledStepProgress(self.task_repo, task_id, step_idx, step_name)
        agg = _ProgressAggregator('同步数据', writer,
                                  {key: w for key, _, w in stages})
        timings = StepTimings()
        t_step = time.perf_counter()
        self.task_repo.update_step_progress(
            task_id, step_idx, total_count=100, completed_count=0,
            message='同步数据中，进度 0%')

        def _run(stage_key, name, weight):
            if tm.is_cancelled(task_id):
                return 'cancelled'
            t0 = time.perf_counter()
            if stage_key == 'etf':
                try:
                    result = svc.sync_etf_daily_stage(
                        dates, max_workers=self.ETF_SYNC_WORKERS)
                    failure = svc.daily_failure_message(result)
                    if failure:
                        raise RuntimeError(failure)
                except Exception as e:  # noqa: BLE001
                    timings.record(name, time.perf_counter() - t0, ok=False,
                                   detail=str(e)[:200])
                    logger.warning(f'[一键更新] ETF 日线同步失败（不阻塞）: {e}')
                    agg.set(stage_key, 1.0, f'ETF日线同步失败: {str(e)[:120]}', force=True)
                    return None
                timings.record(name, time.perf_counter() - t0, ok=True)
                agg.set(stage_key, 1.0, '同步ETF完成', force=True)
                return None

            def _local(local_pct, detail):
                agg.set(stage_key, max(0.01, min(1.0, (local_pct or 0) / 100.0)),
                        detail or f'{name}中')

            try:
                self._execute_sync_step(stage_key, task_id, dates, step_idx, progress=_local)
                timings.record(name, time.perf_counter() - t0, ok=True)
            except Exception as e:  # noqa: BLE001
                timings.record(name, time.perf_counter() - t0, ok=False,
                               detail=str(e)[:200])
                raise
            agg.set(stage_key, 1.0, f'{name}完成', force=True)
            return None

        errors: Dict[str, Exception] = {}
        try:
            with ThreadPoolExecutor(max_workers=len(stages),
                                    thread_name_prefix='sync-data') as ex:
                futures = {ex.submit(_run, key, name, w): key
                           for key, name, w in stages}
                for fut in as_completed(futures):
                    key = futures[fut]
                    try:
                        fut.result()
                    except Exception as e:  # noqa: BLE001
                        errors[key] = e
                        agg.set(key, 1.0, f'{key} 失败', force=True)
        finally:
            writer.stop()
            self._save_timings(
                task_id, step_idx, 'sync_data', step_name,
                trade_date=(dates[0] if dates and len(dates) == 1
                            else (f'{dates[0]}~{dates[-1]}' if dates else '')),
                duration=time.perf_counter() - t_step, timings=timings)

        if errors:
            first_key = next(iter(errors))
            logger.error(f'[一键更新] 同步数据失败({first_key}): {errors[first_key]}')
            raise errors[first_key]

    def _save_timings(self, task_id: str, step_idx: int, step_key: str,
                      step_name: str, trade_date: str, duration: float,
                      timings) -> None:
        """步骤耗时写入任务步骤并持久化（失败忽略）

        仅当 task_repo 为真实 TaskRepository 时才写入 pipeline_timings 持久化集合，
        避免测试替身任务（t1/task-1 等）污染正式统计。
        """
        try:
            from task_repository_adapter import TaskRepository
            from pipeline_timing_service import save_step_timings
            save_step_timings(
                self.task_repo, task_id, step_idx, step_key, step_name,
                trade_date, duration, timings, task_name=self.name,
                persist=isinstance(self.task_repo, TaskRepository))
        except Exception as e:  # noqa: BLE001
            logger.warning(f'[耗时统计] 保存失败（忽略）: {e}')

    def execute_step(self, step_key: str, task_id: str, dates: List[str], step_idx: int = 0) -> None:
        """执行单个步骤"""
        import update_pipeline

        if step_key == 'sync_data':
            self._execute_sync_data(task_id, dates, step_idx)
            return

        step_name = self.STEP_NAMES[self.STEP_INDEX[step_key]]
        writer = ThrottledStepProgress(self.task_repo, task_id, step_idx, step_name)
        timings = StepTimings()
        t_step = time.perf_counter()

        def _progress(percent, message=None):
            writer(percent, message)

        try:
            for i, date in enumerate(dates):
                day_timings = timings if len(dates) == 1 else StepTimings()
                if step_key == 'calc_chg':
                    update_pipeline.calc_chg_for_date(
                        date, progress_callback=_progress, timings=day_timings)
                elif step_key == 'calc_rps':
                    update_pipeline.calc_rps_for_date(
                        date, progress_callback=_progress, timings=day_timings)
                elif step_key == 'calc_data':
                    update_pipeline.calc_data_for_date(
                        date, task_id=task_id, progress_callback=_progress,
                        timings=day_timings)
                elif step_key == 'sync_status':
                    update_pipeline.sync_status_for_date(
                        date, progress_callback=_progress, timings=day_timings)
                elif step_key == 'calc_strong_alert':
                    result = update_pipeline.calc_strong_and_alerts(
                        date, progress_callback=_progress, timings=day_timings)
                    if day_timings is not timings:
                        timings.merge(day_timings, prefix=date)
                    writer(100, f'{step_name}完成：{update_pipeline.strong_alert_summary(result)}')
                    continue
                else:
                    raise ValueError(f'未知步骤: {step_key}')
                if day_timings is not timings:
                    timings.merge(day_timings, prefix=date)
                writer(100, f'{date} {step_name}完成')
        finally:
            writer.stop()
            self._save_timings(
                task_id, step_idx, step_key, step_name,
                trade_date=(dates[0] if dates and len(dates) == 1
                            else (f'{dates[0]}~{dates[-1]}' if dates else '')),
                duration=time.perf_counter() - t_step, timings=timings)

    def _execute_sync_step(self, step_key: str, task_id: str, dates: List[str],
                           step_idx: int = 0, progress=None) -> None:
        """执行单个市场的数据同步（检查缓存，失败率超过5%则停止）

        progress 非空时（并行模式下）只上报本市场内部局部进度（0-100），
        由调用方聚合后再写任务进度；为空时保持原有直接写库行为。
        """
        from factories import get_index_factory, get_stock_factory, get_sector_factory

        if step_key == 'sync_index':
            factory = get_index_factory()
            sync_method = factory.sync_kline
        elif step_key == 'sync_stocks':
            factory = get_stock_factory()
            sync_method = factory.sync_daily
        else:  # sync_sectors
            factory = get_sector_factory()
            sync_method = factory.sync_daily

        from calendar_db import get_db
        db = get_db()
        from data_manager import get_data_manager
        dm = get_data_manager()

        # 获取实际启用数作为 expected
        if step_key == 'sync_stocks':
            expected = db['stock_basics'].count_documents({'is_disable': False})
        elif step_key == 'sync_sectors':
            expected = db['sector_basics'].count_documents({'is_disable': False})
        else:
            expected = db['index_basics'].count_documents({'is_disable': False})

        threshold = int(expected * 0.95)

        dates_to_sync = []
        drift_dates = set()
        for date in dates:
            count = dm._count_final_records(
                'stock' if step_key == 'sync_stocks' else ('sector' if step_key == 'sync_sectors' else 'index'),
                date)
            if count >= threshold:
                if step_key == 'sync_stocks':
                    drifted = self._check_xdxr_drift(db)
                    if drifted > 0:
                        logger.info(f"[一键更新] {step_key} 日期 {date} 数据数量达标({count}>={threshold})，但 {drifted} 只股票除权指纹变化，标记待重拉")
                        drift_dates.add(date)
                        dates_to_sync.append(date)
                        continue
                logger.info(f"[一键更新] {step_key} 日期 {date} 已有数据 ({count}>= {threshold})，跳过")
            else:
                dates_to_sync.append(date)

        stage_base, stage_weight = {
            'sync_index': (0, 10),
            'sync_stocks': (10, 60),
            'sync_sectors': (70, 20),
        }.get(step_key, (0, 10))

        def report(local_pct: float, detail: str = ''):
            local_pct = max(0, min(100, int(round(local_pct))))
            if progress is not None:
                progress(local_pct, detail or f'同步 {step_key}')
            else:
                pct = stage_base + int(stage_weight * local_pct / 100.0)
                self.task_repo.update_step_progress(
                    task_id, step_idx,
                    completed_count=pct,
                    total_count=100,
                    message=f'同步数据中，进度 {pct}%（{detail or f"同步 {step_key}"}）'
                )

        if not dates_to_sync:
            logger.info(f"[一键更新] {step_key} 所有日期数据已存在，跳过")
            report(100, '数据已存在，跳过同步')
            if step_key == 'sync_index':
                logger.info(f"[一键更新] {step_key} 计算指数涨跌幅")
                factory.compute_chg()
            return

        logger.info(f"[一键更新] {step_key} 需要同步 {len(dates_to_sync)} 个日期: {dates_to_sync}")
        total_dates = max(1, len(dates_to_sync))

        # 桌面适配（方案 A，语义等价加速）：逐日同步前先批量预取多日行情。
        # 每个 code 只发一次网络请求拉全 [min,max] 窗口，逐日 get_daily_data
        # 命中缓存按 trade_date 切片；失败率/跳过/进度判定逻辑完全不变。
        # 预取失败自动回退逐日网络路径，不改变正确性。
        if step_key == 'sync_stocks' and len(dates_to_sync) > 1:
            dm.pytdx.clear_prefetch()
            try:
                enabled_codes = factory.repo.get_enabled_codes()
                dm.pytdx.prefetch(
                    enabled_codes, dates_to_sync,
                    max_workers=self.STOCK_SYNC_WORKERS,
                    progress_cb=lambda cur, tot: report(
                        cur * 100 / max(1, tot) * 0.1, f'批量预取行情 {cur}/{tot}'),
                )
            except Exception as e:
                logger.warning(f"[一键更新] {step_key} 批量预取失败，回退逐日拉取: {e}")

        for i, date in enumerate(dates_to_sync):
            logger.info(f"[一键更新] 同步 {step_key} 日期 {date}")

            def progress_callback(current, total, message='', _i=i, _date=date):
                rel = (current / total) if total else 0
                local_pct = min(100, int((_i + rel) * 100 / total_dates))
                report(local_pct, message or f'同步 {_date}')

            if step_key == 'sync_stocks':
                result = sync_method(date, task_id=task_id, progress_callback=progress_callback,
                                     single_date=True, max_workers=self.STOCK_SYNC_WORKERS)
            elif step_key == 'sync_sectors':
                result = sync_method(date, task_id=task_id, progress_callback=progress_callback,
                                     single_date=True, max_workers=self.SECTOR_SYNC_WORKERS)
            else:
                result = sync_method(date, task_id=task_id, progress_callback=progress_callback)

            report((i + 1) * 100 / total_dates, f'同步 {date} 完成')

            _total = _fail = _success = _skipped = 0
            if isinstance(result, dict):
                _total = result.get('total') or 0
                _fail = result.get('fail') or 0
                _success = result.get('success') or 0
                _skipped = result.get('skipped') or 0
            elif result is not None:
                _total = getattr(result, 'total', 0) or 0
                _fail = getattr(result, 'failed', 0) or 0
                _success = getattr(result, 'synced', 0) or 0
                _skipped = getattr(result, 'skipped', 0) or 0

            if _total > 0:
                if _fail / _total > 0.05:
                    raise Exception(f'{step_key} 失败率 {_fail / _total:.1%} 超过阈值，停止执行')
                if _success == 0 and _skipped / _total > 0.9:
                    if date in drift_dates:
                        # 该日数据已达覆盖阈值，单日同步会整体跳过；除权漂移不是数据源故障
                        logger.warning(
                            f"[一键更新] {step_key} {date} 有除权指纹漂移，但单日数据已完整，"
                            f"同步整体跳过（{_skipped}/{_total}），不判为数据源故障")
                        continue
                    raise Exception(
                        f'{step_key} {date} 同步异常：成功 0/{_total}（跳过 {_skipped}），'
                        f'疑似 pytdx 数据源故障，请检查数据源或稍后重试'
                    )

        if step_key == 'sync_stocks':
            dm.pytdx.clear_prefetch()

        if step_key == 'sync_index':
            logger.info(f"[一键更新] {step_key} 计算指数涨跌幅")
            factory.compute_chg()
