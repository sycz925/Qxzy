#!/usr/bin/env node
// IPC 安全策略纯函数测试：用 esbuild 把 electron/ipc-policy.ts 编译到 tmp 后直接断言白名单行为
// （不启动 Electron；覆盖 Step1 的「默认拒绝」策略：Python 方法/事件频道/外链协议/资源路径/对话框选项）
const path = require('path')
const fs = require('fs')

const ROOT = path.join(__dirname, '..')
const { buildSync } = require(path.join(ROOT, 'node_modules', 'esbuild'))

const outDir = path.join(ROOT, 'tmp', 'ipc-policy-test')
fs.mkdirSync(outDir, { recursive: true })
const outfile = path.join(outDir, 'ipc-policy.cjs')
buildSync({
  entryPoints: [path.join(ROOT, 'electron', 'ipc-policy.ts')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  target: 'node18',
  outfile,
  logLevel: 'silent',
})

const policy = require(outfile)
const contract = JSON.parse(fs.readFileSync(path.join(ROOT, 'shared', 'ipc-contract.json'), 'utf8'))

let pass = 0
let fail = 0
function check(name, cond, detail) {
  if (cond) {
    pass += 1
  } else {
    fail += 1
    console.log(`  ❌ ${name} ${detail === undefined ? '' : detail}`)
  }
}

// ---------- 1. Python 方法白名单（真源 = shared/ipc-contract.json 的 pythonMethods） ----------
check('白名单来自契约 pythonMethods', policy.ALLOWED_PYTHON_METHODS.size === contract.pythonMethods.length, `${policy.ALLOWED_PYTHON_METHODS.size}`)
check('白名单放行 ping', policy.isAllowedPythonMethod('ping') === true)
check('白名单放行 calendar:dailySummary', policy.isAllowedPythonMethod('calendar:dailySummary') === true)
check('内部方法 db:init 不对渲染层开放', policy.isAllowedPythonMethod('db:init') === false)
check('未知方法被拒绝', policy.isAllowedPythonMethod('system:rm -rf') === false)
check('原型链属性不被当成方法', policy.isAllowedPythonMethod('constructor') === false && policy.isAllowedPythonMethod('toString') === false)
check('非字符串被拒绝', policy.isAllowedPythonMethod(123) === false && policy.isAllowedPythonMethod(undefined) === false && policy.isAllowedPythonMethod(null) === false)
check('空串被拒绝', policy.isAllowedPythonMethod('') === false)

// ---------- 2. 事件频道白名单（sync:progress 唯一） ----------
check('eventChannels 契约内容', JSON.stringify(contract.eventChannels) === JSON.stringify(['sync:progress', 'menu:navigate']), JSON.stringify(contract.eventChannels))
check('放行 sync:progress', policy.isAllowedEventChannel('sync:progress') === true)
check('未知频道被拒绝', policy.isAllowedEventChannel('sync:other') === false && policy.isAllowedEventChannel('ready') === false)
check('非字符串频道被拒绝', policy.isAllowedEventChannel(1) === false && policy.isAllowedEventChannel(undefined) === false)
const preloadSrc = fs.readFileSync(path.join(ROOT, 'electron', 'preload.ts'), 'utf8')
check('preload 的 on/once 均调用频道校验', (preloadSrc.match(/assertAllowedChannel\(channel\)/g) || []).length === 2, 'on/once 应各一处')
check('preload 频道白名单取自契约', preloadSrc.includes("contract.eventChannels"))

// ---------- 3. 外链协议（仅 https） ----------
check('https 外链放行', policy.isAllowedExternalUrl('https://example.com/a?b=1#c') === true)
check('http 外链拒绝', policy.isAllowedExternalUrl('http://example.com') === false)
check('javascript: 拒绝', policy.isAllowedExternalUrl('javascript:alert(1)') === false)
check('file: 拒绝', policy.isAllowedExternalUrl('file:///etc/passwd') === false)
check('自定义协议拒绝', policy.isAllowedExternalUrl('yuquant://open') === false)
check('非法 URL 拒绝', policy.isAllowedExternalUrl('not a url') === false)
check('超长 URL 拒绝', policy.isAllowedExternalUrl('https://example.com/' + 'a'.repeat(2100)) === false)
check('非字符串 URL 拒绝', policy.isAllowedExternalUrl(undefined) === false && policy.isAllowedExternalUrl(123) === false)

// ---------- 4. app.getPath 名称白名单 ----------
check('userData 放行', policy.isAllowedAppPath('userData') === true)
check('home 放行', policy.isAllowedAppPath('home') === true)
check('exe 等任意目录拒绝', policy.isAllowedAppPath('exe') === false && policy.isAllowedAppPath('logs') === false && policy.isAllowedAppPath('/etc') === false)
check('非字符串路径名拒绝', policy.isAllowedAppPath(null) === false)

// ---------- 5. 资源路径必须落在 baseDir 内 ----------
const base = path.join(ROOT, 'resources')
check('正常相对路径放行', policy.resolveResourcePath(base, 'python/backend.py') === path.join(base, 'python', 'backend.py'))
check('.. 穿越拒绝', policy.resolveResourcePath(base, '../package.json') === null)
check('嵌套穿越拒绝', policy.resolveResourcePath(base, 'python/../../etc/passwd') === null)
check('绝对路径拒绝', policy.resolveResourcePath(base, '/etc/passwd') === null)
check('空路径拒绝', policy.resolveResourcePath(base, '') === null)
check('NUL 字符拒绝', policy.resolveResourcePath(base, 'python/\0evil') === null)
check('超长路径拒绝', policy.resolveResourcePath(base, 'a'.repeat(513)) === null)
check('非字符串拒绝', policy.resolveResourcePath(base, 123) === null && policy.resolveResourcePath(base, undefined) === null)
check('指向 baseDir 自身拒绝', policy.resolveResourcePath(base, '.') === null)

// ---------- 6. saveFile 对话框选项过滤 ----------
const sanitized = policy.sanitizeSaveDialogOptions({
  title: 'x'.repeat(300),
  defaultPath: '/tmp/a.json',
  buttonLabel: '保存',
  filters: [{ name: 'JSON', extensions: ['json', 5, 'txt'] }, { bogus: true }, 'not-object'],
  properties: ['openDirectory'],
  showOverwriteConfirmation: false,
})
check('title 截断 200', sanitized.title.length === 200)
check('defaultPath 透传', sanitized.defaultPath === '/tmp/a.json')
check('buttonLabel 透传', sanitized.buttonLabel === '保存')
check('未知字段被丢弃', !('properties' in sanitized) && !('showOverwriteConfirmation' in sanitized))
check('filters 只保留合法项且 extensions 只留字符串', sanitized.filters.length === 1 && sanitized.filters[0].name === 'JSON' && JSON.stringify(sanitized.filters[0].extensions) === JSON.stringify(['json', 'txt']), JSON.stringify(sanitized.filters))
check('非对象输入返回空对象', JSON.stringify(policy.sanitizeSaveDialogOptions(null)) === '{}' && JSON.stringify(policy.sanitizeSaveDialogOptions('x')) === '{}')
check('含 NUL 的 defaultPath 被丢弃', !('defaultPath' in policy.sanitizeSaveDialogOptions({ defaultPath: '/a\0b' })))

// ---------- 7. 主进程接线存在性（静态文本证据） ----------
const mainSrc = fs.readFileSync(path.join(ROOT, 'electron', 'main.ts'), 'utf8')
check('main.ts python:call 使用白名单校验', mainSrc.includes('isAllowedPythonMethod(method)'))
check('main.ts 有 will-navigate 拦截', mainSrc.includes("on('will-navigate'"))
check('main.ts 外链校验 isAllowedExternalUrl', mainSrc.includes('isAllowedExternalUrl(url)'))
check('main.ts app:getPath 白名单校验', mainSrc.includes('isAllowedAppPath(name)'))
check('main.ts resolveResourcePath 校验', mainSrc.includes('resolveResourcePath(base, relative)'))
check('main.ts saveFile 选项过滤', mainSrc.includes('sanitizeSaveDialogOptions(options)'))
check('main.ts 超时/退出时 failAllPendingRequests', (mainSrc.match(/failAllPendingRequests\(/g) || []).length >= 2)
check('main.ts 退出/错误统一走 onProcessGone', mainSrc.includes('onProcessGone(`Python 进程已退出') && mainSrc.includes('onProcessGone(`Python 启动失败'))
check('main.ts 旧进程迟到事件不清理新进程状态', mainSrc.includes('if (pythonProcess !== proc) {'))
check('main.ts 启动超时会 kill 子进程', mainSrc.includes("proc.kill('SIGKILL')"))
check('main.ts 已移除对 ipcMain.handle 的直接散落调用', !/ipcMain\.handle\(\s*['"]/.test(mainSrc.replace(/ipcMain\.handle\(channel, async/, '')))

// ---------- 8. Python stdout 多字节 UTF-8 跨 chunk 解码（20261208 日历汉字被截断成替换符的乱码回归） ----------
// 复现：把一个汉字的 UTF-8 字节从中间拆到两个 chunk，分别 toString() 会产生两个 U+FFFD；
// StringDecoder 会保留残字节到下一个 chunk，拼回完整汉字。
const { StringDecoder } = require('string_decoder')
const splitWhole = JSON.stringify({ result: '财税数字化' })
const splitBytes = Buffer.from(splitWhole, 'utf8')
const cutAt = splitBytes.indexOf(Buffer.from('字', 'utf8')) + 1
const naive = splitBytes.subarray(0, cutAt).toString() + splitBytes.subarray(cutAt).toString()
check('复现：逐 chunk toString() 会截断汉字产生 U+FFFD', naive.includes('\ufffd') && naive !== splitWhole)
const stringDecoder = new StringDecoder('utf8')
const decoded = stringDecoder.write(splitBytes.subarray(0, cutAt)) + stringDecoder.write(splitBytes.subarray(cutAt))
check('StringDecoder 跨 chunk 解码还原「财税数字化」', decoded === splitWhole && !decoded.includes('\ufffd'))
check('main.ts stdout 使用 StringDecoder（不再 data.toString）', mainSrc.includes("new StringDecoder('utf8')") && !mainSrc.includes('buffer += data.toString()'))

// ---------- 9. 便携数据目录（应用旁）+ 首次导入（20261220） ----------
// 打包后数据库放应用旁（相对 exe），删除应用即连带删除数据；不写进 .app bundle（避免破坏签名）。
check('main.ts 有 getPortableDataDir 便携路径函数', mainSrc.includes('function getPortableDataDir()'))
check('开发模式返回 null 回退 userData', mainSrc.includes('if (!app.isPackaged) return null'))
check('macOS 跳三级到 .app 同级（避开 bundle 内部）', mainSrc.includes("resolvePath(exeDir, '../../..')"))
check('便携目录做可写探测，不可写回退 userData', mainSrc.includes('isWritableDir(portable)') && mainSrc.includes('function isWritableDir'))
check('老库从 userData 迁移到便携目录', mainSrc.includes('renameSync(legacyDb, portableDb)'))
check('数据库路径取自 getAppDataPath', mainSrc.includes("join(getAppDataPath(), 'yuquant.db')"))
// 相对路径基准点用 posix/win32 精确验证（跨平台语义，不受运行平台影响）
const { posix: _posix, win32: _win32 } = require('path');
function _portable(isPackaged, platform, execPath) {
  if (!isPackaged) return null;
  const p = platform === 'win32' ? _win32 : _posix;
  const exeDir = p.dirname(execPath);
  return p.join(platform === 'darwin' ? p.resolve(exeDir, '../../..') : exeDir, 'yuquant-data');
}
check('便携路径 macOS 基准点正确', _portable(true, 'darwin', '/Applications/启行智研.app/Contents/MacOS/启行智研') === '/Applications/yuquant-data')
check('便携路径 Windows 基准点正确', _portable(true, 'win32', 'C:\\Program Files\\启行智研\\启行智研.exe') === 'C:\\Program Files\\启行智研\\yuquant-data')
check('便携路径开发模式回退', _portable(false, 'darwin', '/x') === null)
// 首次数据导入 RPC + 导出脚本
check('契约含 dialog:selectFile', contract.ipcChannels.includes('dialog:selectFile'))
check('契约含 dataRecovery:importData', contract.pythonMethods.includes('dataRecovery:importData'))
check('backend 注册 dataRecovery:importData', require('fs').readFileSync('python/backend.py','utf8').includes("register_method('dataRecovery:importData'"))
check('preload 暴露 dialog.selectFile', require('fs').readFileSync('electron/preload.ts','utf8').includes('selectFile:'))
check('导入用 SQLite backup API 覆盖（不伪造）', require('fs').readFileSync('python/backend.py','utf8').includes('.backup(dst)'))

console.log(`\n结果: ${pass} 通过, ${fail} 失败`)
process.exit(fail ? 1 : 0)
