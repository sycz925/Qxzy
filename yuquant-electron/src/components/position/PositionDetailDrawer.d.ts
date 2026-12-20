import type { FC } from 'react'

interface PositionDetailDrawerProps {
  open: boolean
  positionId?: string | number | null
  onClose?: () => void
  onChanged?: (result?: any) => void
}

declare const PositionDetailDrawer: FC<PositionDetailDrawerProps>
export default PositionDetailDrawer
