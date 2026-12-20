"""照搬上游 tag 1.0.1 app/server/repositories/pipeline_timing_repository.py
（仅 import 适配：app.data.db → calendar_db；MongoDB→SQLite 存储适配）。"""
# app/server/repositories/pipeline_timing_repository.py
"""步骤耗时统计仓储（pipeline_timings）

记录一键更新 / 重算每个步骤及各子线程（市场、子任务）的耗时，
用于分析性能瓶颈；独立于 sync_tasks（任务清理时不会清空）。
"""
from typing import Dict, List

from calendar_db import get_db

COLLECTION = 'pipeline_timings'


class PipelineTimingRepository:
    """pipeline_timings 集合访问（唯一允许直接访问 get_db 的层）"""

    @property
    def collection(self):
        return get_db()[COLLECTION]

    def ensure_indexes(self) -> None:
        try:
            self.collection.create_index([('created_at', -1)], name='created_at_desc')
            self.collection.create_index([('task_id', 1)], name='task_id_idx')
        except Exception:
            pass

    def insert(self, doc: Dict) -> None:
        self.collection.insert_one(doc)

    def get_by_task(self, task_id: str) -> List[Dict]:
        return list(self.collection.find({'task_id': task_id}, {'_id': 0}).sort('created_at', 1))

    def get_recent(self, limit: int = 100) -> List[Dict]:
        return list(self.collection.find({}, {'_id': 0}).sort('created_at', -1).limit(limit))


_repo: PipelineTimingRepository = None


def get_pipeline_timing_repository() -> PipelineTimingRepository:
    global _repo
    if _repo is None:
        _repo = PipelineTimingRepository()
    return _repo
