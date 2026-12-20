#!/usr/bin/env python3
"""
YuQuant SQLite 数据访问层（Python 内置 sqlite3，零依赖）

设计要点：
- 所有 SQL 通过 IPC 从 Electron 传入，本模块负责执行并返回 JSON 兼容数据
- WAL 模式 + 连接池（每线程独立连接）保证并发读写
- 建表、索引集中管理，数据库路径由 Electron 启动时通过 db:init 传入
"""

import os
import sqlite3
import threading
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ============ 连接管理（线程本地，WAL 模式）============
_local = threading.local()
_db_path: Optional[str] = None


# ============ 表结构迁移（旧库 → 对齐 YuQuant 的字段名）============
# 背景：SCHEMA_SQL 用 CREATE TABLE IF NOT EXISTS，已存在的旧表不会被改造。
# 早期版本的表用 code/name/ma_20/change_pct 等列名，需就地改名保留数据。
#
# 每条: (表名, 旧列名, 新列名)
_COLUMN_RENAMES = [
    # 早期桌面版列名 → 上游字段名（仅保留确实需要改名的）
    ('etf_daily', 'code', 'stock_code'),
    ('etf_daily', 'turnover_rate', 'turnover'),
    ('etf_daily', 'ma_10', 'ma10'),
    ('etf_daily', 'ma_20', 'ma20'),
    ('etf_daily', 'ma_50', 'ma50'),
    ('etf_daily', 'ma_120', 'ma120'),
    ('etf_daily', 'ma_250', 'ma250'),
    ('etf_daily', 'vol_ma_5', 'vol_ma5'),
    ('etf_daily', 'vol_ma_10', 'vol_ma10'),
    ('etf_daily', 'vol_ma_20', 'vol_ma20'),
    ('etf_daily', 'vol_ma_50', 'vol_ma50'),
    ('etf_daily', 'updated_at', 'update_time'),
    ('stock_daily', 'code', 'stock_code'),
    ('stock_daily', 'ma_10', 'ma10'),
    ('stock_daily', 'ma_20', 'ma20'),
    ('stock_daily', 'ma_50', 'ma50'),
    ('stock_daily', 'ma_120', 'ma120'),
    ('stock_daily', 'ma_250', 'ma250'),
    ('stock_daily', 'vol_ma_5', 'vol_ma5'),
    ('stock_daily', 'vol_ma_10', 'vol_ma10'),
    ('stock_daily', 'vol_ma_20', 'vol_ma20'),
    ('stock_daily', 'vol_ma_50', 'vol_ma50'),
    ('stock_daily', 'updated_at', 'update_time'),
    ('sector_daily', 'code', 'stock_code'),
    ('sector_daily', 'ma_10', 'ma10'),
    ('sector_daily', 'ma_20', 'ma20'),
    ('sector_daily', 'ma_50', 'ma50'),
    ('sector_daily', 'ma_120', 'ma120'),
    ('sector_daily', 'ma_250', 'ma250'),
    ('sector_daily', 'vol_ma_5', 'vol_ma5'),
    ('sector_daily', 'vol_ma_10', 'vol_ma10'),
    ('sector_daily', 'vol_ma_20', 'vol_ma20'),
    ('sector_daily', 'vol_ma_50', 'vol_ma50'),
    ('sector_daily', 'updated_at', 'update_time'),
    ('index_daily', 'code', 'stock_code'),
    ('index_daily', 'updated_at', 'update_time'),
    ('stock_basics', 'code', 'stock_code'),
    ('stock_basics', 'name', 'stock_name'),
    ('etf_basics', 'updated_at', 'update_time'),
    ('sector_basics', 'updated_at', 'update_time'),
    ('index_basics', 'updated_at', 'update_time'),
]


def _table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info({table})')]


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def migrate_schema(conn: sqlite3.Connection) -> List[str]:
    """把旧版本表结构就地升级到对齐 YuQuant 的字段名（保留数据）。

    只在列名确实不匹配时改；已对齐的库不做任何操作（幂等）。
    SQLite 3.25+ 支持 RENAME COLUMN / DROP COLUMN。
    """
    changes: List[str] = []
    for table, old_col, new_col in _COLUMN_RENAMES:
        if not _table_exists(conn, table):
            continue
        cols = _table_columns(conn, table)
        if old_col not in cols:
            continue
        try:
            if new_col is None:
                conn.execute(f'ALTER TABLE {table} DROP COLUMN {old_col}')
                changes.append(f'{table}.{old_col} 已删除')
            elif new_col in cols:
                # 新旧列都在（半迁移状态）：保留新列，丢弃旧列
                conn.execute(f'ALTER TABLE {table} DROP COLUMN {old_col}')
                changes.append(f'{table}.{old_col} 已删除（{new_col} 已存在）')
            else:
                conn.execute(
                    f'ALTER TABLE {table} RENAME COLUMN {old_col} TO {new_col}')
                changes.append(f'{table}: {old_col} → {new_col}')
        except sqlite3.OperationalError as e:
            # 主键列或索引依赖时无法改名，退化为保留（后续 CREATE TABLE 会兜底）
            logger.warning(f'[DB] 迁移 {table}.{old_col} 失败（跳过）: {e}')
    if changes:
        for c in changes:
            logger.info(f'[DB] 表结构迁移: {c}')
    return changes


