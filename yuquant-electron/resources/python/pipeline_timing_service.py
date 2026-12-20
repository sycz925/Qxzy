"""照搬上游 tag 1.0.1 app/server/services/pipeline_timing_service.py
（仅 import 适配：仓储/perf_stats 由 app.server.* 改为桌面同目录平级 import）。"""
# app/server/services/pipeline_timing_service.py
"""步骤耗时统计服务

一键更新 / 重算的每个步骤结束后，把步骤耗时与各子线程（市场/子任务）耗时
写入任务步骤文档（steps[i].timings）并持久化到 pipeline_timings 集合，
便于分析性能瓶颈（独立于会被清理的 sync_tasks）。
"""
import logging
from datetime import datetime
from typing import Any, Dict, List

from pipeline_timing_repository import get_pipeline_timing_repository

logger = logging.getLogger(__name__)


def record_step_timings(task_id: str, step_key: str, step_name: str,
                        trade_date: str, duration_seconds: float,
                        timings: List[Dict[str, Any]] = None,
                        task_name: str = '', extra: Dict[str, Any] = None) -> Dict[str, Any]:
    """持久化单步耗时记录（失败只告警，不阻塞任务）"""
    doc: Dict[str, Any] = {
        'task_id': task_id,
        'task_name': task_name,
        'step_key': step_key,
        'step_name': step_name,
        'trade_date': trade_date,
        'duration_seconds': round(float(duration_seconds or 0), 3),
        'timings': list(timings or []),
        'created_at': datetime.now().isoformat(timespec='seconds'),
    }
    if extra:
        doc.update(extra)
    try:
        from perf_stats import runtime_snapshot
        for k, v in (runtime_snapshot() or {}).items():
            doc.setdefault(k, v)
    except Exception:  # noqa: BLE001
        pass
    try:
        repo = get_pipeline_timing_repository()
        repo.ensure_indexes()
        repo.insert(doc)
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[耗时统计] 写入失败（忽略）: {e}')
        return doc
    logger.info(
        f"[耗时统计] {task_name or task_id} {trade_date} {step_name} "
        f"{doc['duration_seconds']:.1f}s | "
        + ' · '.join(
            f"{t.get('name')} {float(t.get('seconds') or 0):.1f}s"
            for t in doc['timings'])
    )
    return doc


def save_step_timings(task_repo, task_id: str, step_idx: int, step_key: str,
                      step_name: str, trade_date: str, duration_seconds: float,
                      timings, task_name: str = '',
                      extra: Dict[str, Any] = None,
                      persist: bool = True) -> List[Dict[str, Any]]:
    """步骤结束后统一落盘：写入任务步骤（steps[i].timings/duration_seconds）并持久化统计。

    persist=False 时只写入传入的 task_repo（测试替身场景，避免污染正式库）；
    失败只告警不阻塞；返回本次记录的 timings 列表。
    """
    items = timings.as_list() if hasattr(timings, 'as_list') else list(timings or [])
    try:
        task_repo.update_step_progress(
            task_id, step_idx,
            duration_seconds=round(float(duration_seconds or 0), 2),
            timings=items)
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[耗时统计] 写入任务步骤失败（忽略）: {e}')
    if persist:
        record_step_timings(
            task_id=task_id, step_key=step_key, step_name=step_name,
            trade_date=trade_date, duration_seconds=duration_seconds,
            timings=items, task_name=task_name, extra=extra)
    return items


def get_recent_timings(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        return get_pipeline_timing_repository().get_recent(limit=limit)
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[耗时统计] 查询失败: {e}')
        return []


def summarize_timings(limit: int = 200) -> Dict[str, Any]:
    """最近若干条记录的明细 + 按「步骤/子任务」聚合的平均/最大/总耗时（耗时降序）"""
    docs = get_recent_timings(limit=limit)
    agg: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        step_name = d.get('step_name', '')
        for item in d.get('timings') or []:
            name = item.get('name', '')
            key = f'{step_name}/{name}'
            entry = agg.get(key)
            if entry is None:
                entry = {
                    'step_name': step_name,
                    'name': name,
                    'count': 0,
                    'total_seconds': 0.0,
                    'max_seconds': 0.0,
                    'avg_seconds': 0.0,
                }
                agg[key] = entry
            sec = float(item.get('seconds') or 0)
            entry['count'] += 1
            entry['total_seconds'] = round(entry['total_seconds'] + sec, 3)
            entry['max_seconds'] = round(max(entry['max_seconds'], sec), 3)
    for entry in agg.values():
        n = entry['count']
        entry['avg_seconds'] = round(entry['total_seconds'] / n, 3) if n else 0.0
    summary = sorted(agg.values(), key=lambda r: r['total_seconds'], reverse=True)
    return {'recent': docs, 'summary': summary}
