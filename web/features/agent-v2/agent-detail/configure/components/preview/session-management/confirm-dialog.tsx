'use client'

// Minimal shared confirm dialog. Kept dependency-free (no design-system Modal)
// so the management module stays testable with the plain React render helper.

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
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/40" onClick={onCancel} aria-hidden />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="relative w-full max-w-sm rounded-xl border border-divider-subtle bg-components-panel-bg p-5 shadow-lg"
      >
        <h2 className="system-md-semibold text-text-primary">{title}</h2>
        {body ? <p className="mt-2 body-sm-regular text-text-secondary">{body}</p> : null}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg px-3 py-1.5 system-sm-medium text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className={
              tone === 'danger'
                ? 'rounded-lg bg-state-error-solid px-3 py-1.5 system-sm-medium text-text-primary-on-solid hover:bg-state-error-solid-hover focus-visible:ring-2 focus-visible:ring-state-error-solid focus-visible:outline-hidden'
                : 'rounded-lg bg-state-accent-solid px-3 py-1.5 system-sm-medium text-text-primary-on-solid hover:bg-state-accent-solid-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden'
            }
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
