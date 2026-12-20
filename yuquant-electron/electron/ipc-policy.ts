/**
 * IPC 安全策略 —— 纯函数、不依赖 Electron，可被 Node 测试直接引用。
 *
 * 默认拒绝：渲染层能触达的 Python 方法、主进程 → 渲染层事件频道、外部链接协议、
 * 资源路径全部走白名单。Python 方法白名单直接取 shared/ipc-contract.json 的
 * pythonMethods（契约单一真相源）；internalPythonMethods（db:init）仅供主进程调用，不对渲染层开放。
 */
import { isAbsolute, relative, resolve } from 'path'
import contract from '../shared/ipc-contract.json'

export const ALLOWED_PYTHON_METHODS: ReadonlySet<string> = new Set(contract.pythonMethods)
export const ALLOWED_EVENT_CHANNELS: readonly string[] = contract.eventChannels
const ALLOWED_APP_PATHS: readonly string[] = ['home', 'appData', 'userData', 'documents', 'downloads', 'desktop', 'temp']

export function isAllowedPythonMethod(method: unknown): method is string {
  return typeof method === 'string' && ALLOWED_PYTHON_METHODS.has(method)
}

export function isAllowedEventChannel(channel: unknown): channel is string {
  return typeof channel === 'string' && ALLOWED_EVENT_CHANNELS.includes(channel)
}

/** 仅允许 https 外链；javascript:/file:/自定义协议等一律拒绝 */
export function isAllowedExternalUrl(url: unknown): url is string {
  if (typeof url !== 'string' || url.length > 2048) return false
  try {
    return new URL(url).protocol === 'https:'
  } catch {
    return false
  }
}

export function isAllowedAppPath(name: unknown): name is string {
  return typeof name === 'string' && ALLOWED_APP_PATHS.includes(name)
}

/** 资源相对路径必须落在 baseDir 内（挡住 ../、绝对路径、盘符、NUL 字符） */
export function resolveResourcePath(baseDir: string, relativePath: unknown): string | null {
  if (typeof relativePath !== 'string' || relativePath.length === 0 || relativePath.length > 512) return null
  if (relativePath.includes('\0')) return null
  const base = resolve(baseDir)
  const target = resolve(base, relativePath)
  const rel = relative(base, target)
  if (rel === '' || rel.startsWith('..') || isAbsolute(rel)) return null
  return target
}

/** dialog.showSaveDialog 只透传已知字段，过滤调用方塞进来的任意选项 */
export function sanitizeSaveDialogOptions(options: unknown): Record<string, unknown> {
  const src = options && typeof options === 'object' ? (options as Record<string, unknown>) : {}
  const out: Record<string, unknown> = {}
  if (typeof src.title === 'string') out.title = src.title.slice(0, 200)
  if (typeof src.defaultPath === 'string' && !src.defaultPath.includes('\0')) out.defaultPath = src.defaultPath
  if (typeof src.buttonLabel === 'string') out.buttonLabel = src.buttonLabel.slice(0, 50)
  if (typeof src.nameFieldLabel === 'string') out.nameFieldLabel = src.nameFieldLabel.slice(0, 50)
  if (Array.isArray(src.filters)) {
    out.filters = src.filters
      .filter((f): f is { name?: unknown; extensions: unknown[] } => {
        if (!f || typeof f !== 'object') return false
        return Array.isArray((f as { extensions?: unknown[] }).extensions)
      })
      .map((f) => ({
        name: typeof f.name === 'string' ? f.name.slice(0, 100) : '文件',
        extensions: f.extensions.filter((e): e is string => typeof e === 'string').map((e) => e.slice(0, 20)),
      }))
  }
  return out
}
