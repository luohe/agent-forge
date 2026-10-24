'use client'

/**
 * Renders the trigger's `(tool, registered_domain)` authorization slots:
 * loading skeleton → retry-on-error → empty state → row list.
 *
 * Owns the dialogs (capture / expiry / revoke) so each row stays purely presentational;
 * eligibility data comes from `useTriggerLoginBindingEligibility`.
 */
import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { SkeletonRectangle } from '@/app/components/base/skeleton'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import { CaptureDialog } from './capture-dialog'
import { EligibilityRow } from './eligibility-row'
import { ExpiryConfigDialog } from './expiry-config-form'
import {
  parseTriggerLoginBindingError,
  useRevokeTriggerLoginBinding,
  useTriggerLoginBindingEligibility,
} from '@/service/trigger-login-bindings'
import type { TriggerLoginBindingEligibilityRow } from './types'
import { toast } from '@langgenius/dify-ui/toast'

export type TriggerLoginBindingPanelProps = {
  appId: string
  triggerId: string
}

export function EligibilityList({ appId, triggerId }: TriggerLoginBindingPanelProps) {
  const { t } = useTranslation()
  const { data, isLoading, isError, error, refetch } = useTriggerLoginBindingEligibility(
    appId,
    triggerId,
  )

  const [captureRow, setCaptureRow] = React.useState<TriggerLoginBindingEligibilityRow | null>(null)
  const [adjustRow, setAdjustRow] = React.useState<TriggerLoginBindingEligibilityRow | null>(null)
  const [revokeRow, setRevokeRow] = React.useState<TriggerLoginBindingEligibilityRow | null>(null)

  const { mutateAsync: revokeBinding, isPending: revokePending } = useRevokeTriggerLoginBinding()

  const handleAuthorize = (row: TriggerLoginBindingEligibilityRow) => setCaptureRow(row)
  const handleAdjust = (row: TriggerLoginBindingEligibilityRow) => setAdjustRow(row)
  const handleRevokeClick = (row: TriggerLoginBindingEligibilityRow) => setRevokeRow(row)
  const handleRecapture = (row: TriggerLoginBindingEligibilityRow) => setCaptureRow(row)

  const handleRevokeConfirm = async () => {
    if (!revokeRow?.current_binding) return
    try {
      await revokeBinding({
        appId,
        triggerId,
        bindingId: revokeRow.current_binding.id,
      })
      toast.success(
        t(($) => $['overview.triggerInfo.loginBinding.revoke.success'], {
          ns: 'appOverview',
        }),
      )
      setRevokeRow(null)
    } catch (err) {
      const parsed = await parseTriggerLoginBindingError(err)
      toast.error(
        parsed?.message ??
          t(($) => $['overview.triggerInfo.loginBinding.error.transportFailed'], {
            ns: 'appOverview',
          }),
      )
    }
  }

  if (isLoading) {
    return (
      <div className="flex flex-col gap-3" data-testid="eligibility-skeleton">
        <SkeletonRectangle className="h-14 w-full" />
        <SkeletonRectangle className="h-14 w-full" />
        <SkeletonRectangle className="h-14 w-full" />
      </div>
    )
  }

  if (isError) {
    return (
      <div
        className="flex flex-col items-center gap-2 rounded-lg border border-divider-subtle bg-background-default-dodge p-6"
        data-testid="eligibility-error"
      >
        <p className="system-sm-regular text-text-tertiary">
          {error instanceof Error ? error.message : String(error)}
        </p>
        <Button size="small" variant="primary" onClick={() => refetch()}>
          {t(($) => $['errorBoundary.tryAgain'], { ns: 'common' })}
        </Button>
      </div>
    )
  }

  if (!data || data.total === 0 || data.data.length === 0) {
    return (
      <div
        className="rounded-lg border border-divider-subtle bg-background-default-dodge p-6 text-center system-sm-regular text-text-tertiary"
        data-testid="eligibility-empty"
      >
        {t(($) => $['overview.triggerInfo.loginBinding.eligibility.empty'], {
          ns: 'appOverview',
        })}
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-3" data-testid="eligibility-list">
      <div className="system-sm-semibold text-text-primary">
        {t(($) => $['overview.triggerInfo.loginBinding.eligibility.title'], {
          ns: 'appOverview',
        })}{' '}
        ({data.total})
      </div>

      {data.data.map((row) => (
        <EligibilityRow
          key={`${row.tool_id}-${row.registered_domain}`}
          row={row}
          onAuthorize={handleAuthorize}
          onAdjust={handleAdjust}
          onRevoke={handleRevokeClick}
          onRecapture={handleRecapture}
        />
      ))}

      <CaptureDialog
        key={
          captureRow
            ? `${captureRow.tool_id}-${captureRow.registered_domain}-${captureRow.current_binding?.id ?? 'new'}`
            : 'capture-none'
        }
        appId={appId}
        triggerId={triggerId}
        row={captureRow}
        open={captureRow !== null}
        onClose={() => setCaptureRow(null)}
      />

      <ExpiryConfigDialog
        key={
          adjustRow
            ? `${adjustRow.tool_id}-${adjustRow.registered_domain}-${adjustRow.current_binding?.id ?? 'new'}`
            : 'expiry-none'
        }
        appId={appId}
        triggerId={triggerId}
        row={adjustRow}
        open={adjustRow !== null}
        onClose={() => setAdjustRow(null)}
      />

      <AlertDialog
        open={revokeRow !== null}
        onOpenChange={(open) => !open && setRevokeRow(null)}
      >
        <AlertDialogContent>
          <AlertDialogTitle>
            {t(($) => $['overview.triggerInfo.loginBinding.revoke.confirm.title'], {
              ns: 'appOverview',
            })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {t(($) => $['overview.triggerInfo.loginBinding.revoke.confirm.desc'], {
              ns: 'appOverview',
              params: { domain: revokeRow?.registered_domain ?? '' },
            })}
          </AlertDialogDescription>
          <AlertDialogActions>
            <AlertDialogCancelButton disabled={revokePending}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              disabled={revokePending}
              loading={revokePending}
              onClick={handleRevokeConfirm}
            >
              {t(($) => $['overview.triggerInfo.loginBinding.action.revoke'], {
                ns: 'appOverview',
              })}
            </AlertDialogConfirmButton>
          </AlertDialogActions>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
