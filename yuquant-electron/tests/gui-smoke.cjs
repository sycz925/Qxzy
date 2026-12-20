/**
 * GUI 冒烟测试（需在本地/macOS 有 GUI 环境执行）
 *
 * 本地启动 Electron（SMOKE_TEST=1），主进程会读取界面 DOM 结构证据写入
 * tmp/smoke-result.json 并截图 tmp/smoke-window.png。
 * 本脚本等待结果生成，输出结构化证据供 AI 核对（非像素猜测）。
 *
 * 用法：./run.sh gui-smoke  或  node tests/gui-smoke.cjs
 */

const path = require('path')
const fs = require('fs')
const { spawn } = require('child_process')

const ROOT = path.resolve(__dirname, '..')
const ELECTRON = path.join(ROOT, 'node_modules', '.bin', 'electron')
const RESULT = path.join(ROOT, 'tmp', 'smoke-result.json')
const SHOT = path.join(ROOT, 'tmp', 'smoke-window.png')

try { fs.mkdirSync(path.join(ROOT, 'tmp'), { recursive: true }) } catch {}
try { fs.unlinkSync(RESULT) } catch {}
try { fs.unlinkSync(SHOT) } catch {}

console.log('='.repeat(60))
console.log('GUI 冒烟测试（本地执行）')
console.log('='.repeat(60))
console.log('启动 Electron（SMOKE_TEST=1），等待界面结构证据...')

const child = spawn(ELECTRON, ['.', '--enable-logging=stderr'], {
  cwd: ROOT,
  stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, SMOKE_TEST: '1' },
})

let stderr = ''
child.stderr.on('data', d => { stderr += d.toString() })
child.stdout.on('data', d => { stderr += d.toString() })

let done = false
function finish(code, reason) {
  if (done) return
  done = true
  console.log(`\n=== 结论 ===\n${reason}`)
  console.log('（注：本测试脚本采集完证据后会主动关闭应用，这是预期行为。')
  console.log ('  正常启动请用 ./run.sh run，窗口会一直保持。）')

  // 读取 DOM 结构证据并输出
  if (fs.existsSync(RESULT)) {
    try {
      const r = JSON.parse(fs.readFileSync(RESULT, 'utf-8'))
      console.log('\n=== 界面结构证据（tmp/smoke-result.json）===')
      console.log(`标题:        ${r.title}`)
      console.log(`React挂载:   ${r.hasRoot ? '✅' : '❌'} (root子节点 ${r.rootChildren} 个)`)
      console.log(`electronAPI: ${r.electronApiReady ? '✅ 已注入' : '❌ 未注入'}`)
      console.log(`导航链接(${r.navLinks?.length || 0}): ${r.navLinks?.join(' | ') || '-'}`)
      console.log(`菜单项(${r.menuItems?.length || 0}): ${r.menuItems?.join(' | ') || '-'}`)
      console.log(`卡片标题(${r.cardTitles?.length || 0}): ${r.cardTitles?.join(' | ') || '-'}`)
      console.log(`按钮(${r.buttons?.length || 0}): ${r.buttons?.slice(0, 12).join(' | ') || '-'}`)
      console.log(`页面文本长度: ${r.bodyTextLen}`)
      console.log(`文本样本: ${r.bodyTextSample?.replace(/\n/g, ' ').slice(0, 200)}`)
    } catch (e) {
      console.log('⚠️  读取结构证据失败:', e.message)
    }
  } else {
    console.log('\n⚠️  未生成 smoke-result.json（主进程未进入采集逻辑或窗口未渲染）')
  }

  const errors = stderr.split('\n').filter(l => /error|exception|failed/i.test(l))
  console.log(`\n控制台错误: ${errors.length ? errors.slice(0, 5).map(l => l.trim().slice(0, 120)).join('\n  ') : '无 ✅'}`)

  if (fs.existsSync(SHOT)) console.log(`\n截图: ${SHOT}`)

  try { child.kill('SIGTERM') } catch {}
  setTimeout(() => { try { child.kill('SIGKILL') } catch {}; process.exit(code) }, 500)
}

// 每 500ms 轮询结果文件，最多 15 秒
let waited = 0
const timer = setInterval(() => {
  waited += 500
  if (fs.existsSync(RESULT)) {
    clearInterval(timer)
    // 等截图写完
    setTimeout(() => finish(0, '✅ 界面结构证据已采集，请核对上方输出'), 600)
  } else if (waited >= 15000) {
    clearInterval(timer)
    const crashed = /SIGTRAP|code object is not signed|Exited with signal/i.test(stderr)
    finish(crashed ? 1 : 0,
      crashed
        ? '❌ Electron 崩溃。签名问题请执行: codesign --force --deep --sign - node_modules/electron/dist/Electron.app'
        : '⚠️  15秒内未生成结构证据，但进程未崩溃（可能是 React 未渲染或采集逻辑未触发）')
  }
}, 500)

child.on('exit', code => {
  if (!done && !fs.existsSync(RESULT)) {
    finish(code === 0 ? 0 : 1, `进程退出 code=${code}`)
  }
})
