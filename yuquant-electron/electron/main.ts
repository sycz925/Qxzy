import { app, BrowserWindow, ipcMain, dialog, shell, screen, Menu } from 'electron'
import { join, dirname, resolve as resolvePath } from 'path'
import { pathToFileURL } from 'url'
import { existsSync, mkdirSync, writeFileSync, unlinkSync, renameSync } from 'fs'
import { spawn, ChildProcess } from 'child_process'
import { StringDecoder } from 'string_decoder'
import {
  isAllowedPythonMethod,
  isAllowedExternalUrl,
  isAllowedAppPath,
  resolveResourcePath,
  sanitizeSaveDialogOptions
} from './ipc-policy'
// 品牌信息唯一真源：关于面板、系统菜单、应用名、打包配置都从这里读取
import brand from '../shared/app-brand.json'

// 品牌显示名称取自 shared/app-brand.json。内部包名、appId 与用户数据目录继续沿用原值，
// 避免改名后已有数据库被新目录“藏起来”。
app.setName(brand.name)
const legacyUserDataDir = join(app.getPath('appData'), app.isPackaged ? 'YuQuant' : 'yuquant-electron')
if (!existsSync(legacyUserDataDir)) mkdirSync(legacyUserDataDir, { recursive: true })
app.setPath('userData', legacyUserDataDir)

// ============ 类型定义 ============
interface JsonRpcRequest {
  jsonrpc: '2.0'
  id: number | string
  method: string
  params?: any
}

interface JsonRpcResponse {
  jsonrpc: '2.0'
  id?: number | string
  result?: any
  error?: { code: number; message: string; data?: any }
  // Python 主动推送的通知消息使用以下字段
  method?: string
  params?: any
}

// ============ 全局状态 ============
let mainWindow: BrowserWindow | null = null
let pythonProcess: ChildProcess | null = null
let requestId = 0
interface PendingRequest {
  resolve: (value: any) => void
  reject: (reason: Error) => void
  timer: ReturnType<typeof setTimeout>
}
const pendingRequests = new Map<number, PendingRequest>()

// ============ 路径工具 ============
/**
 * 便携数据目录：打包后放在应用旁（相对可执行文件），删除应用时数据一并可见可删。
 * - macOS：process.execPath = *.app/Contents/MacOS/xxx，跳三级到 .app 同级目录，
 *   不写进 bundle 内部（会破坏代码签名 / Gatekeeper）。
 * - Windows/Linux：exe 同级目录。
 * - 开发模式返回 null：继续用 userData，避免污染 node_modules/electron。
 */
function getPortableDataDir(): string | null {
  if (!app.isPackaged) return null
  const exeDir = dirname(process.execPath)
  const parent = process.platform === 'darwin'
    ? resolvePath(exeDir, '../../..')  // .app 同级
    : exeDir
  return join(parent, 'yuquant-data')
}

/** 便携目录必须可写；不可写（如 /Applications 无权限）时返回 null 以回退 userData */
function isWritableDir(dir: string): boolean {
  try {
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true })
    const probe = join(dir, '.write-probe')
    writeFileSync(probe, '')
    unlinkSync(probe)
    return true
  } catch {
    return false
  }
}

function getAppDataPath(): string {
  const portable = getPortableDataDir()
  if (portable && isWritableDir(portable)) {
    // 老库在 userData：首次切换时迁移过去（同盘 rename 瞬时；跨盘 copy 回退）
    const legacyDb = join(app.getPath('userData'), 'yuquant-data', 'yuquant.db')
    const portableDb = join(portable, 'yuquant.db')
    if (!existsSync(portableDb) && existsSync(legacyDb)) {
      try {
        renameSync(legacyDb, portableDb)
      } catch {
        // 跨盘 rename 会失败，保留老库不动（用户仍可在设置里导入）
      }
    }
    return portable
  }
  const userData = app.getPath('userData')
  const appDataDir = join(userData, 'yuquant-data')
  if (!existsSync(appDataDir)) {
    mkdirSync(appDataDir, { recursive: true })
  }
  return appDataDir
}

