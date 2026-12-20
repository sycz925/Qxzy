import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

// ============ 类型定义 ============
export interface ElectronAPI {
  db: {
    query: (sql: string, params?: any[]) => Promise<any[]>
    exec: (sql: string) => Promise<{ success: boolean }>
    transaction: (operations: { sql: string; params?: any[] }[]) => Promise<{ success: boolean }>
    schema: () => Promise<any>
  }
  python: {
    call: (method: string, params?: any) => Promise<any>
  }
  dialog: {
    selectFolder: () => Promise<string | null>
    saveFile: (options: any) => Promise<string | null>
    selectFile: (options?: any) => Promise<string | null>
  }
  app: {
    getVersion: () => Promise<string>
    getPath: (name: string) => Promise<string>
    getResourcePath: (relative: string) => Promise<string>
  }
  window: {
    minimize: () => Promise<void>
    maximize: () => Promise<void>
    close: () => Promise<void>
    isMaximized: () => Promise<boolean>
  }
  on: (channel: string, callback: (...args: any[]) => void) => () => void
  once: (channel: string, callback: (...args: any[]) => void) => () => void
}

// 全局声明
declare global {
  interface Window {
    electronAPI?: ElectronAPI
  }
}

// ============ 全局稳定 Promise（API 只等待一次）============
let apiPromise: Promise<ElectronAPI> | null = null

function waitForAPI(): Promise<ElectronAPI> {
  if (apiPromise) return apiPromise
  apiPromise = new Promise(resolve => {
    const check = () => {
      if (window.electronAPI) {
        resolve(window.electronAPI)
      } else {
        setTimeout(check, 50)
      }
    }
    check()
  })
  return apiPromise
}

// ============ Hook: useElectronAPI ============
export function useElectronAPI(): ElectronAPI | null {
  const [api, setApi] = useState<ElectronAPI | null>(window.electronAPI || null)

  useEffect(() => {
    let cancelled = false
    waitForAPI().then(a => {
      if (!cancelled) setApi(a)
    })
    return () => { cancelled = true }
  }, [])

  return api
}

// ============ Hook: useDB（返回稳定方法引用）============
export function useDB() {
  const api = useElectronAPI()

  const query = useCallback(async (sql: string, params?: any[]) => {
    const a = api || await waitForAPI()
    return a.db.query(sql, params)
  }, [api])

  const exec = useCallback(async (sql: string) => {
    const a = api || await waitForAPI()
    return a.db.exec(sql)
  }, [api])

  const transaction = useCallback(async (operations: { sql: string; params?: any[] }[]) => {
    const a = api || await waitForAPI()
    return a.db.transaction(operations)
  }, [api])

  // 关键：返回对象必须稳定引用，否则调用方 useEffect([db])/useCallback([db]) 每次渲染都重跑，
  // 造成 ETF 页面不断 loading / 无限查询死循环。
  return useMemo(() => ({ query, exec, transaction }), [query, exec, transaction])
}

// ============ Hook: usePython ============
export function usePython() {
  const api = useElectronAPI()

  const call = useCallback(async (method: string, params?: any) => {
    const a = api || await waitForAPI()
    return a.python.call(method, params)
  }, [api])

  return useMemo(() => ({ call }), [call])
}

// ============ 非 Hook 场景的模块级调用（api 服务层用，与 usePython 同一稳定 API）============
export const electronApi = {
  callPython: (method: string, params?: any): Promise<any> =>
    waitForAPI().then(a => a.python.call(method, params)),
}

// ============ Hook: useDialog ============
export function useDialog() {
  const api = useElectronAPI()

  const selectFolder = useCallback(async () => {
    const a = api || await waitForAPI()
    return a.dialog.selectFolder()
  }, [api])

  const saveFile = useCallback(async (options: any) => {
    const a = api || await waitForAPI()
    return a.dialog.saveFile(options)
  }, [api])

  return { selectFolder, saveFile }
}

// ============ Hook: useWindow ============
export function useWindow() {
  const api = useElectronAPI()

  const minimize = useCallback(async () => {
    const a = api || await waitForAPI()
    return a.window.minimize()
  }, [api])

  const maximize = useCallback(async () => {
    const a = api || await waitForAPI()
    return a.window.maximize()
  }, [api])

  const close = useCallback(async () => {
    const a = api || await waitForAPI()
    return a.window.close()
  }, [api])

  const isMaximized = useCallback(async () => {
    const a = api || await waitForAPI()
    return a.window.isMaximized()
  }, [api])

  return { minimize, maximize, close, isMaximized }
}

// ============ Hook: useIpcListener ============
export function useIpcListener(channel: string, callback: (...args: any[]) => void) {
  const api = useElectronAPI()
  const callbackRef = useRef(callback)
  callbackRef.current = callback

  useEffect(() => {
    if (!api) return
    const unsubscribe = api.on(channel, (...args) => callbackRef.current(...args))
    return unsubscribe
  }, [api, channel])
}

// ============ Hook: useSyncProgress ============
export function useSyncProgress() {
  const [progress, setProgress] = useState<{
    current: number
    total: number
    message: string
  } | null>(null)

  useIpcListener('sync:progress', (data: { current: number; total: number; message: string }) => {
    setProgress(data)
  })

  return progress
}