def _add_missing_columns(conn: sqlite3.Connection) -> List[str]:
    """补齐旧表缺失的列（CREATE TABLE IF NOT EXISTS 不会给已存在的表加列）。

    从 SCHEMA_SQL 里解析出每张表的期望列，对已存在的表执行 ADD COLUMN。
    新增列一律允许 NULL，避免旧数据违反约束。
    """
    import re
    added: List[str] = []

    # 解析 SCHEMA_SQL：CREATE TABLE IF NOT EXISTS xxx ( ... );
    for m in re.finditer(
            r'CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\n\);', SCHEMA_SQL, re.S):
        table, body = m.group(1), m.group(2)
        if not _table_exists(conn, table):
            continue
        existing = set(_table_columns(conn, table))
        # 按逗号拆分成独立的列定义（同行可能有多列：open REAL, high REAL, ...）
        for raw in body.split(','):
            line = raw.strip()
            if not line or line.startswith('--'):
                continue
            upper = line.upper()
            if upper.startswith(('PRIMARY KEY', 'UNIQUE', 'FOREIGN KEY', 'CONSTRAINT')):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            col, col_type = parts[0], parts[1]
            if col in existing:
                continue
            if col_type.upper() in ('PRIMARY', 'NOT', 'UNIQUE', 'DEFAULT', 'REFERENCES'):
                col_type = 'TEXT'
            try:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {col} {col_type}')
                added.append(f'{table}.{col}')
                existing.add(col)
            except sqlite3.OperationalError as e:
                logger.warning(f'[DB] 补列 {table}.{col} 失败: {e}')
    return added


# 早期版本擅自创建、上游并不存在的表：迁移时直接删除，避免残留
_OBSOLETE_TABLES = ['alerts', 'config', 'trade_dates']

# 早期版本臆造、上游任何文档都没有的列：迁移时删掉（上游确实存在的遗留字段一律保留）
_OBSOLETE_COLUMNS = {
    'etf_daily': ['name', 'pre_close', 'ma_5'],
    'index_daily': ['name', 'pre_close', 'vol', 'change_pct'],
    'sector_daily': ['name', 'pre_close', 'ma_5', 'stock_count', 'turnover_rate', 'change_pct'],
    'stock_daily': ['change_amount', 'ma_5', 'pre_close', 'turnover_rate'],
    'stock_basics': ['area', 'circ_mv', 'concept', 'float_share', 'industry', 'pb', 'pe_ttm',
                     'total_mv', 'total_share', 'updated_at'],
    'etf_basics': ['custody_fee', 'fund_type', 'list_date', 'management_fee', 'market',
                   'tracker_index'],
    'sector_basics': ['level', 'parent'],
    'accounts': ['available_cash', 'broker', 'id', 'market_value', 'name', 'profit_loss',
                 'total_asset', 'updated_at'],
    'positions': ['available_volume', 'code', 'cost_price', 'id', 'market_value', 'name',
                  'profit_loss', 'profit_loss_pct', 'updated_at', 'volume'],
    'watchlist': ['added_at', 'group_name', 'id', 'name', 'note'],
    'sync_tasks': ['data_type', 'finished_at', 'id', 'started_at', 'success_count', 'task_type'],
    'tdx_servers': ['id', 'latency_ms'],
}


def _expected_columns(table: str) -> Optional[List[str]]:
    """从 SCHEMA_SQL 解析某张表应有的列（顺序即定义顺序）。"""
    import re
    m = re.search(
        r'CREATE TABLE IF NOT EXISTS ' + table + r'\s*\((.*?)\n\);', SCHEMA_SQL, re.S)
    if not m:
        return None
    cols = []
    for raw in m.group(1).split(','):
        line = raw.strip()
        if not line or line.startswith('--'):
            continue
        if line.upper().startswith(('PRIMARY KEY', 'UNIQUE', 'FOREIGN KEY', 'CONSTRAINT')):
            continue
        cols.append(line.split()[0])
    return cols


def _rebuild_table(conn: sqlite3.Connection, table: str) -> Optional[str]:
    """按 SCHEMA_SQL 的定义重建表（保留同名列数据）。

    用于清不掉的多余列（主键列无法 DROP COLUMN）。
    步骤：建新表 → 搬同名列数据 → 删旧表 → 新表改名 → 补索引。
    """
    expected = _expected_columns(table)
    if not expected:
        return None
    existing = _table_columns(conn, table)
    common = [c for c in expected if c in existing]
    tmp = f'_rebuild_{table}'
    # 用新表定义建临时表
    import re
    m = re.search(
        r'(CREATE TABLE IF NOT EXISTS ' + table + r'\s*\(.*?\n\);)', SCHEMA_SQL, re.S)
    if not m:
        return None
    ddl = m.group(1).replace(f'CREATE TABLE IF NOT EXISTS {table}',
                             f'CREATE TABLE IF NOT EXISTS {tmp}')
    try:
        conn.execute(f'DROP TABLE IF EXISTS {tmp}')
        conn.execute(ddl)
        if common:
            cols = ','.join(common)
            conn.execute(f'INSERT INTO {tmp} ({cols}) SELECT {cols} FROM {table}')
        conn.execute(f'DROP TABLE {table}')
        conn.execute(f'ALTER TABLE {tmp} RENAME TO {table}')
        return f'{table} 已按上游定义重建（保留 {len(common)} 列数据）'
    except sqlite3.OperationalError as e:
        logger.warning(f'[DB] 重建表 {table} 失败: {e}')
        return None


