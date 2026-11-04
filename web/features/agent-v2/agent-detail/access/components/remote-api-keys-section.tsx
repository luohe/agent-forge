'use client'

import type { BulkAuthorizeScopeKind } from '@/service/bulk-login-binding'
import type { OlbApiKeyItem } from '@/service/olb-api-keys'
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
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import CopyFeedback from '@/app/components/base/copy-feedback'
import useTimestamp from '@/hooks/use-timestamp'
import { OLB_API_KEY_LIMIT, useDeleteOlbApiKey, useOlbApiKeys } from '@/service/olb-api-keys'
import { GenerateOlbKeyModal } from './generate-olb-key-modal'

type RemoteApiKeysSectionProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
  /** 传入后 curl 样例用真实 API base 拼接;缺省时用占位符。 */
  apiBaseUrl?: string
}

/**
 * 「远程通路」段 (决策 12 共享组件):两张卡片各挂一份,`kind` 只影响 curl 样例
 * 的端点路径,其余行为(list / create / delete)完全一致。
 *
 * - 列表展示 `olb-` type key (name / mask / last_used_at / 删除),上限 2 把 (决策 10);
 * - 删除弹 AlertDialog 确认,文案强调删除即 401;
 * - 生成走 `<GenerateOlbKeyModal>`,完整 token 仅一次性展示。
 */
