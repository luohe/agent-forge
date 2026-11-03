'use client'

import type { BulkAuthorizeResult } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import { toast } from '@langgenius/dify-ui/toast'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import { useTranslation } from 'react-i18next'
import {
  parseBulkLoginBindingError,
  useBulkAuthorizeLoginBindings,
  useBulkLoginBindingConfig,
} from '@/service/bulk-login-binding'

type BulkAuthorizeButtonProps = {
  appId: string
  /** wire code `bulk_config_missing` (404): 首次未配置,先开配置 Modal (PRD US-2/US-3). */
  onNeedsConfig: () => void
  /** POST 200 (含部分失败) 后的聚合结果;调用方据此决定是否弹失败明细列表. */
  onResult: (result: BulkAuthorizeResult) => void
}

/**
 * 「一键授权所有登录态」主按钮 (app-bulk-login-binding 前端 TRD §2)。
 *
 * 纯触发:直接 POST 空 body,不做 GET 预检——后端 404 `bulk_config_missing` 时转交配置
 * Modal,400 `bulk_disabled` / 403 只 toast。RBAC 零前端控制 (M6 修订),后端
 * CREDENTIAL_CREATE 是唯一权威边界。
 */
export function BulkAuthorizeButton({ appId, onNeedsConfig, onResult }: BulkAuthorizeButtonProps) {
  const { t } = useTranslation('agentV2')
  const authorizeMutation = useBulkAuthorizeLoginBindings()

  async function handleClick() {
    try {
      const result = await authorizeMutation.mutateAsync({ appId })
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
      onResult(result)
    } catch (error) {
      const parsed = await parseBulkLoginBindingError(error)
      if (parsed?.code === 'bulk_config_missing') {
        toast.error(t(($) => $['agentDetail.access.bulkLoginBinding.result.needConfig']))
        onNeedsConfig()
      } else if (parsed?.code === 'bulk_disabled') {
        toast.error(t(($) => $['agentDetail.access.bulkLoginBinding.result.disabled']))
      } else if (parsed?.status === 403 || parsed?.code === 'forbidden') {
        toast.error(t(($) => $['agentDetail.access.bulkLoginBinding.result.forbidden']))
      } else {
        toast.error(parsed?.message ?? t(($) => $['agentDetail.access.actionUnavailable']))
      }
    }
  }

  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            variant="primary"
            size="medium"
            className="gap-1.5 px-3"
            loading={authorizeMutation.isPending}
            disabled={authorizeMutation.isPending}
            onClick={() => {
              void handleClick()
            }}
          >
            <span aria-hidden className="i-ri-key-line size-4" />
            {t(($) => $['agentDetail.access.bulkLoginBinding.button.label'])}
          </Button>
        }
      />
      <TooltipContent>
        <BulkAuthorizeTooltipText appId={appId} />
      </TooltipContent>
    </Tooltip>
  )
}

/** hoist 到独立子组件:Tooltip 内容仅在 hover 打开时渲染,配置查询此时才发起. */
function BulkAuthorizeTooltipText({ appId }: { appId: string }) {
  const { t } = useTranslation('agentV2')
  const configQuery = useBulkLoginBindingConfig(appId)
  const config = configQuery.data
  if (!config) {
    return <>{t(($) => $['agentDetail.access.bulkLoginBinding.button.tooltipUnconfigured'])}</>
  }
  // 天数与文案拼在一起:数字 locale 中性,分隔符用 ·。
  const policyText =
    config.default_expires_policy === 'custom_days'
      ? `${t(($) => $['agentDetail.access.bulkLoginBinding.configModal.policyCustomDays'])}${config.custom_days != null ? ` · ${config.custom_days}` : ''}`
      : t(($) => $['agentDetail.access.bulkLoginBinding.configModal.policyFollowCookie'])
  return (
    <>
      {t(($) => $['agentDetail.access.bulkLoginBinding.button.tooltipConfigured'], {
        policy: policyText,
      })}
    </>
  )
}