def _drop_obsolete_columns(conn: sqlite3.Connection) -> List[str]:
    """删除早期版本臆造、上游不存在的列（仅当该列确实不在上游文档中）。"""
    dropped: List[str] = []
    for table, cols in _OBSOLETE_COLUMNS.items():
        if not _table_exists(conn, table):
            continue
        existing = set(_table_columns(conn, table))
        need_drop = [c for c in cols if c in existing]
        if not need_drop:
            continue
        # 先尝试逐列删除
        failed = []
        for col in need_drop:
            try:
                conn.execute(f'ALTER TABLE {table} DROP COLUMN {col}')
                dropped.append(f'{table}.{col}')
            except sqlite3.OperationalError:
                failed.append(col)
        # 删不掉（主键/索引依赖）则整表重建
        if failed:
            r = _rebuild_table(conn, table)
            if r:
                dropped.append(r)
            else:
                logger.warning(f'[DB] {table} 多余列无法清理: {failed}')
    if dropped:
        logger.info(f'[DB] 已清理 {len(dropped)} 处非上游列')
    return dropped


def _expected_column_types() -> Dict[str, Dict[str, str]]:
    """从 SCHEMA_SQL 解析每张表的 列名 → 声明类型。"""
    import re
    out: Dict[str, Dict[str, str]] = {}
    for m in re.finditer(
            r'CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\n\);', SCHEMA_SQL, re.S):
        table, body = m.group(1), m.group(2)
        cols: Dict[str, str] = {}
        for raw in body.split(','):
            line = raw.strip()
            if not line or line.startswith('--'):
                continue
            if line.upper().startswith(('PRIMARY KEY', 'UNIQUE', 'FOREIGN KEY', 'CONSTRAINT')):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            col, col_type = parts[0], parts[1].upper()
            if col_type in ('PRIMARY', 'NOT', 'UNIQUE', 'DEFAULT', 'REFERENCES'):
                col_type = 'TEXT'
            cols[col] = col_type
        out[table] = cols
    return out


def _sync_column_types(conn: sqlite3.Connection) -> List[str]:
    """已存在表的列声明类型与 SCHEMA_SQL 不一致时，按上游定义重建表。

    SQLite 的 ALTER TABLE 无法修改列类型，只能整表重建（_rebuild_table 会保留同名列数据）。
    典型场景：早期 sync_tasks 把 status/current_stock 声明为 INTEGER、completed_at 声明为
    REAL，而上游写入代码实际是字符串（pending/running/... 与 ISO 时间串）。
    """
    rebuilt: List[str] = []
    for table, expected in _expected_column_types().items():
        if not _table_exists(conn, table):
            continue
        actual = {r[1]: (r[2] or '').upper()
                  for r in conn.execute(f'PRAGMA table_info({table})')}
        diffs = [f'{c}:{actual[c]}→{t}'
                 for c, t in expected.items() if c in actual and actual[c] != t]
        if not diffs:
            continue
        r = _rebuild_table(conn, table)
        if r:
            rebuilt.append(f'{table} 列类型对齐（{", ".join(diffs)}）')
        else:
            logger.warning(f'[DB] {table} 列类型无法对齐: {diffs}')
    if rebuilt:
        for item in rebuilt:
            logger.info(f'[DB] 表结构迁移: {item}')
    return rebuilt


def _drop_obsolete_tables(conn: sqlite3.Connection) -> List[str]:
    """删除上游没有的表（早期版本臆造），只删空表或明确废弃的表。"""
    dropped: List[str] = []
    for t in _OBSOLETE_TABLES:
        if not _table_exists(conn, t):
            continue
        try:
            conn.execute(f'DROP TABLE {t}')
            dropped.append(t)
            logger.info(f'[DB] 已删除非上游表: {t}')
        except sqlite3.OperationalError as e:
            logger.warning(f'[DB] 删除表 {t} 失败: {e}')
    return dropped


