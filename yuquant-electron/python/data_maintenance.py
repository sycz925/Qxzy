# -*- coding: utf-8 -*-
"""
数据维护服务 —— 照搬 YuQuant tag 1.0.0 @ 4625565：
- 对比任务：app/server/services/factors_service.py::_run_compare_stocks_task / _run_compare_sectors_task
- 个股诊断：app/server/services/stock_diagnose_service.py（全量，四步骤）
- 导入端点：app/server/api/factors.py
    * /sectors/import-excel（sectors/import-excel 预览 + 后台验证导入）
    * /import-stocks（次新股导入 + 后台 _sync_new_stocks 拉日线）
    * /import-sectors（待更新板块导入）
- 落库数学：app/data/db.py::bulk_upsert_daily_data + calculate_percentile_fields

桌面端已批准差异（存储/进程适配，业务逻辑不变）：
- MongoDB 查询 → SQLite（db.query/db.execute/db.execute_many）
- 任务存储复用 sync_tasks 表（差异方案 A，task_service）；compare 任务的 result
  存 sync_tasks.result 列，compare-status 直接读取（_serialize 不含 result，与上游一致）
- HTTP multipart 上传 → JSON-RPC base64（filename + content_b64）
- bulk_upsert_daily_data / calculate_percentile_fields → SQLite 等价实现（同一公式、同一列名）
- _sync_new_stocks / load_tdx_tradable_codes 连接走桌面已移植的 _make_api（握手包）：
  裸 TdxHq_API 的旧版 setup 被当前服务器拒绝，与 get_stock_daily 移植时同一决策
- calculate_all_derived_fields → _calc_percentile_fields（上游对 sector/stock 的
  percentiles 阶段只更新最新交易日的 close_pct/amount_pct，桌面保持同一口径）
"""
import base64
import io
import json
import logging
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, __file__[: __file__.rfind('/')])

import numpy as np
import pandas as pd

import db as db_module
import holidays
import pytdx_source
import task_service

logger = logging.getLogger(__name__)


# ==================== ① 对比任务（factors_service.py:494-657） ====================

def _run_compare_stocks_task(task_id):
    """后台执行个股对比任务：基于次新股板块成分股对比本地，排除北交所"""
    try:
        # 1. 获取本地所有股票代码
        task_service.update_progress(task_id, current_stock_name='获取本地数据')
        local_codes = set(
            row['stock_code'] for row in db_module.query('SELECT stock_code FROM stock_basics')
        )

        # 2. 从 pytdx 获取次新股板块成分股（排除北交所）
        task_service.update_progress(task_id, current_stock_name='获取次新股板块')
        blocks = pytdx_source.get_concept_blocks() or []
        remote_stocks = []
        seen_codes = set()
        for block in blocks:
            if '次新股' not in block.get('name', ''):
                continue
            for code in block.get('stock_codes', []):
                if (code and len(code) == 6 and code.isdigit()
                        and code not in seen_codes
                        and not code.startswith(('92', '8', '4'))):
                    seen_codes.add(code)
                    remote_stocks.append({
                        'stock_code': code,
                        'stock_name': '',
                        'market': 1 if code.startswith('6') else 0,
                    })

        # 3. 找出本地缺失的股票
        task_service.update_progress(task_id, current_stock_name='对比数据')
        remote_set = {s['stock_code'] for s in remote_stocks}
        new_codes = remote_set - local_codes
        new_stocks = [s for s in remote_stocks if s['stock_code'] in new_codes]
        new_stocks.sort(key=lambda x: x['stock_code'])

        # 4. 补全缺失股票名称（pytdx 遍历两市，无外部依赖）
        if new_stocks:
            task_service.update_progress(task_id, current_stock_name='补全股票名称')
            try:
                df = pytdx_source.get_stock_basics()
                if df is not None and not df.empty:
                    name_map = dict(zip(df['stock_code'], df['stock_name']))
                    for s in new_stocks:
                        s['stock_name'] = name_map.get(s['stock_code'], s['stock_code'])
            except Exception as e:
                logger.warning(f"获取股票名称失败: {e}")

        # 5. 存储结果并完成
        _set_task_result(task_id, {
            'local_count': len(local_codes),
            'remote_count': len(remote_set),
            'new_count': len(new_stocks),
            'new_stocks': new_stocks,
        })
        task_service.complete_task(task_id, '对比完成')

    except Exception as e:
        logger.error(f"对比个股任务失败: {e}")
        task_service.fail_task(task_id, str(e)[:200])


def _run_compare_sectors_task(task_id):
    """后台执行板块对比任务：区分「新增板块」（本地没有）与「待更新板块」（成分股变化）"""
    try:
        # 1. 获取本地所有板块（名称→code，code→板块）
        task_service.update_progress(task_id, current_stock_name='获取本地数据')
        local_name_to_code = {}
        local_sector_by_code = {}
        for doc in db_module.query('SELECT name, stock_codes, code FROM sector_basics'):
            name = doc.get('name') or ''
            code = doc.get('code') or ''
            if name:
                local_name_to_code[name] = code
            if code:
                local_sector_by_code[code] = doc

        # 2. 从 pytdx 获取远程板块列表
        task_service.update_progress(task_id, current_stock_name='连接pytdx获取板块')
        remote_sectors = []

        try:
            blocks = pytdx_source.get_concept_blocks()
            for block in blocks:
                name = block.get('name', '')
                stock_codes = block.get('stock_codes', [])
                if name and stock_codes:
                    code = local_name_to_code.get(name, '')
                    remote_sectors.append({
                        'code': code,
                        'name': name,
                        'stock_count': len(stock_codes),
                        'stock_codes': stock_codes[:10],
                        'all_stock_codes': stock_codes,
                    })
        except Exception as e:
            logger.warning(f"获取pytdx板块失败: {e}")

        # 3. 对比：分为「新增板块」与「待更新板块」
        task_service.update_progress(task_id, current_stock_name='对比数据')
        new_sectors = []      # 新增：本地没有，pytdx 板块文件不含 885xxx 代码，需 Excel 导入
        update_sectors = []   # 待更新：本地已有，成分股变化
        for sector in remote_sectors:
            code = sector.get('code', '')
            stock_codes = sector.get('all_stock_codes', [])

            # 本地没有此板块（名称匹配不到 code）→ 新增
            if not code:
                new_sectors.append({
                    'code': '',
                    'name': sector.get('name', ''),
                    'stock_count': len(stock_codes),
                    'stock_codes': stock_codes[:10],
                    'all_stock_codes': stock_codes,
                    'status': '新增',
                })
                continue

            local = local_sector_by_code.get(code)
            if not local:
                continue
            # 成分股相同则忽略，不同则标记「待更新」（桌面 stock_codes 为 JSON 文本）
            if set(_decode_stock_codes(local.get('stock_codes'))) == set(stock_codes):
                continue
            sector['status'] = '待更新'
            update_sectors.append(sector)

        update_sectors.sort(key=lambda x: -x['stock_count'])
        new_sectors.sort(key=lambda x: -x['stock_count'])

        # 4. 存储结果并完成
        _set_task_result(task_id, {
            'local_count': len(local_sector_by_code),
            'remote_count': len(remote_sectors),
            'new_count': len(new_sectors),
            'update_count': len(update_sectors),
            'new_sectors': new_sectors,
            'update_sectors': update_sectors,
        })
        task_service.complete_task(task_id, '对比完成')

    except Exception as e:
        logger.error(f"对比板块任务失败: {e}")
        task_service.fail_task(task_id, str(e)[:200])


