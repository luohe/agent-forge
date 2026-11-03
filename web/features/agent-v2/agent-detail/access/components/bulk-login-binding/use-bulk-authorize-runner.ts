'use client'

import type {
  BulkAuthorizeItem,
  BulkAuthorizePolicyChoice,
  BulkAuthorizeResult,
} from '@/service/bulk-login-binding'
import { toast } from '@langgenius/dify-ui/toast'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import {
  bulkRowKey,
  parseBulkLoginBindingError,
  useBulkAuthorizeLoginBindings,
} from '@/service/bulk-login-binding'

export type BulkAuthorizeRunOutcome = {
  result: BulkAuthorizeResult
  policyChoices: ReadonlyMap<string, BulkAuthorizePolicyChoice>
}

/**
 * bulk-authorize 提交执行器 (v2.2 抽出共享): 设置弹窗提交与主按钮直接执行走同一条
 * POST 路径,toast 摘要 / 403 翻译 / policyChoices 聚合只维护一份。
 *
 * - 成功(含部分失败)→ 返回 result + policyChoices,由调用方 decide 后续(弹窗关闭并
 *   落行级设置/入口区展示失败明细);
 * - 整体失败(403 / 参数错误)→ toast 后返回 null,调用方继续当前 UI 状态。
 */
export function useBulkAuthorizeRunner(appId: string) {
  const { t } = useTranslation('agentV2')
  const authorize = useBulkAuthorizeLoginBindings()

  const run = useCallback(
    async (items: BulkAuthorizeItem[]): Promise<BulkAuthorizeRunOutcome | null> => {
      try {
        const result = await authorize.mutateAsync({ appId, items })
        const { succeeded, failed } = result.summary
        if (failed === 0) {
          toast.success(
            t(($) => $['agentDetail.access.bulkLoginBinding.result.success'], { count: succeeded }),
          )
        } else if (succeeded > 0) {
          toast.warning(
            t(($) => $['agentDetail.access.bulkLoginBinding.result.partial'], {
              success: succeeded,
              fail: failed,
            }),
          )
        } else {
          toast.error(t(($) => $['agentDetail.access.bulkLoginBinding.result.allFailed']))
        }
        const policyChoices: ReadonlyMap<string, BulkAuthorizePolicyChoice> = new Map(
          items.map((item) => [
            bulkRowKey(item),
            {
              user_expires_policy: item.user_expires_policy,
              custom_days: item.custom_days ?? null,
            },
          ]),
        )
        return { result, policyChoices }
      } catch (error) {
        const parsed = await parseBulkLoginBindingError(error)
        if (parsed?.status === 403 || parsed?.code === 'forbidden') {
          toast.error(t(($) => $['agentDetail.access.bulkLoginBinding.result.forbidden']))
        } else {
          toast.error(parsed?.message ?? t(($) => $['agentDetail.access.actionUnavailable']))
        }
        return null
      }
    },
    [authorize, appId, t],
  )

  return { run, isPending: authorize.isPending }
}
