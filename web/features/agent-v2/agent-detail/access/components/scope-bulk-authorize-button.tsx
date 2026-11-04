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

type ScopeBulkAuthorizeButtonProps = {
  appId: string
  kind: BulkAuthorizeScopeKind
}

/**
 * v3.5 (决策 12): scope 级一键授权 — 点击即发、无确认弹窗、无 selections 表单。
 *
 * 后端按 scope 从 eligibility 实时展开,行策略 = 有 binding 沿用 / 新行 follow_cookie。
 * 终端态:
 * - 全成功 → 成功 toast;
 * - 部分失败 (200 且 failed>0) → warning toast + 按钮下方 inline 失败行列表(支持重试);
 * - 整轮错误 (400 invalid_param 空 scope / 网络错误等) → error toast 服务端 message。
 */
export function ScopeBulkAuthorizeButton({ appId, kind }: ScopeBulkAuthorizeButtonProps) {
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

  return (
    <>
      <Button
        variant="secondary"
        size="medium"
        className="gap-1.5 px-3"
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

      {partialResult && (
        <div className="w-full rounded-lg border border-divider-subtle bg-components-panel-bg p-3">
          <div className="system-xs-semibold text-text-secondary">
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
    </>
  )
}