def _decode_stock_codes(value) -> list:
    """sector_basics.stock_codes 桌面存 JSON 文本；空/解析失败按空列表（上游为 list）。"""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def _set_task_result(task_id: str, result: dict):
    """上游 task_repo.update_task_progress(task_id, result=...) → sync_tasks.result 列"""
    db_module.execute(
        'UPDATE sync_tasks SET result=?, updated_at=? WHERE task_id=?',
        (json.dumps(result, ensure_ascii=False), task_service._now(), task_id))


def compare_start(kind: str) -> Dict[str, Any]:
    """上游 factors.py:541-553（compare-stocks / compare-sectors）"""
    if kind == 'stocks':
        name = '次新股对比'
        step = {'key': 'compare_stocks', 'name': '次新股对比',
                'total_count': 1, 'completed_count': 0}
    else:
        name = '板块对比'
        step = {'key': 'compare_sectors', 'name': '板块对比',
                'total_count': 1, 'completed_count': 0}
    # 必须用 create_task 内部生成的 task_id（否则前端轮询不到任务）
    task_id = task_service.create_task(name, [step])
    threading.Thread(
        target=_run_compare_stocks_task if kind == 'stocks' else _run_compare_sectors_task,
        args=(task_id,), daemon=True).start()
    return {'success': True, 'task_id': task_id}


def compare_status(task_id: str) -> Dict[str, Any]:
    """上游 factors.py:799-812（compare-status）：_serialize 不含 result，直查任务行"""
    rows = db_module.query('SELECT * FROM sync_tasks WHERE task_id=?', (task_id,))
    if not rows:
        return {'success': False, 'message': '任务不存在'}
    task = rows[0]
    completed = task.get('status') == 'completed'
    result = None
    if task.get('result'):
        try:
            result = json.loads(task['result'])
        except Exception:
            result = None
    return {
        'success': True,
        'status': task.get('status') or 'idle',
        'step': task.get('current_stock_name') or '',
        'progress': '100%' if completed else '',
        'result': result,
        'error': task.get('message') or task.get('error') or '',
    }


# ==================== ② 个股诊断（stock_diagnose_service.py 全量） ====================

STEP_KEYS = ('names', 'shares', 'delisted', 'basics')
STEP_NAMES = ('更新名称', '更新流通股本', '清理退市个股', '补齐基础字段')
SHARE_RECONNECT_EVERY = 500     # 每刷 500 只重连一次行情服务器
SHARE_BATCH_SIZE = 500          # bulk_write 批次
SHARE_DIFF_RATIO = 0.001        # 股本变化 < 0.1% 视为未变（pytdx 偶尔有个位数抖动）

DELIST_CONFIRMED = 'delisted'   # 确认摘牌：行情列表里已经没有它了
DELIST_PENDING = 'pending'      # 还没摘牌：仍在退市整理期交易 / 停牌待摘牌 / 公告了但日期没到

ProgressCb = Optional[Callable[[int, int, int, str], None]]


# ==================== 名称口径（纯函数，便于单测）====================

def _normalize_name(name: str) -> str:
    """名称规范化：去空格、全角转半角"""
    if not name:
        return ''
    name = name.replace(' ', '').replace('\u3000', '')
    out = []
    for ch in name:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return ''.join(out)


def _split_st(name: str) -> Tuple[str, str]:
    """拆分 ST/*ST 标记与核心名，返回 (标记, 核心名)"""
    if name.startswith('*ST'):
        return '*ST', name[3:]
    if name.startswith('ST'):
        return 'ST', name[2:]
    return '', name


def _decide_name_fix(local_name: str, remote_name: str) -> Optional[Dict[str, str]]:
    """判断单个股票的改名动作（只处理名称，退市由调用处按 status/outDate 处理）。

    返回 None（无变化）或 {'action': 'fix', 'name': 新名}。
    规则：截断补全、改名更新、ST/*ST 标记保留、空格/全角清洗。
    """
    ln = _normalize_name(local_name)
    rn = _normalize_name(remote_name)

    if ln == rn:
        # 语义一致但本地含空格/全角 → 清洗规范化（如 "南  玻Ａ" → "南玻A"）
        if local_name != ln:
            return {'action': 'fix', 'name': ln}
        return None

    l_st, l_core = _split_st(ln)
    r_st, r_core = _split_st(rn)

    if l_core == r_core:
        new_name = (r_st or l_st) + r_core          # 只有 ST 标记差异 → 跟 baostock 走
    else:
        new_name = (l_st or r_st) + r_core          # 截断补全 / 改名 → 用 baostock 核心名

    if new_name == ln:
        return None
    return {'action': 'fix', 'name': new_name}


def _market_of(code: str) -> str:
    return 'SH' if code[:1] in ('6', '9') else 'SZ'


def _market_of_tdx(code: str) -> int:
    """pytdx get_finance_info 的 market 参数：1=沪，0=深"""
    return 1 if code[:1] in ('6', '9') else 0


# ==================== baostock 全量基础表 ====================

def load_baostock_basics() -> Dict[str, Dict[str, Any]]:
    """{code: {name, ipo_date, out_date, status}}，只取 type=1（股票）"""
    import baostock as bs

    lg = bs.login()
    if lg.error_code != '0':
        raise RuntimeError(f"baostock 登录失败: {lg.error_msg}")
    remote: Dict[str, Dict[str, Any]] = {}
    try:
        rs = bs.query_stock_basic()
        while (rs.error_code == '0') & rs.next():
            row = rs.get_row_data()   # [code, code_name, ipoDate, outDate, type, status]
            if row[4] != '1':
                continue
            remote[row[0].split('.')[1]] = {
                'name': row[1],
                'ipo_date': (row[2] or '').replace('-', ''),
                'out_date': (row[3] or '').replace('-', ''),
                'status': row[5],
            }
    finally:
        bs.logout()
    return remote


def load_tdx_tradable_codes() -> set:
    """TDX 证券列表里的全部代码。

    「停牌」的股票照样在列表里（只是没成交），真正摘牌后服务器会把代码从列表删掉 ——
    所以「在不在列表」是区分「停牌/退市整理期」和「已摘牌」最可靠的判据。
    取不到时返回空集，调用方要按「未知」处理，不能当成「不在列表」。
    """
    api = None
    for host, port in pytdx_source.TDX_SERVERS:
        api = pytdx_source._make_api(host, port)
        if api:
            break
    if not api:
        logger.warning('[个股诊断] 行情服务器都连不上，退市判定降级为只看 baostock')
        return set()
    codes: set = set()
    try:
        for market in (0, 1):
            start = 0
            while True:
                page = api.get_security_list(market, start) or []
                if not page:
                    break
                codes.update(item['code'] for item in page)
                start += len(page)
                if len(page) < 1000:
                    break
    except Exception as ex:
        logger.warning(f'[个股诊断] 取行情列表失败：{ex}')
    finally:
        try:
            api.disconnect()
        except Exception:
            pass
    logger.info(f'[个股诊断] 行情列表 {len(codes)} 个代码')
    return codes


