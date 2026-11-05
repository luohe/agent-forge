'use client'

import type { OfflineLoginBindingEligibilityRow } from './types'
/**
 * Renders the Service API scope's `(tool, registered_domain)` authorization slots:
 * loading skeleton → retry-on-error → empty state → row list.
 *
 * Owns the dialogs (capture / revoke) so each row stays purely presentational;
 * eligibility data comes from `useOfflineLoginBindingEligibility`.
 *
 * 调整过期策略已下线 (讨论结论): 改 policy 统一走 capture dialog 的 recapture 两步
 * (preview-recapture → confirm-recapture), 不再单独提供 PATCH 入口。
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
import { toast } from '@langgenius/dify-ui/toast'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import { SkeletonRectangle } from '@/app/components/base/skeleton'
import {
  parseOfflineLoginBindingError,
  useOfflineLoginBindingEligibility,
  useRevokeOfflineLoginBinding,
} from '@/service/offline-login-bindings'
import { CaptureDialog } from './capture-dialog'
import { EligibilityRow } from './eligibility-row'
import { normalizeServiceApiScopeRows } from './scope-filter'

export type OfflineLoginBindingEligibilityListProps = {
  appId: string
  /** Modal 打开时才发起 eligibility 查询(卡片常驻时避免空跑)。 */
  enabled?: boolean
}

export function EligibilityList({ appId, enabled }: OfflineLoginBindingEligibilityListProps) {
  const { t } = useTranslation()
  const { data, isLoading, isError, error, refetch } = useOfflineLoginBindingEligibility(appId, {
    enabled,
  })

  const [captureRow, setCaptureRow] = React.useState<OfflineLoginBindingEligibilityRow | null>(null)
  const [revokeRow, setRevokeRow] = React.useState<OfflineLoginBindingEligibilityRow | null>(null)

  const { mutateAsync: revokeBinding, isPending: revokePending } = useRevokeOfflineLoginBinding()

  const handleAuthorize = (row: OfflineLoginBindingEligibilityRow) => setCaptureRow(row)
  const handleRevokeClick = (row: OfflineLoginBindingEligibilityRow) => setRevokeRow(row)
  const handleRecapture = (row: OfflineLoginBindingEligibilityRow) => setCaptureRow(row)

  const handleRevokeConfirm = async () => {
    if (!revokeRow?.current_binding) return
    try {
      await revokeBinding({
        appId,
        bindingId: revokeRow.current_binding.id,
      })
      toast.success(
        t(($) => $['overview.triggerInfo.loginBinding.revoke.success'], {
          ns: 'appOverview',
        }),
      )
      setRevokeRow(null)
    } catch (err) {
      const parsed = await parseOfflineLoginBindingError(err)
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

  const rows = normalizeServiceApiScopeRows(data.data)

  return (
    <div className="flex flex-col gap-3" data-testid="eligibility-list">
      <div className="text-xs font-semibold text-text-tertiary">
        {t(($) => $['overview.triggerInfo.loginBinding.eligibility.title'], {
          ns: 'appOverview',
        })}{' '}
        ({rows.length})
      </div>

      {rows.map((row) => (
        <EligibilityRow
          key={`${row.tool_id}-${row.registered_domain}`}
          row={row}
          onAuthorize={handleAuthorize}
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
        row={captureRow}
        open={captureRow !== null}
        onClose={() => setCaptureRow(null)}
      />

      <AlertDialog open={revokeRow !== null} onOpenChange={(open) => !open && setRevokeRow(null)}>
        <AlertDialogContent>
          <div className="flex flex-col gap-2 px-6 pt-6 pb-4">
            <AlertDialogTitle className="w-full truncate system-md-semibold text-text-primary">
              {t(($) => $['agentDetail.access.serviceApi.loginBinding.revokeConfirmTitle'], {
                ns: 'agentV2',
              })}
            </AlertDialogTitle>
            <AlertDialogDescription className="w-full system-sm-regular wrap-break-word whitespace-pre-wrap text-text-tertiary">
              {t(($) => $['agentDetail.access.serviceApi.loginBinding.revokeConfirmDesc'], {
                ns: 'agentV2',
                domain: revokeRow?.registered_domain ?? '',
              })}
            </AlertDialogDescription>
          </div>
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
