#!/usr/bin/env python3
"""乐咕乐股 Token / 指数 PE_TTM 新方案测试（照上游 2026-12-20 设计；固定夹具/mock，不访问网络）。

覆盖：
- derive_daily_token（md5 日期）/ mask_token / token 优先级（config → env → 自动）
- get_legulegu_token_status 来源与脱敏 / set_legulegu_token 保存与清除
- validate_legulegu_token：401 拒绝、200 接受、空 token 用当前生效 token
- _run_sync_pe 口径（addTtmPe / 指数级 PE 端点）、_PE_AKSHARE_MAP 去掉板块 PE
- sync_pe_historical upsert 不 drop、全部失败不清空旧数据
- 后端 3 个 factor:leguleguToken* RPC 与前端接线存在

运行：resources/python/.venv/bin/python tests/test_legulegu_token.py
"""
import hashlib
import inspect
import json
import sys
import types
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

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
    import legulegu_service as ls
    import factors_service as fs
    import calendar_repos as cr

    # ---------- 第 1 组：纯函数 ----------
    expect = hashlib.md5(b'2026-12-20').hexdigest()
    check('derive_daily_token(date)', ls.derive_daily_token(date(2026, 12, 20)) == expect)
    check('derive_daily_token(str)', ls.derive_daily_token('2026-12-20') == expect)
    check('mask_token 中段脱敏', ls.mask_token('abcdefgh12345678') == 'abcd••••5678', ls.mask_token('abcdefgh12345678'))
    check('mask_token 短串全掩码', ls.mask_token('short') == '•••••', ls.mask_token('short'))
    check('mask_token 空串', ls.mask_token('') == '')

    # ---------- 第 2 组：token 优先级 config → env → 自动 ----------
    orig_stored, orig_env = ls._stored_token, ls._env_token
    try:
        ls._stored_token = lambda: 'config-token'
        ls._env_token = lambda: 'env-token'
        check('优先级 config 最前', ls.get_legulegu_token() == 'config-token')
        ls._stored_token = lambda: ''
        check('优先级 env 次之', ls.get_legulegu_token() == 'env-token')
        ls._env_token = lambda: ''
        check('都未配置用当日 md5', ls.get_legulegu_token() == ls.derive_daily_token())
    finally:
        ls._stored_token, ls._env_token = orig_stored, orig_env

    # ---------- 第 3 组：status 来源与脱敏 ----------
    try:
        ls._stored_token = lambda: 'abcdefgh12345678'
        ls._env_token = lambda: ''
        st = ls.get_legulegu_token_status()
        check('status configured True/source config', st['configured'] is True and st['source'] == 'config', str(st))
        check('status 不泄露完整 token',
              'abcdefgh12345678' not in st['token_masked']
              and st['token_masked'].startswith('abcd') and st['token_masked'].endswith('5678'), str(st))
        ls._stored_token = lambda: ''
        ls._env_token = lambda: 'envtoken123'
        st = ls.get_legulegu_token_status()
        check('status source env', st['source'] == 'env' and st['configured'] is True, str(st))
        ls._env_token = lambda: ''
        st = ls.get_legulegu_token_status()
        check('status auto not configured', st['source'] == 'auto' and st['configured'] is False and bool(st['token_masked']), str(st))
    finally:
        ls._stored_token, ls._env_token = orig_stored, orig_env

    # ---------- 第 4 组：保存 / 清除（真 set_legulegu_token，假仓储） ----------
    class FakeConfigRepo:
        def __init__(self):
            self.store = {}

        def get_config(self, key, default=''):
            return self.store.get(key, default)

        def set_config(self, key, value):
            self.store[key] = value
            return True

        def delete_config(self, key):
            self.store.pop(key, None)
            return True

    fake_repo = FakeConfigRepo()
    orig_get_repo = cr.get_system_config_repo
    try:
        cr.get_system_config_repo = lambda: fake_repo
        ls._env_token = lambda: ''
        st = ls.set_legulegu_token('  new-token  ')
        check('set 去空白并保存到 system_config', fake_repo.store.get('legulegu_token') == 'new-token', str(fake_repo.store))
        check('set 后 status config', st.get('source') == 'config' and st.get('configured') is True, str(st))
        st = ls.set_legulegu_token('')
        check('空串清除设置页 token', 'legulegu_token' not in fake_repo.store)
        check('清除后回退 auto', st.get('source') == 'auto' and st.get('configured') is False, str(st))
    finally:
        cr.get_system_config_repo = orig_get_repo
        ls._stored_token, ls._env_token = orig_stored, orig_env

    # ---------- 第 5 组：validate_legulegu_token ----------
    class FakeResp:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload
            self.text = ''

        def json(self):
            if self._payload is None:
                raise ValueError('no json')
            return self._payload

    class FakeSession:
        def __init__(self, resp):
            self.resp = resp
            self.calls = []

        def get(self, url, params=None, timeout=None):
            self.calls.append((url, params))
            return self.resp

    orig_create = ls.create_legulegu_session
    orig_get_token = ls.get_legulegu_token
    try:
        bad = FakeSession(FakeResp(401, {'message': '接口 token 无效或已过期'}))
        ls.create_legulegu_session = lambda timeout=15: bad
        r = ls.validate_legulegu_token('bad-token')
        check('validate 401 拒绝', r['valid'] is False and r['success'] is False and '无效' in r['message'], str(r))
        good = FakeSession(FakeResp(200, {'data': [{'addTtmPe': 12.73, 'date': '2026-12-19'}]}))
        ls.create_legulegu_session = lambda timeout=15: good
        r = ls.validate_legulegu_token('good-token')
        check('validate 200 接受', r['valid'] is True and r['success'] is True and '12.73' in r['message'], str(r))
        check('validate 探测沪深300', '000300.SH' in str(good.calls[0][1].get('indexCode')), str(good.calls[0][1]))
        # 空 token → 用当前生效 token
        good2 = FakeSession(FakeResp(200, {'data': [{'addTtmPe': 12.73, 'date': '2026-12-19'}]}))
        ls.create_legulegu_session = lambda timeout=15: good2
        ls.get_legulegu_token = lambda: 'effective-token'
        r = ls.validate_legulegu_token('')
        check('空 token 用生效 token', r['valid'] is True and good2.calls[0][1]['token'] == 'effective-token', str(good2.calls))
    finally:
        ls.create_legulegu_session = orig_create
        ls.get_legulegu_token = orig_get_token

    # ---------- 第 6 组：新 PE 口径源码与映射 ----------
    src = inspect.getsource(fs._run_sync_pe)
    check('_run_sync_pe 用 addTtmPe 而非 ttmPe', "'addTtmPe'" in src and "'ttmPe'" not in src)
    check('_run_sync_pe 含指数级端点 399006.SZ/000688.SH/000922.CSI',
          all(x in src for x in ("'399006.SZ'", "'000688.SH'", "'000922.CSI'")))
    check('_run_sync_pe 含 880823→000901.LG', "'000901.LG'" in src)
    check('_run_sync_pe 遇 401 置 invalid_token', 'invalid_token = True' in src)
    check('_PE_AKSHARE_MAP 去掉 000688/399006 板块 PE',
          '000688' not in fs._PE_AKSHARE_MAP and '399006' not in fs._PE_AKSHARE_MAP, str(fs._PE_AKSHARE_MAP))
    check('_PE_AKSHARE_MAP 000300 映射', fs._PE_AKSHARE_MAP.get('000300') == ('stock_index_pe_lg', '沪深300'))

    # ---------- 第 7 组：sync_pe_historical（假 akshare + 假库：upsert 不 drop / 全失败不清空） ----------
    class FakeDF:
        def __init__(self, columns, rows):
            self.columns = columns
            self._rows = rows
            self.empty = len(rows) == 0

        def iterrows(self):
            for i, r in enumerate(self._rows):
                yield i, dict(zip(self.columns, r))

    written = {'ops': []}

    class FakeColl:
        def create_index(self, *a, **k):
            return 'ok'

        def bulk_write(self, ops, ordered=False):
            written['ops'].extend(ops)

        def drop(self):
            raise AssertionError('sync_pe_historical 不允许 drop 清空历史数据')

    class FakeDB:
        def __getitem__(self, name):
            if name != 'index_pe_daily':
                raise AssertionError('unexpected collection ' + name)
            return FakeColl()

    fake_ak = types.ModuleType('akshare')
    fake_ak.stock_market_pe_lg = lambda symbol=None: FakeDF(['日期', '平均市盈率'], [['2026-11-30', 15.96]])
    fake_ak.stock_index_pe_lg = lambda symbol=None: FakeDF(['日期', '滚动市盈率'], [['2026-11-30', 12.73]])
    orig_ak = sys.modules.get('akshare')
    orig_get_db = fs.get_db
    sys.modules['akshare'] = fake_ak
    fs.get_db = lambda: FakeDB()
    try:
        res = fs.sync_pe_historical()
        check('历史 PE upsert 成功 6/6', res['total'] == 6 and res['success'] == 6, str(res))
        ops = written['ops']
        check('历史 PE 每个 op upsert=True', len(ops) == 6 and all(getattr(op, 'upsert', False) is True for op in ops), str(len(ops)))
        up_ops = [op for op in ops if op.filter.get('code') == '000300']
        check('历史 PE date 规范为 YYYYMMDD', bool(up_ops) and up_ops[0].filter.get('date') == '20261130')
        check('历史 PE 值 round 两位', bool(up_ops) and up_ops[0].update['$set']['pe_ttm'] == 12.73)

        written['ops'].clear()
        boom = types.ModuleType('akshare')

        def _boom(**kw):
            raise RuntimeError('network down')

        boom.stock_market_pe_lg = _boom
        boom.stock_index_pe_lg = _boom
        sys.modules['akshare'] = boom
        res2 = fs.sync_pe_historical()
        check('全部失败 success==0 & total>0', res2['success'] == 0 and res2['total'] > 0, str(res2))
        check('全部失败不写库（旧数据保留）', len(written['ops']) == 0, str(len(written['ops'])))
    finally:
        fs.get_db = orig_get_db
        if orig_ak is None:
            sys.modules.pop('akshare', None)
        else:
            sys.modules['akshare'] = orig_ak

    # ---------- 第 8 组：后端 RPC / contract / 前端接线 ----------
    backend_src = (ROOT / 'python' / 'backend.py').read_text(encoding='utf-8')
    check('backend 注册 3 个 leguleguToken RPC',
          all(x in backend_src for x in ('factor:leguleguTokenGet', 'factor:leguleguTokenSave', 'factor:leguleguTokenTest')))
    check('backend 不再有旧 settings:legulegu RPC', 'settings:legulegu' not in backend_src)
    contract = json.loads((ROOT / 'shared' / 'ipc-contract.json').read_text(encoding='utf-8'))
    pm = contract.get('pythonMethods', [])
    check('contract 含 3 新 RPC 无旧 RPC',
          all(x in pm for x in ('factor:leguleguTokenGet', 'factor:leguleguTokenSave', 'factor:leguleguTokenTest'))
          and 'settings:leguleguGet' not in pm and 'settings:leguleguSet' not in pm)
    fa = (ROOT / 'src' / 'api' / 'factorApi.ts').read_text(encoding='utf-8')
    check('factorApi 3 方法', all(x in fa for x in ('getLeguleguToken', 'saveLeguleguToken', 'testLeguleguToken')))
    sp = (ROOT / 'src' / 'SettingsPage.tsx').read_text(encoding='utf-8')
    check('SettingsPage 接入卡片/弹窗', 'LeguleguTokenDialog' in sp and '乐咕乐股 Token' in sp)
    dlg = ROOT / 'src' / 'components' / 'settings' / 'LeguleguTokenDialog.jsx'
    dlg_src = dlg.read_text(encoding='utf-8') if dlg.exists() else ''
    check('LeguleguTokenDialog 存在并调用测试/保存',
          dlg.exists() and 'testLeguleguToken' in dlg_src and 'saveLeguleguToken' in dlg_src)

    print(f'\n结果: {PASS} 通过 / {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
