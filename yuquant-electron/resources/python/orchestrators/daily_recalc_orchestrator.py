"""Daily Recalc Orchestrator - 单日重算编排器（Electron 桌面端移植）

来源（只读取证，未改上游）：YuQuant tag 1.0.1 · app/server/orchestrators/daily_recalc_orchestrator.py（184 行）
import 适配（仅改 import，业务逻辑逐行照搬）：
  - app.server.orchestrators.base → orchestrators.base
  - app.server.services.update_pipeline → update_pipeline
  - app.data.task_manager.get_task_manager → calendar_repos.get_task_manager
  - app.server.repositories.task_repository.TaskRepository → task_repository_adapter.TaskRepository
  - app.server.services.pipeline_timing_service.save_step_timings → pipeline_timing_service.save_step_timings
  - app.server.services.alert_recheck_service → alert_recheck_service（缺失时按上游 try/except 降级为空操作+warning）
"""
import logging
import time
from typing import List, Dict, Optional

from orchestrators.base import BaseOrchestrator

logger = logging.getLogger(__name__)


class DailyRecalcOrchestrator(BaseOrchestrator):
    """单日重算编排器（3~6 步，用于补算指定日期的数据）"""

    name = '单日重算'

    # 步骤 5/6 失败不阻塞整体（对齐一键更新）
    NON_BLOCKING_STEPS = ('sync_status', 'calc_strong_alert')

    def get_steps(self) -> List[Dict[str, str]]:
        from update_pipeline import (
            RECALC_STEP_KEYS, STEP_NAMES, STEP_INDEX,
        )
        return [{'key': k, 'name': STEP_NAMES[STEP_INDEX[k]]} for k in RECALC_STEP_KEYS]

    def execute(self, target_date: str) -> str:
        """单日重算必须指定日期"""
        if not target_date:
            raise ValueError('单日重算必须指定 target_date')
        return super().execute(target_date)

    @staticmethod
    def compute_for_step(step_key: str, target_date: str, task_id: str = None,
                         progress_callback=None, timings=None):
        """执行单步骤的纯计算（不含 step 进度跟踪）"""
        import update_pipeline

        if progress_callback is None:
            if step_key == 'calc_rps':
                logger.info(f"[DailyRecalc] 计算 {target_date} RPS")
                return update_pipeline.calc_rps_for_date(
                    target_date, timings=timings)
            if step_key == 'calc_data':
                logger.info(f"[DailyRecalc] 计算 {target_date} 基础数据")
                return update_pipeline.calc_data_for_date(
                    target_date, task_id=task_id, timings=timings)
            if step_key == 'sync_status':
                logger.info(f"[DailyRecalc] 刷新 {target_date} 三线状态")
                return update_pipeline.sync_status_for_date(
                    target_date, timings=timings)
            if step_key == 'calc_strong_alert':
                logger.info(f"[DailyRecalc] 计算 {target_date} 强势和预警")
                return update_pipeline.calc_strong_and_alerts(
                    target_date, timings=timings)
            raise ValueError(f'未知步骤: {step_key}')

        if step_key == 'calc_rps':
            logger.info(f"[DailyRecalc] 计算 {target_date} RPS")
            return update_pipeline.calc_rps_for_date(
                target_date, progress_callback=progress_callback, timings=timings)
        if step_key == 'calc_data':
            logger.info(f"[DailyRecalc] 计算 {target_date} 基础数据")
            return update_pipeline.calc_data_for_date(
                target_date, task_id=task_id, progress_callback=progress_callback,
                timings=timings)
        if step_key == 'sync_status':
            logger.info(f"[DailyRecalc] 刷新 {target_date} 三线状态")
            return update_pipeline.sync_status_for_date(
                target_date, progress_callback=progress_callback, timings=timings)
        if step_key == 'calc_strong_alert':
            logger.info(f"[DailyRecalc] 计算 {target_date} 强势和预警")
            return update_pipeline.calc_strong_and_alerts(
                target_date, progress_callback=progress_callback, timings=timings)
        raise ValueError(f'未知步骤: {step_key}')

    def execute_step(self, step_key: str, task_id: str, target_date: Optional[str],
                     global_step_idx: Optional[int] = None) -> None:
        """执行单个步骤"""
        import update_pipeline

        step_idx = global_step_idx if global_step_idx is not None else next(
            i for i, s in enumerate(self.get_steps()) if s['key'] == step_key)
        step_name = next(s['name'] for s in self.get_steps() if s['key'] == step_key)

        writer = update_pipeline.ThrottledStepProgress(
            self.task_repo, task_id, step_idx, step_name)
        timings = update_pipeline.StepTimings()
        t_step = time.perf_counter()

        def _progress(percent, message=None):
            writer(percent, message)

        self.task_repo.update_step_progress(
            task_id, step_idx, completed_count=0, total_count=100,
            message=f'{target_date} {step_name}中，进度 0%')
        try:
            result = self.compute_for_step(
                step_key, target_date, task_id=task_id,
                progress_callback=_progress, timings=timings)
            if step_key == 'calc_strong_alert' and isinstance(result, dict):
                message = f'{step_name}完成：{update_pipeline.strong_alert_summary(result)}'
            else:
                message = f'{target_date} {step_name}完成'
            writer(100, message)
        finally:
            writer.stop()
            try:
                from task_repository_adapter import TaskRepository
                from pipeline_timing_service import save_step_timings
                save_step_timings(
                    self.task_repo, task_id, step_idx, step_key, step_name,
                    target_date, time.perf_counter() - t_step, timings,
                    task_name=self.name,
                    persist=isinstance(self.task_repo, TaskRepository))
            except Exception as e:  # noqa: BLE001
                logger.warning(f'[耗时统计] 保存失败（忽略）: {e}')

    def run_dates(self, task_id: str, dates: List[str], complete_message: Optional[str] = None) -> None:
        """多日重算：对每个交易日依次执行 计算RPS → 计算数据 → 同步状态 → 计算强势和预警。

        供 MonthlyRecalcOrchestrator 复用（单日重算也可传单元素列表）。
        """
        from calendar_repos import get_task_manager
        tm = get_task_manager()
        steps = self.get_steps()
        dates = dates or []
        n_dates = len(dates)

        for date_idx, date_str in enumerate(dates):
            for step_idx, step in enumerate(steps):
                global_step_idx = date_idx * len(steps) + step_idx

                if tm.is_cancelled(task_id):
                    logger.info(f'任务 {task_id} 已取消，停止执行')
                    return

                self.task_repo.update_step_progress(
                    task_id, global_step_idx, status='running', completed_count=0,
                    total_count=100, message=f'{step["name"]}中，进度 0%')
                self.task_repo.update_task_progress(
                    task_id,
                    current_step=global_step_idx,
                    current_stock_name=f'重算 {date_str}: {step["name"]}'
                )

                try:
                    self.execute_step(step['key'], task_id, date_str, global_step_idx=global_step_idx)
                except Exception as e:
                    logger.error(f'[{self.__class__.__name__}] {date_str} {step["name"]} 失败: {e}', exc_info=True)
                    self.task_repo.update_step_progress(
                        task_id, global_step_idx, status='failed', message=f'{date_str} 失败: {str(e)[:120]}')
                    if step['key'] in self.NON_BLOCKING_STEPS:
                        logger.warning(f'[{self.__class__.__name__}] {date_str} {step["name"]} 失败，不阻塞整体: {e}')
                        continue
                    self.task_repo.fail_task(task_id, f'{date_str} {step["name"]} 失败: {str(e)[:200]}')
                    return

                self.task_repo.update_step_progress(
                    task_id, global_step_idx, status='completed',
                    completed_count=100, total_count=100)

            logger.info(f'[{self.__class__.__name__}] {date_str} 重算完成 ({date_idx+1}/{n_dates})')

        self._post_sync_recheck()
        self.task_repo.complete_task(task_id, complete_message or f'重算完成，共处理 {n_dates} 个交易日')

    @staticmethod
    def _post_sync_recheck() -> None:
        """收盘后用最新数据覆盖盘中状态并复核当日盘中预警（盘中空转，不接定时器）"""
        try:
            from alert_recheck_service import post_sync_refresh_and_recheck
            post_sync_refresh_and_recheck()
        except Exception as e:  # noqa: BLE001
            logger.warning(f'[DailyRecalc] 收盘后状态/预警复核失败: {e}')

    def _run(self, task_id: str, dates: Optional[List[str]] = None) -> None:
        """单日重算（基类 _run 完成后再做收盘后状态/预警复核）"""
        super()._run(task_id, dates)
        self._post_sync_recheck()
