#!/usr/bin/env python3
"""MongoDB→SQLite 存储适配层（日历复盘模块专用）

桌面上游移植：把上游 calendar_service/仓储使用的 pymongo 集合接口（find/find_one/
count_documents/distinct/update_one/update_many/insert_one + 简单聚合）映射到
桌面 SQLite 表（db.py 提供 query/execute）。

约定（见 docs/architecture/electron-porting-contract.md §4）：
- 集合名 = 表名，字段名 = 列名，不做重命名；
- 布尔按 0/1 存储，读取时按 SQLite 实际值返回（0/1），上游调用方均按真值判断；
- 以 `{` 或 `[` 开头的 TEXT 列读取时 json.loads（对应 Mongo 的嵌套文档/数组字段，
  descriptor 见 docs/database/schema-mapping.md）；
- 写入时 bool→1/0，dict/list→JSON 文本；
- 不支持的 Mongo 操作符会显式抛 NotImplementedError，避免静默语义漂移。
"""

import json
import re
import logging
import sqlite3
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import db as db_module

logger = logging.getLogger(__name__)

# 对应上游 pymongo.errors.DuplicateKeyError（唯一约束冲突）
class DuplicateKeyError(Exception):
    pass


_json_cache: Dict[str, List[Tuple[str, str]]] = {}


def _table_info(table: str) -> List[Tuple[str, str]]:
    cols = _json_cache.get(table)
    if cols is None:
        rows = db_module.query(f'PRAGMA table_info("{table}")')
        cols = [(r['name'], (r.get('type') or '').upper()) for r in rows]
        _json_cache[table] = cols
    return cols


def _col_names(table: str):
    return [n for n, _ in _table_info(table)]


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _json_default(v: Any) -> Any:
    """嵌套文档里的 datetime/date 按 FastAPI jsonable_encoder 语义转为 ISO 字符串。

    上游 Mongo 存 BSON 日期，读取时是 datetime，经 FastAPI 编码为 ISO 字符串；
    桌面以 JSON 文本存储嵌套文档时同样写成 ISO 字符串，保持对外结构一致。
    """
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    raise TypeError(f'Object of type {type(v).__name__} is not JSON serializable')


def _value_in(v: Any) -> Any:
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, default=_json_default)
    return v


def _value_out(v: Any) -> Any:
    if isinstance(v, str) and v[:1] in ('{', '['):
        try:
            return json.loads(v)
        except Exception:
            return v
    return v


# 上游 MongoDB 中为布尔类型的列（按表登记；SQLite 以 INTEGER 0/1 存储）。
# 读取时按 Mongo 语义还原为 bool，避免 API 输出 0/1 与上游 True/False 不一致。
_BOOL_FIELDS: Dict[str, Tuple[str, ...]] = {
    'accounts': ('is_disable', 'is_primary'),
    'base_data_daily': ('is_final',),
    'etf_basics': ('ene_backfilled',),
    'etf_daily': ('is_final',),
    'index_basics': ('is_disable',),
    'index_daily': ('is_final',),
    'market_daily': ('is_final',),
    'sector_basics': ('is_disable',),
    'sector_daily': ('is_final', 'is_stage2'),
    'stock_basics': ('is_disable', 'is_st', 'suspend'),
    'stock_daily': ('is_active', 'is_final', 'is_stage2'),
    'strong_sector_daily': ('is_stage2',),
    'strong_stock_daily': ('is_stage2',),
    'tdx_servers': ('is_primary',),
}