function getDbPath(): string {
  return join(getAppDataPath(), 'yuquant.db')
}

function getPythonExePath(): string {
  // 开发环境：使用 resources/python/.venv/bin/python 直接运行 backend.py
  // 生产环境：PyInstaller --onedir 产物 resources/python-bin/backend/backend(.exe)（见 python/backend.spec）
  if (app.isPackaged) {
    return join(process.resourcesPath, 'python-bin', process.platform === 'win32' ? 'backend.exe' : 'backend')
  }
  // 开发环境返回 python 解释器路径，启动时传入 backend.py 作为参数
  return join(__dirname, '..', 'resources', 'python', '.venv', 'bin', 'python')
}

function getAppIconPath(): string {
  return app.isPackaged
    ? join(process.resourcesPath, 'icon.png')
    : join(__dirname, '..', 'resources', 'icon.png')
}

// macOS：Dock 图标不等 ready，进程一启动就换上，避免首屏前约 1 秒仍显示 Electron 默认图标。
// 打包版由 app bundle 里的 icon.icns 决定；这里是开发运行（electron .）时的补充。
try {
  app.dock?.setIcon(getAppIconPath())
} catch {
  // ready 前不可用（不同 Electron 版本）则交给 whenReady 里的兜底调用
}

// ============ Python 子进程管理 ============
// 就绪 promise：等待 Python 真正发出 ready 信号（不再用固定 2 秒计时），
// 同时作为单例锁避免并发重复 spawn。启动失败/进程退出时会清空，下次调用自动重启（自愈）。
let pythonReadyPromise: Promise<void> | null = null

// 后端启动 = spawn + db:init；与首屏渲染并行进行，所有 callPython 先等它就绪。
let backendBootPromise: Promise<void> | null = null

function failAllPendingRequests(message: string) {
  for (const [id, pending] of pendingRequests) {
    clearTimeout(pending.timer)
    pendingRequests.delete(id)
    pending.reject(new Error(message))
  }
}

