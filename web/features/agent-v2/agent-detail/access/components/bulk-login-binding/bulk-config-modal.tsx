'use client'

import type { BulkLoginBindingConfig, BulkLoginBindingPolicy } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { NumberField, NumberFieldGroup, NumberFieldInput } from '@langgenius/dify-ui/number-field'
import { Radio, RadioGroup } from '@langgenius/dify-ui/radio'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  parseBulkLoginBindingError,
  useBulkLoginBindingConfig,
  useUpsertBulkLoginBindingConfig,
} from '@/service/bulk-login-binding'

const MIN_CUSTOM_DAYS = 1
const MAX_CUSTOM_DAYS = 90

type BulkConfigModalProps = {
  appId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * ⚙ 一键授权配置 Modal (结构平移 `AgentApiKeyModal`:dialog + form + submit + toast)。
 *
 * 分层:外层负责查询装载,表单 `BulkConfigForm` 以 key remount 按数据版本重置
 * (lazy useState 初始化,避免 effect/render 期同步 setState —— lint 双禁);
 * 404 `bulk_config_not_found` 由 service 层归一为 null → 空白默认表单 (follow_cookie)。
 */
export function BulkConfigModal({ appId, open, onOpenChange }: BulkConfigModalProps) {
  const { t } = useTranslation('agentV2')
  const configQuery = useBulkLoginBindingConfig(appId, { enabled: open })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-full max-w-[480px]! overflow-hidden px-8">
        <DialogCloseButton />
        <DialogTitle className="title-2xl-semi-bold text-text-primary">
          {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.title'])}
        </DialogTitle>
        <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
          {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.noteScope'])}
        </DialogDescription>

        {configQuery.data !== undefined && (
          <BulkConfigForm
            key={configFormKey(configQuery.data)}
            appId={appId}
            initialConfig={configQuery.data}
            onOpenChange={onOpenChange}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

/** 保存 refetch 后 updated_at 变化 → key 变化 → 表单按最新持久化值 reset。 */
function configFormKey(config: BulkLoginBindingConfig | null): string {
  return config === null ? 'blank' : `${config.id}:${config.updated_at ?? ''}`
}

type BulkConfigFormProps = {
  appId: string
  /** null = 未配置,空白默认表单。 */
  initialConfig: BulkLoginBindingConfig | null
  onOpenChange: (open: boolean) => void
}

/**
 * 表单字段 (B1 修订,二选一,与后端 `UserExpiresPolicy` 对齐):
 * - `policy` RadioGroup:`follow_cookie | custom_days`;
 * - `custom_days` NumberField:policy=custom_days 时必填 (1..90),否则禁用并清空
 *   (前端 inline 校验 + 自动清空,与后端 Pydantic `model_validator` 同规则);
 * - `enabled_remote` 只读 note (ADR 决策 7,一期不开放编辑)。
 */
function BulkConfigForm({ appId, initialConfig, onOpenChange }: BulkConfigFormProps) {
  const { t } = useTranslation('agentV2')
  const upsertMutation = useUpsertBulkLoginBindingConfig()
  const [policy, setPolicy] = useState<BulkLoginBindingPolicy>(
    () => initialConfig?.default_expires_policy ?? 'follow_cookie',
  )
  const [customDays, setCustomDays] = useState<number | null>(() =>
    initialConfig?.default_expires_policy === 'custom_days'
      ? (initialConfig.custom_days ?? null)
      : null,
  )
  const [showDaysError, setShowDaysError] = useState(false)

  function handlePolicyChange(nextPolicy: BulkLoginBindingPolicy) {
    setPolicy(nextPolicy)
    if (nextPolicy !== 'custom_days') {
      // 自动清空 —— policy 非 custom_days 时提交 payload 必须不含 custom_days
      setCustomDays(null)
      setShowDaysError(false)
    }
  }

  const daysValid =
    customDays != null &&
    Number.isInteger(customDays) &&
    customDays >= MIN_CUSTOM_DAYS &&
    customDays <= MAX_CUSTOM_DAYS

  async function handleSave() {
    if (policy === 'custom_days' && !daysValid) {
      setShowDaysError(true)
      return
    }
    try {
      await upsertMutation.mutateAsync({
        appId,
        payload: {
          default_expires_policy: policy,
          custom_days: policy === 'custom_days' ? customDays : null,
        },
      })
      toast.success(t(($) => $['agentDetail.access.bulkLoginBinding.configModal.saved']))
      onOpenChange(false)
    } catch (error) {
      const parsed = await parseBulkLoginBindingError(error)
      toast.error(parsed?.message ?? t(($) => $['agentDetail.access.actionUnavailable']))
    }
  }

  return (
    <>
      <div className="mt-4 space-y-4">
        <div>
          <div className="system-sm-semibold text-text-secondary">
            {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.policyLabel'])}
          </div>
          <RadioGroup<BulkLoginBindingPolicy>
            className="mt-2 gap-3"
            value={policy}
            onValueChange={handlePolicyChange}
          >
            <label className="flex cursor-pointer items-center gap-2 system-sm-regular text-text-primary">
              <Radio value="follow_cookie" />
              {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.policyFollowCookie'])}
            </label>
            <label className="flex cursor-pointer items-center gap-2 system-sm-regular text-text-primary">
              <Radio value="custom_days" />
              {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.policyCustomDays'])}
            </label>
          </RadioGroup>
        </div>

        <div>
          <div className="system-sm-semibold text-text-secondary">
            {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.customDaysLabel'])}
          </div>
          <NumberField
            className="mt-2"
            min={MIN_CUSTOM_DAYS}
            max={MAX_CUSTOM_DAYS}
            disabled={policy !== 'custom_days'}
            value={customDays}
            onValueChange={(value) => {
              setCustomDays(value)
              setShowDaysError(false)
            }}
          >
            <NumberFieldGroup
              size="large"
              className="w-36"
              data-invalid={showDaysError ? '' : undefined}
            >
              <NumberFieldInput
                aria-label={t(
                  ($) => $['agentDetail.access.bulkLoginBinding.configModal.customDaysLabel'],
                )}
                placeholder={t(
                  ($) => $['agentDetail.access.bulkLoginBinding.configModal.customDaysPlaceholder'],
                )}
              />
            </NumberFieldGroup>
          </NumberField>
          {showDaysError && (
            <div role="alert" className="mt-1 system-xs-regular text-text-destructive">
              {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.invalidCustomDays'])}
            </div>
          )}
        </div>

        <div className="rounded-lg bg-components-panel-on-panel-item-bg px-3 py-2 system-xs-regular text-text-tertiary">
          <p>{t(($) => $['agentDetail.access.bulkLoginBinding.configModal.noteActiveReplace'])}</p>
          <p className="mt-1 inline-flex items-center gap-1 rounded border border-divider-subtle px-1.5 py-0.5">
            <span aria-hidden className="i-ri-lock-line size-3" />
            {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.noteRemoteDisabled'])}
          </p>
        </div>
      </div>

      <div className="mt-6 flex justify-end gap-2">
        <Button variant="secondary" size="medium" onClick={() => onOpenChange(false)}>
          {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.cancel'])}
        </Button>
        <Button
          variant="primary"
          size="medium"
          loading={upsertMutation.isPending}
          onClick={() => {
            void handleSave()
          }}
        >
          {t(($) => $['agentDetail.access.bulkLoginBinding.configModal.save'])}
        </Button>
      </div>
    </>
  )
}
