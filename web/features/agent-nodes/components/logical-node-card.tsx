'use client'

import type { StatusDotStatus } from '@langgenius/dify-ui/status-dot'
import type { ReactNode } from 'react'
import type { LogicalNodeView, NodeEffectiveState } from '../models'
import type { NodeBackupResultItem } from '@/service/agent-workspace-backup'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseWorkspaceBackupError, useBackupNode, useBackupProgress } from '@/service/agent-workspace-backup'
import { formatFileSize } from '@/utils/format'
import { deriveEffectiveState } from '../models'
import { MigrateWizard } from './migrate-wizard'
import { NodeCardActions } from './node-card-actions'
import { RestoreWorkspacePanel } from './restore-workspace-panel'

type StatusBadgeKey =
  | 'status.online'
  | 'status.offline'
  | 'status.unbound'
  | 'status.heartbeatStale'
  | 'status.deploymentDisabled'

const EFFECTIVE_STATE_BADGES: Record<
  NodeEffectiveState,
  { dot: StatusDotStatus; key: StatusBadgeKey }
> = {
  unbound: { dot: 'disabled', key: 'status.unbound' },
  online: { dot: 'success', key: 'status.online' },
  offline: { dot: 'warning', key: 'status.offline' },
  'heartbeat-stale': { dot: 'warning', key: 'status.heartbeatStale' },
}

/**
 * 状态徽标：浅色底 + 状态点 + 文字（交互 §8：不只靠颜色），对齐交互原型的 pill 形态。
 * 「已停用投放」是追加徽标，不替换主徽标。
 */
const BADGE_STYLES: Partial<Record<StatusDotStatus, string>> = {
  success: 'bg-state-success-hover text-text-success',
  warning: 'bg-state-warning-hover text-text-warning',
  disabled: 'bg-components-panel-on-panel-item-bg-hover text-text-tertiary',
}

export function NodeStatusBadge({ dot, label }: { dot: StatusDotStatus; label: string }) {
  return (
    <span
      className={cn(
        'inline-flex h-6 items-center gap-1.5 rounded-md border-[0.5px] px-2 system-xs-medium whitespace-nowrap',
        BADGE_STYLES[dot] ?? 'border-components-panel-border bg-components-panel-on-panel-item-bg text-text-secondary',
        BADGE_STYLES[dot] && 'border-transparent',
      )}
    >
      <StatusDot status={dot} size="small" aria-hidden="true" />
      {label}
    </span>
  )
}

/** meta 行的加粗值（原型：深墨 semibold + 等宽数字）。 */
function MetaValue({ children }: { children: ReactNode }) {
  return <b className="font-semibold tabular-nums text-text-primary">{children}</b>
}

/** 逐项备份失败的可结构化错误码 → 文案映射；无已知码时不追加原因行。 */
const backupResultErrorKey = (code?: string): 'backup.errorNotEnabled' | 'backup.errorTooLarge' | null => {
  if (code === 'backup_not_enabled') return 'backup.errorNotEnabled'
  if (code === 'backup_too_large') return 'backup.errorTooLarge'
  return null
}

/** 逐项备份结果状态：有 snapshot_key = 成功；backup_in_progress = 在途；其余 error = 失败。 */
const backupResultStatusKey = (
  item: NodeBackupResultItem,
): 'backup.resultSuccess' | 'backup.resultInProgress' | 'backup.resultFailed' => {
  if (item.snapshot_key) return 'backup.resultSuccess'
  if (item.error_code === 'backup_in_progress') return 'backup.resultInProgress'
  return 'backup.resultFailed'
}

/** FR-7 一键备份的逐 app×role 汇总行（成功/在途/失败，FR-6 修订版）。 */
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
          isFailed && 'text-text-destructive',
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

export type LogicalNodeCardProps = {
  node: LogicalNodeView
  onBind: (node: LogicalNodeView) => void
  onEdit: (node: LogicalNodeView) => void
  onDelete: (node: LogicalNodeView) => void
  onUnbind: (node: LogicalNodeView) => void
}