function startPythonProcess(): Promise<void> {
  if (pythonReadyPromise) return pythonReadyPromise
  pythonReadyPromise = new Promise<void>((resolve, reject) => {
    const pythonExe = getPythonExePath()
    const isDev = !app.isPackaged
    const backendScript = join(__dirname, '..', 'resources', 'python', 'backend.py')

    console.log('[Python] 启动子进程:', pythonExe, isDev ? backendScript : '')

    if (!existsSync(pythonExe)) {
      pythonReadyPromise = null
      reject(new Error(`Python 解释器不存在: ${pythonExe}`))
      return
    }
    if (isDev && !existsSync(backendScript)) {
      pythonReadyPromise = null
      reject(new Error(`backend.py 不存在: ${backendScript}`))
      return
    }

    const args = isDev ? [backendScript] : []
    const proc = spawn(pythonExe, args, {
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUNBUFFERED: '1' }
    })
    pythonProcess = proc

    let settled = false
    let startupTimer: ReturnType<typeof setTimeout> | undefined
    const finish = (err?: Error) => {
      if (settled) return
      settled = true
      if (startupTimer) clearTimeout(startupTimer)
      if (err) { pythonReadyPromise = null; reject(err) }
      else resolve()
    }

    let buffer = ''
    // Python 的 JSON 输出是 UTF-8 多字节流：一个汉字可能被管道 chunk 拦腰截断。
    // 不能直接对每个 chunk 调 data.toString()（残字节会变成 U+FFFD 替换符，界面显示乱码），
    // 必须用 StringDecoder 跨 chunk 维护未完结的字节序列。
    const stdoutDecoder = new StringDecoder('utf8')
    proc.stdout?.on('data', (data: Buffer) => {
      buffer += stdoutDecoder.write(data)
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''
      for (const line of lines) {
        if (!line.trim()) continue
        // ready 信号：Python 已就绪，完成启动 promise
        try {
          const msg = JSON.parse(line.trim())
          if (msg.method === 'ready') { finish(); continue }
        } catch { /* 非 JSON，交给 handlePythonMessage */ }
        handlePythonMessage(line.trim())
      }
    })
    const stderrDecoder = new StringDecoder('utf8')
    proc.stderr?.on('data', (data: Buffer) => {
      console.error('[Python stderr]:', stderrDecoder.write(data))
    })
    // 已退出/被取代的旧进程迟到的 close/error 不能清理新进程的启动状态与在途请求
    const onProcessGone = (reason: string, err?: Error) => {
      if (pythonProcess !== proc) {
        if (!settled) finish(err || new Error(reason))
        return
      }
      pythonProcess = null
      pythonReadyPromise = null
      backendBootPromise = null
      // 在途请求立即失败，不再干等 180s 超时
      failAllPendingRequests(reason)
      if (!settled) finish(err || new Error(reason))
    }
    proc.on('close', (code) => {
      console.log('[Python] 进程退出，代码:', code)
      onProcessGone(`Python 进程已退出 (code=${code})`, new Error(`Python 进程提前退出 (code=${code})`))
    })
    proc.on('error', (err) => {
      console.error('[Python] 启动失败:', err)
      onProcessGone(`Python 启动失败: ${err.message}`, err)
    })
    // 兜底超时：10 秒内没 ready 视为启动失败，并终止这个卡住的子进程（避免之后再 spawn 出第二个实例）
    startupTimer = setTimeout(() => {
      if (settled) return
      console.error('[Python] 启动超时（10 秒内未收到 ready），终止子进程')
      try { proc.kill('SIGKILL') } catch { /* 已退出 */ }
      finish(new Error('Python 启动超时（未收到 ready）'))
    }, 10000)
  })
  return pythonReadyPromise
}

/** 优雅关闭 Python 子进程：关 stdin 让 Python 的 stdin 循环自然结束；2s 未退出则 SIGKILL */
function stopPythonProcess(): Promise<void> {
  const proc = pythonProcess
  if (!proc) return Promise.resolve()
  return new Promise<void>((resolve) => {
    let done = false
    let timer: ReturnType<typeof setTimeout>
    const finish = () => {
      if (done) return
      done = true
      clearTimeout(timer)
      resolve()
    }
    timer = setTimeout(() => {
      console.warn('[Python] 优雅退出超时（2s），强制结束子进程')
      try { proc.kill('SIGKILL') } catch { /* 已退出 */ }
      finish()
    }, 2000)
    proc.once('close', finish)
    try { proc.stdin?.end() } catch { finish() }
  })
}

function handlePythonMessage(line: string) {
  try {
    const msg: JsonRpcResponse = JSON.parse(line)

    if (typeof msg.id === 'number' && pendingRequests.has(msg.id)) {
      const pending = pendingRequests.get(msg.id)!
      pendingRequests.delete(msg.id)
      clearTimeout(pending.timer)

      if (msg.error) {
        pending.reject(new Error(msg.error.message))
      } else {
        pending.resolve(msg.result)
      }
    } else if (msg.method) {
      // Python 主动推送的通知（如进度、日志）
      handlePythonNotification(msg)
    }
  } catch (e) {
    console.warn('[Python] 非 JSON 消息:', line)
  }
}

function handlePythonNotification(msg: JsonRpcResponse) {
  switch (msg.method) {
    case 'sync_progress':
      // 同步进度推送到前端
      mainWindow?.webContents.send('sync:progress', msg.params)
      break
    case 'log':
      console.log('[Python]', msg.params)
      break
    default:
      console.log('[Python notification]', msg.method, msg.params)
  }
}

