'use client'

import type { LogicalNodeView, NodeAppItem } from '../models'
import type {
  NodeBackupResultItem,
  RestoreWorkspaceBackupResponse,
  WorkspaceBackupRuntimeRole,
} from '@/service/agent-workspace-backup'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { RadioGroup, RadioItem } from '@langgenius/dify-ui/radio'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import {
  parseWorkspaceBackupError,
  useBackupNode,
  useBackupSnapshots,
  useRestoreWorkspaceBackup,
} from '@/service/agent-workspace-backup'
import { formatFileSize } from '@/utils/format'
import { useNodeApps } from '../hooks/use-node-apps'
import { useBindAgentNode, useUnbindAgentNode } from '../hooks/use-node-mutations'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'
import { ConfirmDialog } from './confirm-dialog'

const STEP_KEYS = [
  'migrate.stepBackup',
  'migrate.stepUnbind',
  'migrate.stepBind',
  'migrate.stepRestore',
] as const

/** 步骤卡描述行（复用各步提示文案，步骤卡承担原型中的 step description 角色）。 */
const STEP_DESC_KEYS: Record<(typeof STEP_KEYS)[number], 'migrate.backupHint' | 'migrate.unbindHint' | 'migrate.bindHint' | 'migrate.restoreHint'> = {
  'migrate.stepBackup': 'migrate.backupHint',
  'migrate.stepUnbind': 'migrate.unbindHint',
  'migrate.stepBind': 'migrate.bindHint',
  'migrate.stepRestore': 'migrate.restoreHint',
}

type Step = 1 | 2 | 3 | 4

export type MigrateWizardProps = {
  node: LogicalNodeView
  open: boolean
  onClose: () => void
}

