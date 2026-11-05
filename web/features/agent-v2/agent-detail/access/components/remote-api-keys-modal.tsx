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
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { toast } from '@langgenius/dify-ui/toast'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import CopyFeedback from '@/app/components/base/copy-feedback'
import useTimestamp from '@/hooks/use-timestamp'
import { scopeBulkAuthorizeUrl } from '@/service/bulk-login-binding'
import { OLB_API_KEY_LIMIT, useDeleteOlbApiKey, useOlbApiKeys } from '@/service/olb-api-keys'
import { GenerateOlbKeyModal } from './generate-olb-key-modal'

type RemoteApiKeysButtonProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
  /** 传入后 curl 样例用真实 API base 拼接;缺省时用占位符。 */
  apiBaseUrl?: string
}

/**
 * 「远程通路」入口按钮 (决策 12 共享组件,v3.5 C5 交互调整):挂在对应卡片的
 * 操作区,页面上只渲染按钮 — 弹窗在首次点击时才挂载,对应 olb- key 列表请求
 * 因此不会在页面首屏触发。`kind` 只影响 curl 样例端点路径。
 */
export function RemoteApiKeysButton({ appId, kind, apiBaseUrl }: RemoteApiKeysButtonProps) {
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
        <span aria-hidden className="i-ri-remote-control-line size-4" />
        {t(($) => $['agentDetail.access.remoteApiKeys.title'])}
      </Button>
      {open && (
        <RemoteApiKeysModal
          appId={appId}
          kind={kind}
          apiBaseUrl={apiBaseUrl}
          onOpenChange={setOpen}
        />
      )}
    </>
  )
}

type RemoteApiKeysModalProps = RemoteApiKeysButtonProps & {
  onOpenChange: (open: boolean) => void
}

/**
 * olb- key 管理弹窗,交互范式对齐 `AgentApiKeyModal`:
 * - 列表(name / mask / last_used_at / 复制 / 删除),上限 2 把 (决策 10);
 * - 删除弹 AlertDialog 确认,文案强调删除即 401;
 * - 生成走 `<GenerateOlbKeyModal>`,完整 token 仅一次性展示。
 */