// 底层发送：只给主进程内部用（如 db:init），不经过渲染层白名单
function sendPythonRequest(method: string, params?: any): Promise<any> {
  return new Promise((resolve, reject) => {
    const proc = pythonProcess
    if (!proc) {
      reject(new Error('Python 进程未启动'))
      return
    }

    const id = ++requestId
    const request: JsonRpcRequest = {
      jsonrpc: '2.0',
      id,
      method,
      params
    }

    // 超时（桌面适配：上游 HTTP 无此限制；日历快照生成、AI 输入数据构建、截图压缩等同步调用可能超过 30s）
    const timer = setTimeout(() => {
      if (pendingRequests.has(id)) {
        pendingRequests.delete(id)
        reject(new Error('Python 调用超时'))
      }
    }, 180000)
    pendingRequests.set(id, { resolve, reject, timer })

    proc.stdin?.write(JSON.stringify(request) + '\n', (err) => {
      if (err) {
        const pending = pendingRequests.get(id)
        if (pending) {
          clearTimeout(pending.timer)
          pendingRequests.delete(id)
        }
        reject(err)
      }
    })
  })
}

/** 启动后端并等待 db:init 完成（单例）；失败后清空，下次调用可自愈重试 */
function ensureBackendBooted(): Promise<void> {
  if (backendBootPromise) return backendBootPromise
  const boot = startPythonProcess()
    .then(() => sendPythonRequest('db:init', { db_path: getDbPath() }))
    .then(() => { console.log('[DB] 数据库初始化完成（Python sqlite3）') })
  backendBootPromise = boot
  boot.catch((err: Error) => {
    console.error('[DB] 后端初始化失败:', err.message)
    if (backendBootPromise === boot) backendBootPromise = null
  })
  return boot
}

async function callPython(method: string, params?: any): Promise<any> {
  // 自愈：进程不存在时先（重新）启动它；首次调用会等后端启动 + 数据库初始化完成
  await ensureBackendBooted()
  return sendPythonRequest(method, params)
}

// ============ IPC 处理器 (给渲染进程调用) ============
// 只接受来自主窗口主 frame 的调用；入参走 ipc-policy 白名单（默认拒绝）
function isTrustedSender(event: Electron.IpcMainInvokeEvent): boolean {
  const wc = mainWindow?.webContents
  if (!wc || wc.isDestroyed()) return false
  return event.sender === wc && event.senderFrame === wc.mainFrame
}

function ipcHandle(
  channel: string,
  listener: (event: Electron.IpcMainInvokeEvent, ...args: any[]) => any
): void {
  ipcMain.handle(channel, async (event, ...args) => {
    if (!isTrustedSender(event)) {
      throw new Error('拒绝 IPC 调用：未受信任的来源')
    }
    return listener(event, ...args)
  })
}

