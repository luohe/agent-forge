'use client'

// Shared confirm dialog, now built on the design-system AlertDialog
// (`@langgenius/dify-ui/alert-dialog`) instead of a hand-rolled modal, so it
// matches the rest of the console's dialogs (backdrop, focus trap, animation,
// destructive tone). The props surface stays unchanged for the two remaining
// consumers (delete-session, clear-archived): title/body/confirm/cancel labels,
// an optional `tone`, and onConfirm/onCancel.
//
// Closing always routes through `onOpenChange(false)` (Escape, backdrop click,
// or the cancel button, which is a base-ui Close) → a single `onCancel`. The
// confirm button is a plain Button: the parent closes the dialog itself after
// running its mutation.

import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'

export type ConfirmDialogProps = {
  open: boolean
  title: string
  body?: string
  confirmLabel: string
  cancelLabel: string
  tone?: 'default' | 'danger'
  onConfirm: () => void
  onCancel: () => void
}

export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  cancelLabel,
  tone = 'default',
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onCancel()
      }}
    >
      <AlertDialogContent>
        <div className="px-6 pt-6 pb-3">
          <AlertDialogTitle className="w-full truncate title-2xl-semi-bold text-text-primary">
            {title}
          </AlertDialogTitle>
          {body ? (
            <AlertDialogDescription className="mt-1 w-full system-xs-regular whitespace-pre-wrap wrap-break-word text-text-tertiary">
              {body}
            </AlertDialogDescription>
          ) : null}
        </div>
        <AlertDialogActions>
          <AlertDialogCancelButton>{cancelLabel}</AlertDialogCancelButton>
          <AlertDialogConfirmButton
            tone={tone === 'danger' ? 'destructive' : 'default'}
            onClick={onConfirm}
          >
            {confirmLabel}
          </AlertDialogConfirmButton>
        </AlertDialogActions>
      </AlertDialogContent>
    </AlertDialog>
  )
}
