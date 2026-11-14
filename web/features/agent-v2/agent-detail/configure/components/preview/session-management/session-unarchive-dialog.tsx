'use client'

import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from './confirm-dialog'

export type SessionUnarchiveDialogProps = {
  open: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function SessionUnarchiveDialog({ open, onConfirm, onCancel }: SessionUnarchiveDialogProps) {
  const { t } = useTranslation('agentV2')
  return (
    <ConfirmDialog
      open={open}
      title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.unarchive.title'])}
      body={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.unarchive.body'])}
      confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.unarchive.confirm'])}
      cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  )
}