function setupIpcHandlers() {
  // ===== 数据库操作：全部转发给 Python 子进程（Python 内置 sqlite3，零编译依赖）=====
  // 保持与前端的契约不变：db.query 返回行数组，db.exec 返回 {success/changes}
  ipcHandle('db:query', async (_e, sql: string, params?: any[]) => {
    const result = await callPython('db:query', { sql, params })
    return result.rows || []
  })

  ipcHandle('db:exec', async (_e, sql: string, params?: any[]) => {
    return callPython('db:exec', { sql, params })
  })

  ipcHandle('db:transaction', async (_e, operations: { sql: string; params?: any[] }[]) => {
    return callPython('db:transaction', { operations })
  })

  ipcHandle('db:schema', async () => {
    return callPython('db:schema', {})
  })

  // Python 计算调用：方法名必须在契约 pythonMethods 白名单内（internalPythonMethods 不对外）
  ipcHandle('python:call', async (_e, method: unknown, params?: any) => {
    if (!isAllowedPythonMethod(method)) {
      throw new Error(`拒绝调用：不在 IPC 契约白名单中的 Python 方法: ${String(method)}`)
    }
    return callPython(method, params)
  })

  // 文件对话框
  ipcHandle('dialog:selectFolder', async () => {
    const result = await dialog.showOpenDialog(mainWindow!, {
      properties: ['openDirectory']
    })
    return result.filePaths[0] || null
  })

  ipcHandle('dialog:saveFile', async (_e, options: unknown) => {
    const result = await dialog.showSaveDialog(
      mainWindow!,
      sanitizeSaveDialogOptions(options) as Electron.SaveDialogOptions
    )
    return result.filePath || null
  })

  // 导入初始数据文件（SQLite 裸文件）：单文件选择，限制为 .db
  ipcHandle('dialog:selectFile', async (_e, options: unknown) => {
    const opts = (options || {}) as { title?: string; filters?: { name: string; extensions: string[] }[] }
    const result = await dialog.showOpenDialog(mainWindow!, {
      title: opts.title || '选择文件',
      properties: ['openFile'],
      filters: opts.filters || [{ name: 'SQLite 数据库', extensions: ['db'] }]
    })
    return result.filePaths[0] || null
  })

  // 应用信息
  ipcHandle('app:getVersion', () => app.getVersion())
  ipcHandle('app:getPath', (_e, name: unknown) => {
    if (!isAllowedAppPath(name)) {
      throw new Error(`拒绝访问：不在白名单内的路径名: ${String(name)}`)
    }
    return app.getPath(name as Parameters<typeof app.getPath>[0])
  })
  // 返回 resources 下的资源路径（打包/开发自适应）；禁止 ../ 越出资源根
  ipcHandle('app:getResourcePath', (_e, relative: unknown) => {
    const base = app.isPackaged ? process.resourcesPath : join(__dirname, '..')
    const target = resolveResourcePath(base, relative)
    if (!target) throw new Error('拒绝访问：资源路径越界或非法')
    return target
  })

  // 窗口控制
  ipcHandle('window:minimize', () => mainWindow?.minimize())
  ipcHandle('window:maximize', () => {
    if (mainWindow?.isMaximized()) mainWindow.unmaximize()
    else mainWindow?.maximize()
  })
  ipcHandle('window:close', () => mainWindow?.close())
  ipcHandle('window:isMaximized', () => mainWindow?.isMaximized() || false)
}