def classify_delist(info: Dict[str, Any], tradable_codes: Optional[set],
                    today: str = None) -> Optional[Dict[str, Any]]:
    """把「退市信号」分成两种状态，返回 None 表示不是退市股。

    信号来源（任一）：baostock status=0 / 有 outDate / 名称含「退」。
      - 还在 TDX 行情列表里 -> pending：能交易（退市整理期）或只是停牌待摘牌，**不禁用**
      - outDate 还没到      -> pending：已公告未到期，**不禁用**
      - 其余（不在列表且已到期） -> delisted：确认摘牌，is_disable=True
    `tradable_codes` 为 None 表示没取到列表（降级），此时只按日期判断。
    """
    name = info.get('name') or ''
    status = (info.get('status') or '1').strip()
    out_date = (info.get('out_date') or '').strip()
    signal = ('退' in name) or (status == '0') or bool(out_date)
    if not signal:
        return None

    if tradable_codes is not None and (info.get('code') or '') in tradable_codes:
        return {'state': DELIST_PENDING, 'delist_date': out_date or None,
                'reason': '仍在行情列表（退市整理期或停牌待摘牌）'}
    if out_date and today and out_date > today:
        return {'state': DELIST_PENDING, 'delist_date': out_date, 'reason': '退市日未到'}
    return {'state': DELIST_CONFIRMED, 'delist_date': out_date or None,
            'reason': '不在行情列表且退市日已到'}


# ==================== 四个诊断步骤 ====================

def diagnose_names(db, remote: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """① 更新名称：截断补全 / 改名 / ST 标记"""
    fixed = 0
    samples: List[str] = []
    for code, info in remote.items():
        rows = db_module.query(
            'SELECT stock_name FROM stock_basics WHERE stock_code=?', (code,))
        if not rows:
            continue
        decision = _decide_name_fix(rows[0].get('stock_name') or '', info.get('name', ''))
        if not decision:
            continue
        db_module.execute(
            'UPDATE stock_basics SET stock_name=?, update_time=? WHERE stock_code=?',
            (decision['name'], task_service._now(), code))
        fixed += 1
        if len(samples) < 10:
            samples.append(f"{code} {rows[0].get('stock_name')}→{decision['name']}")
    logger.info(f'[个股诊断] 名称更新 {fixed} 个 {samples}')
    return {'fixed': fixed, 'samples': samples}


def _fetch_share_chunk(chunk: List[str], servers) -> List[Tuple[str, float, float]]:
    """一个线程拉一小批股本（每个线程独立连接，pytdx 是阻塞 IO）。"""
    api = None
    for host, port in servers:
        api = pytdx_source._make_api(host, port)
        if api:
            break
    if api is None:
        raise RuntimeError('通达信行情服务器全部连接失败，无法更新股本')
    out: List[Tuple[str, float, float]] = []
    try:
        for code in chunk:
            try:
                info = api.get_finance_info(_market_of_tdx(code), code) or {}
            except Exception as ex:
                logger.debug(f'get_finance_info 失败 {code}: {ex}')
                info = {}
            out.append((code, float(info.get('liutongguben') or 0), float(info.get('zongguben') or 0)))
    finally:
        try:
            api.disconnect()
        except Exception:
            pass
    return out


def diagnose_shares(db, progress_cb: ProgressCb = None, step_idx: int = 1,
                    limit: Optional[int] = None, workers: int = 6,
                    chunk_size: int = 100) -> Dict[str, Any]:
    """② 更新股本：pytdx get_finance_info → liutongguben / zongguben（单位：股）

    单连接实测 31ms/只，5000 只串行要 3 分钟；这里按 chunk 分给 6 个线程各持一条连接，
    通常 30-60 秒完成。写库仍由主线程批量写，避免并发写同一张表。
    """
    rows_src = db_module.query(
        'SELECT stock_code, stock_name, liutongguben, zongguben FROM stock_basics '
        'WHERE is_disable IS NULL OR is_disable != 1')
    matrix = {d['stock_code']: d for d in rows_src}
    codes = list(matrix.keys())
    if limit:
        codes = codes[:limit]
    total = len(codes)
    if not total:
        return {'updated': 0, 'unchanged': 0, 'failed': 0, 'samples': []}

    chunks = [codes[i:i + chunk_size] for i in range(0, total, chunk_size)]
    updated = unchanged = failed = 0
    samples: List[str] = []
    done = 0

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(chunks)))) as ex:
        futures = {ex.submit(_fetch_share_chunk, c, list(pytdx_source.TDX_SERVERS)): c for c in chunks}
        for fut in as_completed(futures):
            try:
                rows = fut.result()
            except Exception as ex_:
                logger.warning(f'[个股诊断] 股本分片失败: {ex_}')
                failed += len(futures[fut])
                done += len(futures[fut])
                continue

            ops: List[Dict[str, Any]] = []
            for code, lt, zg in rows:
                doc = matrix.get(code) or {}
                if lt <= 0 and zg <= 0:
                    failed += 1
                    continue
                set_doc: Dict[str, Any] = {}
                for field, new_val in (('liutongguben', lt), ('zongguben', zg)):
                    if new_val <= 0:
                        continue
                    old_val = float(doc.get(field) or 0)
                    if old_val > 0 and abs(new_val - old_val) / old_val < SHARE_DIFF_RATIO:
                        continue
                    set_doc[field] = new_val
                    if len(samples) < 10:
                        samples.append(f"{code} {doc.get('stock_name')} {field}: {old_val:.0f}→{new_val:.0f}")
                if set_doc:
                    set_doc['update_time'] = task_service._now()
                    cols = ', '.join(f'{k}=?' for k in set_doc)
                    ops.append({'sql': f'UPDATE stock_basics SET {cols} WHERE stock_code=?',
                                'params': list(set_doc.values()) + [code]})
                    updated += 1
                else:
                    unchanged += 1
            if ops:
                try:
                    db_module.execute_many(ops)
                except Exception as e:
                    logger.error(f'[个股诊断] 股本批量写库失败: {e}')

            done += len(rows)
            if progress_cb:
                progress_cb(step_idx, done, total, f'刷新股本 {done}/{total}')

    logger.info(f'[个股诊断] 股本更新 {updated} 个, 未变 {unchanged}, 取不到 {failed}')
    return {'updated': updated, 'unchanged': unchanged, 'failed': failed, 'samples': samples}