def _where(query: Optional[Dict[str, Any]], table: str) -> Tuple[str, list]:
    """把 Mongo 查询字典翻译为 SQLite WHERE 子句（AND 连接，顶层支持 $or）。"""
    if not query:
        return '', []
    clauses: List[str] = []
    params: List[Any] = []
    cols = set(_col_names(table))
    for key, cond in query.items():
        if key == '$or':
            subs = [_where(sub, table) for sub in (cond or [])]
            if subs:
                clauses.append('(' + ' OR '.join(f'({s[0]})' if s[0] else '1' for s in subs) + ')')
                for sub in subs:
                    params.extend(sub[1])
            continue
        if key == '_id':
            col = 'rowid'
        elif key not in cols:
            raise NotImplementedError(f'calendar_db 未知列: {table}.{key}')
        else:
            col = _q(key)
        if isinstance(cond, dict) and any(isinstance(k, str) and k.startswith('$') for k in cond):
            for op, val in cond.items():
                if op == '$in':
                    vals = list(val or [])
                    if not vals:
                        clauses.append('0')
                    else:
                        clauses.append(f'{col} IN ({",".join("?" for _ in vals)})')
                        params.extend(_value_in(x) for x in vals)
                elif op == '$nin':
                    vals = list(val or [])
                    clauses.append('1')
                    for x in vals:
                        clauses.append(f'({col} IS NULL OR {col} != ?)')
                        params.append(_value_in(x))
                elif op == '$gt':
                    clauses.append(f'{col} > ?')
                    params.append(_value_in(val))
                elif op == '$gte':
                    clauses.append(f'{col} >= ?')
                    params.append(_value_in(val))
                elif op == '$lt':
                    clauses.append(f'{col} < ?')
                    params.append(_value_in(val))
                elif op == '$lte':
                    clauses.append(f'{col} <= ?')
                    params.append(_value_in(val))
                elif op == '$ne':
                    if val is None:
                        # Mongo 语义：{$ne: null} 只匹配「字段存在且非 null」（缺失/null 视为等值）
                        clauses.append(f'{col} IS NOT NULL')
                    else:
                        clauses.append(f'({col} IS NULL OR {col} != ?)')
                        params.append(_value_in(val))
                elif op == '$exists':
                    clauses.append(f'{col} IS NOT NULL' if val else f'{col} IS NULL')
                elif op == '$regex':
                    pat = str(val)
                    if pat.startswith('^') and re.fullmatch(r'[A-Za-z0-9_]+', pat[1:]):
                        clauses.append(f'{col} LIKE ?')
                        params.append(pat[1:] + '%')
                    elif re.fullmatch(r'[^|\\]+(\|[^|\\]+)*', pat):
                        # 字面量（含 | 交替）：每个分支按「包含」匹配
                        parts = pat.split('|')
                        clauses.append('(' + ' OR '.join(f'{col} LIKE ?' for _ in parts) + ')')
                        params.extend('%' + p + '%' for p in parts)
                    else:
                        raise NotImplementedError(f'calendar_db 不支持该 $regex: {pat!r}')
                elif op == '$options':
                    continue
                else:
                    raise NotImplementedError(f'calendar_db 不支持操作符: {op}')
        elif cond is None:
            clauses.append(f'{col} IS NULL')
        else:
            clauses.append(f'{col} = ?')
            params.append(_value_in(cond))
    return ' AND '.join(clauses), params


def _select_cols(table: str, projection: Optional[Dict[str, Any]]) -> List[str]:
    cols = _col_names(table)
    if not projection:
        return cols
    wanted: List[str] = []
    positive = False
    for key, flag in projection.items():
        if key == '_id':
            # 显式投影 {'_id': 1} 时以 SQLite rowid 作为 _id 返回（Mongo 语义：仅显式请求才给）
            if flag:
                positive = True
                wanted.append('__rowid__')
            continue
        if not flag:
            continue
        positive = True
        top = str(key).split('.')[0]
        if top in cols and top not in wanted:
            wanted.append(top)
    if not positive:
        return cols
    return wanted


def _row_dict(cols: List[str], row: Any, table: Optional[str] = None) -> Dict[str, Any]:
    bools = _BOOL_FIELDS.get(table or '', ())
    out: Dict[str, Any] = {}
    for c in cols:
        if c == '__rowid__':
            out['_id'] = row['__rowid__']
        else:
            v = _value_out(row[c])
            if c in bools and isinstance(v, int) and not isinstance(v, bool):
                v = bool(v)
            out[c] = v
    return out


def _prune_nested(value: Any, spec: Dict[str, Any]) -> Any:
    if not isinstance(value, dict):
        return value
    out: Dict[str, Any] = {}
    for k, sub in spec.items():
        if k in value:
            v = value[k]
            out[k] = _prune_nested(v, sub) if isinstance(sub, dict) and isinstance(v, dict) else v
    return out


