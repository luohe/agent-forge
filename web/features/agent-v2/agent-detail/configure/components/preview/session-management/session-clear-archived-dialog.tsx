'use client'

import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from './confirm-dialog'

export type SessionClearArchivedDialogProps = {
  open: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function SessionClearArchivedDialog({
  open,
  onConfirm,
  onCancel,
}: SessionClearArchivedDialogProps) {
  const { t } = useTranslation('agentV2')
  return (
    <ConfirmDialog
      open={open}
      title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.clearArchived.title'])}
      body={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.clearArchived.body'])}
      confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.clearArchived.confirm'])}
      cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
      tone="danger"
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  )
}
