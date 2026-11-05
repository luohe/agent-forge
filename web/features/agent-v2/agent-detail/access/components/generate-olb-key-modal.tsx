'use client'

import type { BulkAuthorizeScopeKind } from '@/service/bulk-login-binding'
import type { OlbApiKeyItem } from '@/service/olb-api-keys'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import CopyFeedback from '@/app/components/base/copy-feedback'
import { parseOlbApiKeyError, useCreateOlbApiKey } from '@/service/olb-api-keys'

/** service-api surface 路由段;版本前缀由 apiBaseUrl(app.api_base_url,含 /v1)提供。 */
const REMOTE_BULK_AUTHORIZE_PATH: Record<BulkAuthorizeScopeKind, string> = {
  service_api: '/login-bindings/manage/service-api/bulk-authorize',
  trigger: '/login-bindings/manage/triggers/bulk-authorize',
}

type GenerateOlbKeyModalProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
  /** 用于拼 curl 样例的 API base;缺省时用占位符。 */
  apiBaseUrl?: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * 生成 olb- 管理用密钥 (决策 1/10):可选 name → create → 切到"一次性 token 展示视图"。
 *
 * 完整 token 只在 create 响应里出现一次:视图只渲染局部 state,不落 localStorage /
 * query cache;关闭视图不删除已创建的 key(与 v2 AgentApiKeyGenerateModal 同语义)。
 */
export function GenerateOlbKeyModal({
  appId,
  kind,
  apiBaseUrl,
  open,
  onOpenChange,
}: GenerateOlbKeyModalProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const [name, setName] = useState('')
  const [createdKey, setCreatedKey] = useState<OlbApiKeyItem | null>(null)
  const createOlbKey = useCreateOlbApiKey()
  const isCreating = createOlbKey.isPending

  const curlSample = [
    `curl -X POST '${(apiBaseUrl || '<api-base-url>').replace(/\/$/, '')}${REMOTE_BULK_AUTHORIZE_PATH[kind]}'`,
    `  -H 'Authorization: Bearer ${createdKey?.token ?? '<olb-key>'}'`,
    `  -H 'Cookie: <your-cookies>'`,
  ].join(' \\\n')

  async function handleCreate() {
    try {
      const created = await createOlbKey.mutateAsync({ appId, name: name || undefined })
      setCreatedKey(created)
      toast.success(t(($) => $['agentDetail.access.remoteApiKeys.generatedSuccess']))
    } catch (error) {
      const parsed = await parseOlbApiKeyError(error)
      toast.error(parsed?.message || tCommon(($) => $['actionMsg.modifiedUnsuccessfully']))
    }
  }

  function handleOpenChange(nextOpen: boolean) {
    if (!nextOpen) {
      setName('')
      setCreatedKey(null)
    }
    onOpenChange(nextOpen)
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="w-full max-w-[520px]! overflow-hidden px-8">
        <DialogCloseButton />
        <DialogTitle className="title-2xl-semi-bold text-text-primary">
          {t(($) => $['agentDetail.access.remoteApiKeys.generateTitle'])}
        </DialogTitle>
        <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
          {t(($) => $['agentDetail.access.remoteApiKeys.generateDescription'])}
        </DialogDescription>

        {createdKey ? (
          <>
            <div className="bg-components-badge-bg-warning-soft mt-4 rounded-lg px-3 py-2 system-xs-regular text-text-warning-secondary">
              {t(($) => $['agentDetail.access.remoteApiKeys.onceOnlyTip'])}
            </div>
            <div className="mt-3 flex h-9 min-w-0 items-center rounded-lg bg-components-input-bg-normal px-2">
              <span
                className="min-w-0 flex-1 truncate font-mono system-sm-medium text-text-secondary"
                translate="no"
              >
                {createdKey.token}
              </span>
              <CopyFeedback content={createdKey.token} />
            </div>
            <div className="mt-4">
              <div className="system-xs-medium text-text-tertiary">
                {t(($) => $['agentDetail.access.remoteApiKeys.curlHint'])}
              </div>
              <pre className="mt-1 overflow-x-auto rounded-lg bg-components-input-bg-normal p-3 font-mono system-xs-regular text-text-secondary">
                {curlSample}
              </pre>
            </div>
            <div className="mt-4 flex justify-end">
              <Button className="w-16 shrink-0" onClick={() => handleOpenChange(false)}>
                {tCommon(($) => $['operation.ok'])}
              </Button>
            </div>
          </>
        ) : (
          <>
            <div className="mt-4">
              <Input
                value={name}
                placeholder={t(($) => $['agentDetail.access.remoteApiKeys.namePlaceholder'])}
                onChange={(event) => setName(event.target.value)}
              />
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <Button
                variant="secondary"
                disabled={isCreating}
                onClick={() => handleOpenChange(false)}
              >
                {tCommon(($) => $['operation.cancel'])}
              </Button>
              <Button
                loading={isCreating}
                onClick={() => {
                  void handleCreate()
                }}
              >
                {t(($) => $['agentDetail.access.remoteApiKeys.create'])}
              </Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
