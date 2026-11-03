'use client'

import type { BulkAuthorizePolicyChoice, BulkAuthorizeResult } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { bulkRowKey } from '@/service/bulk-login-binding'
import { draftedRowsFor, isValidDays, rowItemsOf, useAuthorizableRows } from './authorizable-rows'
import { useBulkAuthorizeSettings } from './settings-store'
import { useBulkAuthorizeRunner } from './use-bulk-authorize-runner'

type BulkAuthorizeButtonProps = {
  appId: string
  /** 打开设置弹窗(v2.2:行选择与行级策略只在弹窗内修改;主按钮直接按已保存设置执行)。 */
  onOpenSettings: () => void
  /** 提交成功(含部分失败)后回传聚合结果与行级策略选择(失败明细列表沿用)。 */
  onSubmitted: (
    result: BulkAuthorizeResult,
    policyChoices: ReadonlyMap<string, BulkAuthorizePolicyChoice>,
  ) => void
}

/**
 * 一键授权主按钮 + 左侧 ⚙ 设置入口 (v2.2, ADR 决策 11)。
 *
 * - ⚙:始终打开设置弹窗,行勾选 / 行级策略在这里改并随提交落 localStorage;
 * - 主按钮:有可用行级设置即按设置直接 POST,不再弹窗。eligibility 查询仍在途时
 *   先挂起本次执行(按钮 loading),查询就绪后自动跑;取数失败才回退弹窗。
 *   行级设置是纯客户端便利态 (settings-store.ts),丢失仅退化为重开弹窗,不影响
 *   权威性(权威策略仍在各 binding 行上)。
 *
 * "无设置/全部去勾/天数非法/取数失败"均不允许发 POST —— 这些情况打开设置弹窗让
 * 用户显式选择,避免静默跑一个用户没看过的行集合。
 */
export function BulkAuthorizeButton({
  appId,
  onOpenSettings,
  onSubmitted,
}: BulkAuthorizeButtonProps) {
  const { t } = useTranslation('agentV2')
  const settings = useBulkAuthorizeSettings(appId)
  const { rows, ready, loadFailed } = useAuthorizableRows(appId, { enabled: true })
  const runner = useBulkAuthorizeRunner(appId)
  /** 点击时 eligibility 仍在途 → 挂起本次执行,等查询命中后自动跑(修首击竞态)。 */
  const [pendingRun, setPendingRun] = useState(false)

  /**
   * 按已保存设置执行授权。自身负责清挂起态:两个触发点(直接点击、就绪 effect)都视作
   * 对一次异步意图的清算,统一走此入口,不在 effect 里同步写状态(set-state-in-effect)。
   */
  const runWithSettings = useCallback(async () => {
    setPendingRun(false)
    if (!settings) {
      // 挂起期间设置被清空(如手动清 localStorage)—— 等价于"无设置点击"。
      onOpenSettings()
      return
    }
    const selected = draftedRowsFor(rows, (row) => settings.get(bulkRowKey(row))).filter(
      ({ draft }) => draft.selected,
    )
    const hasInvalidDays = selected.some(
      ({ draft }) => draft.policy === 'custom_days' && !isValidDays(draft.customDays),
    )
    if (selected.length === 0 || hasInvalidDays) {
      onOpenSettings()
      return
    }
    const outcome = await runner.run(rowItemsOf(selected))
    if (outcome) onSubmitted(outcome.result, outcome.policyChoices)
  }, [settings, rows, runner, onOpenSettings, onSubmitted])

  /** 挂起期间取数失败 → 清挂起并回退弹窗(异步清算,同 runWithSettings 注释)。 */
  const failPendingRun = useCallback(async () => {
    setPendingRun(false)
    onOpenSettings()
  }, [onOpenSettings])

  // 挂起执行的两个终局:查询就绪 → 按设置开跑;取数失败 → 回退设置弹窗(弹窗内呈失败/空态)。
  useEffect(() => {
    if (!pendingRun) return
    if (loadFailed) {
      void failPendingRun()
      return
    }
    if (ready) void runWithSettings()
  }, [pendingRun, ready, loadFailed, failPendingRun, runWithSettings])

  function handlePrimaryClick() {
    if (!settings) {
      onOpenSettings()
      return
    }
    if (!ready) {
      // 查询在途先等一轮,避免进入页面后的第一次点击总被弹窗打断;确定失败立即回退。
      if (loadFailed) onOpenSettings()
      else setPendingRun(true)
      return
    }
    void runWithSettings()
  }

  return (
    <div className="flex items-center gap-2">
      <Button
        variant="secondary"
        size="medium"
        aria-label={t(($) => $['agentDetail.access.bulkLoginBinding.settingsButton.label'])}
        title={t(($) => $['agentDetail.access.bulkLoginBinding.settingsButton.tooltip'])}
        onClick={() => {
          // 从弹窗提交后用户可能已改主意:清掉挂起的直发,避免弹窗提交与挂起执行双发。
          setPendingRun(false)
          onOpenSettings()
        }}
      >
        <span aria-hidden className="i-ri-settings-3-line size-4" />
      </Button>
      <Button
        variant="primary"
        size="medium"
        className="gap-1.5 px-3"
        loading={runner.isPending || pendingRun}
        onClick={handlePrimaryClick}
      >
        <span aria-hidden className="i-ri-key-line size-4" />
        {t(($) => $['agentDetail.access.bulkLoginBinding.button.label'])}
      </Button>
    </div>
  )
}
