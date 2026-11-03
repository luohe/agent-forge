'use client'

import { Button } from '@langgenius/dify-ui/button'
import { useTranslation } from 'react-i18next'

type BulkAuthorizeButtonProps = {
  /** 打开选择式授权弹窗 (v2:行选择与行级策略都在弹窗内完成)。 */
  onOpenAuthorize: () => void
}

/**
 * 「一键授权所有登录态」主按钮 (app-bulk-login-binding v2, TRD 前端 §8.1)。
 *
 * 纯入口:点击只打开授权弹窗,不发请求;弹窗内聚合 eligibility、配置行级策略并提交。
 * RBAC 零前端控制 (M6 修订),后端 CREDENTIAL_CREATE 是唯一权威边界。
 */
export function BulkAuthorizeButton({ onOpenAuthorize }: BulkAuthorizeButtonProps) {
  const { t } = useTranslation('agentV2')
  return (
    <Button variant="primary" size="medium" className="gap-1.5 px-3" onClick={onOpenAuthorize}>
      <span aria-hidden className="i-ri-key-line size-4" />
      {t(($) => $['agentDetail.access.bulkLoginBinding.button.label'])}
    </Button>
  )
}