export function LogicalNodeCard({
  node,
  onBind,
  onEdit,
  onDelete,
  onUnbind,
}: LogicalNodeCardProps) {
  const { t } = useTranslation('agentNodes')
  const { state, deploymentDisabled } = deriveEffectiveState(node)
  const isUnbound = state === 'unbound'
  const badge = EFFECTIVE_STATE_BADGES[state]
  // A 方案: 解绑/恢复均需节点处于下线（冷）态; 在线时置灰并给提示
  const isOffline = state === 'offline'
  const unbindGateTitle = isOffline ? undefined : t(($) => $['actions.needsOffline'])
  const backupNode = useBackupNode()
  const [backupResults, setBackupResults] = useState<NodeBackupResultItem[] | null>(null)
  const [restoreOpen, setRestoreOpen] = useState(false)
  const [migrateOpen, setMigrateOpen] = useState(false)
  const { data: progressData } = useBackupProgress(node.node_id)
  // 进行中以进度条为准：mutation 的 isPending 只活在本次点击的组件实例上，
  // 刷新、重挂载或请求结束后 Redis 里的 run 仍在，按钮必须继续不可点。
  const backupRunning = backupNode.isPending || progressData?.run != null

  // FR-7 节点级一键备份：单个失败不阻断其余（部分成功语义在 Console 编排内完成）。
  const handleBackupAll = () => {
    if (backupRunning) return
    backupNode.mutate(node.node_id, {
      onSuccess: (data) => setBackupResults(data.results),
      onError: (error) => {
        void (async () => {
          const parsed = await parseWorkspaceBackupError(error)
          toast.error(
            parsed?.code === 'backup_not_enabled'
              ? t(($) => $['backup.errorNotEnabled'])
              : t(($) => $['backup.failed']),
          )
        })()
      },
    })
  }

  return (
    <li
      className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-4"
      data-node-id={node.node_id}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="truncate system-md-semibold text-text-primary">{node.display_name}</h3>
        <span className="truncate font-mono system-xs-regular text-text-tertiary">{node.node_id}</span>
        <NodeStatusBadge dot={badge.dot} label={t(($) => $[badge.key])} />
        {deploymentDisabled && (
          <NodeStatusBadge dot="warning" label={t(($) => $['status.deploymentDisabled'])} />
        )}
        {/* 换机指引已非操作,从动作行移到卡片头部做轻量入口(2026-11-18 页面反馈) */}
        {!isUnbound && (
          <button
            type="button"
            onClick={() => setMigrateOpen(true)}
            className="ml-auto inline-flex shrink-0 items-center gap-1 system-xs-medium text-text-tertiary transition-colors hover:text-text-secondary"
          >
            <span aria-hidden className="i-ri-guide-line size-3.5" />
            {t(($) => $['migrate.title'])}
          </button>
        )}
      </div>

      {/* meta 行：对齐原型 —— 短标签 + 加粗值流动排布；未绑定节点没有真实机器，心跳/磁盘/地址一律不展示 */}
      <div className="mt-2 flex flex-wrap items-baseline gap-x-3.5 gap-y-1 system-xs-regular text-text-tertiary">
        {isUnbound ? (
          <>
            <span>{t(($) => $['legend.unbound'])}</span>
            <span>
              <MetaValue>{node.app_count}</MetaValue>
              {' '}
              {t(($) => $['card.metaApps'])}
            </span>
          </>
        ) : (
          <>
            <span className="min-w-0">
              {t(($) => $['card.metaBound'])}
              {' '}
              <MetaValue>{node.physical_node_id ?? t(($) => $['card.notBound'])}</MetaValue>
            </span>
            {node.internal_url && <span className="truncate font-mono">{node.internal_url}</span>}
            <span>
              {t(($) => $['card.heartbeat'])}
              {' '}
              <MetaValue>{node.heartbeat_alive ? t(($) => $['card.heartbeatNormal']) : t(($) => $['card.heartbeatLost'])}</MetaValue>
            </span>
            <span>
              <MetaValue>{node.app_count}</MetaValue>
              {' '}
              {t(($) => $['card.metaApps'])}
            </span>
            <span>
              {t(($) => $['card.metaDisk'])}
              {' '}
              <MetaValue>
                {node.disk_free_gb === null ? t(($) => $['card.none']) : formatFileSize(node.disk_free_gb * 1024 ** 3)}
              </MetaValue>
            </span>
          </>
        )}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-dashed border-divider-deep pt-3">
        {isUnbound ? (
          <>
            <Button variant="primary" size="small" onClick={() => onBind(node)}>
              {t(($) => $['actions.bind'])}
            </Button>
            <Button variant="secondary" size="small" onClick={() => onEdit(node)}>
              {t(($) => $['actions.edit'])}
            </Button>
            <Button
              variant="secondary"
              tone="destructive"
              size="small"
              onClick={() => onDelete(node)}
            >
              {t(($) => $['actions.delete'])}
            </Button>
          </>
        ) : (
          <>
            {/* 按钮顺序(2026-11-18 页面反馈): 编辑 → 停用投放 → 备份 → 下线 → 解绑 → 恢复 */}
            <Button variant="secondary" size="small" onClick={() => onEdit(node)}>
              {t(($) => $['actions.edit'])}
            </Button>
            <NodeCardActions node={node} only="deployment" />
            <Button
              variant="secondary"
              size="small"
              loading={backupRunning}
              disabled={backupRunning}
              onClick={handleBackupAll}
            >
              {t(($) => $['backup.cardAction'])}
            </Button>
            <NodeCardActions node={node} only="offline" />
            <Button
              variant="secondary"
              tone="destructive"
              size="small"
              disabled={!isOffline}
              title={unbindGateTitle}
              onClick={() => onUnbind(node)}
            >
              {t(($) => $['actions.unbind'])}
            </Button>
            <Button
              variant="secondary"
              size="small"
              disabled={!isOffline}
              title={unbindGateTitle}
              onClick={() => setRestoreOpen(true)}
            >
              {t(($) => $['actions.restore'])}
            </Button>
          </>
        )}
      </div>

      {/* 条件挂载：每次打开恢复面板都是全新状态 */}
      {restoreOpen && !isUnbound && (
        <RestoreWorkspacePanel open node={node} onClose={() => setRestoreOpen(false)} />
      )}
      {/* 换机指引：只读说明,非操作流 */}
      {migrateOpen && !isUnbound && (
        <MigrateWizard open node={node} onClose={() => setMigrateOpen(false)} />
      )}

      {/* A 方案进度: 节点级扇出计数(备份进行中), Redis 载体, 刷新可续 */}
      {progressData?.run && (
        <div className="mt-2 flex items-center gap-2 rounded-lg border border-dashed border-divider-deep px-3 py-2 system-xs-regular text-text-tertiary">
          <span aria-hidden className="i-ri-loader-4-line size-3.5 animate-spin text-text-accent" />
          {t(($) => $['backup.running'])}
          {' '}
          <span className="tabular-nums text-text-secondary">
            {progressData.run.done_count}
            /
            {progressData.run.total_count}
          </span>
        </div>
      )}

      {backupResults && (
        <div className="mt-2 flex flex-col gap-1 rounded-lg border border-dashed border-divider-deep px-3 py-2">
          <p className="system-xs-semibold text-text-secondary">
            {t(($) => $['backup.resultsTitle'])}
          </p>
          {backupResults.length === 0 ? (
            <p className="system-xs-regular text-text-tertiary">
              {t(($) => $['backup.resultEmpty'])}
            </p>
          ) : (
            <ul className="flex flex-col gap-1">
              {backupResults.map((item) => (
                <NodeBackupResultRow key={`${item.app_id}:${item.runtime_role}`} item={item} />
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  )
}
