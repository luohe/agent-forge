'use client'

import type { BulkAuthorizeResult, BulkAuthorizeRowFailure } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { toast } from '@langgenius/dify-ui/toast'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useBulkLoginBindingConfig } from '@/service/bulk-login-binding'
import {
  parseOfflineLoginBindingError,
  useConfirmOfflineLoginBinding,
  useOfflineLoginBindingEligibility,
  usePreviewOfflineLoginBinding,
} from '@/service/offline-login-bindings'
import {
  useConfirmTriggerLoginBinding,
  usePreviewTriggerLoginBinding,
  useTriggerLoginBindingEligibility,
} from '@/service/trigger-login-bindings'
import { useAppTriggers } from '@/service/use-tools'

type BulkResultSummaryProps = {
  appId: string
  /** POST bulk-authorize 的聚合结果;null 表示尚未跑过,弹窗不渲染. */
  result: BulkAuthorizeResult | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * 一键授权完成后的失败明细列表 (前端 TRD §4)。
 *
 * 分层:外层负责查询与门控,内层 `FailureListContent` 通过 key remount 保存每次运行的
 * 行快照 (lazy useState 初始化,避免 effect/render 期同步 setState —— lint 双禁)。
 * 调用方应在 result 变化时传递不同的 key。
 */
export function BulkResultSummary({ appId, result, open, onOpenChange }: BulkResultSummaryProps) {
  const triggersQuery = useAppTriggers(appId, { enabled: open })
  // 重试过期策略沿用已保存配置;bulk 能跑说明配置已存在,缓存通常已热。
  const configQuery = useBulkLoginBindingConfig(appId, { enabled: open })

  if (!result) return null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex w-full max-w-[640px]! flex-col overflow-hidden px-8">
        <DialogCloseButton />
        <FailureListHeader result={result} />
        <FailureListContent
          rows={result.failed}
          appId={appId}
          triggerTitleById={
            new Map((triggersQuery.data?.data ?? []).map((trigger) => [trigger.id, trigger.title]))
          }
          retryPolicy={configQuery.data?.default_expires_policy ?? 'follow_cookie'}
          retryCustomDays={configQuery.data?.custom_days ?? null}
          onOpenChange={onOpenChange}
        />
      </DialogContent>
    </Dialog>
  )
}

function FailureListHeader({ result }: { result: BulkAuthorizeResult }) {
  const { t } = useTranslation('agentV2')
  return (
    <>
      <DialogTitle className="title-2xl-semi-bold text-text-primary">
        {t(($) => $['agentDetail.access.bulkLoginBinding.failureList.title'], {
          success: result.summary.succeeded,
          fail: result.summary.failed,
        })}
      </DialogTitle>
      <DialogDescription className="sr-only">
        {t(($) => $['agentDetail.access.bulkLoginBinding.failureList.title'], {
          success: result.summary.succeeded,
          fail: result.summary.failed,
        })}
      </DialogDescription>
    </>
  )
}

type FailureListContentProps = {
  appId: string
  rows: BulkAuthorizeRowFailure[]
  triggerTitleById: Map<string, string>
  retryPolicy: 'follow_cookie' | 'custom_days'
  retryCustomDays: number | null
  onOpenChange: (open: boolean) => void
}

/**
 * 失败明细内容 (一次运行的本地快照):
 * - 每行 [重试] 复用既有单行授权 hooks (preview → confirm,PRD §8),成功后把行从列表
 *   移除,清空时自动关闭;
 * - 重试 payload 的 `declaration_type` 不在 bulk 响应里,来自对应 scope 的 eligibility
 *   查询缓存(按 tool_id + registered_domain 匹配);查不到时重试按钮禁用;
 * - 重试的过期策略沿用已保存的 bulk 配置(配置 Modal 管理的同一份)。
 */
function FailureListContent({
  appId,
  rows,
  triggerTitleById,
  retryPolicy,
  retryCustomDays,
  onOpenChange,
}: FailureListContentProps) {
  const { t } = useTranslation('agentV2')
  const [remaining, setRemaining] = useState<BulkAuthorizeRowFailure[]>(rows)

  // 全部重试成功 → 自动关闭(仅当确实有失败列表时触发)。
  useEffect(() => {
    if (rows.length > 0 && remaining.length === 0) {
      onOpenChange(false)
    }
  }, [rows, remaining, onOpenChange])

  function removeRow(target: BulkAuthorizeRowFailure) {
    setRemaining((prev) => prev.filter((row) => rowKey(row) !== rowKey(target)))
  }

  return (
    <>
      <div className="mt-4 max-h-[320px] overflow-y-auto">
        <ul className="space-y-2">
          {remaining.map((row) => (
            <FailureRow
              key={rowKey(row)}
              appId={appId}
              row={row}
              scopeTitle={
                row.scope_type === 'trigger' ? triggerTitleById.get(row.scope_id) : undefined
              }
              retryPolicy={retryPolicy}
              retryCustomDays={retryCustomDays}
              onRetried={() => removeRow(row)}
            />
          ))}
        </ul>
      </div>

      <div className="mt-6 flex justify-end">
        <Button variant="secondary" size="medium" onClick={() => onOpenChange(false)}>
          {t(($) => $['agentDetail.access.bulkLoginBinding.failureList.close'])}
        </Button>
      </div>
    </>
  )
}

function rowKey(row: BulkAuthorizeRowFailure) {
  return `${row.scope_type}:${row.scope_id}:${row.tool_id}:${row.registered_domain}`
}

