#!/usr/bin/env python3
"""一键更新 API v2 —— 照搬 YuQuant tag 1.0.1 app/server/api/one_click_update_v2.py。

来源（只读取证，未改上游）：git show 1.0.1:app/server/api/one_click_update_v2.py

适配（仅传输/import，业务判断、返回字段与文案逐字保持一致）：
  FastAPI 路由                       → JSON-RPC rpc_* 函数（后端 backend.py 转发）；
  Query(...) 必填 target_date        → params dict 取值与必填校验；
  app.server.services.data_gap_service.get_status → data_gap_service.get_status；
  app.server.utils.sync_window.check_sync_time     → sync_window.check_sync_time；
  TaskRepository()                   → task_repository_adapter.get_task_repo()；
  app.server.orchestrators           → orchestrators（由 port-orchestrators 移植）。

不 mock 成功：编排层未就绪时让 import 失败自然暴露，不伪造 task_id。
"""
import logging

logger = logging.getLogger(__name__)


def rpc_start_update(params: dict = None) -> dict:
    """POST /api/one-click-update/start → oneClickUpdate:start"""
    # 数据缺失超过阈值时锁定：请先在数据恢复页补全缺失数据
    try:
        from data_gap_service import get_status as get_gap_status
        gap = get_gap_status()
        if gap.get('locked'):
            return {
                'success': False,
                'message': f"数据缺失 {gap['missing_count']} 个交易日，请先在数据恢复页补全数据",
                'already_running': False,
                'locked': True,
            }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"数据缺失检查失败（不影响一键更新）: {e}")

    # 检查同步时间窗口
    from sync_window import check_sync_time
    allowed, msg = check_sync_time()
    if not allowed:
        return {
            'success': False,
            'message': msg,
            'already_running': False,
        }

    from task_repository_adapter import get_task_repo
    task_repo = get_task_repo()

    # 取消所有正在运行的任务
    running_task = task_repo.get_running_task()
    if running_task:
        task_repo.cancel_task(running_task['task_id'])

    # 使用 orchestrator 启动新任务
    from orchestrators import get_one_click_orchestrator
    orchestrator = get_one_click_orchestrator()
    task_id = orchestrator.execute()

    return {'success': True, 'message': '一键更新已启动', 'task_id': task_id}


def rpc_sync_time_check(params: dict = None) -> dict:
    """GET /api/one-click-update/sync-time-check → oneClickUpdate:syncTimeCheck"""
    from sync_window import check_sync_time
    allowed, msg = check_sync_time()
    return {'allowed': allowed, 'message': msg}


def rpc_recalculate_date(params: dict = None) -> dict:
    """POST /api/one-click-update/recalculate-date → oneClickUpdate:recalculateDate"""
    p = params or {}
    target_date = p.get('target_date')
    if not target_date:
        # 上游 Query(...) 必填；桌面 JSON-RPC 以显式失败替代 HTTP 422
        return {'success': False, 'message': '缺少参数 target_date'}

    from task_repository_adapter import get_task_repo
    task_repo = get_task_repo()

    # 取消所有正在运行的任务
    running_task = task_repo.get_running_task()
    if running_task:
        task_repo.cancel_task(running_task['task_id'])

    # 使用 orchestrator 启动新任务
    from orchestrators import get_daily_recalc_orchestrator
    orchestrator = get_daily_recalc_orchestrator()
    task_id = orchestrator.execute(target_date)

    return {
        'success': True,
        'message': f'{target_date} 数据重算已启动',
        'already_running': False,
        'task_id': task_id,
    }