export function RemoteApiKeysSection({ appId, kind, apiBaseUrl }: RemoteApiKeysSectionProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const { formatTime } = useTimestamp()
  const olbKeysQuery = useOlbApiKeys(appId)
  const deleteOlbKey = useDeleteOlbApiKey()
  const [createModalOpen, setCreateModalOpen] = useState(false)
  const [keyToDelete, setKeyToDelete] = useState<OlbApiKeyItem | null>(null)

  const olbKeys = olbKeysQuery.data ?? []
  const isBusy = deleteOlbKey.isPending
  const atLimit = olbKeys.length >= OLB_API_KEY_LIMIT

  async function handleDelete() {
    if (!keyToDelete) return

    try {
      await deleteOlbKey.mutateAsync({ appId, apiKeyId: keyToDelete.id })
      setKeyToDelete(null)
      toast.success(tCommon(($) => $['actionMsg.modifiedSuccessfully']))
    } catch {
      toast.error(tCommon(($) => $['actionMsg.modifiedUnsuccessfully']))
    }
  }

  return (
    <>
      <article
        aria-label={t(($) => $['agentDetail.access.remoteApiKeys.title'])}
        className="rounded-xl border border-components-panel-border bg-components-panel-bg shadow-xs"
      >
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 px-4 pt-4">
          <div className="flex min-w-48 flex-1 items-center gap-2">
            <span className="flex size-6 shrink-0 items-center justify-center rounded-lg bg-state-accent-solid text-text-primary-on-surface">
              <span aria-hidden className="i-ri-remote-control-line size-4" />
            </span>
            <h3 className="truncate system-md-semibold text-text-secondary">
              {t(($) => $['agentDetail.access.remoteApiKeys.title'])}
            </h3>
            <span className="rounded-md bg-components-badge-bg-gray-soft px-1.5 code-xs-regular text-text-tertiary">
              {`${olbKeys.length}/${OLB_API_KEY_LIMIT}`}
            </span>
          </div>
          <Tooltip>
            <TooltipTrigger
              render={
                <span className="inline-flex">
                  <Button
                    variant="secondary"
                    size="medium"
                    className="gap-1.5 px-3"
                    disabled={atLimit || olbKeysQuery.isPending}
                    onClick={() => setCreateModalOpen(true)}
                  >
                    <span aria-hidden className="i-heroicons-plus-20-solid size-4" />
                    {t(($) => $['agentDetail.access.remoteApiKeys.create'])}
                  </Button>
                </span>
              }
            />
            {atLimit && (
              <TooltipContent>
                {t(($) => $['agentDetail.access.remoteApiKeys.createLimitTip'], {
                  count: OLB_API_KEY_LIMIT,
                })}
              </TooltipContent>
            )}
          </Tooltip>
        </div>
        <p className="mt-1 px-4 system-xs-regular text-text-tertiary">
          {t(($) => $['agentDetail.access.remoteApiKeys.description'])}
        </p>

        <div className="mt-3 px-4 pb-4">
          {olbKeysQuery.isPending && (
            <div
              role="status"
              className="flex h-12 items-center justify-center system-sm-regular text-text-tertiary"
            >
              {tCommon(($) => $.loading)}
            </div>
          )}
          {olbKeysQuery.isError && (
            <div className="flex h-12 items-center justify-center gap-2 system-sm-regular text-text-tertiary">
              <span>{tCommon(($) => $['api.actionFailed'])}</span>
              <Button
                variant="secondary"
                size="small"
                onClick={() => {
                  void olbKeysQuery.refetch()
                }}
              >
                {tCommon(($) => $['operation.retry'])}
              </Button>
            </div>
          )}
          {olbKeysQuery.isSuccess && olbKeys.length === 0 && (
            <div className="flex h-12 items-center justify-center system-sm-regular text-text-tertiary">
              {t(($) => $['agentDetail.access.remoteApiKeys.empty'])}
            </div>
          )}
          {olbKeysQuery.isSuccess &&
            olbKeys.map((key) => (
              <div
                key={key.id}
                className="flex h-9 items-center gap-3 border-b border-divider-regular text-sm font-normal text-text-secondary last:border-b-0"
              >
                <div className="w-40 shrink-0 truncate px-1">
                  {key.name || t(($) => $['agentDetail.access.remoteApiKeys.unnamed'])}
                </div>
                <div className="min-w-0 flex-1 truncate px-1 font-mono" translate="no">
                  {key.token}
                </div>
                <div className="w-[180px] shrink-0 truncate px-1 system-xs-regular text-text-tertiary">
                  {key.last_used_at
                    ? t(($) => $['agentDetail.access.remoteApiKeys.lastUsed'], {
                        time: formatTime(
                          key.last_used_at,
                          t(($) => $.dateTimeFormat, { ns: 'appLog' }),
                        ),
                      })
                    : t(($) => $['agentDetail.access.remoteApiKeys.neverUsed'])}
                </div>
                <div className="flex shrink-0 gap-2 px-1">
                  <CopyFeedback content={key.token} />
                  <Button
                    variant="ghost"
                    size="small"
                    className="size-6 px-0 text-text-tertiary hover:text-text-secondary"
                    aria-label={tCommon(($) => $['operation.delete'])}
                    disabled={isBusy}
                    onClick={() => setKeyToDelete(key)}
                  >
                    <span aria-hidden className="i-ri-delete-bin-line size-4" />
                  </Button>
                </div>
              </div>
            ))}
        </div>
      </article>

      <GenerateOlbKeyModal
        appId={appId}
        kind={kind}
        apiBaseUrl={apiBaseUrl}
        open={createModalOpen}
        onOpenChange={setCreateModalOpen}
      />

      <AlertDialog
        open={Boolean(keyToDelete)}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) setKeyToDelete(null)
        }}
      >
        <AlertDialogContent>
          <div className="flex flex-col gap-2 px-6 pt-6 pb-4">
            <AlertDialogTitle className="w-full truncate title-2xl-semi-bold text-text-primary">
              {t(($) => $['agentDetail.access.remoteApiKeys.deleteConfirmTitle'])}
            </AlertDialogTitle>
            <AlertDialogDescription className="w-full system-md-regular wrap-break-word whitespace-pre-wrap text-text-tertiary">
              {t(($) => $['agentDetail.access.remoteApiKeys.deleteConfirmTips'])}
            </AlertDialogDescription>
          </div>
          <AlertDialogActions>
            <AlertDialogCancelButton>
              {tCommon(($) => $['operation.cancel'])}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton
              loading={isBusy}
              onClick={() => {
                void handleDelete()
              }}
            >
              {tCommon(($) => $['operation.confirm'])}
            </AlertDialogConfirmButton>
          </AlertDialogActions>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
