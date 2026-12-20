import { contextBridge, ipcRenderer } from 'electron'
import contract from '../shared/ipc-contract.json'

// 主进程 → 渲染层事件频道白名单（真源：shared/ipc-contract.json 的 eventChannels）
const ALLOWED_EVENT_CHANNELS: readonly string[] = contract.eventChannels

function assertAllowedChannel(channel: string): void {
  if (!ALLOWED_EVENT_CHANNELS.includes(channel)) {
    throw new Error(`拒绝监听：不在 IPC 契约白名单内的事件频道: ${String(channel)}`)
  }
}

// ============ 类型定义 ============
interface ElectronAPI {
  // 数据库操作
  db: {
    query: (sql: string, params?: any[]) => Promise<any[]>
    exec: (sql: string, params?: any[]) => Promise<{ success: boolean }>
    transaction: (operations: { sql: string; params?: any[] }[]) => Promise<{ success: boolean }>
    schema: () => Promise<any>
  }
  // Python 计算调用
  python: {
    call: (method: string, params?: any) => Promise<any>
  }
  // 对话框
  dialog: {
    selectFolder: () => Promise<string | null>
    saveFile: (options: any) => Promise<string | null>
    selectFile: (options?: any) => Promise<string | null>
  }
  // 应用信息
  app: {
    getVersion: () => Promise<string>
    getPath: (name: string) => Promise<string>
    getResourcePath: (relative: string) => Promise<string>
  }
  // 窗口控制
  window: {
    minimize: () => Promise<void>
    maximize: () => Promise<void>
    close: () => Promise<void>
    isMaximized: () => Promise<boolean>
  }
  // 事件监听
  on: (channel: string, callback: (...args: any[]) => void) => () => void
  once: (channel: string, callback: (...args: any[]) => void) => () => void
}

// ============ 暴露安全 API ============
const electronAPI: ElectronAPI = {
  db: {
    query: (sql, params) => ipcRenderer.invoke('db:query', sql, params),
    exec: (sql, params) => ipcRenderer.invoke('db:exec', sql, params),
    transaction: (operations) => ipcRenderer.invoke('db:transaction', operations),
    schema: () => ipcRenderer.invoke('db:schema'),
  },
  python: {
    call: (method, params) => ipcRenderer.invoke('python:call', method, params),
  },
  dialog: {
    selectFolder: () => ipcRenderer.invoke('dialog:selectFolder'),
    saveFile: (options) => ipcRenderer.invoke('dialog:saveFile', options),
    selectFile: (options) => ipcRenderer.invoke('dialog:selectFile', options),
  },
  app: {
    getVersion: () => ipcRenderer.invoke('app:getVersion'),
    getPath: (name) => ipcRenderer.invoke('app:getPath', name),
    getResourcePath: (relative) => ipcRenderer.invoke('app:getResourcePath', relative),
  },
  window: {
    minimize: () => ipcRenderer.invoke('window:minimize'),
    maximize: () => ipcRenderer.invoke('window:maximize'),
    close: () => ipcRenderer.invoke('window:close'),
    isMaximized: () => ipcRenderer.invoke('window:isMaximized'),
  },
  on: (channel, callback) => {
    assertAllowedChannel(channel)
    const listener = (_e: Electron.IpcRendererEvent, ...args: any[]) => callback(...args)
    ipcRenderer.on(channel, listener)
    return () => ipcRenderer.removeListener(channel, listener)
  },
  once: (channel, callback) => {
    assertAllowedChannel(channel)
    const listener = (_e: Electron.IpcRendererEvent, ...args: any[]) => callback(...args)
    ipcRenderer.once(channel, listener)
    return () => ipcRenderer.removeListener(channel, listener)
  },
}

contextBridge.exposeInMainWorld('electronAPI', electronAPI)

// 类型声明扩展
declare global {
  interface Window {
    electronAPI: ElectronAPI
  }
}
