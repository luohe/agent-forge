'use client'

import type { AuthorizableRow, RowDraft } from './authorizable-rows'
import type {
  BulkAuthorizePolicyChoice,
  BulkAuthorizeResult,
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
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { bulkRowKey } from '@/service/bulk-login-binding'
import {
  canFollowCookie,
  DEFAULT_CUSTOM_DAYS,
  draftedRowsFor,
  initialDraft,
  isValidDays,
  MAX_CUSTOM_DAYS,
  MIN_CUSTOM_DAYS,
  resolveRowDraft,
  rowItemsOf,
  useAuthorizableRows,
} from './authorizable-rows'
import { useBulkAuthorizeSettings, useSaveBulkAuthorizeSettings } from './settings-store'
import { useBulkAuthorizeRunner } from './use-bulk-authorize-runner'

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
 * 选择式一键授权弹窗 (app-bulk-login-binding v2, TRD 前端 §8;v2.2 起同时承担 ⚙ 设置入口)。
 *
 * - 聚合 service_api + 全部 trigger 的 eligibility (并行取数,复用既有 query key);
 * - 每行独立 checkbox + policy Radio + custom_days NumberField,初始值 = 行级设置
 *   (v2.2 localStorage, settings-store) 与行 current_binding 的合并 (resolveRowDraft);
 * - 提交 `{items:[选中行 × 行内策略]}`;提交成功(含部分失败)把整数行草稿落 localStorage,
 *   主按钮下次直接按设置执行 (ADR 决策 11);toast 摘要与失败明细列表沿用 v1。
 *
 * 「启用远程渠道」开关 2026-11-03 起按需求方要求暂时从弹窗隐藏 (远程通路未落地,
 * 占位开关先不暴露);`login-binding-bulk-config` 端点与 service hook 保留,
 * 恢复时从 git 历史取回开关块即可。
 *
 * 调用方按 open 条件渲染本组件 (closed → unmount),保证每次打开都重新读一次 localStorage
 * 与最新数据初始化表单;打开到提交期间的 background refetch 不清空用户已做的选择。
 */
export function BulkAuthorizeModal({
  appId,
  open,
  onOpenChange,
  onSubmitted,
}: BulkAuthorizeModalProps) {
  const { t } = useTranslation('agentV2')
  const { rows, ready, loadFailed } = useAuthorizableRows(appId, { enabled: open })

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

type BulkAuthorizeFormProps = {
  appId: string
  rows: AuthorizableRow[]
  onOpenChange: (open: boolean) => void
  onSubmitted: BulkAuthorizeModalProps['onSubmitted']
}

function BulkAuthorizeForm({ appId, rows, onOpenChange, onSubmitted }: BulkAuthorizeFormProps) {
  const { t } = useTranslation('agentV2')
  // v2.2 初始化: 有行级设置以设置为准 (selected 与策略含上次显式编辑),无设置行回源 binding。
  const initialSettings = useBulkAuthorizeSettings(appId)
  const [drafts, setDrafts] = useState<Record<string, RowDraft>>(() =>
    Object.fromEntries(
      rows.map((row) => [
        bulkRowKey(row),
        resolveRowDraft(row, initialSettings?.get(bulkRowKey(row))),
      ]),
    ),
  )
  const [submitAttempted, setSubmitAttempted] = useState(false)
  const runner = useBulkAuthorizeRunner(appId)
  const saveSettings = useSaveBulkAuthorizeSettings()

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
    const items = rowItemsOf(draftedRowsFor(selectedRows, draftOf))
    const outcome = await runner.run(items)
    if (!outcome) return
    // 提交成功(含部分失败)即视为"设置已确认":全量行草稿(含去勾项)落 localStorage,
    // 主按钮下次按此设置直接执行。
    saveSettings(
      appId,
      new Map(
        rows.map((row) => {
          const draft = draftOf(row)
          return [
            bulkRowKey(row),
            {
              selected: draft.selected,
              policy: draft.policy,
              customDays: draft.customDays,
            },
          ] as const
        }),
      ),
    )
    onSubmitted(outcome.result, outcome.policyChoices)
    onOpenChange(false)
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
          loading={runner.isPending}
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
