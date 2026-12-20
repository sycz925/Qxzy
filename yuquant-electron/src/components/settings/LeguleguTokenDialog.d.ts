import type { FC } from 'react'
interface LeguleguTokenDialogProps {
  open: boolean
  onClose: () => void
  onSaved?: (res: { configured?: boolean; source?: string; token_masked?: string }) => void
}
declare const LeguleguTokenDialog: FC<LeguleguTokenDialogProps>
export default LeguleguTokenDialog