function RemoteApiKeysModal({ appId, kind, apiBaseUrl, onOpenChange }: RemoteApiKeysModalProps) {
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

  function handleOpenChange(nextOpen: boolean) {
    if (!nextOpen) {
      setCreateModalOpen(false)
      setKeyToDelete(null)
    }
    onOpenChange(nextOpen)
  }

  return (
    <>
      <Dialog open onOpenChange={handleOpenChange}>
        <DialogContent className="flex w-full max-w-[720px]! flex-col overflow-hidden px-8">
          <DialogCloseButton />
          <DialogTitle className="flex items-center gap-2 title-2xl-semi-bold text-text-primary">
            {t(($) => $['agentDetail.access.remoteApiKeys.title'])}
            <RemoteApiKeysUsageTip apiBaseUrl={apiBaseUrl} kind={kind} sampleKey={olbKeys[0]} />
            <span className="rounded-md bg-components-badge-bg-gray-soft px-1.5 code-xs-regular text-text-tertiary">
              {`${olbKeys.length}/${OLB_API_KEY_LIMIT}`}
            </span>
          </DialogTitle>
          <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
            {t(($) => $['agentDetail.access.remoteApiKeys.description'])}
          </DialogDescription>

          <div className="mt-4 min-h-20 overflow-hidden">
            {olbKeysQuery.isPending && (
              <div
                role="status"
                className="flex h-20 items-center justify-center system-sm-regular text-text-tertiary"
              >
                {tCommon(($) => $.loading)}
              </div>
            )}
            {olbKeysQuery.isError && (
              <div className="flex h-20 items-center justify-center gap-2 system-sm-regular text-text-tertiary">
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
              <div className="flex h-20 items-center justify-center system-sm-regular text-text-tertiary">
                {t(($) => $['agentDetail.access.remoteApiKeys.empty'])}
              </div>
            )}
            {olbKeysQuery.isSuccess && olbKeys.length > 0 && (
              <div className="max-h-[280px] overflow-auto">
                {olbKeys.map((key) => {
                  // webhook 式 path 凭证:api_token.id 内嵌于 URL 即凭证本身。
                  const requestUrl = scopeBulkAuthorizeUrl(apiBaseUrl, kind, key.id)
                  return (
                    <div
                      key={key.id}
                      className="flex min-h-9 items-center gap-3 border-b border-divider-regular py-1.5 text-sm font-normal text-text-secondary last:border-b-0"
                    >
                      <div className="w-28 shrink-0 px-1">
                        <div className="truncate">
                          {key.name || t(($) => $['agentDetail.access.remoteApiKeys.unnamed'])}
                        </div>
                      </div>
                      <div
                        className="min-w-0 flex-1 truncate px-1 font-mono system-xs-regular text-text-secondary"
                        title={`POST ${requestUrl}`}
                        translate="no"
                      >
                        <span className="mr-1.5 font-sans font-medium text-text-tertiary">
                          POST
                        </span>
                        {requestUrl}
                      </div>
                      <div
                        className="w-[140px] shrink-0 truncate px-1 system-xs-regular text-text-tertiary"
                        title={
                          key.last_used_at
                            ? t(($) => $['agentDetail.access.remoteApiKeys.lastUsed'], {
                                time: formatTime(
                                  key.last_used_at,
                                  t(($) => $.dateTimeFormat, { ns: 'appLog' }),
                                ),
                              })
                            : undefined
                        }
                      >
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
                        <CopyFeedback content={requestUrl} />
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
                  )
                })}
              </div>
            )}
          </div>

          <div className="mt-4 flex justify-start">
            <Tooltip>
              <TooltipTrigger
                render={
                  <span className="inline-flex">
                    <Button
                      disabled={atLimit || olbKeysQuery.isPending}
                      onClick={() => setCreateModalOpen(true)}
                    >
                      <span aria-hidden className="mr-1 i-heroicons-plus-20-solid size-4" />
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
        </DialogContent>
      </Dialog>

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

type UsageTipProps = {
  kind: BulkAuthorizeScopeKind
  apiBaseUrl?: string
  /** 优先用真实 key id 拼 curl 示例,无 key 时退化为占位符。 */
  sampleKey?: OlbApiKeyItem
}

/**
 * 「远程授权登录态」用法说明 Popover:说明一段 + 整段可复制的 curl 示例 + 注意事项。
 * 用 Popover 而非 Tooltip,因为示例代码需要可点击复制、可读可选。
 */
function RemoteApiKeysUsageTip({ kind, apiBaseUrl, sampleKey }: UsageTipProps) {
  const { t } = useTranslation('agentV2')

  const sampleKeyId = sampleKey?.id ?? '<key-id>'
  const sampleUrl = scopeBulkAuthorizeUrl(apiBaseUrl, kind, sampleKeyId)
  const cookiePlaceholder = t(
    ($) => $['agentDetail.access.remoteApiKeys.usageTipCookiePlaceholder'],
  )
  const curlCommand = [`curl -X POST '${sampleUrl}'`, `  -H 'Cookie: ${cookiePlaceholder}'`].join(
    ' \\\n',
  )

  return (
    <Popover>
      <PopoverTrigger
        aria-label={t(($) => $['agentDetail.access.remoteApiKeys.usageTipAria'])}
        render={
          <button
            type="button"
            className="inline-flex size-4 items-center justify-center rounded-sm outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid"
          >
            <span
              aria-hidden
              className="i-ri-question-line size-3.5 text-text-tertiary hover:text-text-secondary"
            />
          </button>
        }
      />
      <PopoverContent placement="bottom-start" popupClassName="w-[420px] max-w-[90vw] px-4 py-3">
        <div className="space-y-3">
          <p className="system-xs-regular text-text-secondary">
            {t(($) => $['agentDetail.access.remoteApiKeys.usageTipIntro'])}
          </p>
          <div>
            <div className="flex items-center justify-between system-xs-medium text-text-tertiary">
              <span>{t(($) => $['agentDetail.access.remoteApiKeys.usageTipExampleLabel'])}</span>
              <CopyFeedback content={curlCommand} />
            </div>
            <pre className="mt-1 overflow-x-auto rounded-lg bg-components-input-bg-normal p-3 font-mono system-xs-regular wrap-break-word whitespace-pre-wrap text-text-secondary">
              {curlCommand}
            </pre>
          </div>
          <p className="system-xs-regular whitespace-pre-wrap text-text-tertiary">
            {t(($) => $['agentDetail.access.remoteApiKeys.usageTipNotes'])}
          </p>
        </div>
      </PopoverContent>
    </Popover>
  )
}
