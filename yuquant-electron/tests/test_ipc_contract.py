#!/usr/bin/env python3
"""
IPC 契约一致性测试（沙箱内可跑，ROI 最高的一层）

Electron 联调 bug 高发在三处通信边界：
  1. main.ts 的 ipcMain.handle 注册
  2. preload.ts 的 ipcRenderer.invoke / contextBridge 暴露
  3. backend.py 的 register_method（Python JSON-RPC）

本测试以 shared/ipc-contract.json 为单一真相源，静态校验四处一致。
任何通道改名/遗漏在构建前就能被发现，避免运行时白屏。

运行: python3 tests/test_ipc_contract.py
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / 'shared' / 'ipc-contract.json'
MAIN = ROOT / 'electron' / 'main.ts'
PRELOAD = ROOT / 'electron' / 'preload.ts'
HOOK = ROOT / 'src' / 'hooks' / 'useElectronAPI.ts'
BACKEND = ROOT / 'python' / 'backend.py'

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


def extract_handles(text: str) -> set:
    return set(re.findall(r"(?:ipcMain\.handle|ipcHandle)\(\s*['\"]([^'\"]+)['\"]", text))


def extract_invokes(text: str) -> set:
    return set(re.findall(r"ipcRenderer\.invoke\(\s*['\"]([^'\"]+)['\"]", text))


def extract_registered(text: str) -> set:
    return set(re.findall(r"register_method\(\s*['\"]([^'\"]+)['\"]", text))


def main():
    print('=' * 60)
    print('IPC 契约一致性测试')
    print('=' * 60)

    contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
    declared_channels = set(contract['ipcChannels'])
    declared_methods = set(contract['pythonMethods'])
    internal_methods = set(contract.get('internalPythonMethods', []))

    main_text = MAIN.read_text(encoding='utf-8')
    preload_text = PRELOAD.read_text(encoding='utf-8')
    hook_text = HOOK.read_text(encoding='utf-8')
    backend_text = BACKEND.read_text(encoding='utf-8')

    # [1] main.ts handle 集合 == 契约
    print('\n[1] main.ts ↔ 契约')
    handles = extract_handles(main_text)
    check('无遗漏 handle', declared_channels - handles == set(),
          f'缺少: {declared_channels - handles}')
    check('无多余 handle', handles - declared_channels == set(),
          f'多余: {handles - declared_channels}')

    # [2] preload.ts invoke 集合 == 契约
    print('\n[2] preload.ts ↔ 契约')
    invokes = extract_invokes(preload_text)
    check('无遗漏 invoke', declared_channels - invokes == set(),
          f'缺少: {declared_channels - invokes}')
    check('无多余 invoke', invokes - declared_channels == set(),
          f'多余: {invokes - declared_channels}')

    # [3] handle 与 invoke 双向对齐（握手闭环）
    print('\n[3] main.handle ↔ preload.invoke 闭环')
    check('每个通道 handle/invoke 成对', handles == invokes,
          f'handle-only: {handles - invokes}, invoke-only: {invokes - handles}')

    # [4] backend.py 注册方法 == 契约（含内部方法）
    print('\n[4] backend.py ↔ 契约')
    registered = extract_registered(backend_text)
    all_methods = declared_methods | internal_methods
    check('无遗漏 Python 方法', all_methods - registered == set(),
          f'缺少: {all_methods - registered}')
    check('无多余 Python 方法', registered - all_methods == set(),
          f'多余: {registered - all_methods}')

    # [4.1] 每个 register_method 都对应真实函数，且无“模拟成功”残留
    print('\n[4.1] Python 分发实现完整性')
    registered_pairs = re.findall(r"register_method\(\s*['\"]([^'\"]+)['\"]\s*,\s*self\.(\w+)\)", backend_text)
    missing_impl = sorted({fn for _, fn in registered_pairs if f'def {fn}(' not in backend_text})
    check('注册方法均有实现函数', not missing_impl, f'缺少实现: {missing_impl}')
    check('后端无“模拟成功”残留', '（模拟）' not in backend_text and '模拟结果' not in backend_text)

    # [5] db 类 IPC 通道必须有对应 Python 方法（bridge 闭环）
    #     db:init 是启动时内部调用，不暴露给前端，故排除
    print('\n[5] db/python 桥接闭环')
    db_channels = {c for c in declared_channels if c.startswith('db:')}
    db_methods = {m for m in declared_methods if m.startswith('db:')}
    check('每个 db:* 前端通道都有 Python 实现', db_channels == db_methods,
          f'仅通道: {db_channels - db_methods}, 仅方法: {db_methods - db_channels}')
    check('db:init 属于内部方法', 'db:init' in internal_methods and 'db:init' not in declared_channels)

    # [6] contextBridge 暴露的 API 方法名 + hook 类型声明方法名
    #     方法名在项目中唯一，直接检查文本出现即可（避免嵌套对象正则误判）
    print('\n[6] contextBridge 与 hook 方法名')
    for group, methods in contract['rendererApis'].items():
        missing_preload = [m for m in methods if not re.search(rf'\b{re.escape(m)}\s*[:(]', preload_text)]
        missing_hook = [m for m in methods if not re.search(rf'\b{re.escape(m)}\s*[(:]', hook_text)]
        check(f'{group}: preload 暴露完整', not missing_preload, f'缺少: {missing_preload}')
        check(f'{group}: hook 类型完整', not missing_hook, f'缺少: {missing_hook}')

    print('\n' + '=' * 60)
    print(f'结果: {passed} 通过, {failed} 失败')
    print('=' * 60)
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
