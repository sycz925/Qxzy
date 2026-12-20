#!/usr/bin/env python3
"""全局任务中心后端测试（照上游 task_manager + _serialize_task）。

验证：create_task / start_step / update_progress / complete_step / skip_step /
complete_task / fail_task / get_status / get_running，以及结构字段与上游一致。

运行：resources/python/.venv/bin/python tests/test_task_center.py
"""
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import db as db_module
import task_service as ts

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


def main():
    tmpdir = ROOT / 'tmp' / 'task-center-test'
    if tmpdir.exists():
        shutil.rmtree(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    db_module.init_db(str(tmpdir / 'test.db'))

    print('[1] 创建任务（照上游 create_task_with_steps）')
    steps = [
        {'key': 'daily', 'name': '同步ETF日线', 'total_count': 10},
        {'key': 'rps', 'name': '计算ETF RPS', 'total_count': 1},
        {'key': 'derive', 'name': '补全ETF均线', 'total_count': 1},
        {'key': 'alert', 'name': '计算ENE预警', 'total_count': 1},
        {'key': 'share', 'name': '同步宽基份额', 'total_count': 1},
    ]
    tid = ts.create_task('ETF同步', steps)
    check('task_id 非空', bool(tid))
    s = ts.get_status(tid)
    check('status=running', s['status'] == 'running', str(s['status']))
    check('steps 5 步', len(s['steps']) == 5)
    check('步骤初始 pending', all(x['status'] == 'pending' for x in s['steps']))
    check('结构字段齐全（对齐上游 _serialize_task）',
          all(k in s for k in ('status', 'task_id', 'name', 'current_step',
                               'current_stock_name', 'completed_count', 'total_count',
                               'message', 'error', 'steps')))

    print('[2] 进度更新与步骤流转')
    ts.start_step(tid, 0)
    ts.update_progress(tid, completed_count=5, total_count=10,
                       current_stock_name='同步 20261215...', step_idx=0, step_completed=5)
    s = ts.get_status(tid)
    check('completed_count=5', s['completed_count'] == 5)
    check('current_stock_name 写入', '20261215' in s['current_stock_name'])
    check('步骤0 running 且 completed_count=5',
          s['steps'][0]['status'] == 'running' and s['steps'][0]['completed_count'] == 5)
    ts.complete_step(tid, 0, '成功10 失败0')
    s = ts.get_status(tid)
    check('步骤0 completed', s['steps'][0]['status'] == 'completed')
    check('步骤0 message', s['steps'][0]['message'] == '成功10 失败0')

    print('[3] 跳过未移植步骤')
    ts.skip_step(tid, 3, 'ENE预警尚未移植')
    s = ts.get_status(tid)
    check('步骤3 skipped', s['steps'][3]['status'] == 'skipped')

    print('[4] 运行中任务列表（切页面接管用）')
    running = ts.get_running()
    check('get_running 含本任务', any(t['task_id'] == tid for t in running['data']))

    print('[5] 完成任务')
    ts.complete_task(tid, 'ETF同步全部完成')
    s = ts.get_status(tid)
    check('status=completed', s['status'] == 'completed')
    check('message 写入', s['message'] == 'ETF同步全部完成')
    check('current_stock_name 清空', s['current_stock_name'] == '')
    running = ts.get_running()
    check('完成后不在运行列表', not any(t['task_id'] == tid for t in running['data']))

    print('[6] 失败任务')
    tid2 = ts.create_task('失败测试', steps)
    ts.fail_task(tid2, 'pytdx 连接失败')
    s = ts.get_status(tid2)
    check('status=failed', s['status'] == 'failed')
    check('error 写入', s['error'] == 'pytdx 连接失败')

    print('[6b] 取消任务（task:cancel RPC，照上游 api/sync.py cancel_task）')
    from backend import JSONRPCServer
    srv_c = JSONRPCServer()
    tid_c = ts.create_task('取消测试', steps)
    r = srv_c.task_cancel({'task_id': tid_c})
    check('cancel 返回 success', r.get('success') is True, str(r))
    check('cancel 后 status=cancelled', ts.get_status(tid_c)['status'] == 'cancelled')
    check('is_cancelled 为真', ts.is_cancelled(tid_c) is True)
    r2 = srv_c.task_cancel({'task_id': tid_c})
    check('已取消任务再次 cancel 幂等（无需取消）',
          r2.get('success') is True and '无需取消' in (r2.get('message') or ''), str(r2))
    r3 = srv_c.task_cancel({'task_id': 'no-such-task'})
    check('不存在的任务 → 任务不存在', r3.get('success') is False and r3.get('message') == '任务不存在', str(r3))
    r4 = srv_c.task_cancel({})
    check('缺 task_id → success False', r4.get('success') is False, str(r4))

    print('[7] ETF 后台任务初始化守卫（回归：曾因漏掉 init_servers 导致全失败）')
    import inspect
    import etf_sync_task
    src = inspect.getsource(etf_sync_task.run_etf_sync)
    check('run_etf_sync 内调用 init_servers', 'init_servers' in src)
    check('run_etf_sync 使用 16 并发', 'max_workers=16' in inspect.getsource(etf_sync_task))
    check('最新交易日取自 stock_daily',
          'stock_daily' in inspect.getsource(etf_sync_task._latest_stock_trade_date))
    check('同步写入用 ON CONFLICT DO UPDATE（覆盖而非 REPLACE 清空）',
          'ON CONFLICT' in inspect.getsource(etf_sync_task._sync_one)
          and 'OR REPLACE' not in inspect.getsource(etf_sync_task._sync_one))

    print('[8] 启动清理守卫（照上游 _cleanup_sync_tasks：db:init 清空 sync_tasks，'
          '否则重启后 TaskCenter 播种出僵尸通知）')
    from backend import JSONRPCServer
    tid3 = ts.create_task('僵尸任务', [{'key': 'x', 'name': 'x', 'total_count': 1}])
    check('清理前 get_running 含僵尸任务', any(t['task_id'] == tid3 for t in ts.get_running()['data']))
    srv = JSONRPCServer()
    srv.db_init({'db_path': str(tmpdir / 'test.db')})
    check('db:init 后 sync_tasks 全清（上游 clear_all 语义）',
          db_module.query("SELECT COUNT(*) AS c FROM sync_tasks")[0]['c'] == 0)
    check('清理后 get_running 为空', len(ts.get_running()['data']) == 0)

    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
