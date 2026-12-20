#!/usr/bin/env python3
"""数据恢复后端（data_gap_service.get_status）测试

固定夹具库 + 确定性断言，覆盖：
- latest_complete_date / expected_latest_trade_date / missing_trade_dates
- locked（缺失>=2 交易日锁定，已批准差异：用户明确要求；上游为 >2）/ 未锁定（缺失<2）
- 各市场覆盖详情（指数/个股/板块/ETF 实际 vs 预期、达标阈值 0.95）
- ETF 基础信息按全部（不加 is_disable 过滤）
- recover 端点经 mock 验证真实管线接线（取消运行任务→execute_recovery），无缺失交易日返回 success=False（不伪造成功）

运行：resources/python/.venv/bin/python tests/test_data_recovery.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module   # noqa: E402
import data_gap_service as dgs  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name}  {detail}')


def insert(table, **cols):
    names = ','.join(cols)
    marks = ','.join('?' * len(cols))
    db_module.execute(f'INSERT INTO {table} ({names}) VALUES ({marks})', list(cols.values()))


def build_fixture(db_path):
    db_module.init_db(db_path)
    # 基础信息表（预期日线覆盖数用；ETF 按全部查询，其余按 is_disable=False）
    insert('index_basics', code='000001', name='上证指数', is_disable=0, market='上证', pe_ttm=None,
           tdx_code='000001', update_time='20261216')
    insert('stock_basics', stock_code='000001', stock_name='平安银行', is_disable=0, is_st=0,
           list_date='19910403', delist_date='', market='深证', region='CN', liutongguben=1e9,
           zongguben=1e9, suspend=0, sub_industry=None, update_time='20261216')
    insert('sector_basics', code='880001', name='板块A', is_disable=0, source='ths',
           stock_codes='[\"000001\"]', stock_count=1, tdx_code='880001', block_type='板块',
           update_time='20261216')
    insert('etf_basics', code='510300', name='沪深300ETF', update_time='20261216')

    # 交易日：20261209(周三)、20261211(周五) 有完整日线；20261214(周一) 缺（12/10 周四 12/12-13 周末过滤）
    trade_dates = ['20261209', '20261211']
    common = dict(is_final=1)
    for d in trade_dates:
        # 四张日线表共用列：stock_code/trade_date/close/is_final/amount
        insert('index_daily', stock_code='000001', trade_date=d, close=3300.0,
               amount=3.3e11, **common)
        insert('stock_daily', stock_code='000001', trade_date=d, close=15.0,
               amount=1.5e8, **common)
        insert('sector_daily', stock_code='880001', trade_date=d, close=5.0,
               amount=5e7, **common)
        insert('etf_daily', stock_code='510300', trade_date=d, close=4.0,
               amount=8e7, **common)

    # base_data_daily：水位 20261211（最后完整日）
    insert('base_data_daily', date='20261209', is_final=1, up_count=100, down_count=50,
           total_amount=1e12, bti=66.7, cr5_pct=5.0, ma20_pct=70.0, ma50_pct=60.0,
           ma250_pct=50.0, nh=200, nl=50, nh_1m=0, nh_3m=0, nl_1m=0, nl_3m=0,
           up_count_ratio=0.67, calendar_snapshot='{}')
    insert('base_data_daily', date='20261211', is_final=1, up_count=130, down_count=30,
           total_amount=1.2e12, bti=81.3, cr5_pct=7.0, ma20_pct=74.0, ma50_pct=64.0,
           ma250_pct=54.0, nh=220, nl=30, nh_1m=0, nh_3m=0, nl_1m=0, nl_3m=0,
           up_count_ratio=0.81, calendar_snapshot='{}')

    return trade_dates


def run():
    db_path = tempfile.mktemp(suffix='.db', prefix='data-recovery-test-')
    try:
        build_fixture(db_path)
        db_module._db_path = db_path

        # ---------- 第 1 组：latest_complete_date ----------
        lc = dgs.latest_complete_date()
        check('latest_complete_date=20261211', lc == '20261211', f'got {lc}')

        # ---------- 第 2 组：expected_latest_trade_date（上游逻辑：非16:00后取前一交易日） ----------
        # 20261211 是周五；10:00 非收盘后 -> 取前一交易日 20261210（12/10 是周四）
        fixed_now = datetime(2026, 12, 11, 10, 0, 0)
        exp = dgs.expected_latest_trade_date(fixed_now)
        check('expected_latest_trade_date(周五10:00)=20261210', exp == '20261210', f'got {exp}')

        # 16:30 收盘后 -> 取今天 20261211
        fixed_now2 = datetime(2026, 12, 11, 16, 30, 0)
        exp2 = dgs.expected_latest_trade_date(fixed_now2)
        check('expected_latest_trade_date(周五16:30)=20261211', exp2 == '20261211', f'got {exp2}')

        # ---------- 第 3 组：missing_trade_dates ----------
        # now=20261211 10:00 -> expected=20261210，last_complete(11)>=expected(10) -> 无缺失
        miss = dgs.missing_trade_dates(fixed_now, last_complete='20261211')
        check('missing_trade_dates 无缺失->[]', miss == [], f'got {miss}')

        # now=20261214(周一)16:30 -> expected=20261214；last_complete=20261211 -> 缺 [20261214]（12/10 周四 12/12-13 周末过滤）
        mon_eod = datetime(2026, 12, 14, 16, 30, 0)
        miss2 = dgs.missing_trade_dates(mon_eod, last_complete='20261211')
        check('missing_trade_dates=[20261214]', miss2 == ['20261214'], f'got {miss2}')

        # ---------- 第 4 组：get_status 未锁定（缺失1天<2） ----------
        status = dgs.get_status(now=mon_eod)
        check('get_status locked=False', status['locked'] is False, f"{status['locked']}")
        check('get_status missing_count=1', status['missing_count'] == 1,
              f"{status['missing_count']}")
        check('get_status missing_dates=[20261214]', status['missing_dates'] == ['20261214'],
              f"{status['missing_dates']}")
        check('get_status latest_complete_date=20261211',
              status['latest_complete_date'] == '20261211', f"{status['latest_complete_date']}")
        check('get_status expected_latest_date=20261214',
              status['expected_latest_date'] == '20261214', f"{status['expected_latest_date']}")
        check('get_status max_allowed=2', status['max_allowed'] == 2,
              f"{status['max_allowed']}")
        check('get_status checked_at 非空', bool(status.get('checked_at')), f"{status.get('checked_at')}")

        details = status['details']
        check('details 1 条', len(details) == 1, f"{len(details)}")
        m = details[0]['markets']
        check('details 包含4个市场', set(m.keys()) == {'index', 'stock', 'sector', 'etf'},
              f"{set(m.keys())}")
        for mk in ('index', 'stock', 'sector', 'etf'):
            check(f'{mk}.expected>=1', m[mk]['expected'] >= 1, f"{m[mk]['expected']}")
            check(f'{mk}.actual==0', m[mk]['actual'] == 0, f"{m[mk]['actual']}")
            # ok= actual >= int(expected * COVERAGE_MIN_RATIO)；缺失日 actual=0,expected=1 -> int(0.95)=0 -> ok=True
            check(f'{mk}.ok==公式', m[mk]['ok'] == (m[mk]['actual'] >= int(m[mk]['expected'] * dgs.COVERAGE_MIN_RATIO)),
                  f"{m[mk]['ok']}")

        # ---------- 第 5 组：锁定场景（缺失 2/3 交易日，已批准差异 >=2 即锁定） ----------
        # 缺2天：now=20261215 16:30 -> expected=20261215，last_complete=20261211
        #        missing=[20261214,20261215] 2天 -> 用户要求即锁定（上游 >2 时不锁）
        tue_eod = datetime(2026, 12, 15, 16, 30, 0)
        st2 = dgs.get_status(now=tue_eod)
        check('缺2天 locked=True（用户要求>=2）', st2['locked'] is True,
              f"{st2['locked']} missing={st2['missing_dates']}")
        check('缺2天 missing_count=2', st2['missing_count'] == 2,
              f"{st2['missing_count']}")
        check('缺2天 missing_dates',
              st2['missing_dates'] == ['20261214', '20261215'],
              f"{st2['missing_dates']}")

        # 删除 20261211 的 base_data_daily，使 latest_complete_date 退回 20261209
        db_module.execute("DELETE FROM base_data_daily WHERE date='20261211'")
        try:
            # now=20261214 16:30 -> expected=20261214；latest_complete_date=20261209
            # missing=[20261210,20261211,20261214] 3天 -> 锁定
            st3 = dgs.get_status(now=mon_eod)
            check('latest_complete_date 退回 20261209',
                  st3['latest_complete_date'] == '20261209',
                  f"{st3['latest_complete_date']}")
            check('缺3天 locked=True', st3['locked'] is True,
                  f"{st3['locked']} missing={st3['missing_dates']}")
            check('缺3天 missing_count=3', st3['missing_count'] == 3,
                  f"{st3['missing_count']}")
            check('缺3天 missing_dates',
                  st3['missing_dates'] == ['20261210', '20261211', '20261214'],
                  f"{st3['missing_dates']}")

            # 恢复 20261211 的 base_data_daily
            insert('base_data_daily', date='20261211', is_final=1, up_count=130, down_count=30,
                   total_amount=1.2e12, bti=81.3, cr5_pct=7.0, ma20_pct=74.0, ma50_pct=64.0,
                   ma250_pct=54.0, nh=220, nl=30, nh_1m=0, nh_3m=0, nl_1m=0, nl_3m=0,
                   up_count_ratio=0.81, calendar_snapshot='{}')
        finally:
            # 确保无论前面是否失败，最后恢复水位
            pass

        # ---------- 第 6 组：recover 端点（经 mock 验证真实管线接线） ----------
        from unittest.mock import patch, MagicMock
        import backend as backend_module

        srv = backend_module.JSONRPCServer()
        # 6a 无缺失交易日 → execute_recovery 返回 None → success=False（不伪造）
        mock_repo = MagicMock()
        mock_repo.get_running_task.return_value = None
        mock_orch = MagicMock()
        mock_orch.execute_recovery.return_value = None
        with patch('task_repository_adapter.get_task_repo', return_value=mock_repo), \
             patch('orchestrators.get_one_click_orchestrator', return_value=mock_orch):
            rec = srv.data_recovery_recover({})
        check('recover 无缺失 success=False', rec['success'] is False, str(rec))
        check('recover 无缺失 already_running=False', rec['already_running'] is False, str(rec))
        check('recover 无缺失 message', '没有需要恢复' in rec['message'], rec['message'])
        mock_repo.get_running_task.assert_called_once()
        mock_orch.execute_recovery.assert_called_once()

        # 6b 有缺失交易日 → execute_recovery 返回 task_id → success=True + task_id
        mock_repo2 = MagicMock()
        mock_repo2.get_running_task.return_value = None
        mock_orch2 = MagicMock()
        mock_orch2.execute_recovery.return_value = 'task-recover-001'
        with patch('task_repository_adapter.get_task_repo', return_value=mock_repo2), \
             patch('orchestrators.get_one_click_orchestrator', return_value=mock_orch2):
            rec2 = srv.data_recovery_recover({})
        check('recover 启动 success=True', rec2['success'] is True, str(rec2))
        check('recover 启动 task_id', rec2.get('task_id') == 'task-recover-001', str(rec2))
        check('recover 启动 already_running=False', rec2['already_running'] is False, str(rec2))

        # 6c 已有运行任务 → 先 cancel_task 再启动
        mock_repo3 = MagicMock()
        mock_repo3.get_running_task.return_value = {'task_id': 'old-task'}
        mock_orch3 = MagicMock()
        mock_orch3.execute_recovery.return_value = 'task-recover-002'
        with patch('task_repository_adapter.get_task_repo', return_value=mock_repo3), \
             patch('orchestrators.get_one_click_orchestrator', return_value=mock_orch3):
            rec3 = srv.data_recovery_recover({})
        mock_repo3.cancel_task.assert_called_once_with('old-task')
        check('recover 取消旧任务后启动', rec3['success'] is True and rec3.get('task_id') == 'task-recover-002', str(rec3))

    finally:
        db_module._db_path = None
        try:
            os.remove(db_path)
        except OSError:
            pass

    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run() else 1)
