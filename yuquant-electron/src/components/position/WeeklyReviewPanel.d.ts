import type { FC } from 'react'

interface WeeklyReviewPanelProps {
  accountId?: string | number | null
  enabled?: boolean
  onOpenDetail?: (record: any) => void
}

declare const WeeklyReviewPanel: FC<WeeklyReviewPanelProps>
export default WeeklyReviewPanel