def _apply_nested_projection(row: Dict[str, Any], projection: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Mongo 子字段投影（'summary.realized_pnl': 1）→ 裁剪嵌套 dict 只保留投影子键。

    SQLite 列里存的是整份 JSON 文本，_select_cols 只能选整列；这里补上 Mongo
    「只返回被投影子字段」的语义（如 position_repository.list_period_reviews）。
    """
    if not projection:
        return row
    spec: Dict[str, Any] = {}
    for key, flag in projection.items():
        if '.' not in str(key) or not flag:
            continue
        parts = str(key).split('.')
        cur = spec.setdefault(parts[0], {})
        for p in parts[1:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = 1
    for top, sub in spec.items():
        v = row.get(top)
        if isinstance(v, dict):
            row[top] = _prune_nested(v, sub)
    return row


class _UpdateResult:
    def __init__(self, matched_count: int = 0, modified_count: int = 0):
        self.matched_count = matched_count
        self.modified_count = modified_count
        self.upserted_id = None
        self.deleted_count = 0


class _Cursor:
    def __init__(self, collection: '_Collection', query: Optional[Dict[str, Any]],
                 projection: Optional[Dict[str, Any]]):
        self._c = collection
        self._q = query
        self._p = projection
        self._sort: Optional[List[Tuple[str, int]]] = None
        self._limit: Optional[int] = None
        self._skip: int = 0

    def sort(self, key, direction=None):
        if direction is None and isinstance(key, (list, tuple)):
            if key and isinstance(key[0], (list, tuple)):
                self._sort = [(str(k), int(d) if d is not None else 1) for k, d in key]
            else:
                self._sort = [(str(key[0]), int(key[1]) if len(key) > 1 else 1)]
        else:
            self._sort = [(str(key), int(direction) if direction is not None else 1)]
        return self

    def limit(self, n: int):
        self._limit = int(n)
        return self

    def skip(self, n: int):
        self._skip = int(n)
        return self

    def _fetch(self) -> List[Dict[str, Any]]:
        table = self._c.name
        cols = _select_cols(table, self._p)
        if not cols:
            return []
        where, params = _where(self._q, table)
        sel = ', '.join('rowid AS "__rowid__"' if c == '__rowid__' else _q(c) for c in cols)
        sql = f'SELECT {sel} FROM {_q(table)}'
        if where:
            sql += f' WHERE {where}'
        if self._sort:
            order = ', '.join(f'{_q(k)} {"DESC" if d < 0 else "ASC"}' for k, d in self._sort)
            sql += f' ORDER BY {order}'
        if self._limit is not None:
            sql += f' LIMIT {int(self._limit)}'
            if self._skip:
                sql += f' OFFSET {int(self._skip)}'
        elif self._skip:
            sql += f' LIMIT -1 OFFSET {int(self._skip)}'
        rows = db_module.query(sql, params)
        out = [_row_dict(cols, r, table) for r in rows]
        if self._p:
            out = [_apply_nested_projection(d, self._p) for d in out]
        return out

    def __iter__(self):
        return iter(self._fetch())


class _Collection:
    def __init__(self, name: str):
        self.name = name

    def find(self, query: Optional[Dict[str, Any]] = None,
             projection: Optional[Dict[str, Any]] = None) -> _Cursor:
        return _Cursor(self, query, projection)

    def find_one(self, query: Optional[Dict[str, Any]] = None,
                 projection: Optional[Dict[str, Any]] = None,
                 sort=None, **kwargs) -> Optional[Dict[str, Any]]:
        if projection is None and 'projection' in kwargs:
            projection = kwargs['projection']
        cur = _Cursor(self, query, projection)
        if sort:
            cur.sort(sort)
        cur.limit(1)
        for doc in cur:
            return doc
        return None

    def count_documents(self, query: Optional[Dict[str, Any]] = None) -> int:
        where, params = _where(query, self.name)
        sql = f'SELECT COUNT(*) AS n FROM {_q(self.name)}'
        if where:
            sql += f' WHERE {where}'
        rows = db_module.query(sql, params)
        return int(rows[0]['n']) if rows else 0

    def distinct(self, field: str, query: Optional[Dict[str, Any]] = None) -> List[Any]:
        where, params = _where(query, self.name)
        col = _q(str(field).split('.')[0])
        sql = f'SELECT DISTINCT {col} AS v FROM {_q(self.name)}'
        if where:
            sql += f' WHERE {where}'
        out: List[Any] = []
        seen = set()
        for r in db_module.query(sql, params):
            v = _value_out(r['v'])
            key = json.dumps(v, sort_keys=True, ensure_ascii=False, default=str)
            if key in seen:
                continue
            seen.add(key)
            out.append(v)
        return out

    # ---- 写入 ----

    def _apply_update(self, query: Optional[Dict[str, Any]], update: Dict[str, Any],
                      multi: bool, upsert: bool) -> _UpdateResult:
        sets = dict(update.get('$set') or {})
        # Mongo 的 $unset 对不存在的字段是幂等 no-op；桌面 SQLite 表可能没有该列
        # （如 market_daily.signals 在桌面无对应列），应忽略而非报错，保持 Mongo 语义。
        table = self.name
        cols = set(_col_names(table))
        unsets = [k for k in (update.get('$unset') or {}).keys()
                  if str(k).split('.')[0] in cols]
        # 上游 position_repository.adjust_account_cash 使用 $inc {current_cash: delta}
        incs = dict(update.get('$inc') or {})
        nested = {k: v for k, v in sets.items() if '.' in k}
        flat = {k: v for k, v in sets.items() if '.' not in k}
        for k in (list(flat.keys()) + [k.split('.')[0] for k in nested]
                  + [str(k).split('.')[0] for k in unsets] + list(incs.keys())):
            if k not in cols:
                raise NotImplementedError(f'calendar_db 未知写入列: {table}.{k}')
        where, params = _where(query, table)
        matched_rows = db_module.query(
            f'SELECT {", ".join(_q(c) for c in _col_names(table))} FROM {_q(table)}'
            + (f' WHERE {where}' if where else '')
            + ('' if multi else ' LIMIT 1'),
            params,
        )
        matched = len(matched_rows)
        if matched == 0:
            if upsert and bool(sets):
                self._do_upsert(query, {**sets, **incs})
                return _UpdateResult(0, 0)
            return _UpdateResult(0, 0)
        modified = 0
        if nested:
            # 嵌套 JSON 字段更新：逐行读取 JSON 列、改路径、写回（按主键/全列等值定位）
            # 支持 Mongo 点路径的数组下标语义：steps.0.status → steps[0]['status']
            def _is_index(seg: str) -> bool:
                return seg.isdigit()

            def _container_for(next_seg: str):
                return [] if _is_index(next_seg) else {}

            for row in matched_rows:
                orig_row = dict(row)  # 原始行值（用于定位 WHERE，避免把改后的 dict 绑进参数）
                row_map = dict(row)
                new_vals: Dict[str, Any] = {}
                paths = [(p.split('.'), v) for p, v in nested.items()]
                for path, v in paths:
                    top = path[0]
                    base = row_map.get(top)
                    if isinstance(base, str):
                        try:
                            base = json.loads(base)
                        except Exception:
                            base = {}
                    # 顶层容器类型由第一段子路径决定（数组下标→list，否则→dict）
                    want_list = len(path) > 1 and _is_index(path[1])
                    if not isinstance(base, (dict, list)) or isinstance(base, list) != want_list:
                        base = _container_for(path[1]) if len(path) > 1 else {}
                    cur = base
                    for i, seg in enumerate(path[1:-1], start=1):
                        nxt_seg = path[i + 1]
                        if isinstance(cur, list):
                            idx = int(seg)
                            while len(cur) <= idx:
                                cur.append(None)
                            nxt = cur[idx]
                            if not isinstance(nxt, (dict, list)) or isinstance(nxt, list) != _is_index(nxt_seg):
                                nxt = _container_for(nxt_seg)
                            cur[idx] = nxt
                        else:
                            nxt = cur.get(seg)
                            if not isinstance(nxt, (dict, list)) or isinstance(nxt, list) != _is_index(nxt_seg):
                                nxt = _container_for(nxt_seg)
                            cur[seg] = nxt
                        cur = nxt
                    last = path[-1]
                    if isinstance(cur, list):
                        idx = int(last)
                        while len(cur) <= idx:
                            cur.append(None)
                        cur[idx] = v
                    else:
                        cur[last] = v
                    row_map[top] = base
                    new_vals[top] = base
                all_sets = {**flat, **new_vals}
                set_parts = [f'{_q(k)} = ?' for k in all_sets]
                row_params = [_value_in(v) for v in all_sets.values()]
                for k, v in incs.items():
                    # Mongo $inc：字段不存在/为 NULL 时按 0 起算
                    set_parts.append(f'{_q(k)} = COALESCE({_q(k)}, 0) + ?')
                    row_params.append(_value_in(v))
                if set_parts:
                    set_sql = ', '.join(set_parts)
                    # 优先用主键定位；无主键时退回全列等值，但必须用原始行值（含未改的 JSON 列字符串）
                    pk_cols = _primary_key(table)
                    loc_cols = pk_cols if pk_cols else list(_col_names(table))
                    row_where = ' AND '.join(f'({_q(c)} IS ?)' for c in loc_cols)
                    row_params.extend([orig_row[c] for c in loc_cols])
                    if unsets:
                        set_sql = ', '.join([set_sql] + [f'{_q(u)} = NULL' for u in unsets])
                    res = db_module.execute(
                        f'UPDATE {_q(table)} SET {set_sql} WHERE {row_where}', row_params)
                    modified += int(res.get('changes', 0))
        else:
            set_parts = []
            set_params: List[Any] = []
            for k, v in flat.items():
                set_parts.append(f'{_q(k)} = ?')
                set_params.append(_value_in(v))
            for k, v in incs.items():
                set_parts.append(f'{_q(k)} = COALESCE({_q(k)}, 0) + ?')
                set_params.append(_value_in(v))
            for u in unsets:
                set_parts.append(f'{_q(u)} = NULL')
            if not set_parts:
                return _UpdateResult(matched, 0)
            set_sql = ', '.join(set_parts)
            if multi:
                where_sql = f' WHERE {where}' if where else ''
                res = db_module.execute(
                    f'UPDATE {_q(table)} SET {set_sql}{where_sql}', set_params + list(params))
                modified = int(res.get('changes', 0))
            else:
                # 只更新第一条命中：用主键/全列等值定位第一行（matched_rows[0]）
                row_map = dict(matched_rows[0])
                pk_cols = _primary_key(table) or [c for c in _col_names(table) if c != 'rowid']
                if _primary_key(table):
                    loc_cols = _primary_key(table)
                else:
                    loc_cols = list(_col_names(table))
                loc_where = ' AND '.join(f'({_q(c)} IS ?)' for c in loc_cols)
                loc_params = [row_map[c] for c in loc_cols]
                if not pk_cols:
                    loc_where = f'rowid = (SELECT rowid FROM {_q(table)} WHERE {where} LIMIT 1)' if where else '0'
                    loc_params = list(params)
                res = db_module.execute(
                    f'UPDATE {_q(table)} SET {set_sql} WHERE {loc_where}',
                    set_params + loc_params)
                modified = int(res.get('changes', 0))
        return _UpdateResult(matched, modified)

    def _do_upsert(self, query: Optional[Dict[str, Any]], sets: Dict[str, Any]) -> None:
        table = self.name
        cols = _col_names(table)
        doc: Dict[str, Any] = {}
        # 过滤条件中的等值字段写入新行
        for k, cond in (query or {}).items():
            if isinstance(cond, dict):
                continue
            if k in cols:
                doc[k] = cond
        for k, v in sets.items():
            if '.' in k:
                top, seg = k.split('.', 1)
                base = doc.get(top)
                if not isinstance(base, dict):
                    base = {}
                base[seg] = v
                doc[top] = base
            elif k in cols:
                doc[k] = v
        if not doc:
            return
        keys = list(doc.keys())
        sql = f'INSERT INTO {_q(table)} ({", ".join(_q(k) for k in keys)}) VALUES ({", ".join("?" for _ in keys)})'
        db_module.execute(sql, [_value_in(doc[k]) for k in keys])

    def insert_one(self, doc: Dict[str, Any]):
        table = self.name
        cols = set(_col_names(table))
        keys = [k for k in doc.keys() if k in cols and k != '_id']
        if not keys:
            raise ValueError('insert_one 为空')
        sql = f'INSERT INTO {_q(table)} ({", ".join(_q(k) for k in keys)}) VALUES ({", ".join("?" for _ in keys)})'
        try:
            db_module.execute(sql, [_value_in(doc[k]) for k in keys])
        except sqlite3.IntegrityError as e:
            raise DuplicateKeyError(str(e)) from e
        class _InsertResult:
            def __init__(self):
                self.inserted_id = None
                self.acknowledged = True
        return _InsertResult()

    def insert_many(self, docs: List[Dict[str, Any]], ordered: bool = True):
        """照搬 pymongo insert_many 语义（桌面 SQLite 逐条写入）；遇重复键按 ordered 决定是否中断。"""
        class _ManyResult:
            def __init__(self):
                self.inserted_ids = []
                self.acknowledged = True
        result = _ManyResult()
        for doc in docs:
            try:
                self.insert_one(doc)
                result.inserted_ids.append(None)
            except DuplicateKeyError:
                if ordered:
                    raise
        return result

    def update_one(self, query: Optional[Dict[str, Any]], update: Dict[str, Any], upsert: bool = False):
        return self._apply_update(query, update, multi=False, upsert=upsert)

    def update_many(self, query: Optional[Dict[str, Any]], update: Dict[str, Any]):
        return self._apply_update(query, update, multi=True, upsert=False)

    def delete_one(self, query: Optional[Dict[str, Any]]):
        """pymongo delete_one 等价：只删第一条匹配行，返回 deleted_count。
        SQLite 不支持 DELETE ... LIMIT，用 rowid 子查询限定一条。"""
        where, params = _where(query, self.name)
        sql = f'DELETE FROM {_q(self.name)} WHERE rowid IN (SELECT rowid FROM {_q(self.name)}'
        sql += (f' WHERE {where}' if where else '') + ' LIMIT 1)'
        res = db_module.execute(sql, params)
        class _DeleteResult:
            def __init__(self, n):
                self.deleted_count = n
        return _DeleteResult(int(res.get('changes', 0)))

    def create_index(self, *args, **kwargs):
        """Mongo create_index 的桌面空操作：索引由 db.py 的 SCHEMA_SQL/INDEX_SQL 定义。"""
        return None

    def delete_many(self, query: Optional[Dict[str, Any]]):
        where, params = _where(query, self.name)
        sql = f'DELETE FROM {_q(self.name)}' + (f' WHERE {where}' if where else '')
        res = db_module.execute(sql, params)
        class _DeleteResult:
            def __init__(self, n):
                self.deleted_count = n
        return _DeleteResult(int(res.get('changes', 0)))

    def aggregate(self, pipeline: List[Dict[str, Any]]):
        """把上游服务使用的 Mongo 聚合管道（$match→$group→$sort→$limit）翻译为 SQLite。

        仅支持已观测到的子集：
        - $match（任意个，AND 合并）→ WHERE（走 _where，与 find 同一口径）
        - $group._id：None 或 '$字段' 或表达式；累加器 $sum(1 / '$字段' / $cond)、$max、$min、$avg、$push
        - $sort（字段:1/-1）、$limit
        其他阶段/累加器显式抛 NotImplementedError。
        """
        return _run_aggregate(self.name, pipeline)

    def bulk_write(self, operations, ordered: bool = False):
        """支持 UpdateOne/InsertOne/DeleteOne 包装对象（替代 pymongo 的对应类）。"""
        matched = 0
        for op in operations:
            if isinstance(op, UpdateOne):
                res = self.update_one(op.filter, op.update, upsert=op.upsert)
                matched += int(getattr(res, 'matched_count', 0) or 0)
            elif isinstance(op, InsertOne):
                self.insert_one(op.document)
            elif isinstance(op, DeleteOne):
                self.delete_many(op.filter)
            else:
                raise NotImplementedError(f'calendar_db 不支持 bulk 操作: {type(op).__name__}')

        class _BulkResult:
            acknowledged = True
            matched_count = matched

        return _BulkResult()


class UpdateOne:
    """对应 pymongo.UpdateOne 的最小替代（供上游服务 bulk_write 管道使用）。"""

    def __init__(self, filter_doc: Dict[str, Any], update: Dict[str, Any], upsert: bool = False):
        self.filter = filter_doc
        self.update = update
        self.upsert = upsert


class InsertOne:
    def __init__(self, document: Dict[str, Any]):
        self.document = document


class DeleteOne:
    def __init__(self, filter_doc: Dict[str, Any]):
        self.filter = filter_doc


def _accum_expr_sql(expr: Any, table: str, params: list) -> str:
    """把 Mongo 累加器表达式译成 SQL 聚合表达式。"""
    if isinstance(expr, str) and expr.startswith('$'):
        return _operand_sql(expr, table, params)
    if not isinstance(expr, dict):
        params.append(_value_in(expr))
        return '?'
    if '$sum' in expr:
        inner = expr['$sum']
        if isinstance(inner, (int, float)):
            return f'COUNT(*) * {inner}' if inner != 1 else 'COUNT(*)'
        return f'COALESCE(SUM({_accum_expr_sql(inner, table, params)}), 0)'
    if '$max' in expr:
        return f'MAX({_accum_expr_sql(expr["$max"], table, params)})'
    if '$min' in expr:
        return f'MIN({_accum_expr_sql(expr["$min"], table, params)})'
    if '$avg' in expr:
        return f'AVG({_accum_expr_sql(expr["$avg"], table, params)})'
    if '$push' in expr:
        return f'json_group_array({_accum_expr_sql(expr["$push"], table, params)})'
    return _field_expr_sql(expr, table, params)


def _operand_sql(op: Any, table: str, params: list) -> str:
    if isinstance(op, str) and op.startswith('$'):
        col = op[1:].split('.')[0]
        if col not in _col_names(table):
            raise NotImplementedError(f'calendar_db 聚合未知列: {table}.{col}')
        return _q(col)
    if isinstance(op, dict):
        return _field_expr_sql(op, table, params)
    params.append(_value_in(op))
    return '?'


def _field_expr_sql(expr: Dict[str, Any], table: str, params: list) -> str:
    """译 Mongo 表达式（$cond/$gt/$gte/$lt/$lte/$eq/$ne/$and/$or/$not/$ifNull）。"""
    if len(expr) != 1:
        raise NotImplementedError(f'calendar_db 聚合不支持复合表达式: {list(expr)[:4]}')
    op, arg = next(iter(expr.items()))
    if op == '$cond':
        cond, a, b = arg
        return (f'CASE WHEN {_operand_sql(cond, table, params)} THEN '
                f'{_operand_sql(a, table, params)} ELSE {_operand_sql(b, table, params)} END')
    if op in ('$gt', '$gte', '$lt', '$lte', '$eq', '$ne'):
        a, b = arg
        sql_op = {'$gt': '>', '$gte': '>=', '$lt': '<', '$lte': '<=', '$eq': '=', '$ne': '!='}[op]
        return f'({_operand_sql(a, table, params)} {sql_op} {_operand_sql(b, table, params)})'
    if op == '$and':
        return '(' + ' AND '.join(_operand_sql(x, table, params) for x in arg) + ')'
    if op == '$or':
        return '(' + ' OR '.join(_operand_sql(x, table, params) for x in arg) + ')'
    if op == '$not':
        return f'(NOT {_operand_sql(arg, table, params)})'
    if op == '$ifNull':
        a, b = arg
        return f'COALESCE({_operand_sql(a, table, params)}, {_operand_sql(b, table, params)})'
    raise NotImplementedError(f'calendar_db 聚合不支持表达式: {op}')


def _run_aggregate(table: str, pipeline: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    stages: List[str] = []
    where_parts: List[str] = []
    where_params: List[Any] = []
    group_stage: Optional[Dict[str, Any]] = None
    sort_stage: Optional[Dict[str, Any]] = None
    limit_stage: Optional[int] = None
    for st in pipeline:
        if '$match' in st:
            if sort_stage is not None or group_stage is not None:
                raise NotImplementedError('calendar_db 聚合仅支持 $match 出现在 $group 之前')
            m = st['$match']
            if m:
                w, p = _where(m, table)
                where_parts.append(f'({w})' if w else '1')
                where_params.extend(p)
        elif '$group' in st:
            if group_stage is not None:
                raise NotImplementedError('calendar_db 聚合仅支持单个 $group')
            group_stage = st['$group']
        elif '$sort' in st:
            sort_stage = st['$sort']
        elif '$limit' in st:
            limit_stage = int(st['$limit'])
        else:
            raise NotImplementedError(f'calendar_db 聚合不支持阶段: {list(st)}')
    if group_stage and any(
        isinstance(acc, dict) and '$first' in acc for acc in group_stage.values()
    ):
        # $first 需要“分组前的第一条”，SQLite 用窗口函数 ROW_NUMBER 精确等价翻译，
        # 不并入下面的 GROUP BY 通用路径（通用路径无法表达组内顺序）。
        return _run_aggregate_first(table, where_parts, where_params,
                                    group_stage, sort_stage, limit_stage)
    if group_stage is None:
        if sort_stage or limit_stage:
            raise NotImplementedError('calendar_db 聚合缺少 $group 时不能带 $sort/$limit')
        where, params = _where(pipeline[0].get('$match') if pipeline else None, table)
        sql = f'SELECT * FROM {_q(table)}' + (f' WHERE {where}' if where else '')
        return [_row_dict(_col_names(table), r, table) for r in db_module.query(sql, params)]

    where = ' AND '.join(where_parts)
    params: List[Any] = []  # SELECT 中的占位符参数先入列，WHERE 参数随后追加
    select_parts: List[str] = []
    gid = group_stage.get('_id')
    gid_expr = ''
    if gid is None:
        select_parts.append('NULL AS "_id"')
    elif isinstance(gid, str) and gid.startswith('$'):
        col = gid[1:]
        if col not in _col_names(table):
            raise NotImplementedError(f'calendar_db 聚合未知列: {table}.{col}')
        select_parts.append(f'{_q(col)} AS "_id"')
        gid_expr = _q(col)
    elif isinstance(gid, dict):
        raise NotImplementedError('calendar_db 聚合不支持表达式型 $group._id')
    else:
        params.append(_value_in(gid))
        select_parts.append('? AS "_id"')
        gid_expr = '?'

    push_names: List[str] = []
    for name, acc in group_stage.items():
        if name == '_id':
            continue
        if isinstance(acc, dict) and '$push' in acc:
            push_names.append(name)
        select_parts.append(f'{_accum_expr_sql(acc, table, params)} AS {_q(name)}')
    select_parts.append('COUNT(*) AS "__cnt__"')

    sql = f'SELECT {", ".join(select_parts)} FROM {_q(table)}'
    if where:
        sql += f' WHERE {where}'
        params.extend(where_params)
    if gid_expr:
        sql += f' GROUP BY {gid_expr}'
    if sort_stage:
        order = []
        for k, d in sort_stage.items():
            if k == '_id':
                order.append(f'"_id" {"DESC" if int(d) < 0 else "ASC"}')
            else:
                order.append(f'{_q(k)} {"DESC" if int(d) < 0 else "ASC"}')
        sql += ' ORDER BY ' + ', '.join(order)
    if limit_stage is not None:
        sql += f' LIMIT {limit_stage}'

    out: List[Dict[str, Any]] = []
    for row in db_module.query(sql, params):
        cnt = int(row.get('__cnt__') or 0)
        if gid is None and cnt == 0:
            continue
        doc: Dict[str, Any] = {'_id': _value_out(row.get('_id'))}
        for k, v in row.items():
            if k in ('_id', '__cnt__'):
                continue
            if k in push_names:
                try:
                    doc[k] = json.loads(v) if isinstance(v, str) else v
                except Exception:
                    doc[k] = []
            else:
                doc[k] = _value_out(v)
        out.append(doc)
    return out


def _run_aggregate_first(table: str, where_parts: List[str], where_params: List[Any],
                         group_stage: Dict[str, Any], sort_stage: Optional[Dict[str, Any]],
                         limit_stage: Optional[int]) -> List[Dict[str, Any]]:
    """$group 含 $first 累加器时的专用路径。

    上游唯一用法 position_repository.get_latest_bars：
        $match → $sort{stock_code:1, trade_date:-1} → $group{_id:'$stock_code',
                                                           doc:{$first:'$$ROOT'}}
    语义 = 每组按 $sort 取第一条完整文档。桌面用
        ROW_NUMBER() OVER (PARTITION BY _id ORDER BY <$sort>) = 1
    精确等价（SQLite 3.51 支持窗口函数）。
    """
    gid = group_stage.get('_id')
    if not (isinstance(gid, str) and gid.startswith('$')):
        raise NotImplementedError('calendar_db $first 聚合仅支持字段型 $group._id')
    gid_col = gid[1:].split('.')[0]
    cols = _col_names(table)
    if gid_col not in cols:
        raise NotImplementedError(f'calendar_db 聚合未知列: {table}.{gid_col}')
    if not sort_stage:
        raise NotImplementedError('calendar_db $first 聚合缺少 $sort，无法确定“第一条”')
    order_sql = ', '.join(
        f'{_q(str(k))} {"DESC" if int(d) < 0 else "ASC"}' for k, d in sort_stage.items()
    )
    where = ' AND '.join(f'({w})' for w in where_parts)
    inner = (f'SELECT *, ROW_NUMBER() OVER (PARTITION BY {_q(gid_col)} '
             f'ORDER BY {order_sql}) AS "__rn__" FROM {_q(table)}')
    if where:
        inner += f' WHERE {where}'
    select_parts = [f'{_q(gid_col)} AS "_id"']
    root_names: List[str] = []
    for name, acc in group_stage.items():
        if name == '_id':
            continue
        if not (isinstance(acc, dict) and '$first' in acc):
            raise NotImplementedError(f'calendar_db $first 聚合不支持混合累加器: {name}')
        expr = acc['$first']
        if expr == '$$ROOT':
            args: List[str] = []
            for c in cols:
                args.append("'" + c.replace("'", "''") + "'")
                args.append(_q(c))
            select_parts.append(f'json_object({", ".join(args)}) AS {_q(name)}')
            root_names.append(name)
        elif isinstance(expr, str) and expr.startswith('$'):
            col = expr[1:].split('.')[0]
            if col not in cols:
                raise NotImplementedError(f'calendar_db 聚合未知列: {table}.{col}')
            select_parts.append(f'{_q(col)} AS {_q(name)}')
        else:
            raise NotImplementedError(f'calendar_db $first 不支持表达式: {expr!r}')
    sql = f'SELECT {", ".join(select_parts)} FROM ({inner}) WHERE "__rn__" = 1'
    if limit_stage is not None:
        sql += f' LIMIT {limit_stage}'
    bools = set(_BOOL_FIELDS.get(table, ()))
    out: List[Dict[str, Any]] = []
    for row in db_module.query(sql, list(where_params)):
        doc: Dict[str, Any] = {'_id': _value_out(row.get('_id'))}
        for k, v in row.items():
            if k == '_id':
                continue
            val = _value_out(v)
            if k in root_names and isinstance(val, dict):
                # json_object 只把列原样拼进 JSON；嵌套 JSON 文本列（stage2_detail 等）
                # 在 Mongo 中是内嵌文档，桌面需与 _row_dict 同语义解码（_value_out）
                val = {kk: _value_out(vv) for kk, vv in val.items()}
                # $$ROOT 的 JSON 不走 _row_dict，手动按登记表还原布尔语义
                for b in bools:
                    if b in val and isinstance(val[b], int) and not isinstance(val[b], bool):
                        val[b] = bool(val[b])
            doc[k] = val
        out.append(doc)
    return out


def _primary_key(table: str) -> List[str]:
    rows = db_module.query(f'PRAGMA table_info("{table}")')
    pk = sorted([r for r in rows if int(r.get('pk') or 0) > 0], key=lambda r: int(r['pk']))
    return [r['name'] for r in pk]


class _DB:
    def __getitem__(self, name: str) -> _Collection:
        return _Collection(name)


def get_db() -> _DB:
    """返回集合访问入口（db['集合名'] → _Collection）。"""
    return _DB()


class BaseRepository:
    """与上游 BaseRepository 对应的最小基类（仓储自身实现均通过 self.collection 访问）。"""

    def __init__(self, collection_name: str):
        self._collection_name = collection_name
        self._collection: Optional[_Collection] = None

    @property
    def collection(self) -> _Collection:
        if self._collection is None:
            self._collection = get_db()[self._collection_name]
        return self._collection

    def find_one(self, query, projection=None, sort=None):
        if projection is None:
            return self.collection.find_one(query, sort=sort)
        return self.collection.find_one(query, projection, sort=sort)

    def find_many(self, query=None, projection=None, sort=None, limit=None):
        cur = self.collection.find(query, projection)
        if sort:
            cur.sort(sort)
        if limit:
            cur.limit(limit)
        return list(cur)

    def count(self, query=None) -> int:
        return self.collection.count_documents(query)

    def insert_one(self, doc: Dict[str, Any]):
        return self.collection.insert_one(doc)

    def update_one(self, query, update, upsert: bool = False):
        return self.collection.update_one(query, update, upsert=upsert)

    def update_many(self, query, update):
        return self.collection.update_many(query, update)

    def delete_one(self, query):
        return self.collection.delete_one(query)

    def delete_many(self, query):
        return self.collection.delete_many(query)