// ============ 窗口创建 ============
function createWindow() {
  // 默认窗口不能超过当前屏幕可用工作区，并留出可拖动余量：
  // 窗口一旦比工作区还高，macOS 会把它钉在屏幕顶部，按住顶栏往下拖也会被弹回。
  const { width: workWidth, height: workHeight } = screen.getPrimaryDisplay().workAreaSize
  const width = Math.min(1400, workWidth - 48)
  const height = Math.min(900, workHeight - 64)
  mainWindow = new BrowserWindow({
    width,
    height,
    minWidth: Math.min(1200, width),
    minHeight: Math.min(720, height),
    center: true,
    icon: getAppIconPath(),
    webPreferences: {
      preload: join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true
    },
    titleBarStyle: 'hiddenInset',
    trafficLightPosition: { x: 16, y: 16 },
    show: false
  })
  
  // 默认加载构建产物（dist/index.html），保证 `electron .` 直接可用
  // 只有显式设置 VITE_DEV_SERVER=1 时才连接 Vite 热更新服务
  const useDevServer = process.env.VITE_DEV_SERVER === '1'
  if (useDevServer) {
    mainWindow.loadURL('http://localhost:5173')
    mainWindow.webContents.openDevTools()
  } else {
    mainWindow.loadFile(join(__dirname, '..', 'dist', 'index.html'))
  }
  
  mainWindow.once('ready-to-show', () => {
    mainWindow?.show()
  })

  // 阻止渲染层导航到外部页面：只允许停留在应用自身页面（dev: Vite 服务；生产: dist/index.html）
  const appPageUrl = useDevServer
    ? 'http://localhost:5173/'
    : pathToFileURL(join(__dirname, '..', 'dist', 'index.html')).href
  mainWindow.webContents.on('will-navigate', (event, url) => {
    const target = url.split('#')[0].split('?')[0]
    const allowed = useDevServer
      ? target === 'http://localhost:5173' || target.startsWith('http://localhost:5173/')
      : target === appPageUrl
    if (!allowed) {
      console.warn('[安全] 已拦截页面导航:', url)
      event.preventDefault()
    }
  })

  // GUI 冒烟测试模式：窗口加载后读取 DOM 结构证据，写 JSON + 截图，供本地回传核对
  if (process.env.SMOKE_TEST === '1') {
    mainWindow.webContents.once('did-finish-load', async () => {
      // 等 React 渲染完成
      await new Promise(r => setTimeout(r, 1500))
      try {
        const dom = await mainWindow!.webContents.executeJavaScript(`(() => {
          const txt = (sel) => Array.from(document.querySelectorAll(sel))
            .map(e => (e.textContent || '').trim()).filter(Boolean);
          return {
            title: document.title,
            hasRoot: !!document.getElementById('root'),
            rootChildren: document.getElementById('root')?.children.length || 0,
            menuItems: txt('.ant-menu-item'),
            navLinks: txt('nav a').slice(0, 20),
            buttons: txt('button').slice(0, 30),
            headings: txt('h1,h2').slice(0, 10),
            cardTitles: txt('.ant-card-head-title').slice(0, 10),
            bodyTextLen: (document.body.innerText || '').length,
            bodyTextSample: (document.body.innerText || '').slice(0, 400),
            electronApiReady: typeof window.electronAPI === 'object',
          };
        })()`)
        const outPath = join(__dirname, '..', 'tmp', 'smoke-result.json')
        writeFileSync(outPath, JSON.stringify(dom, null, 2), 'utf-8')
        mainWindow!.webContents.capturePage().then(img => {
          writeFileSync(join(__dirname, '..', 'tmp', 'smoke-window.png'), img.toPNG())
        }).catch(() => {})
        console.log('[SMOKE] DOM 证据已写入 tmp/smoke-result.json')
      } catch (e: any) {
        console.error('[SMOKE] 采集失败:', e.message)
      }
    })
  }
  
  mainWindow.on('closed', () => {
    mainWindow = null
  })
  
  // 外部链接：只允许 https 交给系统浏览器打开；javascript:/file: 等协议一律拒绝
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isAllowedExternalUrl(url)) {
      void shell.openExternal(url)
    } else {
      console.warn('[安全] 已拒绝打开外部链接:', url)
    }
    return { action: 'deny' }
  })
}

// ============ 应用菜单（中文）与「关于」「设置」 ============
// 注：macOS 菜单栏左上角的应用名取自运行中 app bundle 的 CFBundleName——开发运行（electron .）
// 用的是 node_modules 里的 Electron.app，所以那里显示 Electron；打包后（productName 取品牌文件）即显示品牌名。
// 「关于」面板的名字用 setAboutPanelOptions 显式指定，开发运行时也能显示品牌名。
function openSettingsFromMenu(): void {
  if (!mainWindow) createWindow()
  if (!mainWindow) return
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
  mainWindow.webContents.send('menu:navigate', '/settings')
}

