/**
 * 交易日日历：给 RangePicker 等日期控件提供「非交易日不可选」。
 * 照搬上游 app/client/src/hooks/useTradingDays.js（tag 1.0.0 @ 4625565），仅 API 层适配。
 *
 * - 全量交易日一次拉取后缓存在模块级（同一次页面会话复用，避免多页重复请求）
 * - 拉取失败时退化为「只禁周末」，不至于把选择器锁死
 */
import { useEffect, useMemo, useState } from 'react'
import { calendarApi } from '../api/calendarApi'

let _cache: Set<any> | null = null
let _loading: Promise<Set<any>> | null = null

async function loadTradingDays() {
  if (_cache) return _cache
  if (_loading) return _loading
  _loading = calendarApi.getTradingDays(undefined, undefined)
    .then((res) => {
      const arr = Array.isArray(res) ? res : ((res as any)?.data || [])
      _cache = new Set(arr)
      return _cache
    })
    .catch(() => new Set<any>())   // 不缓存失败结果，下次再试
    .finally(() => { _loading = null })
  return _loading
}

export function useTradingDays() {
  const [dates, setDates] = useState<Set<any>>(_cache || new Set())

  useEffect(() => {
    let alive = true
    loadTradingDays().then((set) => {
      if (alive && set && set.size) setDates(new Set(set))
    }).catch(() => {})
    return () => { alive = false }
  }, [])

  const disabledDate = useMemo(() => (current: any) => {
    if (!current) return false
    if (current.day() === 0 || current.day() === 6) return true   // 周末直接禁
    if (!dates.size) return false                                  // 日历未就绪：先只禁周末
    return !dates.has(current.format('YYYYMMDD'))
  }, [dates])

  return { disabledDate, ready: dates.size > 0 }
}

export default useTradingDays