/** 后端 MissingCookieError 消息形态固定为 `missing cookie: <name>`,取 cookie 名做插值。 */
function extractCookieName(message: string): string {
  const match = /^missing cookie: (.+)$/.exec(message)
  return match?.[1] ?? message
}

const REASON_KEY: Record<string, string> = {
  missing_cookie: 'agentDetail.access.bulkLoginBinding.failureList.reasonMissingCookie',
  target_rejected: 'agentDetail.access.bulkLoginBinding.failureList.reasonTargetRejected',
  target_unreachable: 'agentDetail.access.bulkLoginBinding.failureList.reasonTargetUnreachable',
  ssrf_blocked: 'agentDetail.access.bulkLoginBinding.failureList.reasonSsrfBlocked',
  internal_error: 'agentDetail.access.bulkLoginBinding.failureList.reasonInternalError',
}

type FailureRowProps = {
  appId: string
  row: BulkAuthorizeRowFailure
  /** trigger 行的 scope 标题(取不到时退化为 `trigger`);service_api 行忽略. */
  scopeTitle: string | undefined
  retryPolicy: 'follow_cookie' | 'custom_days'
  retryCustomDays: number | null
  onRetried: () => void
}

function FailureRow({
  appId,
  row,
  scopeTitle,
  retryPolicy,
  retryCustomDays,
  onRetried,
}: FailureRowProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const isTrigger = row.scope_type === 'trigger'
  // eligibility 查询同时承担两件事:badge 数据源(既有)与重试 payload 的 declaration_type 来源。
  const serviceApiEligibility = useOfflineLoginBindingEligibility(isTrigger ? undefined : appId)
  const triggerEligibility = useTriggerLoginBindingEligibility(
    isTrigger ? appId : undefined,
    isTrigger ? row.scope_id : undefined,
  )
  // 两类 eligibility 行在 (tool_id, registered_domain, declaration_type) 上结构同形;声明
  // 一个结构子类型避免 union 数组上 find 的重载候选冲突。
  const eligibilityRows = (
    isTrigger ? triggerEligibility.data?.data : serviceApiEligibility.data?.data
  ) as
    | { tool_id: string; registered_domain: string; declaration_type: 'forward' | 'exchange' }[]
    | undefined
  const declarationType = eligibilityRows?.find(
    (item) => item.tool_id === row.tool_id && item.registered_domain === row.registered_domain,
  )?.declaration_type

  const previewServiceApi = usePreviewOfflineLoginBinding()
  const confirmServiceApi = useConfirmOfflineLoginBinding()
  const previewTrigger = usePreviewTriggerLoginBinding()
  const confirmTrigger = useConfirmTriggerLoginBinding()
  const [retrying, setRetrying] = useState(false)

  const scopeLabel = isTrigger ? `trigger: ${scopeTitle ?? 'trigger'}` : 'service_api'
  // 未知 reason_code 与 internal_error 同兜底,附后端原始 message (与 i18n {{message}} 插值对齐)。
  const reasonKey = (REASON_KEY[row.reason_code] ??
    REASON_KEY.internal_error) as 'agentDetail.access.bulkLoginBinding.failureList.reasonMissingCookie'
  const reasonInterpolation: Record<string, string> =
    row.reason_code === 'missing_cookie'
      ? { cookie: extractCookieName(row.message) }
      : { message: row.message }

  async function handleRetry() {
    if (!declarationType) return
    setRetrying(true)
    try {
      const previewPayload = {
        tool_id: row.tool_id,
        declaration_type: declarationType,
        registered_domain: row.registered_domain,
      }
      const confirmBase = {
        user_expires_policy: retryPolicy,
        custom_days: retryPolicy === 'custom_days' ? retryCustomDays : null,
      }
      if (isTrigger) {
        const preview = await previewTrigger.mutateAsync({
          appId,
          triggerId: row.scope_id,
          payload: previewPayload,
        })
        await confirmTrigger.mutateAsync({
          appId,
          triggerId: row.scope_id,
          payload: { preview_token: preview.preview_token, ...confirmBase },
        })
      } else {
        const preview = await previewServiceApi.mutateAsync({ appId, payload: previewPayload })
        await confirmServiceApi.mutateAsync({
          appId,
          payload: { preview_token: preview.preview_token, ...confirmBase },
        })
      }
      toast.success(tCommon(($) => $['actionMsg.modifiedSuccessfully']))
      onRetried()
    } catch (error) {
      const parsed = await parseOfflineLoginBindingError(error)
      toast.error(parsed?.message ?? tCommon(($) => $['actionMsg.modifiedUnsuccessfully']))
    } finally {
      setRetrying(false)
    }
  }

  return (
    <li className="flex items-center justify-between gap-3 rounded-lg border border-divider-subtle px-3 py-2">
      <div className="min-w-0">
        <div className="truncate system-sm-semibold text-text-primary">
          {`[${scopeLabel}] ${row.tool_title} · ${row.registered_domain}`}
        </div>
        <div className="mt-0.5 system-xs-regular text-text-tertiary">
          {t(($) => $[reasonKey], reasonInterpolation)}
        </div>
      </div>
      <Button
        variant="secondary"
        size="small"
        className="shrink-0"
        loading={retrying}
        disabled={!declarationType}
        onClick={() => {
          void handleRetry()
        }}
      >
        {t(($) => $['agentDetail.access.bulkLoginBinding.failureList.retry'])}
      </Button>
    </li>
  )
}
