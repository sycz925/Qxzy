#!/usr/bin/env python3
"""TaskRepository 上游签名兼容适配器（Electron 桌面端移植层）。

来源（只读 git show 1.0.1 取证，未改上游）：
  YuQuant tag 1.0.1 · app/server/repositories/task_repository.py
    class TaskRepository(BaseRepository)  —— sync_tasks 集合的数据访问层。

桌面适配：
  - 直接复用 calendar_db.BaseRepository / get_db()['sync_tasks']，与 task_service.py
    共用同一张 sync_tasks 表（steps 为 JSON 文本），保证读写同步语义；
  - create_task(task_id, steps, name='') 接受上游/编排层传入的 task_id，直接写库
    （task_service.create_task(name, steps) 自生成 uuid 且签名不同，故不转发、不伪造成功）；
  - update_step_progress 在适配器内对 sync_tasks.steps JSON 做读-改-写，写 steps[i].timings /
    steps[i].duration_seconds 等任意字段，等价于上游 Mongo 的 steps.{i}.{key} 点路径 $set；
  - is_cancelled 转发 task_service.is_cancelled（六步更新管线每步轮询取消；
    上游该方法在 TaskManager 上，这里为兼容编排层补充同名方法）。

适配规则：保持上游方法名/参数名/返回结构与 **kwargs 透传；时间字段按桌面 SQLite
约定存 ISO-8601 字符串（上游 Mongo 为 datetime 对象），字典序即时间序，排序语义一致。
"""
import json
from datetime import datetime
from typing import Dict, List, Optional

import db as db_module
import task_service
from calendar_db import BaseRepository


def _now_iso() -> str:
    """秒精度 ISO-8601，与 task_service._now() 对齐，保证跨写入方 created_at 可比。"""
    return datetime.now().isoformat(timespec='seconds')