/** 名下应用列表（第 1 步备份、第 4 步恢复共用，per-app 复用 useNodeApps）。 */
function NodeAppsList({
  apps,
  loading,
  error,
}: {
  apps: NodeAppItem[]
  loading: boolean
  error?: boolean
}) {
  const { t } = useTranslation('agentNodes')

  if (loading) {
    return (
      <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
        {t(($) => $['migrate.appsLoading'])}
      </p>
    )
  }
  if (error) {
    return (
      <p
        role="alert"
        className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-destructive"
      >
        {t(($) => $['migrate.appsError'])}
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
      {apps.map((app) => (
        <li
          key={app.app_id}
          className="flex min-w-0 items-baseline gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2"
        >
          <span className="truncate system-sm-medium text-text-primary">
            {app.name ?? app.app_id}
          </span>
          {app.name && (
            <span className="truncate system-xs-regular text-text-tertiary">{app.app_id}</span>
          )}
        </li>
      ))}
    </ul>
  )
}

/** 换机向导第 1 步：逐项备份结果状态（与 logical-node-card 同口径，保持本无环依赖，不复用其内部实现）。 */
const backupResultStatusKey = (
  item: NodeBackupResultItem,
): 'backup.resultSuccess' | 'backup.resultInProgress' | 'backup.resultFailed' => {
  if (item.snapshot_key) return 'backup.resultSuccess'
  if (item.error_code === 'backup_in_progress') return 'backup.resultInProgress'
  return 'backup.resultFailed'
}

/** 逐项备份失败的可结构化错误码 → 文案映射；无已知码时回退 error_message 原文。 */
const backupResultErrorKey = (code?: string): 'backup.errorNotEnabled' | null =>
  code === 'backup_not_enabled' ? 'backup.errorNotEnabled' : null

function NodeBackupResultRow({ item }: { item: NodeBackupResultItem }) {
  const { t } = useTranslation('agentNodes')
  const statusKey = backupResultStatusKey(item)
  const isFailed = statusKey === 'backup.resultFailed'
  const errorKey = isFailed ? backupResultErrorKey(item.error_code) : null
  return (
    <li className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
      <span className="truncate system-xs-medium text-text-primary">{item.app_id}</span>
      <span className="system-xs-regular text-text-tertiary">
        {t(
          ($) => $[item.runtime_role === 'preview' ? 'backup.rolePreview' : 'backup.rolePublished'],
        )}
      </span>
      <span
        className={cn(
          'system-xs-medium',
          statusKey === 'backup.resultSuccess' && 'text-text-success',
          statusKey === 'backup.resultInProgress' && 'text-text-warning',
          statusKey === 'backup.resultFailed' && 'text-text-destructive',
        )}
      >
        {t(($) => $[statusKey])}
      </span>
      {item.snapshot_key && typeof item.size_bytes === 'number' && (
        <span className="system-xs-regular text-text-tertiary">
          {formatFileSize(item.size_bytes)}
        </span>
      )}
      {errorKey && (
        <span className="basis-full system-xs-regular text-text-destructive">
          {t(($) => $[errorKey])}
        </span>
      )}
      {isFailed && !errorKey && item.error_message && (
        <span className="basis-full system-xs-regular text-text-tertiary">
          {item.error_message}
        </span>
      )}
    </li>
  )
}

/** 恢复错误的结构化错误码映射（契约 §3.2 错误表）；读不到回通用文案。 */
const restoreErrorKey = (
  code?: string,
):
  | 'backup.errorNotEnabled'
  | 'backup.errorRestoreInProgress'
  | 'backup.errorContainerRunning'
  | 'backup.errorInvalidSnapshot'
  | 'backup.errorSnapshotNotFound'
  | 'backup.errorRestoreGeneric' => {
  switch (code) {
    case 'backup_not_enabled':
      return 'backup.errorNotEnabled'
    case 'restore_in_progress':
      return 'backup.errorRestoreInProgress'
    case 'container_running':
      return 'backup.errorContainerRunning'
    case 'invalid_snapshot_key':
      return 'backup.errorInvalidSnapshot'
    case 'snapshot_not_found':
      return 'backup.errorSnapshotNotFound'
    default:
      return 'backup.errorRestoreGeneric'
  }
}

/**
 * 换机向导第 4 步的 per-(app, role) 恢复区（FR-6 修订版：快照列表 + 单选恢复 + 二次确认 + loading）。
 * 每个 (app, role) 独立的快照查询与恢复状态；控制面未配 OSS 凭证时呈现「未启用备份」，
 * 不展示错误堆栈。
 */
function AppRoleRestoreSection({
  nodeId,
  app,
  role,
}: {
  nodeId: string
  app: NodeAppItem
  role: WorkspaceBackupRuntimeRole
}) {
  const { t } = useTranslation('agentNodes')
  const { data, isPending, isError } = useBackupSnapshots(nodeId, app.app_id, role)
  const restoreMutation = useRestoreWorkspaceBackup()
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [restoreError, setRestoreError] = useState<string | null>(null)
  const [restoreDone, setRestoreDone] = useState<RestoreWorkspaceBackupResponse | null>(null)

  const snapshots = data?.snapshots ?? []
  const roleLabelKey = role === 'preview' ? 'backup.rolePreview' : 'backup.rolePublished'

  const openConfirm = () => {
    if (!selectedKey) return
    setRestoreError(null)
    setConfirmOpen(true)
  }

  const handleRestore = () => {
    if (!selectedKey) return
    setRestoreError(null)
    restoreMutation.mutate(
      { nodeId, appId: app.app_id, role, snapshotKey: selectedKey },
      {
        onSuccess: (result) => {
          setConfirmOpen(false)
          setRestoreDone(result)
          setSelectedKey(null)
        },
        onError: (error) => {
          void (async () => {
            const parsed = await parseWorkspaceBackupError(error)
            setRestoreError(t(($) => $[restoreErrorKey(parsed?.code)]))
          })()
        },
      },
    )
  }

  return (
    <section className="flex flex-col gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2">
      <div className="flex min-w-0 items-baseline gap-2">
        <span className="truncate system-sm-medium text-text-primary">
          {app.name ?? app.app_id}
        </span>
        <span className="system-xs-regular text-text-tertiary">{t(($) => $[roleLabelKey])}</span>
      </div>

      {isPending && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['backup.snapshotsLoading'])}
        </p>
      )}
      {!isPending && isError && (
        <p role="alert" className="system-xs-regular text-text-destructive">
          {t(($) => $['backup.snapshotsError'])}
        </p>
      )}
      {!isPending && data && !data.enabled && (
        <p className="system-xs-regular text-text-tertiary">{t(($) => $['backup.notEnabled'])}</p>
      )}
      {!isPending && data?.enabled && snapshots.length === 0 && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['backup.snapshotsEmpty'])}
        </p>
      )}

      {data?.enabled && snapshots.length > 0 && !restoreDone && (
        <>
          <RadioGroup
            value={selectedKey ?? ''}
            onValueChange={(value) => setSelectedKey(value)}
            aria-label={t(($) => $[roleLabelKey])}
            className="flex-col items-stretch gap-1"
          >
            {snapshots.map((snapshot) => (
              <RadioItem
                key={snapshot.snapshot_key}
                value={snapshot.snapshot_key}
                disabled={restoreMutation.isPending}
                className="flex w-full cursor-pointer items-start gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2 text-left outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid data-checked:border-state-accent-solid data-checked:bg-state-accent-hover data-disabled:cursor-not-allowed data-disabled:opacity-60"
              >
                <span className="min-w-0">
                  <span className="block truncate system-sm-medium text-text-primary">
                    {snapshot.time}
                  </span>
                  <span className="block system-xs-regular text-text-tertiary">
                    {formatFileSize(snapshot.size_bytes)}
                  </span>
                </span>
              </RadioItem>
            ))}
          </RadioGroup>
          <div>
            <Button
              variant="secondary"
              size="small"
              disabled={!selectedKey || restoreMutation.isPending}
              loading={restoreMutation.isPending}
              onClick={openConfirm}
            >
              {t(($) => $['migrate.restoreAction'])}
            </Button>
          </div>
        </>
      )}

      {restoreDone && (
        <div role="status" className="flex flex-col gap-0.5">
          <p className="system-xs-regular text-text-success">
            {t(($) => $['backup.restoreSuccess'])}
          </p>
          {restoreDone.repaired_files.length > 0 && (
            <p className="system-xs-regular text-text-tertiary">
              <span>{t(($) => $['backup.repairedFiles'])}</span>
              {' · '}
              {restoreDone.repaired_files.length}
            </p>
          )}
        </div>
      )}

      <ConfirmDialog
        open={confirmOpen}
        title={t(($) => $['backup.restoreConfirm.title'])}
        description={t(($) => $['backup.restoreConfirm.description'])}
        confirmText={t(($) => $['backup.restoreConfirm.confirm'])}
        loading={restoreMutation.isPending}
        errorText={restoreError}
        onConfirm={handleRestore}
        onClose={() => setConfirmOpen(false)}
      />
    </section>
  )
}

