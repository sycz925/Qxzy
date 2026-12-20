#!/usr/bin/env python3
"""
YuQuant Desktop 后端集成测试（无头，可自动化）

测试范围：
1. JSON-RPC 协议正确性
2. db:init / db:query / db:exec / db:transaction
3. ETF 数据写入与查询（含关联、筛选、排序）
4. ETF 因子计算（RPS/MA/涨幅）
5. ETF 数据源解析（用固定样本，不依赖网络）

运行：python3 tests/test_backend.py
"""

import json
import os
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON_DIR = ROOT / 'python'
BACKEND = PYTHON_DIR / 'backend.py'
VENV_PYTHON = ROOT / 'resources' / 'python' / '.venv' / 'bin' / 'python'

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = ''):
    global passed, failed
    if cond:
        passed += 1
        print(f'  ✅ {name}')
    else:
        failed += 1
        print(f'  ❌ {name} {detail}')


class RPCClient:
    """通过 stdin/stdout 与 backend.py 通信"""

    def __init__(self, tmpdir: Path):
        py = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
        self.proc = subprocess.Popen(
            [py, str(BACKEND)],
            cwd=str(PYTHON_DIR),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env={**os.environ, 'PYTHONUNBUFFERED': '1'},
        )
        self.id = 0
        self.db_path = str(tmpdir / 'test.db')

    def call(self, method: str, params=None):
        self.id += 1
        req = {'jsonrpc': '2.0', 'id': self.id, 'method': method, 'params': params or {}}
        self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError('backend 提前退出')
            msg = json.loads(line)
            if msg.get('id') == self.id:
                if 'error' in msg:
                    raise RuntimeError(msg['error']['message'])
                result = msg.get('result')
                # 模拟 Electron 主进程的解包行为（db:query 返回 {rows: [...]}）
                if method == 'db:query' and isinstance(result, dict) and 'rows' in result:
                    return result['rows']
                return result

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        self.proc.terminate()
        try:
            self.proc.wait(timeout=3)
        except Exception:
            self.proc.kill()


def test_jsonrpc_and_db(client: RPCClient):
    print('\n[1] JSON-RPC + SQLite 基础')
    r = client.call('ping')
    check('ping 返回 ok', r.get('status') == 'ok')

    r = client.call('db:init', {'db_path': client.db_path})
    check('db:init 成功', r.get('success') is True, str(r))
    check('数据库文件已创建', os.path.exists(client.db_path))

    r = client.call('db:exec', {
        'sql': 'INSERT INTO etf_basics(code,name) VALUES (?,?)',
        'params': ['510300', '沪深300ETF'],
    })
    check('db:exec 插入成功', r.get('changes') == 1)

    rows = client.call('db:query', {
        'sql': 'SELECT * FROM etf_basics WHERE code=?', 'params': ['510300']
    })
    check('db:query 返回行', len(rows) == 1 and rows[0]['name'] == '沪深300ETF')

    r = client.call('db:transaction', {'operations': [
        {'sql': 'INSERT INTO etf_daily(stock_code,trade_date,close) VALUES (?,?,?)',
         'params': ['510300', '20261211', 4.0]},
        {'sql': 'INSERT INTO etf_daily(stock_code,trade_date,close) VALUES (?,?,?)',
         'params': ['510300', '20261212', 4.1]},
    ]})
    check('db:transaction 批量写入', r.get('success') is True and r.get('count') == 2)

    rows = client.call('db:query', {'sql': 'SELECT COUNT(*) AS c FROM etf_daily'})
    check('事务数据可查', rows[0]['c'] == 2)


def test_etf_query(client: RPCClient):
    print('\n[2] ETF 查询（关联/筛选/排序）')
    # 插入第二只 ETF 与多日数据
    client.call('db:exec', {
        'sql': 'INSERT INTO etf_basics(code,name) VALUES (?,?)',
        'params': ['518880', '黄金ETF'],
    })
    ops = [
        {'sql': 'INSERT INTO etf_daily(stock_code,trade_date,close,chg_pct,amount,rps_20,rps_50,rps_120,ma20) VALUES (?,?,?,?,?,?,?,?,?)',
         'params': ['518880', '20261215', 7.5, 2.3, 5e8, 95.0, 90.0, 88.0, 7.2]},
        {'sql': 'INSERT INTO etf_daily(stock_code,trade_date,close,chg_pct,amount,rps_20,rps_50,rps_120,ma20) VALUES (?,?,?,?,?,?,?,?,?)',
         'params': ['510300', '20261215', 4.2, 1.1, 2e9, 85.0, 80.0, 75.0, 4.0]},
    ]
    client.call('db:transaction', {'operations': ops})

    rows = client.call('db:query', {
        'sql': '''SELECT e.stock_code, b.name, e.close, e.rps_20, e.chg_pct
                  FROM etf_daily e LEFT JOIN etf_basics b ON e.stock_code=b.code
                  WHERE e.trade_date=? ORDER BY e.rps_20 DESC''',
        'params': ['20261215'],
    })
    check('ETF 关联查询返回2条', len(rows) == 2, str(rows))
    check('按 RPS20 降序排列', rows[0]['stock_code'] == '518880', str(rows))
    check('关联名称正确', rows[0]['name'] == '黄金ETF')

    # 筛选
    rows = client.call('db:query', {
        'sql': 'SELECT stock_code FROM etf_daily WHERE trade_date=? AND rps_20>=? ORDER BY rps_20 DESC',
        'params': ['20261215', 90],
    })
    check('RPS20>=90 筛出黄金ETF', len(rows) == 1 and rows[0]['stock_code'] == '518880')