def diagnose_delisted(db, remote: Dict[str, Dict[str, Any]],
                      tradable_codes: Optional[set] = None,
                      today: str = None) -> Dict[str, Any]:
    """③ 清理退市个股：确认摘牌的 is_disable=True；还在交易/待摘牌的只记 delist_date。

    「停牌」和「退市」必须分开：停牌股、退市整理期的股票仍在 TDX 行情列表里，禁用了就查不到、
    持仓也显示不出来。只有行情列表里已经消失、且退市日已到的，才算确认摘牌。
    """
    disabled = revived = pending = 0
    samples: List[str] = []
    today = today or datetime.now().strftime('%Y%m%d')

    for code, info in remote.items():
        state = classify_delist({'code': code, **info}, tradable_codes, today)
        if not state:
            continue
        rows = db_module.query(
            'SELECT stock_name, is_disable, delist_date FROM stock_basics WHERE stock_code=?',
            (code,))
        if not rows:
            continue
        doc = rows[0]
        set_doc: Dict[str, Any] = {'update_time': task_service._now()}
        if state['delist_date']:
            set_doc['delist_date'] = state['delist_date']

        if state['state'] == DELIST_CONFIRMED:
            if doc.get('is_disable') in (1, '1', True) and doc.get('delist_date') == state['delist_date']:
                continue
            set_doc['is_disable'] = 1
            _update_stock_basics(code, set_doc)
            disabled += 1
            if len(samples) < 10:
                samples.append(f"{code} {doc.get('stock_name')} 禁用（{state['reason']}）")
        else:
            pending += 1
            if doc.get('is_disable') in (1, '1', True):      # 之前误禁的（其实还在交易）恢复启用
                set_doc['is_disable'] = 0
                _update_stock_basics(code, set_doc)
                revived += 1
                if len(samples) < 10:
                    samples.append(f"{code} {doc.get('stock_name')} 恢复启用（{state['reason']}）")
            elif state['delist_date'] and doc.get('delist_date') != state['delist_date']:
                _update_stock_basics(code, set_doc)

    logger.info(f'[个股诊断] 退市：禁用 {disabled} 个，恢复启用 {revived} 个，'
                f'待摘牌 {pending} 个 {samples}')
    return {'disabled': disabled, 'revived': revived, 'pending': pending, 'samples': samples}


def _update_stock_basics(code: str, set_doc: Dict[str, Any]):
    cols = ', '.join(f'{k}=?' for k in set_doc)
    db_module.execute(f'UPDATE stock_basics SET {cols} WHERE stock_code=?',
                      list(set_doc.values()) + [code])


