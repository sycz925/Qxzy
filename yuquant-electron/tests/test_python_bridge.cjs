#!/usr/bin/env node
/* 验证 Electron ↔ Python 子进程的 ready 等待 + RPC 调用（与 main.ts 同构）。
 * 沙箱无 GUI，这里直接用 Node spawn 复刻 main.ts 的进程管理逻辑。 */
const { spawn } = require('child_process')
const path = require('path')

const ROOT = path.resolve(__dirname, '..')
const PY = path.join(ROOT, 'resources', 'python', '.venv', 'bin', 'python')
const BACKEND = path.join(ROOT, 'resources', 'python', 'backend.py')

let pass = 0, fail = 0
function check(name, ok, detail = '') {
  if (ok) { pass++; console.log(`  ✅ ${name}`) }
  else { fail++; console.log(`  ❌ ${name} ${detail}`) }
}

function start() {
  return new Promise((resolve, reject) => {
    const proc = spawn(PY, [BACKEND], {
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
    })
    let buf = '', settled = false
    const pending = new Map()
    let id = 0
    proc.stdout.on('data', (d) => {
      buf += d.toString()
      const lines = buf.split('\n'); buf = lines.pop() || ''
      for (const line of lines) {
        if (!line.trim()) continue
        const msg = JSON.parse(line.trim())
        if (msg.method === 'ready') {
          if (!settled) { settled = true; resolve({ proc, pending, nextId: () => ++id }) }
          continue
        }
        if (msg.id && pending.has(msg.id)) {
          const { resolve: r, reject: j } = pending.get(msg.id); pending.delete(msg.id)
          msg.error ? j(new Error(msg.error.message)) : r(msg.result)
        }
      }
    })
    proc.stderr.on('data', (d) => console.error('  [stderr]', d.toString().trim()))
    proc.on('close', (code) => { if (!settled) reject(new Error('进程提前退出 ' + code)) })
    setTimeout(() => { if (!settled) reject(new Error('ready 超时')) }, 10000)
  })
}

function call(bridge, method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = bridge.nextId()
    bridge.pending.set(id, { resolve, reject })
    bridge.proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n')
    setTimeout(() => { if (bridge.pending.has(id)) { bridge.pending.delete(id); reject(new Error('调用超时')) } }, 10000)
  })
}

async function main() {
  console.log('=== Python 子进程桥接测试 ===')
  let bridge
  try { bridge = await start(); check('收到 Python ready 信号', true) }
  catch (e) { check('收到 Python ready 信号', false, e.message); return finish() }

  check('ping 可用', (await call(bridge, 'ping')).status === 'ok')
  check('db:init 可用', (await call(bridge, 'db:init', { db_path: path.join(ROOT, 'tmp', 'bridge-test.db') })).success === true)
  const eps = await call(bridge, 'settings:deepseekGet')
  check('settings:deepseekGet 可用', typeof eps.enabled === 'boolean')
  const qt = await call(bridge, 'settings:quotesList')
  check('settings:quotesList 可用', qt.success === true && Array.isArray(qt.data))
  const ix = await call(bridge, 'settings:listIndices')
  check('settings:listIndices 可用', ix.success === true && Array.isArray(ix.data))
  // 前端管理弹窗对所有类别统一传 {keyword}；listIndices 不接受该参数也不能报错
  const ixKw = await call(bridge, 'settings:listIndices', { keyword: '510' })
  check('settings:listIndices 带 keyword 不报错', ixKw.success === true && Array.isArray(ixKw.data), JSON.stringify(ixKw).slice(0, 200))
  const qtListKw = await call(bridge, 'settings:quotesList', { keyword: '', page: 1, page_size: 50 })
  check('settings:quotesList 带多余参数不报错', qtListKw.success === true)
  const tdxKw = await call(bridge, 'settings:tdxList', { keyword: '' })
  check('settings:tdxList 带多余参数不报错', tdxKw.success === true)

  // 前端 SettingsPage 实际参数矩阵：全部模拟真实调用形态
  const matrix = [
    ['settings:listStocks', { keyword: '' }],
    ['settings:listSectors', { keyword: '' }],
    ['settings:listEtfs', { keyword: '' }],
    // 管理对话框（照上游 ManagementDialog）实际传参：筛选/二阶段/新增/测试通达信
    ['settings:listIndices', { keyword: '', filter_mode: 'enabled' }],
    ['settings:listStocks', { keyword: '', page: 1, page_size: 10, filter_mode: 'enabled', stage2: undefined }],
    ['settings:listSectors', { keyword: '', page: 1, page_size: 10, filter_mode: 'disabled', stage2: 'no' }],
    ['etf:getList', { keyword: '', stage2: 'yes' }],
    ['settings:createItem', { category: 'index', code: '999999', name: '桥接测试指数' }],
    ['settings:testTdx', { code: '510300' }],
    ['settings:searchIndices', { keyword: '510' }],
    ['settings:deepseekGet', undefined],
    ['settings:deepseekSet', { enabled: true }],
    ['settings:quotesAdd', { text: '桥接测试语录', tag: '名言' }],
    ['settings:quotesUpdate', { quote_id: 'nonexistent', text: 'x', tag: '名言' }],
    ['settings:quotesDelete', { quote_id: 'nonexistent' }],
    ['settings:tdxAdd', { host: '9.9.9.9', port: 7709, name: 'test' }],
    ['settings:tdxSetPrimary', { host: '9.9.9.9', port: 7709 }],
    ['settings:tdxRemove', { host: '9.9.9.9', port: 7709 }],
    // 数据维护 RPC（照上游 factors.py 端点；空/只读参数形态，不触发外网任务）
    ['maintenance:compareStatus', { task_id: '__nonexistent__' }],
    ['maintenance:importStocks', { stocks: [] }],
    ['maintenance:importSectors', { sectors: [] }],
    ['maintenance:importSectorCodes', { filename: 'empty.csv', content_b64: '', preview: true }],
  ]
  for (const [m, p] of matrix) {
    try {
      const r = await call(bridge, m, p)
      // quotesUpdate/Delete 对不存在 id 返回 success:false 是正常的（业务错误），只要不是参数错误
      const paramErr = r && r.message && /unexpected keyword|missing .* argument|takes .* positional/i.test(r.message)
      check(`${m} 前端参数形态可用`, !paramErr, JSON.stringify(r).slice(0, 160))
    } catch (e) {
      check(`${m} 前端参数形态可用`, false, e.message)
    }
  }
  bridge.proc.kill()
  finish()
}

function finish() { console.log(`\n结果: ${pass} 通过, ${fail} 失败`); process.exit(fail ? 1 : 0) }
main().catch(e => { console.error(e); process.exit(1) })