def _backfill_chg_pct(conn: sqlite3.Connection) -> str:
    """兼容性回填：仅当 chg_pct 为空、change_pct 有值时才搬运。

    上游事实（已实测核对 2026-12-15）：
    - `chg_pct` 是**唯一权威涨跌幅字段**，所有文档 100% 有值
    - `change_pct` 在上游 `etf_daily` 中**基本全为 None**（仅历史遗留）
    - 上游 `app/server/api/etf.py:93` 是 `change_pct=latest.get('chg_pct')`，
      即对外 API 字段叫 change_pct、数据库字段叫 chg_pct

    因此本函数只在旧版桌面库（曾把涨跌幅存进 change_pct 列）上生效，
    不会覆盖任何上游真实数据。
    """
    try:
        if not _table_exists(conn, 'etf_daily'):
            return ''
        cols = set(_table_columns(conn, 'etf_daily'))
        if 'chg_pct' not in cols or 'change_pct' not in cols:
            return ''
        cur = conn.execute(
            'UPDATE etf_daily SET chg_pct = change_pct '
            'WHERE chg_pct IS NULL AND change_pct IS NOT NULL')
        if cur.rowcount:
            return f'etf_daily.chg_pct 由 change_pct 回填 {cur.rowcount} 行'
    except sqlite3.OperationalError as e:
        logger.warning(f'[DB] 回填 chg_pct 失败: {e}')
    return ''


def init_db(db_path: str) -> Dict[str, Any]:
    """初始化数据库：设置路径、建表、建索引、迁移旧表结构"""
    global _db_path
    _db_path = db_path
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    conn = _get_conn()
    try:
        # 顺序很重要：
        # 1) 旧列改名（保留数据）
        # 2) 建表（补建缺失的表）
        # 3) 补缺失列（CREATE TABLE IF NOT EXISTS 不会给旧表加列）
        migrated = migrate_schema(conn)
        conn.executescript(SCHEMA_SQL)
        added = _add_missing_columns(conn)
        # 3.1) 删除早期版本臆造、上游不存在的表/列
        dropped = _drop_obsolete_tables(conn)
        dropped += _drop_obsolete_columns(conn)
        # 3.1.1) 列声明类型与 SCHEMA_SQL 不一致时按上游定义重建（SQLite 不能改列类型）
        dropped += _sync_column_types(conn)
        # 3.2) 补列完成后再建索引（旧表缺列会导致 CREATE INDEX 失败）
        conn.executescript(INDEX_SQL)
        # 3.5) 旧库把涨跌幅存在 change_pct，而上游前端读 chg_pct，搬过去
        moved = _backfill_chg_pct(conn)
        if moved:
            migrated.append(moved)
        conn.commit()
        logger.info(f"[DB] 初始化完成: {db_path}")
        if migrated:
            logger.info(f"[DB] 共迁移 {len(migrated)} 处表结构")
        if added:
            logger.info(f"[DB] 共补齐 {len(added)} 个缺失列")
    except Exception as e:
        logger.error(f"[DB] 建表失败: {e}", exc_info=True)
        raise
    return {"success": True, "path": db_path,
            "migrated": bool(migrated or added or dropped),
            "dropped": dropped}


def get_db_path() -> Optional[str]:
    """返回当前数据库文件路径（未初始化时为 None）"""
    return _db_path


