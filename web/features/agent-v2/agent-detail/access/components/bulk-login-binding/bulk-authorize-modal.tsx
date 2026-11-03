'use client'

import type {
  BulkAuthorizeItem,
  BulkAuthorizePolicyChoice,
  BulkAuthorizeResult,
  BulkAuthorizeScopeType,
  BulkLoginBindingPolicy,
} from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import { Checkbox } from '@langgenius/dify-ui/checkbox'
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
  bulkRowKey,
  parseBulkLoginBindingError,
  useBulkAuthorizeLoginBindings,
} from '@/service/bulk-login-binding'
import { useOfflineLoginBindingEligibility } from '@/service/offline-login-bindings'
import { useTriggerLoginBindingEligibilityMany } from '@/service/trigger-login-bindings'
import { useAppTriggers } from '@/service/use-tools'

const MIN_CUSTOM_DAYS = 1
const MAX_CUSTOM_DAYS = 90
const DEFAULT_CUSTOM_DAYS = 30

/** 行内可授权单元 (scope × tool × registered_domain),两类 eligibility 行归一后的形状。 */
export type AuthorizableRow = {
  scope_type: BulkAuthorizeScopeType
  scope_id: string
  /** trigger 行的展示标题;service_api 恒 undefined。 */
  scopeTitle: string | undefined
  tool_id: string
  tool_title: string
  registered_domain: string
  declaration_type: 'forward' | 'exchange'
  cookie_natural_ttl_seconds: number | null
  currentBinding: BulkAuthorizePolicyChoice | null
}

/**
 * follow_cookie 置灰 ⇔ 「forward 且浏览器侧无法解析 Cookie 自然寿命」。
 * exchange 行乐观放开 (v2.1): 寿命只能在捕获时确定 —— 目标站给出 Expires 就用真值,
 * 未给出时后端按 1 天降级 (custom_days 行则以用户天数兜底),捕获失败不会让行失败。
 * 选中 follow_cookie 的 exchange 行以行内 caption 告知该降级语义。
 */
const canFollowCookie = (row: AuthorizableRow): boolean =>
  row.declaration_type === 'exchange' || row.cookie_natural_ttl_seconds != null

type BulkAuthorizeModalProps = {
  appId: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 提交成功(含部分失败)后回传聚合结果与行级策略选择(失败列表重试沿用)。 */
  onSubmitted: (
    result: BulkAuthorizeResult,
    policyChoices: ReadonlyMap<string, BulkAuthorizePolicyChoice>,
  ) => void
}

/**
 * 选择式一键授权弹窗 (app-bulk-login-binding v2, TRD 前端 §8;替代旧 ⚙ 配置 Modal)。
 *
 * - 聚合 service_api + 全部 trigger 的 eligibility (并行取数,复用既有 query key);
 * - 每行独立 checkbox + policy Radio + custom_days NumberField,初始值回源行 current_binding;
 * - 提交 `{items:[选中行 × 行内策略]}`;toast 摘要与失败明细列表沿用 v1。
 *
 * 「启用远程渠道」开关 2026-11-03 起按需求方要求暂时从弹窗隐藏 (远程通路未落地,
 * 占位开关先不暴露);`login-binding-bulk-config` 端点与 service hook 保留,
 * 恢复时从 git 历史取回开关块即可。
 *
 * 调用方按 open 条件渲染本组件 (closed → unmount),保证每次打开都是最新数据版本的初始表单;
 * 表单内部用 lazy useState 初始化,打开期间的后台 refetch 不清空用户已做的选择。
 */
