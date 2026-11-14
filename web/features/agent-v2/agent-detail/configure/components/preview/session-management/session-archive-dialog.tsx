'use client'

import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from './confirm-dialog'

export type SessionArchiveDialogProps = {
  open: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function SessionArchiveDialog({ open, onConfirm, onCancel }: SessionArchiveDialogProps) {
  const { t } = useTranslation('agentV2')
  return (
    <ConfirmDialog
      open={open}
      title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.archive.title'])}
      body={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.archive.body'])}
      confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.archive.confirm'])}
      cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  )
}