def _get_conn() -> sqlite3.Connection:
    """获取当前线程的数据库连接（WAL 模式）"""
    conn = getattr(_local, 'conn', None)
    if conn is None:
        if _db_path is None:
            raise RuntimeError("数据库未初始化，请先调用 db:init")
        conn = sqlite3.connect(_db_path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-32000")  # 32MB
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


def query(sql: str, params: Optional[List] = None) -> List[Dict]:
    """执行 SELECT，返回字典列表"""
    conn = _get_conn()
    try:
        cur = conn.execute(sql, params or [])
        rows = cur.fetchall()
        return [dict(row) for row in rows]
    except Exception as e:
        logger.error(f"[DB] 查询失败: {sql[:80]}... -> {e}")
        raise


def execute(sql: str, params: Optional[List] = None) -> Dict:
    """执行单条 INSERT/UPDATE/DELETE，返回变更信息"""
    conn = _get_conn()
    try:
        cur = conn.execute(sql, params or [])
        conn.commit()
        return {"changes": cur.rowcount, "last_insert_rowid": cur.lastrowid}
    except Exception as e:
        conn.rollback()
        logger.error(f"[DB] 执行失败: {sql[:80]}... -> {e}")
        raise


def execute_many(operations: List[Dict]) -> Dict:
    """事务批量执行：operations = [{"sql": ..., "params": [...]}, ...]"""
    conn = _get_conn()
    try:
        conn.execute("BEGIN")
        for op in operations:
            conn.execute(op["sql"], op.get("params") or [])
        conn.commit()
        return {"success": True, "count": len(operations)}
    except Exception as e:
        conn.rollback()
        logger.error(f"[DB] 事务失败: {e}")
        raise


def get_schema_info() -> Dict:
    """返回数据库表结构信息（便于调试/迁移）"""
    conn = _get_conn()
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    result = {}
    for t in tables:
        name = t['name']
        cols = conn.execute(f"PRAGMA table_info({name})").fetchall()
        result[name] = [dict(c) for c in cols]
    return result


# ============ 建表 SQL ============
# 一一对应 YuQuant 的 30 个 MongoDB 集合：表名=集合名，字段名=集合字段名（逐字一致）。
# 类型映射：str→TEXT, int/bool→INTEGER, float→REAL, datetime→TEXT(ISO),
#           list/dict/嵌套→TEXT(JSON)。主键取上游唯一索引，其余索引照搬。
SCHEMA_SQL = """
-- accounts（9 字段） PK=('account_id',)
CREATE TABLE IF NOT EXISTS accounts (
  account_id TEXT,
  account_name TEXT,
  created_at TEXT,
  current_cash REAL,
  initial_capital REAL,
  is_disable INTEGER,
  is_primary INTEGER,
  risk_ratio_per_trade REAL,
  update_time TEXT,
  PRIMARY KEY (account_id)
);

-- backfill_progress（8 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS backfill_progress (
  cursor TEXT,
  done INTEGER,
  done_codes TEXT,
  fixed_codes TEXT,
  stats TEXT,
  status INTEGER,
  total INTEGER,
  updated_at TEXT
);

-- base_data_daily（19 字段） PK=('date',)
CREATE TABLE IF NOT EXISTS base_data_daily (
  bti REAL,
  calendar_snapshot TEXT,
  cr10_pct REAL,
  cr5_pct REAL,
  date TEXT,
  down_count INTEGER,
  is_final INTEGER,
  ma20_pct REAL,
  ma250_pct REAL,
  ma50_pct REAL,
  nh INTEGER,
  nh_1m INTEGER,
  nh_3m INTEGER,
  nl INTEGER,
  nl_1m INTEGER,
  nl_3m INTEGER,
  total_amount REAL,
  up_count INTEGER,
  up_count_ratio REAL,
  PRIMARY KEY (date)
);

-- etf_alerts（15 字段） PK=('code', 'trade_date', 'reason')
CREATE TABLE IF NOT EXISTS etf_alerts (
  amount REAL,
  chg_pct REAL,
  close REAL,
  close_raw REAL,
  code TEXT,
  created_at TEXT,
  ene_lower REAL,
  ene_ma REAL,
  ene_upper REAL,
  month_status TEXT,
  name TEXT,
  reason TEXT,
  status INTEGER,
  trade_date TEXT,
  week_status TEXT,
  PRIMARY KEY (code, trade_date, reason)
);

-- etf_basics（4 字段） PK=('code',)
CREATE TABLE IF NOT EXISTS etf_basics (
  code TEXT,
  ene_backfilled INTEGER,
  name TEXT,
  update_time TEXT,
  PRIMARY KEY (code)
);

-- etf_daily（48 字段） PK=('stock_code', 'trade_date')
CREATE TABLE IF NOT EXISTS etf_daily (
  amount REAL,
  amplitude REAL,
  change REAL,
  change_pct REAL,
  chg_10d REAL,
  chg_120d REAL,
  chg_20d REAL,
  chg_250d REAL,
  chg_50d REAL,
  chg_5d REAL,
  chg_pct REAL,
  close REAL,
  close_raw REAL,
  data_source TEXT,
  derived_skipped INTEGER,
  high REAL,
  high_52w REAL,
  high_raw REAL,
  is_final INTEGER,
  is_stage2 INTEGER,
  low REAL,
  low_52w REAL,
  low_raw REAL,
  ma10 REAL,
  ma120 REAL,
  ma150 REAL,
  ma20 REAL,
  ma200 REAL,
  ma250 REAL,
  ma50 REAL,
  open REAL,
  open_raw REAL,
  rps_10 REAL,
  rps_120 REAL,
  rps_20 REAL,
  rps_250 REAL,
  rps_50 REAL,
  stage2_detail TEXT,
  stock_code TEXT,
  trade_date TEXT,
  turnover REAL,
  update_time TEXT,
  vol REAL,
  vol_ma10 REAL,
  vol_ma20 REAL,
  vol_ma5 REAL,
  vol_ma50 REAL,
  volume REAL,
  PRIMARY KEY (stock_code, trade_date)
);

-- etf_share_daily（7 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS etf_share_daily (
  code TEXT,
  exchange TEXT,
  name TEXT,
  shares REAL,
  source TEXT,
  trade_date TEXT,
  update_time TEXT
);

-- holidays（3 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS holidays (
  dates TEXT,
  update_time TEXT,
  year INTEGER
);

-- index_basics（7 字段） PK=('code',)
CREATE TABLE IF NOT EXISTS index_basics (
  code TEXT,
  is_disable INTEGER,
  market TEXT,
  name TEXT,
  pe_ttm REAL,
  tdx_code TEXT,
  update_time TEXT,
  PRIMARY KEY (code)
);

-- index_daily（24 字段） PK=('stock_code', 'trade_date')
CREATE TABLE IF NOT EXISTS index_daily (
  amount REAL,
  amplitude REAL,
  change REAL,
  chg_10d REAL,
  chg_120d REAL,
  chg_20d REAL,
  chg_250d REAL,
  chg_50d REAL,
  chg_5d REAL,
  chg_pct REAL,
  close REAL,
  data_source TEXT,
  data_type TEXT,
  high REAL,
  is_final INTEGER,
  low REAL,
  ma20 REAL,
  ma200 REAL,
  ma50 REAL,
  open REAL,
  stock_code TEXT,
  trade_date TEXT,
  update_time TEXT,
  volume REAL,
  PRIMARY KEY (stock_code, trade_date)
);

-- index_pe_daily（3 字段） PK=('code', 'date')
CREATE TABLE IF NOT EXISTS index_pe_daily (
  code TEXT,
  date TEXT,
  pe_ttm REAL,
  PRIMARY KEY (code, date)
);

-- industry_map（5 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS industry_map (
  chain TEXT,
  generated_at TEXT,
  industry TEXT,
  keyword TEXT,
  overview TEXT
);

-- market_daily（9 字段） PK=('trade_date',)
CREATE TABLE IF NOT EXISTS market_daily (
  active_sectors TEXT,
  ai_analysis TEXT,
  compute_time TEXT,
  group_stats TEXT,
  is_final INTEGER,
  low_position_sectors TEXT,
  new_high TEXT,
  overview TEXT,
  trade_date TEXT,
  PRIMARY KEY (trade_date)
);

-- monthly_summary（8 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS monthly_summary (
  generated_at TEXT,
  month INTEGER,
  position_source TEXT,
  prompt_version TEXT,
  sector_ranking TEXT,
  summary TEXT,
  week_count INTEGER,
  year INTEGER
);

-- positions（35 字段） PK=('position_id',)
CREATE TABLE IF NOT EXISTS positions (
  account_id TEXT,
  anchor_close REAL,
  asset_type TEXT,
  atr_entry REAL,
  avg_sell_price REAL,
  buy_date TEXT,
  buy_price REAL,
  buy_shares INTEGER,
  close_note TEXT,
  closed_at TEXT,
  created_at TEXT,
  holding_calendar_days INTEGER,
  holding_days INTEGER,
  initial_stop_loss_price REAL,
  last_sell_date TEXT,
  last_sell_price REAL,
  last_updated TEXT,
  note TEXT,
  position_id TEXT,
  realized_cost REAL,
  realized_pnl REAL,
  remaining_shares INTEGER,
  return_ratio REAL,
  risk_check_status TEXT,
  sell_date TEXT,
  sell_price REAL,
  sells TEXT,
  snapshot TEXT,
  sold_shares INTEGER,
  status INTEGER,
  stock_code TEXT,
  stock_name TEXT,
  suggested_max_shares INTEGER,
  take_profit_reference_price REAL,
  update_time TEXT,
  PRIMARY KEY (position_id)
);

-- sector_basics（10 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS sector_basics (
  block_type TEXT,
  code TEXT,
  is_disable INTEGER,
  name TEXT,
  source TEXT,
  stock_codes REAL,
  stock_count INTEGER,
  tdx_code TEXT,
  ths_code TEXT,
  update_time TEXT
);

-- sector_daily（46 字段） PK=('stock_code', 'trade_date')
CREATE TABLE IF NOT EXISTS sector_daily (
  amount REAL,
  amount_pct REAL,
  chg_10d REAL,
  chg_120d REAL,
  chg_20d REAL,
  chg_250d REAL,
  chg_50d REAL,
  chg_5d REAL,
  chg_pct REAL,
  close REAL,
  close_pct REAL,
  data_source TEXT,
  derived_skipped INTEGER,
  followers REAL,
  high REAL,
  high_52w REAL,
  is_final INTEGER,
  is_stage2 INTEGER,
  low REAL,
  low_52w REAL,
  ma10 REAL,
  ma120 REAL,
  ma150 REAL,
  ma20 REAL,
  ma200 REAL,
  ma250 REAL,
  ma5 REAL,
  ma50 REAL,
  main_force REAL,
  open REAL,
  pioneer REAL,
  rps_10 REAL,
  rps_120 REAL,
  rps_20 REAL,
  rps_250 REAL,
  rps_50 REAL,
  stage2_detail TEXT,
  stock_code TEXT,
  trade_date TEXT,
  update_time TEXT,
  vol REAL,
  vol_ma10 REAL,
  vol_ma20 REAL,
  vol_ma5 REAL,
  vol_ma50 REAL,
  vol_orig REAL,
  PRIMARY KEY (stock_code, trade_date)
);

-- stock_basics（13 字段） PK=('stock_code',)
CREATE TABLE IF NOT EXISTS stock_basics (
  delist_date TEXT,
  is_disable INTEGER,
  is_st INTEGER,
  list_date TEXT,
  liutongguben REAL,
  market TEXT,
  region TEXT,
  stock_code TEXT,
  stock_name TEXT,
  sub_industry TEXT,
  suspend INTEGER,
  update_time TEXT,
  zongguben REAL,
  PRIMARY KEY (stock_code)
);

-- stock_daily（55 字段） PK=('stock_code', 'trade_date')
CREATE TABLE IF NOT EXISTS stock_daily (
  amount REAL,
  amount_pct REAL,
  amplitude REAL,
  change REAL,
  change_pct REAL,
  chg_10d REAL,
  chg_120 REAL,
  chg_120d REAL,
  chg_20 REAL,
  chg_20d REAL,
  chg_250 REAL,
  chg_250d REAL,
  chg_50 REAL,
  chg_50d REAL,
  chg_5d REAL,
  chg_pct REAL,
  close REAL,
  close_pct REAL,
  data_source TEXT,
  data_type TEXT,
  high REAL,
  high_52w REAL,
  is_active INTEGER,
  is_final INTEGER,
  is_stage2 INTEGER,
  low REAL,
  low_52w REAL,
  ma10 REAL,
  ma120 REAL,
  ma150 REAL,
  ma20 REAL,
  ma200 REAL,
  ma250 REAL,
  ma5 REAL,
  ma50 REAL,
  open REAL,
  repaired_orig REAL,
  rps_10 REAL,
  rps_120 REAL,
  rps_20 REAL,
  rps_250 REAL,
  rps_50 REAL,
  rps_sum REAL,
  source_repaired REAL,
  stage2_detail TEXT,
  stock_code TEXT,
  trade_date TEXT,
  turnover REAL,
  update_time TEXT,
  vol REAL,
  vol_ma10 REAL,
  vol_ma20 REAL,
  vol_ma5 REAL,
  vol_ma50 REAL,
  volume REAL,
  PRIMARY KEY (stock_code, trade_date)
);

-- stock_restricted_release（10 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS stock_restricted_release (
  close_price REAL,
  created_at TEXT,
  float_ratio REAL,
  release_date TEXT,
  release_market_value REAL,
  release_shares REAL,
  release_type TEXT,
  stock_code TEXT,
  stock_name TEXT,
  updated_at TEXT
);

-- stock_status_daily（8 字段） PK=('type', 'code', 'trade_date')
CREATE TABLE IF NOT EXISTS stock_status_daily (
  code TEXT,
  day TEXT,
  month INTEGER,
  tdx_status TEXT,
  trade_date TEXT,
  type TEXT,
  update_time TEXT,
  week TEXT,
  PRIMARY KEY (type, code, trade_date)
);

-- stock_xdxr（3 字段） PK=('stock_code',)
CREATE TABLE IF NOT EXISTS stock_xdxr (
  fingerprint TEXT,
  stock_code TEXT,
  update_time TEXT,
  PRIMARY KEY (stock_code)
);

-- strong_sector_daily（17 字段） PK=('trade_date', 'sector_code')
CREATE TABLE IF NOT EXISTS strong_sector_daily (
  chg_pct REAL,
  close REAL,
  code TEXT,
  is_stage2 INTEGER,
  name TEXT,
  rank INTEGER,
  red_count INTEGER,
  red_ratio REAL,
  rps_10 REAL,
  rps_120 REAL,
  rps_50 REAL,
  rps_sum REAL,
  sector_code TEXT,
  sector_name TEXT,
  total_count INTEGER,
  trade_date TEXT,
  update_time TEXT,
  PRIMARY KEY (trade_date, sector_code)
);

-- strong_stock_daily（21 字段） PK=('trade_date','code')；照搬上游 tag 1.0.1 强股快照集合
CREATE TABLE IF NOT EXISTS strong_stock_daily (
  amount REAL,
  change_pct REAL,
  chg_5d REAL,
  close REAL,
  code TEXT,
  is_stage2 INTEGER,
  market TEXT,
  name TEXT,
  rank INTEGER,
  rps_10 REAL,
  rps_120 REAL,
  rps_20 REAL,
  rps_250 REAL,
  rps_50 REAL,
  tdx_day TEXT,
  tdx_month TEXT,
  tdx_status TEXT,
  tdx_week TEXT,
  trade_date TEXT,
  turnover REAL,
  update_time TEXT,
  PRIMARY KEY (trade_date, code)
);

-- sync_tasks（21 字段） PK=('task_id',)
-- 上游该集合当前 0 条文档，字段集由上游写入代码补全（用户已批准“方案 A”，
-- 登记为已批准差异，证据见 docs/parity/schema-parity.md §4）。
CREATE TABLE IF NOT EXISTS sync_tasks (
  cancelled_at TEXT,
  completed_at TEXT,
  completed_count INTEGER,
  created_at TEXT,
  current_step INTEGER,
  current_stock TEXT,
  current_stock_name TEXT,
  error TEXT,
  failed_at TEXT,
  failed_count INTEGER,
  failed_stocks TEXT,
  message TEXT,
  name TEXT,
  result TEXT,
  skipped_count INTEGER,
  sources TEXT,
  status TEXT,
  steps TEXT,
  task_id TEXT,
  total_count INTEGER,
  updated_at TEXT,
  PRIMARY KEY (task_id)
);

-- system_config（3 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS system_config (
  key TEXT,
  update_time TEXT,
  value TEXT
);

-- tdx_servers（5 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS tdx_servers (
  created_at TEXT,
  host TEXT,
  is_primary INTEGER,
  name TEXT,
  port INTEGER
);

-- watchlist（5 字段） PK=('code', 'type')
CREATE TABLE IF NOT EXISTS watchlist (
  code TEXT,
  created_at TEXT,
  mark TEXT,
  tdx_status TEXT,
  type TEXT,
  PRIMARY KEY (code, type)
);

-- watchlist_alerts（18 字段） PK=('code', 'trade_date', 'reason')
CREATE TABLE IF NOT EXISTS watchlist_alerts (
  chg_pct REAL,
  close REAL,
  close_raw REAL,
  code TEXT,
  created_at TEXT,
  ene_lower REAL,
  ene_ma REAL,
  ene_upper REAL,
  ma_period INTEGER,
  month_status TEXT,
  name TEXT,
  reason TEXT,
  status INTEGER,
  trade_date TEXT,
  type TEXT,
  vol REAL,
  vol_min REAL,
  week_status TEXT,
  PRIMARY KEY (code, trade_date, reason)
);

-- weekly_reviews（22 字段） PK=('account_id', 'period', 'period_start')
-- stock_alerts（16 字段）PK=('code', 'trade_date', 'reason')；上游唯一索引 code+trade_date+reason
CREATE TABLE IF NOT EXISTS stock_alerts (
  amount REAL,
  chg_pct REAL,
  close REAL,
  close_raw REAL,
  code TEXT,
  created_at TEXT,
  ene_lower REAL,
  ene_ma REAL,
  ene_upper REAL,
  month_status TEXT,
  name TEXT,
  reason TEXT,
  status INTEGER,
  trade_date TEXT,
  type TEXT,
  week_status TEXT,
  PRIMARY KEY (code, trade_date, reason)
);

CREATE TABLE IF NOT EXISTS weekly_reviews (
  account_id TEXT,
  account_name TEXT,
  commentary TEXT,
  discipline TEXT,
  end_date TEXT,
  equity_curve TEXT,
  generated_at TEXT,
  period TEXT,
  period_end TEXT,
  period_label TEXT,
  period_start TEXT,
  prev_trade_day TEXT,
  quality TEXT,
  start_date TEXT,
  summary TEXT,
  trade_day_count INTEGER,
  trade_days TEXT,
  trades TEXT,
  update_time TEXT,
  week_end TEXT,
  week_label TEXT,
  week_start TEXT,
  PRIMARY KEY (account_id, period, period_start)
);

-- weekly_summary（13 字段） 无唯一索引
CREATE TABLE IF NOT EXISTS weekly_summary (
  ai_position_range TEXT,
  dates TEXT,
  generated_at TEXT,
  month INTEGER,
  position_consistency TEXT,
  position_range TEXT,
  position_source TEXT,
  prompt_version TEXT,
  rule_position TEXT,
  sector_ranking TEXT,
  summary TEXT,
  week_index INTEGER,
  year INTEGER
);

-- 步骤耗时统计（上游 tag 1.0.1 pipeline_timings 集合；独立于 sync_tasks，任务清理不会清空）
CREATE TABLE IF NOT EXISTS pipeline_timings (
    task_id TEXT,
    task_name TEXT,
    step_key TEXT,
    step_name TEXT,
    trade_date TEXT,
    duration_seconds REAL,
    timings TEXT,
    created_at TEXT,
    rss_mb REAL,
    load TEXT
);
CREATE INDEX IF NOT EXISTS created_at_desc ON pipeline_timings (created_at DESC);
CREATE INDEX IF NOT EXISTS task_id_idx ON pipeline_timings (task_id ASC);

-- stage2_detail 清理进度游标（上游 tag 1.0.1 factor_meta 集合，3 文档，无唯一索引）
-- 上游 _id 为业务键 'stage2_prune:{coll}'，桌面 calendar_db 将 _id 映射为 rowid，
-- 按业务键 find_one 退化为每次初始化（仅性能降级，不影响清理正确性）；
-- 写入仅落 pruned_before/updated_at 两列，与上游字段集一致。
CREATE TABLE IF NOT EXISTS factor_meta (
    pruned_before TEXT,
    updated_at TEXT
);

"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_etf_alerts_trade_date_created_at_code ON etf_alerts (trade_date, created_at, code);
CREATE INDEX IF NOT EXISTS idx_etf_daily_trade_date ON etf_daily (trade_date);
CREATE INDEX IF NOT EXISTS idx_index_daily_trade_date ON index_daily (trade_date);
CREATE INDEX IF NOT EXISTS idx_positions_account_id_status ON positions (account_id, status);
CREATE INDEX IF NOT EXISTS idx_positions_stock_code ON positions (stock_code);
CREATE INDEX IF NOT EXISTS idx_sector_daily_trade_date ON sector_daily (trade_date);
CREATE INDEX IF NOT EXISTS idx_stock_basics_market ON stock_basics (market);
CREATE INDEX IF NOT EXISTS idx_stock_daily_trade_date ON stock_daily (trade_date);
CREATE INDEX IF NOT EXISTS idx_stock_status_daily_type_trade_date_day_week_month ON stock_status_daily (type, trade_date, day, week, month);
CREATE INDEX IF NOT EXISTS idx_strong_sector_daily_trade_date ON strong_sector_daily (trade_date);
CREATE INDEX IF NOT EXISTS idx_strong_stock_daily_trade_date ON strong_stock_daily (trade_date);
CREATE INDEX IF NOT EXISTS idx_sync_tasks_updated_at ON sync_tasks (updated_at);
CREATE INDEX IF NOT EXISTS idx_watchlist_alerts_trade_date_created_at_code ON watchlist_alerts (trade_date, created_at, code);
CREATE INDEX IF NOT EXISTS idx_stock_alerts_trade_date_created_at_code ON stock_alerts (trade_date, created_at, code);
"""
