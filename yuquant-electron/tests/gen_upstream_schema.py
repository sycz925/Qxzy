#!/usr/bin/env python3
"""从 YuQuant MongoDB 导出上游 schema 快照 → tests/upstream_schema.json

用法（用 YuQuant 的 venv，因为需要 pymongo）：
    /Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/gen_upstream_schema.py

上游 YuQuant 更新后重新运行本脚本，再跑 test_schema_fidelity.py
即可知道桌面端哪张表/哪个字段偏离了原项目。

字段集必须用**全量 `$objectToArray` 聚合扫描**，不能抽样：
抽样会系统性漏掉稀有字段（曾漏掉 etf_daily.stage2_detail / derived_skipped /
ma150 / ma200 与 sector_daily.main_force / pioneer / followers）。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'tests' / 'upstream_schema.json'

MONGO_URI = 'mongodb://localhost:27017/'
DB_NAME = 'yuquant'


def scan_fields(coll):
    """全量扫描集合所有文档的键（$objectToArray 聚合），不含 _id。"""
    pipeline = [
        {'$project': {'kv': {'$objectToArray': '$$ROOT'}}},
        {'$unwind': '$kv'},
        {'$group': {'_id': '$kv.k'}},
    ]
    keys = [doc['_id'] for doc in coll.aggregate(pipeline, allowDiskUse=True)]
    keys = [k for k in keys if k != '_id']
    return sorted(keys)


def main():
    try:
        from pymongo import MongoClient
    except ImportError:
        print('需要 pymongo，请用 YuQuant 的 venv 运行本脚本')
        return 1

    db = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)[DB_NAME]
    collections = {}
    for name in sorted(db.list_collection_names()):
        coll = db[name]
        fields = scan_fields(coll)

        indexes = []
        for idx_name, info in coll.index_information().items():
            if idx_name == '_id_':
                continue
            indexes.append({
                'keys': [k for k, _ in info.get('key', [])],
                'unique': bool(info.get('unique')),
            })

        collections[name] = {
            'fields': fields,
            'indexes': indexes,
            'count': coll.count_documents({}),
        }

    OUT.write_text(json.dumps(
        {'source': f'{MONGO_URI}{DB_NAME} 全量 $objectToArray + list_indexes',
         'collections': collections},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'已导出 {len(collections)} 个集合 → {OUT}')
    for name, info in collections.items():
        print(f"  {name:<28} {len(info['fields']):>3} 字段  {info['count']:>10} 条")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