export function BulkAuthorizeModal({
  appId,
  open,
  onOpenChange,
  onSubmitted,
}: BulkAuthorizeModalProps) {
  const { t } = useTranslation('agentV2')
  const serviceEligibility = useOfflineLoginBindingEligibility(appId, { enabled: open })
  const triggersQuery = useAppTriggers(appId, { enabled: open })
  const triggers = triggersQuery.data?.data ?? []
  const triggerEligibilities = useTriggerLoginBindingEligibilityMany(
    appId,
    triggers.map((trigger) => trigger.id),
    { enabled: open },
  )
  const ready =
    serviceEligibility.data !== undefined &&
    triggersQuery.data !== undefined &&
    triggerEligibilities.every((query) => query.data !== undefined)
  const loadFailed =
    serviceEligibility.isError ||
    triggersQuery.isError ||
    triggerEligibilities.some((query) => query.isError)

  // service_api 行排在前面,trigger 行按 useAppTriggers 的顺序拼接(后端返回即稳定序)。
  const rows: AuthorizableRow[] = ready
    ? [
        ...(serviceEligibility.data?.data ?? []).map((row) => ({
          scope_type: 'service_api' as const,
          scope_id: appId,
          scopeTitle: undefined,
          tool_id: row.tool_id,
          tool_title: row.tool_title,
          registered_domain: row.registered_domain,
          declaration_type: row.declaration_type,
          cookie_natural_ttl_seconds: row.cookie_natural_ttl_seconds,
          currentBinding: row.current_binding
            ? {
                user_expires_policy: row.current_binding.user_expires_policy,
                custom_days: row.current_binding.custom_days,
              }
            : null,
        })),
        ...triggers.flatMap((trigger, index) =>
          (triggerEligibilities[index]?.data?.data ?? []).map((row) => ({
            scope_type: 'trigger' as const,
            scope_id: trigger.id,
            scopeTitle: trigger.title,
            tool_id: row.tool_id,
            tool_title: row.tool_title,
            registered_domain: row.registered_domain,
            declaration_type: row.declaration_type,
            cookie_natural_ttl_seconds: row.cookie_natural_ttl_seconds,
            currentBinding: row.current_binding
              ? {
                  user_expires_policy: row.current_binding.user_expires_policy,
                  custom_days: row.current_binding.custom_days,
                }
              : null,
          })),
        ),
      ]
    : []

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex w-full max-w-[720px]! flex-col overflow-hidden px-8">
        <DialogCloseButton />
        <DialogTitle className="title-2xl-semi-bold text-text-primary">
          {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.title'])}
        </DialogTitle>
        <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
          {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.description'])}
        </DialogDescription>

        {loadFailed && (
          <div role="alert" className="mt-6 system-sm-regular text-text-destructive">
            {t(($) => $['agentDetail.access.actionUnavailable'])}
          </div>
        )}
        {ready && (
          <BulkAuthorizeForm
            appId={appId}
            rows={rows}
            onOpenChange={onOpenChange}
            onSubmitted={onSubmitted}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

type RowDraft = {
  selected: boolean
  policy: BulkLoginBindingPolicy
  customDays: number | null
}

/**
 * 初始值回源行 current_binding (TRD §8.2);follow_cookie 不可选时在初始化阶段收敛为
 * custom_days —— 与 capture-dialog 的防御性 auto-reset 等价,只是这里的可选性由静态
 * 行数据决定(不做逐行 preview),无需运行期 effect。
 */
function initialDraft(row: AuthorizableRow): RowDraft {
  const bindingDays =
    row.currentBinding?.user_expires_policy === 'custom_days'
      ? row.currentBinding.custom_days
      : null
  if (!canFollowCookie(row)) {
    return { selected: true, policy: 'custom_days', customDays: bindingDays ?? DEFAULT_CUSTOM_DAYS }
  }
  const policy = row.currentBinding?.user_expires_policy ?? 'follow_cookie'
  return {
    selected: true,
    policy,
    customDays: policy === 'custom_days' ? (bindingDays ?? DEFAULT_CUSTOM_DAYS) : null,
  }
}

const isValidDays = (days: number | null): boolean =>
  days != null && Number.isInteger(days) && days >= MIN_CUSTOM_DAYS && days <= MAX_CUSTOM_DAYS

type BulkAuthorizeFormProps = {
  appId: string
  rows: AuthorizableRow[]
  onOpenChange: (open: boolean) => void
  onSubmitted: BulkAuthorizeModalProps['onSubmitted']
}

function BulkAuthorizeForm({ appId, rows, onOpenChange, onSubmitted }: BulkAuthorizeFormProps) {
  const { t } = useTranslation('agentV2')
  const [drafts, setDrafts] = useState<Record<string, RowDraft>>(() =>
    Object.fromEntries(rows.map((row) => [bulkRowKey(row), initialDraft(row)])),
  )
  const [submitAttempted, setSubmitAttempted] = useState(false)
  const authorize = useBulkAuthorizeLoginBindings()

  // noUncheckedIndexedAccess:索引访问收敛到 draftFrom/draftOf 两个访问器,防御性回退 initialDraft。
  const draftFrom = (row: AuthorizableRow, source: Record<string, RowDraft>): RowDraft =>
    source[bulkRowKey(row)] ?? initialDraft(row)
  const draftOf = (row: AuthorizableRow): RowDraft => draftFrom(row, drafts)

  function patchDraft(row: AuthorizableRow, patch: Partial<RowDraft>) {
    setDrafts((prev) => ({
      ...prev,
      [bulkRowKey(row)]: { ...draftFrom(row, prev), ...patch },
    }))
  }

  const selectedRows = rows.filter((row) => draftOf(row).selected)
  const invalidSelectedRows = selectedRows.filter((row) => {
    const draft = draftOf(row)
    return draft.policy === 'custom_days' && !isValidDays(draft.customDays)
  })

  async function handleSubmit() {
    if (selectedRows.length === 0) return
    if (invalidSelectedRows.length > 0) {
      setSubmitAttempted(true)
      return
    }
    const items: BulkAuthorizeItem[] = selectedRows.map((row) => {
      const draft = draftOf(row)
      return {
        scope_type: row.scope_type,
        scope_id: row.scope_id,
        tool_id: row.tool_id,
        registered_domain: row.registered_domain,
        declaration_type: row.declaration_type,
        user_expires_policy: draft.policy,
        custom_days: draft.policy === 'custom_days' ? draft.customDays : null,
      }
    })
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
      onSubmitted(result, policyChoices)
      onOpenChange(false)
    } catch (error) {
      const parsed = await parseBulkLoginBindingError(error)
      if (parsed?.status === 403 || parsed?.code === 'forbidden') {
        toast.error(t(($) => $['agentDetail.access.bulkLoginBinding.result.forbidden']))
      } else {
        toast.error(parsed?.message ?? t(($) => $['agentDetail.access.actionUnavailable']))
      }
    }
  }

  const allSelected = rows.length > 0 && selectedRows.length === rows.length

  return (
    <>
      <div className="mt-4">
        <label className="flex cursor-pointer items-center gap-2 system-sm-semibold text-text-secondary">
          <Checkbox
            checked={allSelected}
            aria-label={t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.selectAll'])}
            onCheckedChange={(checked) => {
              const next = checked === true
              setDrafts((prev) =>
                Object.fromEntries(
                  rows.map((row) => [bulkRowKey(row), { ...draftFrom(row, prev), selected: next }]),
                ),
              )
            }}
          />
          {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.selectAll'])}
        </label>
      </div>

      <div className="mt-3 max-h-[360px] overflow-y-auto">
        {rows.length === 0 && (
          <div className="py-6 text-center system-sm-regular text-text-tertiary">
            {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.empty'])}
          </div>
        )}
        <ul className="space-y-2">
          {rows.map((row) => {
            const key = bulkRowKey(row)
            const draft = draftOf(row)
            const followCookieAvailable = canFollowCookie(row)
            const showDaysError =
              submitAttempted &&
              draft.selected &&
              draft.policy === 'custom_days' &&
              !isValidDays(draft.customDays)
            const scopeLabel =
              row.scope_type === 'trigger'
                ? `trigger: ${row.scopeTitle ?? 'trigger'}`
                : 'service_api'
            return (
              <li key={key} className="rounded-lg border border-divider-subtle px-3 py-2">
                <div className="flex items-center gap-2">
                  <Checkbox
                    checked={draft.selected}
                    aria-label={`${row.tool_title} · ${row.registered_domain}`}
                    onCheckedChange={(checked) => patchDraft(row, { selected: checked === true })}
                  />
                  <div className="min-w-0 flex-1 truncate system-sm-semibold text-text-primary">
                    {`[${scopeLabel}] ${row.tool_title} · ${row.registered_domain}`}
                  </div>
                </div>

                <div className="mt-2 flex flex-wrap items-center gap-x-6 gap-y-2 pl-7">
                  <RadioGroup<BulkLoginBindingPolicy>
                    className="gap-3"
                    value={draft.policy}
                    onValueChange={(policy) =>
                      patchDraft(row, {
                        policy,
                        customDays:
                          policy === 'custom_days'
                            ? (draft.customDays ?? DEFAULT_CUSTOM_DAYS)
                            : null,
                      })
                    }
                  >
                    <label
                      className="flex items-center gap-2 system-sm-regular text-text-primary"
                      title={
                        followCookieAvailable
                          ? undefined
                          : t(
                              ($) =>
                                $[
                                  'agentDetail.access.bulkLoginBinding.authorizeModal.followCookieUnavailable'
                                ],
                            )
                      }
                    >
                      <Radio value="follow_cookie" disabled={!followCookieAvailable} />
                      <span className={followCookieAvailable ? '' : 'text-text-quaternary'}>
                        {t(
                          ($) =>
                            $[
                              'agentDetail.access.bulkLoginBinding.authorizeModal.policyFollowCookie'
                            ],
                        )}
                      </span>
                    </label>
                    <label className="flex cursor-pointer items-center gap-2 system-sm-regular text-text-primary">
                      <Radio value="custom_days" />
                      {t(
                        ($) =>
                          $['agentDetail.access.bulkLoginBinding.authorizeModal.policyCustomDays'],
                      )}
                    </label>
                  </RadioGroup>

                  <NumberField
                    min={MIN_CUSTOM_DAYS}
                    max={MAX_CUSTOM_DAYS}
                    disabled={draft.policy !== 'custom_days'}
                    value={draft.customDays}
                    onValueChange={(value) => patchDraft(row, { customDays: value })}
                  >
                    <NumberFieldGroup
                      size="large"
                      className="w-28"
                      data-invalid={showDaysError ? '' : undefined}
                    >
                      <NumberFieldInput
                        aria-label={`${t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.policyCustomDays'])} — ${row.tool_title}`}
                      />
                    </NumberFieldGroup>
                  </NumberField>
                </div>
                {!followCookieAvailable && (
                  <div className="mt-1 pl-7 system-xs-regular text-text-tertiary">
                    {t(
                      ($) =>
                        $[
                          'agentDetail.access.bulkLoginBinding.authorizeModal.followCookieUnavailable'
                        ],
                    )}
                  </div>
                )}
                {followCookieAvailable &&
                  draft.policy === 'follow_cookie' &&
                  row.declaration_type === 'exchange' && (
                    <div className="mt-1 pl-7 system-xs-regular text-text-tertiary">
                      {t(
                        ($) =>
                          $[
                            'agentDetail.access.bulkLoginBinding.authorizeModal.followCookieDegradedHint'
                          ],
                      )}
                    </div>
                  )}
                {showDaysError && (
                  <div role="alert" className="mt-1 pl-7 system-xs-regular text-text-destructive">
                    {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.invalidDays'])}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      </div>

      <div className="mt-6 flex justify-end gap-2">
        <Button variant="secondary" size="medium" onClick={() => onOpenChange(false)}>
          {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.cancel'])}
        </Button>
        <Button
          variant="primary"
          size="medium"
          loading={authorize.isPending}
          disabled={selectedRows.length === 0}
          onClick={() => {
            void handleSubmit()
          }}
        >
          {t(($) => $['agentDetail.access.bulkLoginBinding.authorizeModal.submit'], {
            count: selectedRows.length,
          })}
        </Button>
      </div>
    </>
  )
}