/**
 * 换机四步向导（交互 §3.7，TRD §5）：[1 备份] → [2 解绑] → [3 绑定] → [4 恢复]。
 *
 * - 第 1 步（备份）：调节点级一键备份编排（POST /agent-nodes/mgmt/{node}/backup），
 *   逐 app×role 汇总展示；任一失败停在该步可重试，全部成功（或名下无应用）才能继续。
 * - 第 4 步（恢复）：逐个 app×role 列快照 + 单选恢复 + 二次确认 + loading，
 *   enabled=false 时呈现「未启用备份」。
 * - 解绑 / 绑定两步真实调用 mutation：失败停在当前步、内联错误、可重试；
 *   成功才推进（备份已在 OSS 兜底，解绑后绑定失败节点处于未绑定态、可回第 3 步重试）。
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
  const { data: appsData, isPending: appsPending, isError: appsError } = useNodeApps(node.node_id)
  const { data: poolData } = usePhysicalNodePool()
  const unbindMutation = useUnbindAgentNode()
  const bindMutation = useBindAgentNode()
  const backupNode = useBackupNode()

  const [step, setStep] = useState<Step>(1)
  const [stepError, setStepError] = useState<string | null>(null)
  const [selectedPhysicalId, setSelectedPhysicalId] = useState<string | null>(null)
  const [backupResults, setBackupResults] = useState<NodeBackupResultItem[] | null>(null)

  const apps = appsData?.apps ?? []
  const physicalNodes = poolData?.physical_nodes ?? []
  const selectedPhysical =
    physicalNodes.find((item) => item.physical_node_id === selectedPhysicalId) ?? null
  const canBind =
    !!selectedPhysical && selectedPhysical.internal_url !== null && !bindMutation.isPending
  // 第 1 步推进条件：名下应用加载失败不得放行（否则「无应用」误判会绕过备份）；
  // 名下无应用（无物可备）或逐项全部成功（任一失败停在第 1 步）。
  const backupAllSucceeded =
    backupResults !== null && backupResults.every((item) => !!item.snapshot_key && !item.error_code)
  const canAdvanceFromBackup = appsError
    ? false
    : apps.length === 0
      ? !appsPending
      : backupAllSucceeded

  const advance = (next: Step) => {
    setStepError(null)
    setStep(next)
  }

  const handleBackup = () => {
    setStepError(null)
    backupNode.mutate(node.node_id, {
      onSuccess: (data) => setBackupResults(data.results),
      onError: (error) => {
        void (async () => {
          const parsed = await parseWorkspaceBackupError(error)
          setStepError(
            parsed?.code === 'backup_not_enabled'
              ? t(($) => $['backup.errorNotEnabled'])
              : t(($) => $['backup.failed']),
          )
        })()
      },
    })
  }

  const handleUnbind = () => {
    setStepError(null)
    unbindMutation.mutate(node.node_id, {
      onSuccess: () => advance(3),
      onError: (error) => {
        void (async () => {
          const parsed = await parseNodeMgmtError(error)
          setStepError(
            parsed?.code === 'node_not_bound'
              ? t(($) => $['runtime.errorNotBound'])
              : t(($) => $['unbind.failed']),
          )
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

        {/* 步骤指示器：竖排大步骤卡（序号 + 标题 + 描述；当前高亮、完成 ✓），不支持跨步跳转 */}
        <ol className="flex shrink-0 flex-col gap-2 overflow-y-auto px-6 pb-3">
          {STEP_KEYS.map((key, index) => {
            const stepNo = index + 1
            const isDone = stepNo < step
            const isCurrent = stepNo === step
            return (
              <li
                key={key}
                aria-current={isCurrent ? 'step' : undefined}
                className={cn(
                  'flex items-start gap-3 rounded-xl border-[0.5px] p-3',
                  isCurrent
                    ? 'border-state-accent-solid bg-state-accent-hover'
                    : 'border-components-panel-border',
                )}
              >
                <span
                  aria-hidden
                  className={cn(
                    'flex size-6 shrink-0 items-center justify-center rounded-full system-xs-semibold',
                    isCurrent && 'bg-state-accent-solid text-text-primary-on-surface',
                    isDone && 'bg-state-success-solid text-text-primary-on-surface',
                    !isCurrent && !isDone && 'bg-components-panel-on-panel-item-bg text-text-tertiary',
                  )}
                >
                  {isDone ? '✓' : stepNo}
                </span>
                <span className="min-w-0">
                  <span className={cn('block system-sm-semibold', isCurrent ? 'text-text-primary' : 'text-text-secondary')}>
                    {t(($) => $[key])}
                  </span>
                  <span className="mt-0.5 block system-xs-regular text-text-tertiary">
                    {t(($) => $[STEP_DESC_KEYS[key]])}
                  </span>
                </span>
              </li>
            )
          })}
        </ol>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 pb-2">
          {step === 1 && (
            <>
              <h4 className="system-sm-semibold text-text-secondary">
                {t(($) => $['migrate.appsTitle'])}
              </h4>
              <NodeAppsList apps={apps} loading={appsPending} error={appsError} />
              <div>
                <Button
                  loading={backupNode.isPending}
                  disabled={appsPending || appsError || apps.length === 0 || backupNode.isPending}
                  onClick={handleBackup}
                >
                  {t(($) => $['migrate.backupAction'])}
                </Button>
              </div>
              {backupResults && (
                <div className="flex flex-col gap-1 rounded-lg border border-dashed border-divider-deep px-3 py-2">
                  <p className="system-xs-semibold text-text-secondary">
                    {t(($) => $['backup.resultsTitle'])}
                  </p>
                  <ul className="flex flex-col gap-1">
                    {backupResults.map((item) => (
                      <NodeBackupResultRow
                        key={`${item.app_id}:${item.runtime_role}`}
                        item={item}
                      />
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}

          {step === 3 && (
            <>
              {physicalNodes.length === 0 ? (
                <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
                  {t(($) => $['bind.emptyPhysical'])}
                </p>
              ) : (
                <RadioGroup
                  value={selectedPhysicalId ?? ''}
                  onValueChange={(value) => setSelectedPhysicalId(value)}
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
                          <span className="block truncate system-sm-medium text-text-primary">
                            {item.physical_node_id}
                          </span>
                          <span className="block truncate system-xs-regular text-text-tertiary">
                            {item.internal_url ?? t(($) => $['card.none'])}
                            {' · '}
                            {t(($) => $['card.diskFree'])}{' '}
                            {item.disk_free_gb === null
                              ? t(($) => $['card.none'])
                              : formatFileSize(item.disk_free_gb * 1024 ** 3)}
                          </span>
                          {missingUrl && (
                            <span className="block system-xs-regular text-text-warning">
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
              <h4 className="system-sm-semibold text-text-secondary">
                {t(($) => $['migrate.appsTitle'])}
              </h4>
              <NodeAppsList apps={apps} loading={appsPending} error={appsError} />
              {!appsPending &&
                apps.flatMap((app) =>
                  (['preview', 'published'] as const).map((role) => (
                    <AppRoleRestoreSection
                      key={`${app.app_id}:${role}`}
                      nodeId={node.node_id}
                      app={app}
                      role={role}
                    />
                  )),
                )}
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
            <Button
              onClick={onClose}
              disabled={unbindMutation.isPending || bindMutation.isPending || backupNode.isPending}
            >
              {tCommon(($) => $['operation.cancel'])}
            </Button>
          )}
          {step === 1 && (
            <Button
              variant="primary"
              disabled={!canAdvanceFromBackup || backupNode.isPending}
              onClick={() => advance(2)}
            >
              {t(($) => $['migrate.backupContinue'])}
            </Button>
          )}
          {step === 2 && (
            <Button
              variant="primary"
              tone="destructive"
              loading={unbindMutation.isPending}
              disabled={unbindMutation.isPending}
              onClick={handleUnbind}
            >
              {t(($) => $['migrate.unbindAction'])}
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
