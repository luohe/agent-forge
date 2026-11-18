'use client'

import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { useTranslation } from 'react-i18next'

export type ConfirmDialogProps = {
  open: boolean
  title: string
  description: string
  confirmText: string
  loading?: boolean
  /** 内联错误（如 mutation 失败），展示在描述下方。 */
  errorText?: string | null
  onConfirm: () => void
  onClose: () => void
}

/**
 * 通用二次确认对话框（交互 §8：危险动作 danger 色 + 二次确认）。
 * 解绑 / 删除等危险动作复用；AlertDialogConfirmButton 默认 destructive。
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmText,
  loading = false,
  errorText = null,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  const { t: tCommon } = useTranslation('common')

  return (
    <AlertDialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !loading) onClose()
      }}
    >
      <AlertDialogContent>
        <div className="flex flex-col items-start gap-1.5 self-stretch px-6 pt-6 pb-3">
          <AlertDialogTitle className="system-md-semibold text-text-primary">
            {title}
          </AlertDialogTitle>
          <AlertDialogDescription className="system-sm-regular text-text-tertiary">
            {description}
          </AlertDialogDescription>
          {errorText && (
            <p role="alert" className="system-sm-regular text-text-destructive">
              {errorText}
            </p>
          )}
        </div>
        <AlertDialogActions>
          <AlertDialogCancelButton disabled={loading}>
            {tCommon(($) => $['operation.cancel'])}
          </AlertDialogCancelButton>
          <AlertDialogConfirmButton loading={loading} disabled={loading} onClick={onConfirm}>
            {confirmText}
          </AlertDialogConfirmButton>
        </AlertDialogActions>
      </AlertDialogContent>
    </AlertDialog>
  )
}
