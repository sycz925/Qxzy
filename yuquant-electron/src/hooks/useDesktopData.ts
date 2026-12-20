import { useEffect, useState } from 'react'
import { useDB } from './useDB'

export interface Alert {
  id: number
  alert_type: string
  code: string
  name: string
  message: string
  trade_date: string
  is_read: number
  created_at: string
}

export interface DashboardStats {
  stocks: number
  sectors: number
  etfs: number
  latestDate: string
  alerts: number
  watchlist: number
}

export function useDashboardData() {
  const db = useDB()
  const [stats, setStats] = useState<DashboardStats>({
    stocks: 0, sectors: 0, etfs: 0, latestDate: '-', alerts: 0, watchlist: 0,
  })
  const [recentAlerts, setRecentAlerts] = useState<Alert[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let alive = true
    const load = async () => {
      try {
        const [stocks, sectors, etfs, latestDate, alerts, watchlist, recent] = await Promise.all([
          db.query('SELECT COUNT(*) as count FROM stock_basics'),
          db.query('SELECT COUNT(DISTINCT stock_code) as count FROM sector_daily'),
          db.query('SELECT COUNT(DISTINCT stock_code) as count FROM etf_daily'),
          db.query('SELECT MAX(trade_date) as d FROM etf_daily'),
          db.query('SELECT COUNT(*) as count FROM etf_alerts WHERE status = 0'),
          db.query('SELECT COUNT(*) as count FROM watchlist'),
          db.query('SELECT * FROM etf_alerts ORDER BY created_at DESC LIMIT 5'),
        ])
        if (!alive) return
        setStats({
          stocks: stocks[0]?.count || 0,
          sectors: sectors[0]?.count || 0,
          etfs: etfs[0]?.count || 0,
          latestDate: latestDate[0]?.d || '-',
          alerts: alerts[0]?.count || 0,
          watchlist: watchlist[0]?.count || 0,
        })
        setRecentAlerts(recent as Alert[])
      } catch {
        /* 概览查询失败时保留空态 */
      } finally {
        if (alive) setLoading(false)
      }
    }
    load()
    return () => { alive = false }
  }, [db])

  return { stats, recentAlerts, loading }
}

export function useDesktopStatus() {
  const db = useDB()
  const [healthy, setHealthy] = useState(true)

  useEffect(() => {
    let alive = true
    const check = async () => {
      try {
        await db.query('SELECT 1')
        if (alive) setHealthy(true)
      } catch {
        if (alive) setHealthy(false)
      }
    }
    check()
    const timer = window.setInterval(check, 30000)
    return () => {
      alive = false
      window.clearInterval(timer)
    }
  }, [db])

  return { healthy }
}