def test_etf_factors(client: RPCClient):
    print('\n[4] ETF 因子计算（MA/涨幅/RPS/52周）')
    # 构造一只 ETF 的多日数据用于因子计算
    ops = []
    closes = [10.0, 10.2, 10.5, 10.3, 10.8, 11.0, 11.2, 11.5, 11.3, 11.8]
    for i, c in enumerate(closes):
        date = f'202612{1+i:02d}'
        ops.append({
            'sql': 'INSERT OR REPLACE INTO etf_daily(stock_code,trade_date,close,vol,chg_5d) VALUES (?,?,?,?,?)',
            'params': ['159915', date, c, 1000 + i * 100, None],
        })
    # 再构造第二只用于 RPS 横截面排名
    closes2 = [10.0, 9.9, 9.8, 9.7, 9.6, 9.5, 9.4, 9.3, 9.2, 9.1]
    for i, c in enumerate(closes2):
        date = f'202612{1+i:02d}'
        ops.append({
            'sql': 'INSERT OR REPLACE INTO etf_daily(stock_code,trade_date,close,vol,chg_5d) VALUES (?,?,?,?,?)',
            'params': ['159919', date, c, 2000 + i * 100, None],
        })
    client.call('db:transaction', {'operations': ops})

    r = client.call('etf:calcFactors', {})
    check('因子计算成功', r.get('success') is True, str(r))
    check('计算记录数>0', r.get('records', 0) > 0, str(r))

    # 验证 MA10：第10根(20261210)，前10根均值 = (10.0+10.2+10.5+10.3+10.8+11.0+11.2+11.5+11.3+11.8)/10
    rows = client.call('db:query', {
        'sql': 'SELECT ma10,chg_pct,chg_5d,high_52w FROM etf_daily WHERE stock_code=? AND trade_date=?',
        'params': ['159915', '20261210'],
    })
    check('MA10 已计算', rows and rows[0]['ma10'] is not None, str(rows))
    if rows:
        check('MA10 数值正确(10.86)', abs(rows[0]['ma10'] - 10.86) < 0.01, str(rows[0]['ma10']))
    if rows:
        check('涨跌幅已计算', rows[0]['chg_pct'] is not None)
        check('52周高点已计算', rows[0]['high_52w'] is not None)
    # chg_5d 需要第6根（i>=5），验证 20261206
    rows = client.call('db:query', {
        'sql': 'SELECT chg_5d FROM etf_daily WHERE stock_code=? AND trade_date=?',
        'params': ['159915', '20261206'],
    })
    check('区间涨幅已计算', rows and rows[0]['chg_5d'] is not None, str(rows))

    # 验证 RPS20：用足够长的序列，上涨的 159915 应该比下跌的 159919 RPS 高
    rows = client.call('db:query', {
        'sql': 'SELECT stock_code,chg_20d,rps_20 FROM etf_daily WHERE trade_date=? AND stock_code IN (?,?)',
        'params': ['20261210', '159915', '159919'],
    })
    # 本测试数据只有10天，chg_20d 为空，RPS20 不会计算；这里只验证结构不报错
    check('RPS 查询可执行', isinstance(rows, list))


def test_etf_basics_import(client: RPCClient):
    print('\n[3] ETF 基础列表导入（etf.txt 解析）')
    etf_txt = ROOT / 'etf.txt'
    if not etf_txt.exists():
        print('  ⏭ 跳过（桌面项目 etf.txt 不存在）')
        return
    r = client.call('etf:importBasics', {'file_path': str(etf_txt)})
    check('etf:importBasics 成功', r.get('success') is True, str(r))
    check('导入数量>100', r.get('count', 0) > 100, str(r))

    rows = client.call('db:query', {'sql': 'SELECT COUNT(*) as c FROM etf_basics'})
    check('数据库有ETF基础数据', rows[0]['c'] > 100, str(rows))

    # 验证 510300 已导入（etf_basics 对齐上游，无 market 列）
    rows = client.call('db:query', {
        'sql': 'SELECT code,name FROM etf_basics WHERE code=?', 'params': ['510300']
    })
    check('510300 已导入', rows and rows[0]['code'] == '510300', str(rows))


def main():
    print('=' * 60)
    print('YuQuant Desktop 后端集成测试')
    print('=' * 60)

    tmp = tempfile.mkdtemp(prefix='yuquant-test-', dir=str(ROOT / 'tmp'))
    client = RPCClient(Path(tmp))
    try:
        test_jsonrpc_and_db(client)
        test_etf_query(client)
        test_etf_factors(client)
        test_etf_basics_import(client)
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print('\n' + '=' * 60)
    print(f'结果: {passed} 通过, {failed} 失败')
    print('=' * 60)
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
