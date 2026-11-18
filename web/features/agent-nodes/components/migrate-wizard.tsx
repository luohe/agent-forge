'use client'

import type { LogicalNodeView } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { useTranslation } from 'react-i18next'
import { useBackupLatest } from '@/service/agent-workspace-backup'

type StepKey = 'migrate.stepBackup' | 'migrate.stepOffline' | 'migrate.stepUnbind' | 'migrate.stepBindRestore'
type HintKey = 'migrate.backupHint' | 'migrate.offlineHint' | 'migrate.unbindHint' | 'migrate.bindRestoreHint'
type GuideKey = 'migrate.guideBackup' | 'migrate.guideOffline' | 'migrate.guideUnbind' | 'migrate.guideBindRestore'

export type MigrateWizardProps = {
  node: LogicalNodeView
  open: boolean
  onClose: () => void
}

/**
 * 换机指引清单（决策 D5，2026-11-18 由一次性向导改造：跨天断点续接）。
 *
 * - 四步原子操作：备份 → 下线 → 解绑 → 绑定+恢复。真实换机常「备份→下线旧机→解绑→
 *   隔天再绑定新机→恢复」，不可能在一轮会话里走完，因此本清单不内联执行任何动作，
 *   只展示步序 + 说明 + **当前状态**，操作入口指向页面已有独立按钮（guide 文案）。
 * - 状态全部来自后端真实状态：备份看账本最新快照（useBackupLatest），下线看
 *   service_state，解绑/绑定看 physical_node_id——关掉重开、隔天回来重开即当前进度。
 * - 每步以序号/✓+文字区分完成态与待办（交互 §8：不只靠颜色）。
 */
export function MigrateWizard({ node, open, onClose }: MigrateWizardProps) {
  const { t } = useTranslation('agentNodes')
  const { data: latestData, isPending: latestPending } = useBackupLatest(node.node_id)

  const isUnbound = node.physical_node_id == null
  const isOffline = node.service_state === 'offline'
  const latest = latestData?.latest ?? null

  type ChecklistStep = {
    key: StepKey
    hintKey: HintKey
    guideKey: GuideKey
    done: boolean
    status: string
  }

  const steps: ChecklistStep[] = [
    {
      key: 'migrate.stepBackup',
      hintKey: 'migrate.backupHint',
      guideKey: 'migrate.guideBackup',
      done: latest !== null,
      status: latestPending
        ? t(($) => $['migrate.latestLoading'])
        : latest !== null
          ? t(($) => $['migrate.statusBackupDone'], { time: latest.time, count: latest.count })
          : t(($) => $['migrate.statusBackupPending']),
    },
    {
      key: 'migrate.stepOffline',
      hintKey: 'migrate.offlineHint',
      guideKey: 'migrate.guideOffline',
      done: isUnbound || isOffline,
      status: isUnbound
        ? t(($) => $['migrate.statusOfflineSkipped'])
        : isOffline
          ? t(($) => $['migrate.statusOfflineDone'])
          : t(($) => $['migrate.statusOfflinePending']),
    },
    {
      key: 'migrate.stepUnbind',
      hintKey: 'migrate.unbindHint',
      guideKey: 'migrate.guideUnbind',
      done: isUnbound,
      status: isUnbound
        ? t(($) => $['migrate.statusUnbindDone'])
        : t(($) => $['migrate.statusUnbindPending'], { physical: node.physical_node_id }),
    },
    {
      key: 'migrate.stepBindRestore',
      hintKey: 'migrate.bindRestoreHint',
      guideKey: 'migrate.guideBindRestore',
      done: !isUnbound,
      status: isUnbound
        ? t(($) => $['migrate.statusBindRestorePending'])
        : t(($) => $['migrate.statusBindRestoreDone'], { physical: node.physical_node_id }),
    },
  ]

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose()
      }}
    >
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 max-w-[calc(100vw-2rem)] flex-col overflow-hidden! p-0!">
        <DialogCloseButton className="top-5 right-5" />
        <div className="shrink-0 pt-6 pr-14 pb-3 pl-6">
          <DialogTitle className="title-2xl-semi-bold text-text-primary">
            {t(($) => $['migrate.title'])}
          </DialogTitle>
          <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
            {node.display_name}
            {' · '}
            {node.node_id}
          </DialogDescription>
          <p className="mt-2 system-xs-regular text-text-tertiary">
            {t(($) => $['migrate.hint'])}
          </p>
        </div>

        {/* 步骤清单：只读。完成态 ✓ + 绿色状态文案；待办为序号 + 灰文案 */}
        <ol className="flex shrink-0 flex-col gap-2 overflow-y-auto px-6 pb-3">
          {steps.map((step, index) => (
            <li
              key={step.key}
              className="flex items-start gap-3 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-3"
            >
              <span
                aria-hidden
                className={cn(
                  'flex size-6 shrink-0 items-center justify-center rounded-full system-xs-semibold',
                  step.done
                    ? 'bg-state-success-solid text-text-primary-on-surface'
                    : 'bg-components-panel-on-panel-item-bg text-text-tertiary',
                )}
              >
                {step.done ? '✓' : index + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline justify-between gap-2">
                  <span className="system-sm-semibold text-text-primary">
                    {t(($) => $[step.key])}
                  </span>
                  <span
                    className={cn(
                      'shrink-0 system-xs-medium tabular-nums',
                      step.done ? 'text-text-success' : 'text-text-tertiary',
                    )}
                  >
                    {step.status}
                  </span>
                </span>
                <span className="mt-0.5 block system-xs-regular text-text-tertiary">
                  {t(($) => $[step.hintKey])}
                </span>
                <span className="mt-1 block system-xs-regular text-text-tertiary/80">
                  {t(($) => $[step.guideKey])}
                </span>
              </span>
            </li>
          ))}
        </ol>

        <div className="flex shrink-0 justify-end gap-2 px-6 pt-4">
          <Button variant="primary" onClick={onClose}>
            {t(($) => $['migrate.finish'])}
          </Button>
        </div>

        <p className="shrink-0 px-6 pt-3 pb-6 system-xs-regular text-text-tertiary">
          {t(($) => $['migrate.attachmentsNote'])}
        </p>
      </DialogContent>
    </Dialog>
  )
}
