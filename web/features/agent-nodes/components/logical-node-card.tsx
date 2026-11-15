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
import { parseWorkspaceBackupError, useBackupNode } from '@/service/agent-workspace-backup'
import { formatFileSize } from '@/utils/format'
import { deriveEffectiveState } from '../models'
import { NodeCardActions } from './node-card-actions'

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
 * 状态徽标：文字标签 + 状态点双表达（交互 §8：不只靠颜色）。
 * 「已停用投放」是追加徽标，不替换主徽标。
 */
export function NodeStatusBadge({ dot, label }: { dot: StatusDotStatus; label: string }) {
  return (
    <span className="inline-flex h-6 items-center gap-1.5 rounded-md border-[0.5px] border-components-panel-border bg-components-panel-on-panel-item-bg px-2 system-xs-medium whitespace-nowrap text-text-secondary">
      <StatusDot status={dot} size="small" aria-hidden="true" />
      {label}
    </span>
  )
}

function MetaItem({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="system-xs-regular text-text-tertiary">{label}</dt>
      <dd className="truncate system-sm-regular text-text-secondary">{children}</dd>
    </div>
  )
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
  const backupNode = useBackupNode()
  const [backupResults, setBackupResults] = useState<NodeBackupResultItem[] | null>(null)

  // FR-7 节点级一键备份：单个失败不阻断其余（部分成功语义在 Console 编排内完成）。
  const handleBackupAll = () => {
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
      className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4"
      data-node-id={node.node_id}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-baseline gap-2">
            <h3 className="truncate system-md-semibold text-text-primary">{node.display_name}</h3>
            <span className="truncate system-xs-regular text-text-tertiary">{node.node_id}</span>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <NodeStatusBadge dot={badge.dot} label={t(($) => $[badge.key])} />
          {deploymentDisabled && (
            <NodeStatusBadge dot="warning" label={t(($) => $['status.deploymentDisabled'])} />
          )}
        </div>
      </div>

      <dl className={cn('mt-3 grid grid-cols-2 gap-x-4 gap-y-2 md:grid-cols-3')}>
        <MetaItem label={t(($) => $['card.boundPhysical'])}>
          {node.physical_node_id ?? t(($) => $['card.notBound'])}
        </MetaItem>
        <MetaItem label={t(($) => $['card.internalUrl'])}>
          {node.internal_url ?? t(($) => $['card.none'])}
        </MetaItem>
        <MetaItem label={t(($) => $['card.heartbeat'])}>
          {isUnbound
            ? t(($) => $['card.none'])
            : node.heartbeat_alive
              ? t(($) => $['card.heartbeatNormal'])
              : t(($) => $['card.heartbeatLost'])}
        </MetaItem>
        <MetaItem label={t(($) => $['card.appCount'])}>{node.app_count}</MetaItem>
        <MetaItem label={t(($) => $['card.diskFree'])}>
          {node.disk_free_pct === null ? t(($) => $['card.none']) : `${node.disk_free_pct}%`}
        </MetaItem>
      </dl>

      <div className="mt-3 flex items-center gap-2 border-t border-divider-subtle pt-3">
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
            <Button variant="secondary" size="small" onClick={() => onEdit(node)}>
              {t(($) => $['actions.edit'])}
            </Button>
            <Button
              variant="secondary"
              tone="destructive"
              size="small"
              onClick={() => onUnbind(node)}
            >
              {t(($) => $['actions.unbind'])}
            </Button>
          </>
        )}
        {/* agent-workspace-backup FR-6 修订：节点卡独立「备份全部应用」入口（未绑定节点无名下应用，不渲染） */}
        {!isUnbound && (
          <Button
            variant="secondary"
            size="small"
            loading={backupNode.isPending}
            disabled={backupNode.isPending}
            onClick={handleBackupAll}
          >
            {t(($) => $['backup.cardAction'])}
          </Button>
        )}
        {/* D3 运行时动作接缝：下线/上线/停用投放/恢复投放/换机 */}
        <NodeCardActions node={node} />
      </div>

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
