#!/usr/bin/env python3
"""设置页后端服务测试（照上游 tag 1.0.0 语义）。

覆盖：语录增删改（system_config key='quotes'）、DeepSeek 配置、实体列表、
启禁用、通达信服务器增删改/设主；验证无主键表不累积重复行。

运行：resources/python/.venv/bin/python tests/test_settings.py
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module
import settings as s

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
    tmpdir = ROOT / 'tmp' / 'settings-test'
    if tmpdir.exists():
        shutil.rmtree(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    db_path = str(tmpdir / 'test.db')
    db_module.init_db(db_path)
    print(f'测试库: {db_path}')

    print('\n[1] 语录（system_config key=quotes）')
    r = s.quotes_add('市场有风险，投资需谨慎', '名言')
    check('添加语录返回 1 条', len(r['data']) == 1)
    qid = r['data'][0]['id']
    check('语录字段完整(id/text/tag/created_at)',
          all(k in r['data'][0] for k in ('id', 'text', 'tag', 'created_at')))
    try:
        s.quotes_add('市场有风险，投资需谨慎', '名言')
        check('重复语录被拒绝', False)
    except s.QuoteError as e:
        check('重复语录被拒绝', '已经存在' in e.message)
    try:
        s.quotes_add('x' * 151, '名言')
        check('超长语录被拒绝', False)
    except s.QuoteError as e:
        check('超长语录被拒绝', '150' in e.message)
    r = s.quotes_update(qid, '买入需谨慎', '策略')
    check('更新语录生效', r['data'][0]['text'] == '买入需谨慎' and r['data'][0]['tag'] == '策略')
    r = s.quotes_delete(qid)
    check('删除语录生效', len(r['data']) == 0)
    # 多次 set 不产生重复行（system_config 无主键）
    s.quotes_add('语录A', '名言')
    s.quotes_add('语录B', '策略')
    s.quotes_delete(s.quotes_list()['data'][0]['id'])
    rows = db_module.query("SELECT COUNT(*) AS c FROM system_config WHERE key='quotes'")
    check('system_config quotes 仅 1 行（无重复）', rows[0]['c'] == 1, str(rows))

    print('\n[2] DeepSeek 配置')
    check('默认启用', s.deepseek_get()['enabled'] is True)
    s.deepseek_set(False)
    check('关闭生效', s.deepseek_get()['enabled'] is False)
    s.deepseek_set(True)
    check('再次开启生效', s.deepseek_get()['enabled'] is True)
    rows = db_module.query("SELECT COUNT(*) AS c FROM system_config WHERE key='deepseek_time_limit'")
    check('deepseek 配置仅 1 行（无重复）', rows[0]['c'] == 1, str(rows))

    print('\n[3] 实体列表与启禁用')
    for name, fn in [('指数', s.list_indices), ('个股', s.list_stocks),
                     ('板块', s.list_sectors), ('ETF', s.list_etfs)]:
        r = fn()
        check(f'{name}列表返回 success', r.get('success') is True)
    # 插入一只测试个股再切换启禁用
    db_module.execute("INSERT OR REPLACE INTO stock_basics (stock_code, stock_name, is_disable) VALUES ('TEST001','测试股',0)")
    s.update_disable('stock', [{'stock_code': 'TEST001', 'is_disable': 1}])
    v = db_module.query("SELECT is_disable FROM stock_basics WHERE stock_code='TEST001'")[0]['is_disable']
    check('个股启禁用更新生效', int(v) == 1, str(v))
    s.update_disable('stock', [{'stock_code': 'TEST001', 'is_disable': 0}])
    v = db_module.query("SELECT is_disable FROM stock_basics WHERE stock_code='TEST001'")[0]['is_disable']
    check('个股重新启用生效', int(v) == 0, str(v))

    print('\n[4] 通达信服务器（无主键表）')
    s.tdx_add('1.2.3.4', 7709, '测试A')
    s.tdx_add('1.2.3.4', 7709, '测试A')  # 重复添加应幂等
    rows = s.tdx_list()['data']
    check('重复添加不产生重复行', sum(1 for r in rows if r['host'] == '1.2.3.4') == 1, str(rows))
    s.tdx_add('5.6.7.8', 7710, '测试B')
    s.tdx_set_primary('5.6.7.8', 7710)
    rows = s.tdx_list()['data']
    b = [r for r in rows if r['host'] == '5.6.7.8'][0]
    check('设为主服务器生效', int(b['is_primary']) == 1, str(b))
    s.tdx_remove('1.2.3.4', 7709)
    rows = s.tdx_list()['data']
    check('删除服务器生效', all(r['host'] != '1.2.3.4' for r in rows))

    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