function setupApplicationMenu(): void {
  const isMac = process.platform === 'darwin'
  const appName = brand.name
  app.setAboutPanelOptions({
    applicationName: appName,
    applicationVersion: app.getVersion(),
    version: app.getVersion(),
    credits: brand.credits,
    copyright: brand.copyright,
    // macOS 的关于面板图标取自 app bundle，开发运行时仍是 Electron 原子图标；
    // 正式打包写入 build.icon 后即显示项目图标。iconPath 仅对 Windows / Linux 生效。
    iconPath: join(__dirname, '..', 'resources', 'icon.png')
  })

  const template: Electron.MenuItemConstructorOptions[] = [
    ...(isMac
      ? [{
          label: appName,
          submenu: [
            { label: `关于${appName}`, role: 'about' },
            { type: 'separator' },
            { label: '设置…', accelerator: 'Command+,', click: () => openSettingsFromMenu() },
            { type: 'separator' },
            { label: '服务', role: 'services', submenu: [] },
            { type: 'separator' },
            { label: `隐藏${appName}`, role: 'hide' },
            { label: '隐藏其他', role: 'hideOthers' },
            { label: '全部显示', role: 'unhide' },
            { type: 'separator' },
            { label: `退出${appName}`, role: 'quit' }
          ]
        } satisfies Electron.MenuItemConstructorOptions]
      : [{
          label: '文件',
          submenu: [
            { label: '设置…', accelerator: 'CmdOrCtrl+,', click: () => openSettingsFromMenu() },
            { type: 'separator' },
            { label: '退出', role: 'quit' }
          ]
        } satisfies Electron.MenuItemConstructorOptions]),
    ...(isMac
      ? [{
          label: '文件',
          submenu: [{ label: '关闭窗口', role: 'close' }]
        } satisfies Electron.MenuItemConstructorOptions]
      : []),
    {
      label: '编辑',
      submenu: [
        { label: '撤销', role: 'undo' },
        { label: '重做', role: 'redo' },
        { type: 'separator' },
        { label: '剪切', role: 'cut' },
        { label: '复制', role: 'copy' },
        { label: '粘贴', role: 'paste' },
        ...(isMac ? [{ label: '粘贴并匹配样式', role: 'pasteAndMatchStyle' as const }] : []),
        { label: '删除', role: 'delete' },
        { type: 'separator' },
        { label: '全选', role: 'selectAll' }
      ]
    },
    {
      label: '视图',
      submenu: [
        { label: '重新加载', role: 'reload' },
        { label: '强制重新加载', role: 'forceReload' },
        { label: '开发者工具', role: 'toggleDevTools' },
        { type: 'separator' },
        { label: '实际大小', role: 'resetZoom' },
        { label: '放大', role: 'zoomIn' },
        { label: '缩小', role: 'zoomOut' },
        { type: 'separator' },
        { label: '切换全屏', role: 'togglefullscreen' }
      ]
    },
    {
      label: '窗口',
      submenu: [
        { label: '最小化', role: 'minimize' },
        { label: '缩放', role: 'zoom' },
        ...(isMac
          ? [{ type: 'separator' as const }, { label: '前置全部窗口', role: 'front' as const }]
          : [{ label: '关闭窗口', role: 'close' as const }])
      ]
    },
    {
      label: '帮助',
      submenu: [
        { label: `关于${appName}`, click: () => app.showAboutPanel() }
      ]
    }
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

// ============ 应用生命周期 ============
// IPC 与窗口先就绪，Python 启动 + db:init 并行预热：首屏不再等待后端，首次 callPython 会自动等待同一个 backendBootPromise
app.whenReady().then(() => {
  app.dock?.setIcon(getAppIconPath())
  setupIpcHandlers()
  setupApplicationMenu()
  createWindow()

  ensureBackendBooted().catch((err: Error) => {
    console.warn('[Python] 后端预热失败，相关功能暂不可用:', err.message)
  })

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  // macOS 保持应用与后端常驻（activate 时重建窗口）；其余平台退出应用，
  // Python 子进程在 will-quit 里优雅关闭（关 stdin → 等退出 → 超时 SIGKILL）
  if (process.platform !== 'darwin') app.quit()
})

let quitCleanupStarted = false
// 兜底：任何退出路径（Cmd+Q、app.quit() 等）都先优雅关闭 Python 子进程，防止残留僵尸进程/后台线程继续写库
app.on('will-quit', (event) => {
  if (quitCleanupStarted || !pythonProcess) return
  quitCleanupStarted = true
  event.preventDefault()
  void stopPythonProcess().finally(() => app.quit())
})

// 安全：阻止新窗口创建
app.on('web-contents-created', (_e, contents) => {
  contents.setWindowOpenHandler(() => ({ action: 'deny' }))
})
