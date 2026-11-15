'use client'

import type { StatusDotStatus } from '@langgenius/dify-ui/status-dot'
import type { ReactNode } from 'react'
import type { LogicalNodeView, NodeEffectiveState } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { useTranslation } from 'react-i18next'
import { deriveEffectiveState } from '../models'
import { NodeCardActions } from './node-card-actions'

type StatusBadgeKey = 'status.online' | 'status.offline' | 'status.unbound' | 'status.heartbeatStale' | 'status.deploymentDisabled'

const EFFECTIVE_STATE_BADGES: Record<NodeEffectiveState, { dot: StatusDotStatus, key: StatusBadgeKey }> = {
  unbound: { dot: 'disabled', key: 'status.unbound' },
  online: { dot: 'success', key: 'status.online' },
  offline: { dot: 'warning', key: 'status.offline' },
  'heartbeat-stale': { dot: 'warning', key: 'status.heartbeatStale' },
}

/**
 * 状态徽标：文字标签 + 状态点双表达（交互 §8：不只靠颜色）。
 * 「已停用投放」是追加徽标，不替换主徽标。
 */
export function NodeStatusBadge({ dot, label }: { dot: StatusDotStatus, label: string }) {
  return (
    <span className="inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-md border-[0.5px] border-components-panel-border bg-components-panel-on-panel-item-bg px-2 system-xs-medium text-text-secondary">
      <StatusDot status={dot} size="small" aria-hidden="true" />
      {label}
    </span>
  )
}

function MetaItem({ label, children }: { label: string, children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="system-xs-regular text-text-tertiary">{label}</dt>
      <dd className="system-sm-regular truncate text-text-secondary">{children}</dd>
    </div>
  )
}

export type LogicalNodeCardProps = {
  node: LogicalNodeView
  onBind: (node: LogicalNodeView) => void
  onEdit: (node: LogicalNodeView) => void
  onDelete: (node: LogicalNodeView) => void
  onUnbind: (node: LogicalNodeView) => void
}

export function LogicalNodeCard({ node, onBind, onEdit, onDelete, onUnbind }: LogicalNodeCardProps) {
  const { t } = useTranslation('agentNodes')
  const { state, deploymentDisabled } = deriveEffectiveState(node)
  const isUnbound = state === 'unbound'
  const badge = EFFECTIVE_STATE_BADGES[state]

  return (
    <li
      className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4"
      data-node-id={node.node_id}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-baseline gap-2">
            <h3 className="system-md-semibold truncate text-text-primary">{node.display_name}</h3>
            <span className="system-xs-regular truncate text-text-tertiary">{node.node_id}</span>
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
        {isUnbound
          ? (
              <>
                <Button variant="primary" size="small" onClick={() => onBind(node)}>
                  {t(($) => $['actions.bind'])}
                </Button>
                <Button variant="secondary" size="small" onClick={() => onEdit(node)}>
                  {t(($) => $['actions.edit'])}
                </Button>
                <Button variant="secondary" tone="destructive" size="small" onClick={() => onDelete(node)}>
                  {t(($) => $['actions.delete'])}
                </Button>
              </>
            )
          : (
              <>
                <Button variant="secondary" size="small" onClick={() => onEdit(node)}>
                  {t(($) => $['actions.edit'])}
                </Button>
                <Button variant="secondary" tone="destructive" size="small" onClick={() => onUnbind(node)}>
                  {t(($) => $['actions.unbind'])}
                </Button>
              </>
            )}
        {/* D3 运行时动作接缝：下线/上线/停用投放/恢复投放/换机 */}
        <NodeCardActions node={node} />
      </div>
    </li>
  )
}
