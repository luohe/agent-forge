'use client'

import type { LogicalNodeView, NodeAppItem } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { Dialog, DialogCloseButton, DialogContent, DialogDescription, DialogTitle } from '@langgenius/dify-ui/dialog'
import { RadioGroup, RadioItem } from '@langgenius/dify-ui/radio'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import { useNodeApps } from '../hooks/use-node-apps'
import { useBindAgentNode, useOfflineAgentNode } from '../hooks/use-node-mutations'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'

const STEP_KEYS = ['migrate.stepBackup', 'migrate.stepOffline', 'migrate.stepOnline', 'migrate.stepRestore'] as const

type Step = 1 | 2 | 3 | 4

export type MigrateWizardProps = {
  node: LogicalNodeView
  open: boolean
  onClose: () => void
}

/** 名下应用列表（第 1 步备份、第 4 步恢复共用，per-app 复用 useNodeApps）。 */
function NodeAppsList({ apps, loading }: { apps: NodeAppItem[], loading: boolean }) {
  const { t } = useTranslation('agentNodes')

  if (loading) {
    return (
      <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
        {t(($) => $['migrate.appsLoading'])}
      </p>
    )
  }
  if (apps.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
        {t(($) => $['migrate.appsEmpty'])}
      </p>
    )
  }
  return (
    <ul className="flex flex-col gap-1">
      {apps.map(app => (
        <li
          key={app.app_id}
          className="flex min-w-0 items-baseline gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2"
        >
          <span className="system-sm-medium truncate text-text-primary">{app.name ?? app.app_id}</span>
          {app.name && (
            <span className="system-xs-regular truncate text-text-tertiary">{app.app_id}</span>
          )}
        </li>
      ))}
    </ul>
  )
}

/**
 * 换机四步向导（交互 §3.7，TRD §5）：[1 备份] → [2 下线] → [3 上线] → [4 恢复]。
 *
 * - 备份 / 恢复两步是**占位**：依赖 agent-workspace-backup 需求（PRD 已确认、代码未实现），
 *   动作禁用；管理员须显式确认「备份未实现、继续」才能进入下线。
 * - 下线 / 绑定两步真实调用 mutation：失败停在当前步、内联错误、可重试；
 *   成功才推进（源数据与绑定保留，无半迁移残留）。
 * - 步骤指示器以序号 + 文字 + ✓ 区分当前/已完成步骤（交互 §8：不只靠颜色），
 *   不支持跨步跳转。
 * - 底部固定提示「attachments 不在快照范围，换机不保留」。
 *
 * 第 3 步不嵌套复用 BindNodeDialog：它的 onClose 同时覆盖成功与取消关闭，
 * 无法区分「绑定成功进第 4 步」与「取消留在第 3 步」；这里内联同一物理节点选择
 * 交互 + useBindAgentNode，成功/失败回调语义由向导自持。
 *
 * 状态存组件内（useState + mutation 状态），不做跨刷新持久化；由调用方条件挂载，
 * 每次打开都是全新步骤状态。
 */