class TaskRepository(BaseRepository):
    """上游 TaskRepository（1.0.1）的桌面 SQLite 适配，方法签名逐一对齐。

    上游类继承 app.server.repositories.base.BaseRepository；桌面侧继承
    calendar_db.BaseRepository（同一最小接口：collection 属性 + find/update/delete）。
    """

    def __init__(self):
        super().__init__('sync_tasks')

    def get_running_task(self) -> Optional[Dict]:
        """获取正在运行的任务（照搬上游：status=running，created_at 倒序取第一条）。"""
        return self.collection.find_one(
            {'status': 'running'},
            sort=[('created_at', -1)],
        )

    def find_running_by_stock_name(self, name_regex: str) -> Optional[Dict]:
        """按 current_stock_name 正则匹配查找运行中的任务（照搬上游）。"""
        return self.collection.find_one(
            {'status': 'running', 'current_stock_name': {'$regex': name_regex}},
            sort=[('created_at', -1)],
        )

    def get_by_task_id(self, task_id: str) -> Optional[Dict]:
        """根据任务 ID 获取任务文档（照搬上游）。"""
        return self.collection.find_one({'task_id': task_id})

    def create_task(self, task_id: str, steps: List[Dict], name: str = '') -> str:
        """创建带步骤的任务，使用传入的 task_id（照搬上游步骤初始化规则）。

        注意：上游签名为 (task_id, steps, name='')，与桌面 task_service.create_task(name, steps)
        不同；这里按上游语义写入 sync_tasks，返回同一个 task_id。
        """
        initialized_steps = []
        for step in steps or []:
            total_count = step.get('total_count', 0)
            if total_count < 1:
                total_count = 1
            initialized_steps.append({
                'key': step.get('key', ''),
                'name': step.get('name', ''),
                'status': 'pending',
                'completed_count': step.get('completed_count', 0),
                'total_count': total_count,
                'failed_count': 0,
                'skipped_count': 0,
                'message': '',
            })
        doc = {
            'task_id': task_id,
            'name': name,
            'status': 'running',
            'steps': initialized_steps,
            'created_at': _now_iso(),
            'current_step': 0,
            'total_count': 0,
            'completed_count': 0,
            'failed_count': 0,
            'skipped_count': 0,
            'current_stock_name': '',
        }
        self.collection.insert_one(doc)
        return task_id

    def update_task_progress(self, task_id: str, **kwargs) -> None:
        """更新任务顶层字段（照搬上游 $set kwargs）。"""
        self.collection.update_one({'task_id': task_id}, {'$set': kwargs})

    def update_step_progress(self, task_id: str, step_idx: int, **kwargs) -> None:
        """更新步骤字段（等价上游 steps.{idx}.{key} 点路径 $set）。

        六步管线写入 timings/duration_seconds/completed_count/message/status 等任意字段，
        落库到 sync_tasks.steps JSON，不改变其它步骤。
        注意：calendar_db._apply_update 的嵌套 $set 分支会把 row_map[top] 换成 dict 后又
        绑进全列等值 WHERE，触发 sqlite3.ProgrammingError（已上报，不擅自改共享文件），
        故此处在适配器内直接对 sync_tasks.steps 做 JSON 读-改-写，语义与上游一致。
        """
        if not kwargs:
            return
        rows = db_module.query('SELECT steps FROM sync_tasks WHERE task_id=?', (task_id,))
        if not rows:
            return  # 上游 $set 未命中文档时也是 no-op
        raw = rows[0].get('steps')
        if isinstance(raw, str):
            try:
                steps = json.loads(raw) if raw else []
            except Exception:
                steps = []
        elif isinstance(raw, list):
            steps = raw
        else:
            steps = []
        if not isinstance(steps, list):
            steps = []
        while len(steps) <= step_idx:
            steps.append({})  # 对齐 Mongo 对越界数字路径的扩展写入
        step = steps[step_idx]
        if not isinstance(step, dict):
            step = {}
            steps[step_idx] = step
        for key, value in kwargs.items():
            step[key] = value
        db_module.execute('UPDATE sync_tasks SET steps=? WHERE task_id=?',
                          [json.dumps(steps, ensure_ascii=False), task_id])

    def complete_task(self, task_id: str, message: str = '') -> None:
        """完成任务（照搬上游：status=completed + message + completed_at）。"""
        self.collection.update_one({'task_id': task_id}, {'$set': {
            'status': 'completed',
            'message': message,
            'completed_at': _now_iso(),
        }})

    def fail_task(self, task_id: str, message: str = '') -> None:
        """失败任务（照搬上游：status=failed + message + failed_at）。"""
        self.collection.update_one({'task_id': task_id}, {'$set': {
            'status': 'failed',
            'message': message,
            'failed_at': _now_iso(),
        }})

    def cancel_task(self, task_id: str) -> None:
        """取消任务（照搬上游：status=cancelled + cancelled_at）。"""
        self.collection.update_one({'task_id': task_id}, {'$set': {
            'status': 'cancelled',
            'cancelled_at': _now_iso(),
        }})

    def clear_all(self) -> int:
        """清除所有任务，返回删除数量（照搬上游 delete_many 返回 deleted_count）。"""
        return int(self.collection.delete_many({}).deleted_count)

    def get_tasks_by_status(self, status: str, limit: int = 10) -> List[Dict]:
        """按状态获取任务列表（照搬上游投影与 created_at 倒序、limit）。"""
        return list(self.collection.find(
            {'status': status},
            {'_id': 0},
        ).sort([('created_at', -1)]).limit(limit))

    def get_running_tasks(self) -> List[Dict]:
        """获取所有运行中任务（照搬上游投影字段集，供前端任务中心渲染步骤/进度）。"""
        return list(self.collection.find(
            {'status': 'running'},
            {'_id': 0, 'task_id': 1, 'name': 1, 'status': 1, 'steps': 1, 'message': 1,
             'current_step': 1, 'current_stock_name': 1, 'completed_count': 1,
             'total_count': 1, 'error': 1, 'created_at': 1},
        ).sort([('created_at', -1)]))

    # ---- 桌面端补充（不在上游 TaskRepository 上，供六步管线轮询取消）----

    def is_cancelled(self, task_id: str) -> bool:
        """检查任务是否已被取消；转发 task_service.is_cancelled（与上游 TaskManager 同名）。"""
        return task_service.is_cancelled(task_id)


_task_repo = None


def get_task_repo() -> TaskRepository:
    """与上游 repositories.__init__.get_task_repo() 对应的桌面单例入口。"""
    global _task_repo
    if _task_repo is None:
        _task_repo = TaskRepository()
    return _task_repo
