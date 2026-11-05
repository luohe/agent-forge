'use client'

import type { BulkAuthorizeResult, BulkAuthorizeScopeKind } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  bulkRowKey,
  parseBulkLoginBindingError,
  useScopeBulkAuthorize,
} from '@/service/bulk-login-binding'

type BulkAuthorizeActionProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
  /**
   * 传入后与按钮组成「标题 + 右侧按钮」行,失败行列表在行下方占满整宽展开,
   * 避免列表挤进标题行的右侧窄列;不传则只渲染按钮。
   */
  heading?: React.ReactNode
}

/**
 * scope 级一键授权动作 (决策 12)。后端按 scope 从 eligibility 实时展开,行策略 =
 * 有 binding 沿用 / 新行 follow_cookie,因此没有选择表单也没有确认弹窗。
 *
 * 终端态:
 * - 全成功 → 成功 toast;
 * - 部分失败 (200 且 failed>0) → warning toast + 下方 inline 失败行列表(支持重试);
 * - 整轮错误 (400 invalid_param 空 scope / 网络错误等) → error toast 服务端 message。
 */
export function BulkAuthorizeAction({ appId, kind, heading }: BulkAuthorizeActionProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const scopeAuthorize = useScopeBulkAuthorize()
  const [partialResult, setPartialResult] = useState<BulkAuthorizeResult | null>(null)
  const isRunning = scopeAuthorize.isPending

  async function handleAuthorize() {
    setPartialResult(null)
    try {
      const result = await scopeAuthorize.mutateAsync({ appId, kind })
      if (result.summary.failed === 0) {
        toast.success(
          t(($) => $['agentDetail.access.scopeBulkAuthorize.success'], {
            count: result.summary.succeeded,
          }),
        )
        return
      }
      setPartialResult(result)
      toast.warning(
        t(($) => $['agentDetail.access.scopeBulkAuthorize.partial'], {
          success: result.summary.succeeded,
          fail: result.summary.failed,
        }),
      )
    } catch (error) {
      const parsed = await parseBulkLoginBindingError(error)
      toast.error(parsed?.message || t(($) => $['agentDetail.access.scopeBulkAuthorize.error']))
    }
  }

  const triggerButton = (
    <Button
      variant="secondary"
      size="medium"
      className="shrink-0 gap-1.5 px-3"
      disabled={isRunning}
      onClick={() => {
        void handleAuthorize()
      }}
    >
      <span
        aria-hidden
        className={
          isRunning ? 'i-ri-loader-4-line size-4 animate-spin' : 'i-ri-shield-check-line size-4'
        }
      />
      {t(($) => $['agentDetail.access.scopeBulkAuthorize.label'])}
    </Button>
  )

  return (
    <div className="flex flex-col gap-3">
      {heading ? (
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 system-sm-semibold text-text-primary">{heading}</div>
          {triggerButton}
        </div>
      ) : (
        triggerButton
      )}

      {partialResult && (
        <div className="w-full rounded-lg border border-divider-regular bg-components-panel-bg p-3">
          <div className="system-sm-semibold text-text-secondary">
            {t(($) => $['agentDetail.access.scopeBulkAuthorize.failureList.title'], {
              count: partialResult.summary.failed,
            })}
          </div>
          <ul className="mt-2 space-y-1">
            {partialResult.failed.map((row) => (
              <li key={bulkRowKey(row)} className="system-xs-regular text-text-tertiary">
                <span className="text-text-secondary">{row.tool_title}</span>
                {` · ${row.registered_domain} · ${row.reason_code}`}
                {row.message ? ` — ${row.message}` : ''}
              </li>
            ))}
          </ul>
          <div className="mt-2 flex justify-end">
            <Button
              variant="secondary"
              size="small"
              loading={isRunning}
              onClick={() => {
                void handleAuthorize()
              }}
            >
              {tCommon(($) => $['operation.retry'])}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