def diagnose_basics(db, remote: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """④ 补齐基础字段：list_date（缺才补）/ is_st 同步 / market 补全"""
    filled_date = synced_st = filled_market = 0
    for code, info in remote.items():
        rows = db_module.query(
            'SELECT stock_name, list_date, is_st, market FROM stock_basics WHERE stock_code=?',
            (code,))
        if not rows:
            continue
        doc = rows[0]
        set_doc: Dict[str, Any] = {}
        ipo = (info.get('ipo_date') or '').strip()
        if ipo and len(ipo) == 8 and not doc.get('list_date'):
            set_doc['list_date'] = ipo
            filled_date += 1
        want_st = 'ST' in (doc.get('stock_name') or '').upper()
        if want_st != bool(doc.get('is_st')):
            set_doc['is_st'] = 1 if want_st else 0
            synced_st += 1
        if not doc.get('market'):
            set_doc['market'] = _market_of(code)
            filled_market += 1
        if set_doc:
            set_doc['update_time'] = task_service._now()
            _update_stock_basics(code, set_doc)
    logger.info(f'[个股诊断] 基础字段：补上市日期 {filled_date}, 同步 ST {synced_st}, 补市场 {filled_market}')
    return {'list_date': filled_date, 'is_st': synced_st, 'market': filled_market}


# ==================== 编排 ====================

def diagnose_stock_basics(progress_cb: ProgressCb = None,
                          steps: Tuple[str, ...] = STEP_KEYS,
                          share_limit: Optional[int] = None) -> Dict[str, Any]:
    """个股诊断总入口。progress_cb(step_idx, done, total, message)。

    执行顺序与 STEP_KEYS 一致（names → shares → delisted → basics），
    每个步骤开始/结束都回报一次进度，供任务中心把 step 状态从 pending 切到 running/completed。
    """
    result: Dict[str, Any] = {'steps': []}
    idx = {k: i for i, k in enumerate(STEP_KEYS)}

    def _report(step_idx: int, done: int, total: int, msg: str):
        if progress_cb:
            try:
                progress_cb(step_idx, done, total, msg)
            except Exception:
                pass

    remote: Dict[str, Dict[str, Any]] = {}
    need_remote = any(k in steps for k in ('names', 'delisted', 'basics'))
    if need_remote:
        _report(idx['names'] if 'names' in steps else idx['delisted'], 0, 1,
                '连接 baostock 并查询股票基础表...')
        remote = load_baostock_basics()
        logger.info(f'[个股诊断] baostock 返回 {len(remote)} 只')

    if 'names' in steps:
        _report(idx['names'], 0, 1, f'对比 {len(remote)} 只的名称')
        names = diagnose_names(None, remote)
        result['names'] = names
        result['steps'].append({'key': 'names', 'message': f"更新名称 {names['fixed']} 个"})

    if 'shares' in steps:
        _report(idx['shares'], 0, 1, '准备刷新股本...')
        shares = diagnose_shares(None, progress_cb=progress_cb, step_idx=idx['shares'], limit=share_limit)
        result['shares'] = shares
        result['steps'].append({'key': 'shares',
                                'message': f"更新股本 {shares['updated']} 个（未变 {shares['unchanged']}，"
                                           f"取不到 {shares['failed']}）"})

    if 'delisted' in steps:
        _report(idx['delisted'], 0, 1, '对比行情列表判断停牌 / 摘牌...')
        tradable = load_tdx_tradable_codes()
        if not tradable:
            logger.warning('[个股诊断] 行情列表为空，退市判定降级（只看日期，不停牌保护）')
        delisted = diagnose_delisted(None, remote, tradable_codes=tradable or None)
        result['delisted'] = delisted
        result['steps'].append({'key': 'delisted',
                                'message': f"清理退市 {delisted['disabled']} 个"
                                           f"（待摘牌 {delisted['pending']}，恢复启用 {delisted['revived']}）"})

    if 'basics' in steps:
        _report(idx['basics'], 0, 1, '补齐基础字段...')
        basics = diagnose_basics(None, remote)
        result['basics'] = basics
        result['steps'].append({'key': 'basics',
                                'message': f"补齐字段 上市日期 {basics['list_date']} / ST {basics['is_st']}"})

    result['summary'] = '；'.join(s['message'] for s in result['steps']) or '无变化'
    logger.info(f'[个股诊断] 完成：{result["summary"]}')
    return result


def diagnose_start() -> Dict[str, Any]:
    """上游 factors.py:1002-1056（diagnose-stock-basics API + 后台编排）"""
    steps = [{'key': k, 'name': n, 'total_count': 1, 'completed_count': 0}
             for k, n in zip(STEP_KEYS, STEP_NAMES)]
    # 必须用 create_task 内部生成的 task_id（否则前端轮询不到任务）
    task_id = task_service.create_task('个股诊断', steps)

    def _run():
        try:
            if task_service.is_cancelled(task_id):
                logger.info(f'个股诊断任务 {task_id} 已取消')
                return
            started = set()

            def _progress(step_idx, done, total, message):
                if step_idx not in started:            # 首次回报才把步骤切成 running
                    started.add(step_idx)
                    task_service.start_step(task_id, step_idx)
                task_service.update_progress(task_id, step_idx=step_idx,
                                             step_completed=done, step_total=max(total, 1),
                                             message=message, current_stock_name=message)

            result = diagnose_stock_basics(progress_cb=_progress)
            detail = {s['key']: s['message'] for s in result['steps']}
            for i, key in enumerate(STEP_KEYS):
                if key in detail:
                    if key == 'shares':
                        done = max(result['shares']['updated'] + result['shares']['unchanged'], 1)
                    else:
                        done = 1
                    task_service.update_progress(task_id, step_idx=i, step_completed=done,
                                                 step_total=done, message=detail[key])
                    task_service.complete_step(task_id, i, detail[key])
                else:
                    task_service.skip_step(task_id, i, '未执行')
            _set_task_result(task_id, result)
            task_service.complete_task(task_id, f"个股诊断完成：{result.get('summary', '')}")
        except Exception as e:
            logger.error(f'个股诊断失败: {e}')
            task_service.fail_task(task_id, str(e)[:200])

    threading.Thread(target=_run, daemon=True).start()
    return {'success': True, 'task_id': task_id, 'message': '个股诊断已启动'}


# ==================== ③ 日线落库（app/data/db.py::bulk_upsert_daily_data） ====================

NAN_TO_ZERO_FIELDS = ('vol', 'amount', 'volume')
_DAILY_TABLES = {'stock': 'stock_daily', 'sector': 'sector_daily',
                 'index': 'index_daily', 'etf': 'etf_daily'}
_TABLE_COLS_CACHE: Dict[str, set] = {}


def _table_cols(table: str) -> set:
    if table not in _TABLE_COLS_CACHE:
        _TABLE_COLS_CACHE[table] = {r['name'] for r in db_module.query(f'PRAGMA table_info({table})')}
    return _TABLE_COLS_CACHE[table]


def _sanitize_daily_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    """把日线记录中成交类字段的 NaN 归一为 0.0（db.py:65-75）"""
    import math
    for field in NAN_TO_ZERO_FIELDS:
        value = record.get(field)
        if isinstance(value, float) and math.isnan(value):
            record[field] = 0.0
    return record


def _py(v):
    """numpy 标量 → Python 原生类型（sqlite3 不认 np.int64）"""
    if isinstance(v, np.generic):
        return v.item()
    return v


def bulk_upsert_daily_data(stock_code: str, records: List[Dict[str, Any]],
                           data_source: str = 'unknown', data_type: str = 'stock'):
    """批量更新或插入日线数据（高性能批量版本，db.py:298-447）。

    写入时直接计算所有冗余字段：chg_pct, MA, VOL_MA, 区间涨幅。
    """
    table = _DAILY_TABLES.get(data_type)
    if not table:
        return
    cols = _table_cols(table)

    update_time = datetime.utcnow().isoformat(timespec='seconds')
    local_now = datetime.utcnow() + timedelta(hours=8)
    today_local = local_now.strftime('%Y%m%d')

    sorted_records = sorted(records, key=lambda r: str(r['trade_date']))
    if not sorted_records:
        return

    # 过滤周末和节假日
    sorted_records = [r for r in sorted_records if holidays.is_workday(str(r['trade_date']))]
    if not sorted_records:
        return

    earliest_date = str(sorted_records[0]['trade_date'])
    latest_date = str(sorted_records[-1]['trade_date'])

    # 预查：哪些日期当前 is_final=false（晚间收盘后需要清除RPS重算）
    dates_needing_rps_clear = set()
    try:
        rows = db_module.query(
            f"SELECT trade_date FROM {table} WHERE stock_code=? AND trade_date>=? "
            "AND trade_date<=? AND is_final=0",
            (stock_code, earliest_date, latest_date))
        dates_needing_rps_clear = {r['trade_date'] for r in rows}
    except Exception:
        pass

    # 查历史数据（用于计算MA/VOL_MA/区间涨幅）
    hist_docs = list(reversed(db_module.query(
        f"SELECT trade_date, close, vol, amount FROM {table} "
        "WHERE stock_code=? AND trade_date<? AND close>0 "
        "ORDER BY trade_date DESC LIMIT 300", (stock_code, earliest_date))))

    # 合并历史+新数据
    def _get_vol(d):
        # 优先 vol（手）；个股 fallback 到 volume（股）转换 /100 为手
        v = d.get('vol', 0) or 0
        if v <= 0:
            vol_amt = d.get('volume', 0) or 0
            if vol_amt > 0:
                v = vol_amt / 100 if data_type == 'stock' else vol_amt
        if v <= 0:
            amt = d.get('amount', 0) or 0
            c = d.get('close', 0) or 0
            if amt > 0 and c > 0:
                v = amt / c
                if data_type == 'stock':
                    v = v / 100  # amount/close 得到股数，转换为手
        return v

    all_docs = hist_docs + [{'trade_date': str(r['trade_date']), 'close': r.get('close', 0),
                             'vol': r.get('vol', 0) or 0, 'amount': r.get('amount', 0) or 0}
                            for r in sorted_records]
    n = len(all_docs)
    closes = np.array([d.get('close', 0) or 0 for d in all_docs], dtype=np.float64)
    vols = np.array([_get_vol(d) for d in all_docs], dtype=np.float64)
    dates = [str(d['trade_date']) for d in all_docs]

    hist_count = len(hist_docs)

    operations = []
    for i in range(hist_count, n):
        trade_date_str = dates[i]
        # 盘后（15:30后）才标记为已收盘，留30分钟缓冲等交易所清算
        after_market = local_now.hour > 15 or (local_now.hour == 15 and local_now.minute >= 30)
        is_final = True if trade_date_str < today_local else (after_market if trade_date_str == today_local else False)

        doc = {
            'stock_code': stock_code,
            'trade_date': trade_date_str,
            'data_source': data_source,
            'update_time': update_time,
            'is_final': 1 if is_final else 0,
        }
        # 写入原始字段（成交类字段的 NaN 统一归一为 0，避免坏行炸掉上层接口）
        orig = _sanitize_daily_fields(dict(sorted_records[i - hist_count]))
        # `code` 与 `stock_code` 完全重复、`reloaded_orig` 是早年重载脚本的调试残留，一律不落库
        doc.update({k: v for k, v in orig.items()
                    if k not in ('stock_code', 'trade_date', 'data_source', 'update_time',
                                 'is_final', 'code', 'reloaded_orig')})

        curr_close = closes[i]
        if curr_close <= 0:
            # 坏 bar（close<=0）不能覆盖已有好数据
            logger.warning(f"{stock_code} {trade_date_str} close={curr_close}，跳过写入")
            continue

        # chg_pct
        if i > 0 and closes[i - 1] > 0:
            doc['chg_pct'] = round(float((curr_close - closes[i - 1]) / closes[i - 1] * 100), 2)

        # MA（etf 保留 3 位小数，其他 2 位）
        ma_decimals = 3 if data_type == 'etf' else 2
        for p in [10, 20, 50, 120, 250]:
            if i >= p - 1:
                doc[f'ma{p}'] = round(float(np.mean(closes[i - p + 1:i + 1])), ma_decimals)

        # VOL_MA
        for p in [5, 10, 20, 50]:
            if i >= p - 1 and vols[i] > 0:
                doc[f'vol_ma{p}'] = round(float(np.mean(vols[i - p + 1:i + 1])), 2)

        # 区间涨幅
        for p in [5, 10, 20, 50, 120, 250]:
            if i >= p and closes[i - p] > 0:
                doc[f'chg_{p}d'] = round(float((curr_close - closes[i - p]) / closes[i - p] * 100), 2)

        # is_final 从 false 变 true 时清除 RPS 字段，确保下次用收盘价重算
        unset_cols = []
        if is_final and trade_date_str in dates_needing_rps_clear:
            unset_cols = ['rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250',
                          'chg_10', 'chg_20', 'chg_50', 'chg_120', 'chg_250']

        doc = {k: v for k, v in doc.items() if k in cols}
        col_list = list(doc.keys())
        update_clause = ', '.join(f'{c}=excluded.{c}' for c in col_list)
        unset_clause = ('' if not unset_cols
                        else ', ' + ', '.join(f'{c}=NULL' for c in unset_cols if c in cols))
        sql = (f'INSERT INTO {table} ({", ".join(col_list)}) '
               f'VALUES ({", ".join("?" for _ in col_list)}) '
               f'ON CONFLICT(stock_code, trade_date) DO UPDATE SET {update_clause}{unset_clause}')
        operations.append({'sql': sql, 'params': [_py(v) for v in doc.values()]})

    if operations:
        try:
            db_module.execute_many(operations)
        except Exception as e:
            logger.error(f"批量更新日线数据失败 {stock_code}: {e}")


# ==================== ④ 冗余字段重算（factor_engine.calculate_all_derived 等价） ====================

MA_PERIODS = [10, 20, 50, 120, 250]
VOL_MA_PERIODS = [5, 10, 20, 50]
CHG_PERIODS = [5, 10, 20, 50, 120, 250]
HIGH_52W_WINDOW = 250


def _rolling_extremes(values, window: int = HIGH_52W_WINDOW):
    """按标的滚动算 52 周最高/最低收盘（factor_engine.py:57-66）"""
    series = pd.Series(np.asarray(values, dtype='float64'))
    return (series.rolling(window, min_periods=1).max().to_numpy(),
            series.rolling(window, min_periods=1).min().to_numpy())


def _calc_derived_fields(data_type: str = 'sector', trade_date: str = None) -> Dict[str, int]:
    """calculate_derived_fields 的指定日期路径（factor_engine.py:308-508）。"""
    table = _DAILY_TABLES.get(data_type)
    if not table or not trade_date:
        return {'dates': 0, 'updates': 0}
    cols = _table_cols(table)
    dates_to_calc = [str(trade_date)]
    rows = db_module.query(
        f"SELECT stock_code, trade_date, close, vol, amount, rps_20, rps_50, rps_120, rps_250 "
        f"FROM {table} WHERE trade_date=? AND close>0", (str(trade_date),))
    if not rows:
        return {'dates': 0, 'updates': 0}

    max_period = max(MA_PERIODS + VOL_MA_PERIODS + CHG_PERIODS)
    lookback_days = int(max(max_period, HIGH_52W_WINDOW) * 1.8)
    earliest_date = min(dates_to_calc)
    try:
        start_dt = datetime.strptime(earliest_date, '%Y%m%d') - timedelta(days=lookback_days)
        hist_start = start_dt.strftime('%Y%m%d')
    except Exception:
        hist_start = earliest_date

    hist = db_module.query(
        f"SELECT stock_code, trade_date, close, vol FROM {table} "
        "WHERE trade_date>=? AND trade_date<? AND close>0", (hist_start, earliest_date))

    full_df = pd.concat([pd.DataFrame(hist), pd.DataFrame(rows)], ignore_index=True)
    full_df = full_df.sort_values(['stock_code', 'trade_date'])
    target_df = pd.DataFrame(rows)

    calc_set = set(dates_to_calc)
    ops = []
    total_updates = 0

    for code in target_df['stock_code'].unique():
        code_df = full_df[full_df['stock_code'] == code].sort_values('trade_date')
        if len(code_df) < 2:
            continue

        close_arr = code_df['close'].values
        vol_arr = code_df['vol'].values if 'vol' in code_df.columns else None
        dates_arr = code_df['trade_date'].values
        high_52w_arr, low_52w_arr = _rolling_extremes(close_arr)

        for i, d in enumerate(dates_arr):
            if d not in calc_set:
                continue

            set_doc: Dict[str, Any] = {'update_time': datetime.utcnow().isoformat(timespec='seconds')}
            # 上市最初几天历史不足、均线数学上无法计算：标记跳过
            if i < max_period - 1:
                set_doc['derived_skipped'] = 1

            # 1. 涨跌幅 chg_pct
            if i >= 1:
                prev_close = close_arr[i - 1]
                curr_close = close_arr[i]
                if prev_close > 0:
                    set_doc['chg_pct'] = round((curr_close - prev_close) / prev_close * 100, 2)

            # 2. 均线 MA（etf 保留 3 位小数，其他 2 位）
            ma_decimals = 3 if data_type == 'etf' else 2
            for period in MA_PERIODS:
                if i >= period - 1:
                    ma_val = np.mean(close_arr[i - period + 1:i + 1])
                    set_doc[f'ma{period}'] = round(float(ma_val), ma_decimals)

            # 3. 成交量均线 VOL_MA
            if vol_arr is not None:
                for period in VOL_MA_PERIODS:
                    if i >= period - 1:
                        vol_ma_val = np.mean(vol_arr[i - period + 1:i + 1])
                        set_doc[f'vol_ma{period}'] = round(float(vol_ma_val), 2)

            # 4. 区间涨幅 CHG_Xd
            for period in CHG_PERIODS:
                if i >= period:
                    curr_close = close_arr[i]
                    prev_close = close_arr[i - period]
                    if prev_close > 0:
                        set_doc[f'chg_{period}d'] = round((curr_close - prev_close) / prev_close * 100, 2)

            # 4.5 52 周最高/最低收盘
            if len(close_arr) and i < len(high_52w_arr):
                set_doc['high_52w'] = round(float(high_52w_arr[i]), ma_decimals)
                set_doc['low_52w'] = round(float(low_52w_arr[i]), ma_decimals)

            # 5. RPS 衍生指标（仅个股）
            if data_type == 'stock':
                row = code_df.iloc[i]
                rps_20 = row.get('rps_20')
                rps_50 = row.get('rps_50')
                rps_120 = row.get('rps_120')
                rps_250 = row.get('rps_250')
                rps_vals = [v for v in [rps_20, rps_50, max(rps_120 or 0, rps_250 or 0)]
                            if v is not None and v > 0]
                if len(rps_vals) == 3:
                    rps_sum = rps_vals[0] + rps_vals[1] + rps_vals[2]
                    set_doc['rps_sum'] = int(rps_sum)
                    chg_pct = set_doc.get('chg_pct', 0) or 0
                    set_doc['is_active'] = 1 if (rps_sum > 270 and chg_pct > 5) else 0

            set_doc = {k: _py(v) for k, v in set_doc.items()
                       if k in cols and k not in ('stock_code', 'trade_date')}
            set_clause = ', '.join(f'{k}=?' for k in set_doc)
            ops.append({'sql': f'UPDATE {table} SET {set_clause} WHERE stock_code=? AND trade_date=?',
                        'params': list(set_doc.values()) + [str(code), str(d)]})
            total_updates += 1

    if ops:
        try:
            db_module.execute_many(ops)
        except Exception as e:
            logger.error(f'[Derived-{data_type}] 批量写库失败: {e}')

    logger.info(f"[Derived-{data_type}] 计算完成: {len(dates_to_calc)} 天, {total_updates} 条更新")
    return {'dates': len(dates_to_calc), 'updates': total_updates}


def _calc_percentile_fields(data_type: str = 'sector', trade_date: str = None) -> Dict[str, int]:
    """calculate_percentile_fields 的指定日期路径（factor_engine.py:591-661）。"""
    table = _DAILY_TABLES.get(data_type)
    if not table or not trade_date:
        return {'dates': 0, 'updates': 0}
    dates_to_calc = [str(trade_date)]
    rows = db_module.query(
        f"SELECT stock_code, trade_date, close, amount FROM {table} "
        f"WHERE trade_date IN ({','.join('?' * len(dates_to_calc))}) AND close>0 AND amount>0",
        dates_to_calc)
    if not rows:
        return {'dates': 0, 'updates': 0}

    df = pd.DataFrame(rows)
    ops = []
    total_updates = 0

    for calc_date in dates_to_calc:
        day_df = df[df['trade_date'] == calc_date]
        if len(day_df) < 10:
            continue
        day_df = day_df.copy()
        day_df['close_rank'] = day_df['close'].rank(pct=True) * 100
        day_df['amount_rank'] = day_df['amount'].rank(pct=True) * 100
        for _, row in day_df.iterrows():
            ops.append({
                'sql': f'UPDATE {table} SET close_pct=?, amount_pct=?, update_time=? '
                       'WHERE stock_code=? AND trade_date=?',
                'params': [int(round(row['close_rank'])), int(round(row['amount_rank'])),
                           datetime.utcnow().isoformat(timespec='seconds'),
                           str(row['stock_code']), calc_date]})
            total_updates += 1

    if ops:
        try:
            db_module.execute_many(ops)
        except Exception as e:
            logger.error(f'[Percentile-{data_type}] 批量写库失败: {e}')
            return {'dates': 0, 'updates': 0}

    logger.info(f"[Percentile-{data_type}] 计算完成: {len(dates_to_calc)} 天, {total_updates} 条更新")
    return {'dates': len(dates_to_calc), 'updates': total_updates}


def _calc_all_derived_fields(target: str = 'sector') -> Dict[str, Any]:
    """manager.calculate_all_derived_fields(target) 等价：最新交易日的 derived + percentile"""
    results: Dict[str, Any] = {}
    table = _DAILY_TABLES.get(target)
    if not table:
        return results
    latest_rows = db_module.query(
        f'SELECT trade_date FROM {table} WHERE close>0 ORDER BY trade_date DESC LIMIT 1')
    if not latest_rows:
        return results
    latest = latest_rows[0]['trade_date']
    results['derived'] = _calc_derived_fields(target, latest)
    results['percentile'] = _calc_percentile_fields(target, latest)
    return results


# ==================== ⑤ 导入板块（factors.py:567-796） ====================

def _parse_concept_txt(content: bytes) -> List[Dict]:
    """解析概念板块 txt（UTF-8，分号分隔：板块代码;板块名称;成分股代码;成分股名称），按板块聚合成分股"""
    text = content.decode('utf-8-sig', errors='ignore')
    sectors = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(';')
        if len(parts) < 3:
            continue
        code = parts[0].strip()
        name = parts[1].strip()
        stock_code = parts[2].strip()
        if not code or not name or not stock_code:
            continue
        sectors.setdefault((code, name), []).append(stock_code)
    return [{'code': c, 'name': n, 'stock_codes': codes} for (c, n), codes in sectors.items()]


def import_sector_codes(filename: str, content_b64: str, preview: bool = False) -> Dict[str, Any]:
    """上游 factors.py:586-796 /sectors/import-excel（multipart → base64 传输，已批准差异）"""
    try:
        content = base64.b64decode(content_b64 or '')
        filename = filename or ''

        # ---- 解析：得到统一板块列表 [{code, name, stock_codes}] ----
        sectors: List[Dict[str, Any]] = []
        if filename.endswith('.txt'):
            sectors = _parse_concept_txt(content)
        else:
            # Excel/CSV：解析 code + name 两列，成分股从 pytdx 拿
            df = None
            if filename.endswith('.xlsx'):
                try:
                    df = pd.read_excel(io.BytesIO(content), engine='openpyxl')
                except Exception:
                    df = None
            elif filename.endswith('.xls'):
                try:
                    df = pd.read_excel(io.BytesIO(content), engine='xlrd')
                except Exception:
                    df = None
                if df is None:
                    for enc in ('gbk', 'gb18030', 'utf-8'):
                        try:
                            df = pd.read_csv(io.BytesIO(content), sep='\t', encoding=enc)
                            break
                        except Exception:
                            df = None
            else:
                for enc in ('utf-8', 'gbk', 'gb18030'):
                    try:
                        df = pd.read_csv(io.BytesIO(content), sep=None, engine='python', encoding=enc)
                        break
                    except Exception:
                        df = None

            if df is None:
                return {'success': False,
                        'message': '无法解析文件，请使用 Excel(.xlsx)、CSV 或通达信导出的 .xls'}

            code_col = name_col = None
            for col in df.columns:
                col_lower = str(col).strip().lower()
                if col_lower in ['code', '代码', '板块代码', 'tdx_code']:
                    code_col = col
                elif col_lower in ['name', '名称', '板块名称', '板块名']:
                    name_col = col
            if not code_col or not name_col:
                return {'success': False,
                        'message': f'未找到 code/name 列，当前列: {list(df.columns)}'}

            # pytdx 成分股（name -> stock_codes）
            remote_blocks: Dict[str, list] = {}
            try:
                blocks = pytdx_source.get_concept_blocks()
                for block in blocks:
                    nm = block.get('name', '')
                    sc = block.get('stock_codes', [])
                    if nm and sc:
                        remote_blocks[nm] = sc
            except Exception as e:
                logger.warning(f"获取 pytdx 板块失败: {e}")

            for _, row in df.iterrows():
                code = str(row[code_col]).strip()
                name = str(row[name_col]).strip()
                if code.startswith('="') and code.endswith('"'):
                    code = code[2:-1]
                if not code or not name:
                    continue
                sectors.append({'code': code, 'name': name,
                                'stock_codes': remote_blocks.get(name, [])})

        if not sectors:
            return {'success': False, 'message': '文件无有效板块数据'}

        # ---- 对比：按 code 判重 ----
        local_rows = db_module.query('SELECT code FROM sector_basics WHERE code IS NOT NULL')
        local_codes = {r['code'] for r in local_rows if r.get('code')}

        new_sectors = []
        skipped = []
        invalid = []
        no_data = []

        for s in sectors:
            code = s['code']
            name = s['name']
            if not (len(code) == 6 and code.isdigit()):
                invalid.append({'code': code, 'name': name})
                continue
            if code in local_codes:
                skipped.append({'code': code, 'name': name})
                continue
            if not s['stock_codes']:
                no_data.append({'code': code, 'name': name})
                continue
            new_sectors.append({
                'code': code,
                'name': name,
                'stock_count': len(s['stock_codes']),
                'all_stock_codes': s['stock_codes'],
            })

        # ---- 预览 ----
        if preview:
            return {
                'success': True,
                'preview': True,
                'total': len(sectors),
                'new_count': len(new_sectors),
                'skipped_count': len(skipped),
                'no_data_count': len(no_data),
                'invalid_count': len(invalid),
                'new_sectors': new_sectors,
                'skipped': skipped,
                'no_data': no_data,
                'invalid': invalid,
            }

        # ---- 导入：后台线程逐个验证拉日线，能拉到才存 ----
        if not new_sectors:
            return {'success': True, 'imported': 0, 'skipped': len(skipped),
                    'message': f'无新增板块（重复 {len(skipped)} 个）'}

        def _import_with_verify():
            imported = 0
            failed_codes = []
            for s in new_sectors:
                code = s['code']
                df = pytdx_source.get_tdx_index_daily(code, market=1, start_date='20200101', max_bars=250)
                if df is None or df.empty:
                    logger.warning(f"[导入] 板块 {s['name']}({code}) 无法通过 pytdx 拉取日线，跳过")
                    failed_codes.append(code)
                    continue

                db_module.execute(
                    'INSERT INTO sector_basics (code, tdx_code, name, source, stock_count, '
                    'stock_codes, block_type, is_disable, update_time) '
                    'VALUES (?,?,?,?,?,?,?,?,?)',
                    (code, code, s['name'], '概念板块导入', s['stock_count'],
                     json.dumps(s['all_stock_codes'], ensure_ascii=False), 2, 0,
                     datetime.now().isoformat(timespec='seconds')))

                records = []
                for _, bar in df.iterrows():
                    records.append({
                        'stock_code': code,
                        'trade_date': bar['trade_date'],
                        'open': bar['open'],
                        'high': bar['high'],
                        'low': bar['low'],
                        'close': bar['close'],
                        'vol': bar['vol'],
                        'amount': bar['amount'],
                        'data_source': 'tdx_concept',
                    })
                bulk_upsert_daily_data(code, records, 'tdx_concept', 'sector')
                imported += 1

            # 统一计算板块衍生字段（均线/涨跌幅/百分位等）
            if imported > 0:
                try:
                    _calc_all_derived_fields('sector')
                except Exception as e:
                    logger.warning(f"[导入] 计算板块衍生字段失败: {e}")

            logger.info(
                f"[导入] 板块导入完成：成功 {imported}/{len(new_sectors)} 个" +
                (f"，失败 {len(failed_codes)} 个: {failed_codes}" if failed_codes else ''))

        threading.Thread(target=_import_with_verify, daemon=True).start()

        return {
            'success': True,
            'imported': 0,
            'pending': len(new_sectors),
            'skipped': len(skipped),
            'message': f'已启动导入，后台验证 {len(new_sectors)} 个板块日线并导入中...',
        }
    except Exception as e:
        logger.error(f"导入板块失败: {e}")
        return {'success': False, 'message': str(e)}


# ==================== ⑥ 导入次新股（factors.py:845-939） ====================

def import_stocks(stocks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """导入新增的个股到 stock_basics，并自动同步日线数据和技术指标"""
    try:
        imported_codes = []
        skipped = 0
        for stock in stocks:
            code = stock.get('stock_code', '')
            name = stock.get('stock_name', '')
            market = stock.get('market', 0)

            if not code or not name:
                continue

            if db_module.query('SELECT stock_code FROM stock_basics WHERE stock_code=?', (code,)):
                skipped += 1
                continue

            db_module.execute(
                'INSERT INTO stock_basics (stock_code, stock_name, market, list_date, '
                'is_st, suspend, update_time) VALUES (?,?,?,?,?,?,?)',
                (code, name, market, '19900101', 1 if 'ST' in name else 0, 0,
                 datetime.now().isoformat(timespec='seconds')))
            imported_codes.append(code)

        imported = len(imported_codes)

        if imported_codes:
            def _sync_new_stocks():
                """照搬 factors.py:875-927；连接走桌面 _make_api（裸 connect 的旧版
                setup 被当前服务器拒绝，与 get_stock_daily 移植同一决策）"""
                try:
                    for host, port in pytdx_source.TDX_SERVERS:
                        api = None
                        try:
                            api = pytdx_source._make_api(host, port)
                            if not api:
                                continue
                            for code in imported_codes:
                                market = 0 if code.startswith(('00', '30')) else 1
                                data = api.get_security_bars(9, market, code, 0, 300)
                                if not data or len(data) == 0:
                                    continue
                                records = []
                                for bar in data:
                                    dt_str = bar['datetime']
                                    trade_date = dt_str[:10].replace('-', '')
                                    records.append({
                                        'stock_code': code,
                                        'trade_date': trade_date,
                                        'open': bar['open'],
                                        'high': bar['high'],
                                        'low': bar['low'],
                                        'close': bar['close'],
                                        'vol': bar['vol'],
                                        'amount': bar['amount'],
                                        'volume': 0,
                                        'data_source': 'pytdx',
                                    })
                                bulk_upsert_daily_data(code, records, 'pytdx', 'stock')
                                logger.info(f"[导入] 股票 {code} 日线同步完成，{len(data)} 条")
                            try:
                                api.disconnect()
                            except Exception:
                                pass
                            break
                        except Exception as e:
                            logger.warning(f"[导入] pytdx 连接失败: {e}")
                            if api:
                                try:
                                    api.disconnect()
                                except Exception:
                                    pass
                            continue

                    logger.info(f"[导入] 同步 {imported} 只新股票日线数据完成")
                except Exception as e:
                    logger.error(f"[导入] 同步股票日线数据失败: {e}")

            threading.Thread(target=_sync_new_stocks, daemon=True).start()

        return {
            'success': True,
            'imported': imported,
            'skipped': skipped,
            'message': f'导入完成: 成功 {imported} 只, 已存在 {skipped} 只' +
                       (f', 正在后台同步日线数据...' if imported > 0 else '')
        }
    except Exception as e:
        logger.error(f"导入股票失败: {e}")
        return {'success': False, 'message': str(e)}


# ==================== ⑦ 导入待更新板块（factors.py:942-999） ====================

def import_sectors(sectors: List[Dict[str, Any]]) -> Dict[str, Any]:
    """导入或更新板块：新增板块插入 sector_basics，已存在板块同步远程最新成分股"""
    try:
        imported_codes = []
        updated_codes = []
        skipped = 0
        for sector in sectors:
            code = sector.get('code', '')
            name = sector.get('name', '')
            stock_codes = sector.get('all_stock_codes') or sector.get('stock_codes', [])

            if not code or not name:
                continue

            existing_rows = db_module.query('SELECT * FROM sector_basics WHERE code=?', (code,))
            if existing_rows:
                old_codes = _decode_stock_codes(existing_rows[0].get('stock_codes'))
                if set(old_codes) != set(stock_codes):
                    db_module.execute(
                        'UPDATE sector_basics SET stock_codes=?, stock_count=?, update_time=? '
                        'WHERE code=?',
                        (json.dumps(stock_codes, ensure_ascii=False), len(stock_codes),
                         datetime.now().isoformat(timespec='seconds'), code))
                    updated_codes.append(code)
                else:
                    skipped += 1
                continue

            db_module.execute(
                'INSERT INTO sector_basics (code, tdx_code, name, stock_codes, stock_count, '
                'source, block_type, is_disable, update_time) VALUES (?,?,?,?,?,?,?,?,?)',
                (code, code, name, json.dumps(stock_codes, ensure_ascii=False), len(stock_codes),
                 '手工导入', 2, 0, datetime.now().isoformat(timespec='seconds')))
            imported_codes.append(code)

        return {
            'success': True,
            'imported': len(imported_codes),
            'updated': len(updated_codes),
            'skipped': skipped,
            'message': f'导入完成: 新增 {len(imported_codes)} 个, 更新 {len(updated_codes)} 个, 未变 {skipped} 个'
        }
    except Exception as e:
        logger.error(f"导入板块失败: {e}")
        return {'success': False, 'message': str(e)}
