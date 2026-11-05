'use client'

import type { BulkAuthorizeScopeKind } from '@/service/bulk-login-binding'
import type { AppTrigger } from '@/service/use-tools'
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogCloseButton, DialogContent, DialogTitle } from '@langgenius/dify-ui/dialog'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import LoginBindingPanel from '@/app/components/app/overview/trigger-login-binding'
import { isLoginBindingUsable } from '@/app/components/app/overview/trigger-login-binding/badge'
import { SkeletonRectangle } from '@/app/components/base/skeleton'
import { useTriggerLoginBindingEligibilityMany } from '@/service/trigger-login-bindings'
import { useAppTriggers } from '@/service/use-tools'
import { EligibilityList } from '../offline-login-binding-modal/eligibility-list'
import { BulkAuthorizeAction } from './bulk-authorize-action'

type ByEntryPanelProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
}

/**
 * 「按入口管理」Tab:
 * - service_api:只有一个 app 级入口,直接嵌入 Service API eligibility 列表,
 *   顶部右侧提供一键授权(1 行 scope 时“一键”=该入口,并入此 Tab 避免空 Tab);
 * - trigger:列出全部触发器及各自授权进度,点「管理」打开该触发器的
 *   二级授权弹窗(复用老 overview 的 per-trigger `LoginBindingPanel`)。
 */
export function ByEntryPanel({ appId, kind }: ByEntryPanelProps) {
  const { t } = useTranslation('agentV2')

  if (kind === 'service_api') {
    return (
      <div className="flex flex-col gap-3">
        <BulkAuthorizeAction
          appId={appId}
          kind={kind}
          heading={t(($) => $['agentDetail.access.openapiAuthorization.byEntry.serviceApiHeading'])}
        />
        <EligibilityList appId={appId} enabled />
      </div>
    )
  }

  return <TriggerEntryList appId={appId} />
}

function TriggerEntryList({ appId }: { appId: string }) {
  const { t } = useTranslation('agentV2')
  const triggersQuery = useAppTriggers(appId)
  const triggers = triggersQuery.data?.data ?? []
  const eligibilityQueries = useTriggerLoginBindingEligibilityMany(
    appId,
    triggers.map((trigger) => trigger.id),
  )
  const [managedTrigger, setManagedTrigger] = useState<AppTrigger | null>(null)

  if (triggersQuery.isPending) {
    return (
      <div className="flex flex-col gap-3" data-testid="by-entry-skeleton">
        <SkeletonRectangle className="h-14 w-full" />
        <SkeletonRectangle className="h-14 w-full" />
        <SkeletonRectangle className="h-14 w-full" />
      </div>
    )
  }

  if (triggersQuery.isError) {
    return (
      <div
        className="flex flex-col items-center gap-2 rounded-lg border border-divider-subtle bg-background-default-dodge p-6"
        data-testid="by-entry-error"
      >
        <p className="system-sm-regular text-text-tertiary">
          {t(($) => $['agentDetail.access.openapiAuthorization.byEntry.error'])}
        </p>
        <Button
          size="small"
          variant="primary"
          onClick={() => {
            void triggersQuery.refetch()
          }}
        >
          {t(($) => $['operation.retry'], { ns: 'common' })}
        </Button>
      </div>
    )
  }

  if (triggers.length === 0) {
    return (
      <div
        className="rounded-lg border border-divider-subtle bg-background-default-dodge p-6 text-center system-sm-regular text-text-tertiary"
        data-testid="by-entry-empty"
      >
        {t(($) => $['agentDetail.access.openapiAuthorization.byEntry.empty'])}
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-3" data-testid="by-entry-list">
      <BulkAuthorizeAction
        appId={appId}
        kind="trigger"
        heading={t(($) => $['agentDetail.access.openapiAuthorization.byEntry.triggerHeading'])}
      />
      {triggers.map((trigger, index) => {
        const eligibility = eligibilityQueries[index]?.data
        const rows = eligibility?.data
        const total = rows?.length ?? 0
        // 口径与徽标一致:revoked/expired 的 binding 不算「已授权」
        const authorized =
          rows?.filter((row) => row.current_binding && isLoginBindingUsable(row.current_binding))
            .length ?? 0
        return (
          <div
            key={trigger.id}
            className="flex items-center gap-3 rounded-lg border border-divider-regular px-4 py-3 transition-colors hover:bg-state-base-hover"
          >
            <div className="min-w-0 flex-1">
              <div className="truncate system-sm-medium text-text-primary">{trigger.title}</div>
              <div className="mt-1 system-xs-regular text-text-tertiary">
                {t(($) => $['agentDetail.access.openapiAuthorization.byEntry.authorizedCount'], {
                  authorized,
                  total,
                })}
              </div>
            </div>
            <Button
              variant="secondary"
              size="medium"
              className="shrink-0 gap-1.5"
              disabled={eligibilityQueries[index]?.isPending}
              onClick={() => setManagedTrigger(trigger)}
            >
              {t(($) => $['agentDetail.access.openapiAuthorization.byEntry.manage'])}
              <span aria-hidden className="i-ri-arrow-right-s-line size-4" />
            </Button>
          </div>
        )
      })}

      <Dialog
        open={managedTrigger !== null}
        onOpenChange={(open) => {
          if (!open) setManagedTrigger(null)
        }}
      >
        <DialogContent className="flex flex-col gap-3 sm:max-w-md">
          <DialogCloseButton />
          <DialogTitle className="system-md-semibold text-text-primary">
            {t(($) => $['agentDetail.access.openapiAuthorization.perTrigger.title'], {
              name: managedTrigger?.title ?? '',
            })}
          </DialogTitle>
          {managedTrigger && <LoginBindingPanel appId={appId} triggerId={managedTrigger.id} />}
        </DialogContent>
      </Dialog>
    </div>
  )
}
