#!/usr/bin/env python3
"""全局任务服务（照搬 YuQuant tag 1.0.0 的 task_manager + task_repository + _serialize_task）。

桌面端用已有 SQLite `sync_tasks` 表（21 列，已批准差异方案 A）承载任务状态。
前端 TaskCenter 通过 `task:getStatus` / `task:getRunning` 轮询，
切页面/刷新后仍能接管正在执行的任务。
"""
import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

import db as db_module

logger = logging.getLogger(__name__)

ACTIVE_STATUS = ('pending', 'running', 'idle')


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _set(task_id: str, **fields):
    """更新 sync_tasks 指定列（TaskRepository.update_task_progress 等价）。"""
    if not fields:
        return
    cols = ', '.join(f'{k}=?' for k in fields)
    db_module.execute(f'UPDATE sync_tasks SET {cols} WHERE task_id=?',
                      list(fields.values()) + [task_id])


def _serialize(row: Dict) -> Dict:
    """照搬上游 calendar.py::_serialize_task —— 前端统一结构。"""
    steps = row.get('steps')
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except Exception:
            steps = []
    return {
        'status': row.get('status') or 'idle',
        'task_id': row.get('task_id'),
        'name': row.get('name') or '',
        'current_step': row.get('current_step') or 0,
        'current_stock_name': row.get('current_stock_name') or '',
        'completed_count': row.get('completed_count') or 0,
        'total_count': row.get('total_count') or 0,
        'message': row.get('message') or '',
        'error': row.get('error') or '',
        'steps': steps or [],
    }


def create_task(name: str, steps: List[Dict]) -> str:
    """照搬 task_manager.create_task_with_steps：status='running'（字符串）。"""
    task_id = str(uuid.uuid4())
    now = _now()
    norm_steps = []
    for s in steps:
        norm_steps.append({
            'key': s.get('key', ''),
            'name': s.get('name', ''),
            'status': 'pending',
            'completed_count': 0,
            'total_count': max(int(s.get('total_count') or 0), 1),
            'failed_count': 0,
            'skipped_count': 0,
            'message': '',
        })
    db_module.execute(
        'INSERT INTO sync_tasks (task_id,name,status,steps,created_at,updated_at,'
        'current_step,total_count,completed_count,failed_count,skipped_count,'
        'current_stock_name) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        [task_id, name, 'running', json.dumps(norm_steps, ensure_ascii=False),
         now, now, 0, 0, 0, 0, 0, ''])
    return task_id


def get_status(task_id: str) -> Dict:
    rows = db_module.query('SELECT * FROM sync_tasks WHERE task_id=?', (task_id,))
    if not rows:
        return {'status': 'not_found', 'task_id': task_id}
    return _serialize(rows[0])


def get_running() -> Dict:
    rows = db_module.query('SELECT * FROM sync_tasks WHERE status IN (?,?,?) '
                           'ORDER BY updated_at DESC', ACTIVE_STATUS)
    data = [_serialize(r) for r in rows]
    return {'total': len(data), 'data': data}


def start_step(task_id: str, step_idx: int):
    s = get_status(task_id)
    steps = s.get('steps') or []
    if 0 <= step_idx < len(steps):
        steps[step_idx]['status'] = 'running'
    _set(task_id, status='running', current_step=step_idx, steps=json.dumps(steps, ensure_ascii=False),
         updated_at=_now())


def complete_step(task_id: str, step_idx: int, message: str = ''):
    s = get_status(task_id)
    steps = s.get('steps') or []
    if 0 <= step_idx < len(steps):
        steps[step_idx]['status'] = 'completed'
        steps[step_idx]['message'] = message
        steps[step_idx]['completed_count'] = steps[step_idx].get('total_count', 1)
    _set(task_id, steps=json.dumps(steps, ensure_ascii=False), updated_at=_now())


def skip_step(task_id: str, step_idx: int, message: str = ''):
    s = get_status(task_id)
    steps = s.get('steps') or []
    if 0 <= step_idx < len(steps):
        steps[step_idx]['status'] = 'skipped'
        steps[step_idx]['message'] = message
    _set(task_id, steps=json.dumps(steps, ensure_ascii=False), updated_at=_now())


def update_progress(task_id: str, completed_count: int = None, total_count: int = None,
                    current_stock_name: str = None, message: str = None,
                    step_idx: int = None, step_completed: int = None,
                    step_total: int = None):
    """step_idx 传值时等价上游 task_repo.update_step_progress（step 内 completed/total/message），
    message 仅写入步骤对象，不动任务行 message（与上游两段式调用一致）。"""
    fields = {'updated_at': _now()}
    if completed_count is not None:
        fields['completed_count'] = int(completed_count)
    if total_count is not None:
        fields['total_count'] = int(total_count)
    if current_stock_name is not None:
        fields['current_stock_name'] = str(current_stock_name)
    if message is not None and step_idx is None:
        fields['message'] = str(message)
    if step_idx is not None:
        fields['current_step'] = int(step_idx)
    _set(task_id, **fields)
    if step_idx is not None and (step_completed is not None or step_total is not None
                                 or message is not None):
        s = get_status(task_id)
        steps = s.get('steps') or []
        if 0 <= step_idx < len(steps):
            if step_completed is not None:
                steps[step_idx]['completed_count'] = int(step_completed)
            if step_total is not None:
                steps[step_idx]['total_count'] = int(step_total)
            if message is not None:
                steps[step_idx]['message'] = str(message)
            _set(task_id, steps=json.dumps(steps, ensure_ascii=False))


def complete_task(task_id: str, message: str = ''):
    _set(task_id, status='completed', message=message, current_stock_name='',
         completed_count=0, updated_at=_now())


def fail_task(task_id: str, error: str = ''):
    _set(task_id, status='failed', error=str(error)[:200], current_stock_name='',
         updated_at=_now())


def is_cancelled(task_id: str) -> bool:
    rows = db_module.query('SELECT status FROM sync_tasks WHERE task_id=?', (task_id,))
    return bool(rows) and rows[0]['status'] == 'cancelled'
