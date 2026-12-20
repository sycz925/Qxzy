import type { FC } from 'react'
declare const DataRecoveryPage: FC<{
  status?: {
    locked?: boolean
    missing_count?: number
    missing_dates?: string[]
    details?: Array<{ date: string; markets: Record<string, any> }>
  } | null
  onRefresh?: () => void
}>
export default DataRecoveryPage
