'use client'

import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from './confirm-dialog'

export type SessionDeleteDialogProps = {
  open: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function SessionDeleteDialog({ open, onConfirm, onCancel }: SessionDeleteDialogProps) {
  const { t } = useTranslation('agentV2')
  return (
    <ConfirmDialog
      open={open}
      title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.delete.title'])}
      body={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.delete.body'])}
      confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.delete.confirm'])}
      cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
      tone="danger"
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  )
}
