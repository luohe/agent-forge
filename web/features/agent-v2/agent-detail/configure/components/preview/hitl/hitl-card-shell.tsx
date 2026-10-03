import type { ReactNode } from 'react'
import { cn } from '@langgenius/dify-ui/cn'

export type HitlCardShellProps = {
  icon: string
  eyebrow: string
  title: string
  description?: string
  readonly?: boolean
  readonlyLabel?: string
  errorMessage?: string
  onRetry?: () => void
  retryLabel?: string
  children?: ReactNode
  actions: ReactNode
  /** `row` packs short decisions to the end. `stack` is a full-width form. */
  actionsLayout?: 'row' | 'stack'
  className?: string
}

export function HitlCardShell({
  icon,
  eyebrow,
  title,
  description,
  readonly,
  readonlyLabel,
  errorMessage,
  onRetry,
  retryLabel,
  children,
  actions,
  actionsLayout = 'row',
  className,
}: HitlCardShellProps) {
  return (
    <section
      aria-label={title}
      className={cn(
        'min-w-0 overflow-hidden rounded-xl border border-divider-regular bg-background-default shadow-lg shadow-shadow-shadow-5',
        className,
      )}
    >
      <div className="flex items-start gap-3 px-4 pt-3.5 pb-3">
        <span
          aria-hidden
          className={cn(
            'mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg bg-background-section text-text-secondary',
            icon,
          )}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="system-xs-medium text-text-tertiary uppercase">{eyebrow}</span>
            {readonly && readonlyLabel ? (
              <span className="rounded-md bg-background-section px-1.5 py-0.5 system-xs-medium text-text-tertiary">
                {readonlyLabel}
              </span>
            ) : null}
          </div>
          <h3 className="mt-0.5 system-sm-semibold text-text-primary">{title}</h3>
          {description ? (
            <p className="mt-1 body-xs-regular text-text-tertiary">{description}</p>
          ) : null}
        </div>
      </div>
      {children ? <div className="border-t border-divider-subtle px-4 py-3">{children}</div> : null}
      {errorMessage ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 border-t border-divider-subtle px-4 py-2 system-xs-regular text-text-destructive"
        >
          <span>{errorMessage}</span>
          {onRetry && retryLabel ? (
            <button
              type="button"
              onClick={onRetry}
              className="shrink-0 system-xs-medium text-text-accent hover:underline"
            >
              {retryLabel}
            </button>
          ) : null}
        </div>
      ) : null}
      <div
        className={cn(
          'border-t border-divider-subtle px-4 py-2.5',
          actionsLayout === 'stack'
            ? 'flex w-full flex-col gap-2 bg-background-default py-3'
            : 'flex flex-wrap justify-end gap-2 bg-background-section',
        )}
      >
        {actions}
      </div>
    </section>
  )
}