export function MigrateWizard({ node, open, onClose }: MigrateWizardProps) {
  const { t } = useTranslation('agentNodes')
  const { t: tCommon } = useTranslation('common')
  const { data: appsData, isPending: appsPending } = useNodeApps(node.node_id)
  const { data: poolData } = usePhysicalNodePool()
  const offlineMutation = useOfflineAgentNode()
  const bindMutation = useBindAgentNode()

  const [step, setStep] = useState<Step>(1)
  const [stepError, setStepError] = useState<string | null>(null)
  const [selectedPhysicalId, setSelectedPhysicalId] = useState<string | null>(null)

  const apps = appsData?.apps ?? []
  const physicalNodes = poolData?.physical_nodes ?? []
  const selectedPhysical = physicalNodes.find(item => item.physical_node_id === selectedPhysicalId) ?? null
  const canBind = !!selectedPhysical && selectedPhysical.internal_url !== null && !bindMutation.isPending

  const advance = (next: Step) => {
    setStepError(null)
    setStep(next)
  }

  const handleOffline = () => {
    setStepError(null)
    offlineMutation.mutate(node.node_id, {
      onSuccess: () => advance(3),
      onError: (error) => {
        void (async () => {
          const parsed = await parseNodeMgmtError(error)
          setStepError(parsed?.code === 'node_not_bound'
            ? t(($) => $['runtime.errorNotBound'])
            : t(($) => $['runtime.failedOffline']))
        })()
      },
    })
  }

  const handleBind = () => {
    if (!selectedPhysical?.internal_url) return
    setStepError(null)
    bindMutation.mutate(
      {
        nodeId: node.node_id,
        payload: {
          physical_node_id: selectedPhysical.physical_node_id,
          internal_url: selectedPhysical.internal_url,
        },
      },
      {
        onSuccess: () => advance(4),
        onError: (error) => {
          void (async () => {
            const parsed = await parseNodeMgmtError(error)
            const codeMap: Record<string, string> = {
              binding_conflict: t(($) => $['bind.errorConflict']),
              physical_node_unavailable: t(($) => $['bind.errorPhysicalUnavailable']),
            }
            setStepError((parsed?.code && codeMap[parsed.code]) || t(($) => $['bind.failed']))
          })()
        },
      },
    )
  }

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
        </div>

        {/* 步骤指示器：序号 + 文字 + 已完成 ✓（不只靠颜色），不支持跨步跳转 */}
        <ol className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 px-6 pb-3">
          {STEP_KEYS.map((key, index) => {
            const stepNo = index + 1
            const isDone = stepNo < step
            const isCurrent = stepNo === step
            return (
              <li
                key={key}
                aria-current={isCurrent ? 'step' : undefined}
                className="flex items-center gap-1.5"
              >
                <span
                  aria-hidden
                  className={cn(
                    'flex size-5 shrink-0 items-center justify-center rounded-full border system-xs-semibold',
                    isCurrent && 'border-state-accent-solid bg-state-accent-hover text-text-primary',
                    isDone && 'border-divider-deep bg-components-panel-on-panel-item-bg text-text-secondary',
                    !isCurrent && !isDone && 'border-divider-deep text-text-tertiary',
                  )}
                >
                  {isDone ? '✓' : stepNo}
                </span>
                <span className={cn('system-xs-medium', isCurrent ? 'text-text-primary' : 'text-text-tertiary')}>
                  {t(($) => $[key])}
                </span>
              </li>
            )
          })}
        </ol>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 pb-2">
          {step === 1 && (
            <>
              <h4 className="system-sm-semibold text-text-secondary">{t(($) => $['migrate.appsTitle'])}</h4>
              <NodeAppsList apps={apps} loading={appsPending} />
              <p className="rounded-lg border border-dashed border-divider-deep p-3 system-sm-regular text-text-warning" role="note">
                {t(($) => $['migrate.backupPending'])}
              </p>
              <div>
                <Button disabled>{t(($) => $['migrate.backupAction'])}</Button>
              </div>
            </>
          )}

          {step === 2 && (
            <p className="system-sm-regular text-text-secondary">
              {t(($) => $['migrate.offlineHint'])}
            </p>
          )}

          {step === 3 && (
            <>
              <p className="system-sm-regular text-text-secondary">
                {t(($) => $['migrate.bindHint'])}
              </p>
              {physicalNodes.length === 0
                ? (
                    <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
                      {t(($) => $['bind.emptyPhysical'])}
                    </p>
                  )
                : (
                    <RadioGroup
                      value={selectedPhysicalId ?? ''}
                      onValueChange={value => setSelectedPhysicalId(value)}
                      aria-label={t(($) => $['bind.pickPhysical'])}
                      className="flex-col items-stretch gap-2"
                    >
                      {physicalNodes.map((item) => {
                        const missingUrl = item.internal_url === null
                        return (
                          <RadioItem
                            key={item.physical_node_id}
                            value={item.physical_node_id}
                            disabled={missingUrl}
                            className="flex w-full cursor-pointer items-start gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2 text-left outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid data-checked:border-state-accent-solid data-checked:bg-state-accent-hover data-disabled:cursor-not-allowed data-disabled:opacity-60"
                          >
                            <span className="min-w-0">
                              <span className="system-sm-medium block truncate text-text-primary">{item.physical_node_id}</span>
                              <span className="system-xs-regular block truncate text-text-tertiary">
                                {item.internal_url ?? t(($) => $['card.none'])}
                                {' · '}
                                {t(($) => $['card.diskFree'])}
                                {' '}
                                {item.disk_free_pct === null ? t(($) => $['card.none']) : `${item.disk_free_pct}%`}
                              </span>
                              {missingUrl && (
                                <span className="system-xs-regular block text-text-warning">
                                  {t(($) => $['bind.internalUrlMissing'])}
                                </span>
                              )}
                            </span>
                          </RadioItem>
                        )
                      })}
                    </RadioGroup>
                  )}
            </>
          )}

          {step === 4 && (
            <>
              <h4 className="system-sm-semibold text-text-secondary">{t(($) => $['migrate.appsTitle'])}</h4>
              <NodeAppsList apps={apps} loading={appsPending} />
              <p className="rounded-lg border border-dashed border-divider-deep p-3 system-sm-regular text-text-warning" role="note">
                {t(($) => $['migrate.restorePending'])}
              </p>
              <div>
                <Button disabled>{t(($) => $['migrate.restoreAction'])}</Button>
              </div>
            </>
          )}

          {stepError && (
            <p role="alert" className="system-sm-regular text-text-destructive">
              {stepError}
            </p>
          )}
        </div>

        <div className="flex shrink-0 justify-end gap-2 px-6 pt-4">
          {step < 4 && (
            <Button onClick={onClose} disabled={offlineMutation.isPending || bindMutation.isPending}>
              {tCommon(($) => $['operation.cancel'])}
            </Button>
          )}
          {step === 1 && (
            <Button variant="primary" onClick={() => advance(2)}>
              {t(($) => $['migrate.backupAcknowledge'])}
            </Button>
          )}
          {step === 2 && (
            <Button
              variant="primary"
              tone="destructive"
              loading={offlineMutation.isPending}
              disabled={offlineMutation.isPending}
              onClick={handleOffline}
            >
              {t(($) => $['migrate.offlineAction'])}
            </Button>
          )}
          {step === 3 && (
            <Button
              variant="primary"
              disabled={!canBind}
              loading={bindMutation.isPending}
              onClick={handleBind}
            >
              {t(($) => $['migrate.bindAction'])}
            </Button>
          )}
          {step === 4 && (
            <Button variant="primary" onClick={onClose}>
              {t(($) => $['migrate.finish'])}
            </Button>
          )}
        </div>

        <p className="shrink-0 px-6 pt-3 pb-6 system-xs-regular text-text-tertiary">
          {t(($) => $['migrate.attachmentsNote'])}
        </p>
      </DialogContent>
    </Dialog>
  )
}
