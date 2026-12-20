import type { FC } from 'react'

interface PositionEntryDialogProps {
  open: boolean
  defaultAccountId?: string | number | null
  accounts?: any[]
  onCancel?: () => void
  onOk?: (result?: any) => void
}

declare const PositionEntryDialog: FC<PositionEntryDialogProps>
export default PositionEntryDialog
