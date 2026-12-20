import type { FC } from 'react'

interface RiskParamsDialogProps {
  open: boolean
  onCancel?: () => void
  onSaved?: (result?: any) => void
}

declare const RiskParamsDialog: FC<RiskParamsDialogProps>
export default RiskParamsDialog
