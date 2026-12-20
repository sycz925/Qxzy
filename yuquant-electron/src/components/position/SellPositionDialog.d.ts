import type { FC } from 'react'

interface SellPositionDialogProps {
  open: boolean
  position?: any | null
  onCancel?: () => void
  onOk?: (result?: any) => void
}

declare const SellPositionDialog: FC<SellPositionDialogProps>
export default SellPositionDialog
