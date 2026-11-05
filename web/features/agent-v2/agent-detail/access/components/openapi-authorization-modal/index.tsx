'use client'

import type { BulkAuthorizeScopeKind } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Tabs, TabsList, TabsPanel, TabsTab } from '@langgenius/dify-ui/tabs'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ByEntryPanel } from './by-entry-panel'
import { RemoteCredentialsPanel } from './remote-credentials-panel'

type OpenApiAuthorizationButtonProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
  /** 传入后 curl 样例用真实 API base 拼接;缺省时用占位符。 */
  apiBaseUrl?: string
}

/**
 * 「OpenAPI 工具授权」统一入口 (UI 收敛企划):挂在访问点卡片操作区,
 * 每卡片只暴露这一个授权按钮,原「一键授权 / 远程凭证 / 登录授权管理」
 * 三个独立弹窗收进同一个 Tabs Modal:
 * - 「按入口管理」:service-api 直接嵌 eligibility 列表;trigger 逐触发器行
 *   + 二级弹窗复用老 overview 的 per-trigger `LoginBindingPanel`(两步 capture);
 *   一键授权按钮收在此 Tab 标题行右侧(两张 scope 一致);
 * - 「远程授权凭证」:webhook 式 path 凭证管理,两张 scope 共用。
 *
 * 弹窗在首次点击时才挂载 — 列表/Ey/授权查询因此不会在页面首屏触发。
 */
export function OpenApiAuthorizationButton({
  appId,
  kind,
  apiBaseUrl,
}: OpenApiAuthorizationButtonProps) {
  const { t } = useTranslation('agentV2')
  const [open, setOpen] = useState(false)

  return (
    <>
      <Button
        variant="secondary"
        size="medium"
        className="gap-1.5 px-3"
        onClick={() => setOpen(true)}
      >
        <span aria-hidden className="i-ri-shield-keyhole-line size-4" />
        {t(($) => $['agentDetail.access.openapiAuthorization.title'])}
      </Button>
      {open && (
        <OpenApiAuthorizationModal
          appId={appId}
          kind={kind}
          apiBaseUrl={apiBaseUrl}
          onOpenChange={setOpen}
        />
      )}
    </>
  )
}

type OpenApiAuthorizationModalProps = OpenApiAuthorizationButtonProps & {
  onOpenChange: (open: boolean) => void
}

function OpenApiAuthorizationModal({
  appId,
  kind,
  apiBaseUrl,
  onOpenChange,
}: OpenApiAuthorizationModalProps) {
  const { t } = useTranslation('agentV2')
  const isTrigger = kind === 'trigger'

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="flex w-full max-w-[720px]! flex-col overflow-hidden">
        <DialogCloseButton />
        <DialogTitle className="system-md-semibold text-text-primary">
          {t(($) =>
            isTrigger
              ? $['agentDetail.access.openapiAuthorization.titleWithTrigger']
              : $['agentDetail.access.openapiAuthorization.titleWithServiceApi'],
          )}
        </DialogTitle>
        <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
          {t(($) =>
            isTrigger
              ? $['agentDetail.access.openapiAuthorization.description.trigger']
              : $['agentDetail.access.openapiAuthorization.description.serviceApi'],
          )}
        </DialogDescription>

        <Tabs defaultValue="byEntry" className="mt-4">
          <TabsList>
            <TabsTab value="byEntry" className="system-sm-medium!">
              {t(($) => $['agentDetail.access.openapiAuthorization.tab.byEntry'])}
            </TabsTab>
            <TabsTab value="remoteCredentials" className="system-sm-medium!">
              {t(($) => $['agentDetail.access.openapiAuthorization.tab.remoteCredentials'])}
            </TabsTab>
          </TabsList>

          <TabsPanel value="byEntry" className="mt-3">
            <ByEntryPanel appId={appId} kind={kind} />
          </TabsPanel>
          <TabsPanel value="remoteCredentials" className="mt-3">
            <RemoteCredentialsPanel appId={appId} kind={kind} apiBaseUrl={apiBaseUrl} />
          </TabsPanel>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}
