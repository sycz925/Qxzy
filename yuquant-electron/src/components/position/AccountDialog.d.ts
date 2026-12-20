import type { FC } from 'react'

interface AccountDialogProps {
  open: boolean
  mode?: 'create' | 'edit'
  account?: any | null
  positionCount?: number
  onCancel?: () => void
  onOk?: (result?: any) => void
  onDeleted?: (account: any) => void
}

declare const AccountDialog: FC<AccountDialogProps>
export default AccountDialog
