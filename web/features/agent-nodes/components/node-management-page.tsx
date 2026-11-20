'use client'

import type { LogicalNodeView } from '../models'
import type { StatusDotStatus } from '@langgenius/dify-ui/status-dot'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import { useNodeMgmtList } from '../hooks/use-node-mgmt-list'
import { useDeleteAgentNode, useUnbindAgentNode } from '../hooks/use-node-mutations'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'
import { deriveEffectiveState } from '../models'
import { BindNodeDialog } from './bind-node-dialog'
import { ConfirmDialog } from './confirm-dialog'
import { CreateNodeDialog } from './create-node-dialog'
import { EditNodeDialog } from './edit-node-dialog'
import { NodeStatusBadge } from './logical-node-card'
import { LogicalNodeList } from './logical-node-list'
import { PhysicalNodePool } from './physical-node-pool'

type BindDialogState = {
  node: LogicalNodeView | null
  preselectedPhysicalId: string | null
}

type ConfirmState = {
  kind: 'delete' | 'unbind'
  node: LogicalNodeView
}

type SummaryTileKey = 'summary.total' | 'summary.onlineBound' | 'summary.offline' | 'summary.unboundResources'

type ConfirmDialogKey = 'delete.title' | 'delete.description' | 'delete.confirm' | 'unbind.title' | 'unbind.description' | 'unbind.confirm'

const CONFIRM_META: Record<ConfirmState['kind'], { title: ConfirmDialogKey, description: ConfirmDialogKey, confirm: ConfirmDialogKey }> = {
  delete: { title: 'delete.title', description: 'delete.description', confirm: 'delete.confirm' },
  unbind: { title: 'unbind.title', description: 'unbind.description', confirm: 'unbind.confirm' },
}

const LEGEND_ITEMS: { dot: StatusDotStatus, key: 'status.online' | 'status.offline' | 'status.unbound' | 'status.deploymentDisabled', descKey: 'legend.online' | 'legend.offline' | 'legend.unbound' | 'legend.deploymentDisabled' }[] = [
  { dot: 'success', key: 'status.online', descKey: 'legend.online' },
  { dot: 'warning', key: 'status.offline', descKey: 'legend.offline' },
  { dot: 'disabled', key: 'status.unbound', descKey: 'legend.unbound' },
  { dot: 'warning', key: 'status.deploymentDisabled', descKey: 'legend.deploymentDisabled' },
]

function SummaryTile({ label, value, tone }: { label: string, value: number, tone?: 'success' | 'warning' }) {
  return (
    <div className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4">
      <div
        className={cn(
          'title-2xl-semi-bold tabular-nums',
          tone === 'success' && 'text-text-success',
          tone === 'warning' && 'text-text-warning',
          !tone && 'text-text-primary',
        )}
      >
        {value}
      </div>
      <div className="mt-1 system-xs-regular text-text-tertiary">{label}</div>
    </div>
  )
}

export function NodeManagementPage() {
  const { t } = useTranslation('agentNodes')
  const { data: listData } = useNodeMgmtList()
  const { data: poolData } = usePhysicalNodePool()
  const deleteMutation = useDeleteAgentNode()
  const unbindMutation = useUnbindAgentNode()

  const [createOpen, setCreateOpen] = useState(false)
  const [editTarget, setEditTarget] = useState<LogicalNodeView | null>(null)
  const [bindState, setBindState] = useState<BindDialogState | null>(null)
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null)
  const [confirmError, setConfirmError] = useState<string | null>(null)

  const nodes = useMemo(() => listData?.nodes ?? [], [listData])
  const physicalNodes = useMemo(() => poolData?.physical_nodes ?? [], [poolData])

  const summaryTiles: { key: SummaryTileKey, value: number, tone?: 'success' | 'warning' }[] = useMemo(() => {
    let onlineBound = 0
    let offline = 0
    for (const node of nodes) {
      const { state } = deriveEffectiveState(node)
      if (state === 'online') onlineBound += 1
      if (state === 'offline') offline += 1
    }
    return [
      { key: 'summary.total', value: nodes.length },
      { key: 'summary.onlineBound', value: onlineBound, tone: 'success' as const },
      { key: 'summary.offline', value: offline, tone: 'warning' as const },
      { key: 'summary.unboundResources', value: physicalNodes.length },
    ]
  }, [nodes, physicalNodes])

  const openConfirm = (state: ConfirmState) => {
    setConfirmError(null)
    setConfirmState(state)
  }

  const handleConfirmAction = () => {
    if (!confirmState) return
    const { kind, node } = confirmState
    const options = {
      onSuccess: () => setConfirmState(null),
      onError: async (error: unknown) => {
        // 拆错误码: node_still_bound(仍绑物理机) vs node_owns_app_bindings(名下仍有应用)
        // 各自给准确文案, 不再笼统提示"可能仍有绑定"。
        if (kind === 'delete') {
          const parsed = await parseNodeMgmtError(error)
          const code = parsed?.code
          const key = code === 'node_still_bound'
            ? 'delete.errorStillBound'
            : code === 'node_owns_app_bindings'
              ? 'delete.errorOwnsApps'
              : 'delete.failed'
          setConfirmError(t(($) => $[key]))
        }
        else {
          setConfirmError(t(($) => $['unbind.failed']))
        }
      },
    }
    if (kind === 'delete') deleteMutation.mutate(node.node_id, options)
    else unbindMutation.mutate(node.node_id, options)
  }

  return (
    <div className="flex h-full flex-col gap-4 overflow-y-auto p-6">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="title-2xl-semi-bold text-text-primary">{t(($) => $['page.title'])}</h1>
          <p className="mt-1 system-sm-regular text-text-tertiary">{t(($) => $['page.subtitle'])}</p>
        </div>
        <Button variant="primary" className="shrink-0 gap-0.5" onClick={() => setCreateOpen(true)}>
          <span aria-hidden className="i-ri-add-line size-4" />
          {t(($) => $['page.create'])}
        </Button>
      </header>

      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {summaryTiles.map(tile => (
          <SummaryTile key={tile.key} label={t(($) => $[tile.key])} value={tile.value} tone={tile.tone} />
        ))}
      </div>

      <div data-testid="node-mgmt-legend" className="flex flex-wrap items-center gap-x-5 gap-y-2 system-xs-regular text-text-tertiary">
        {LEGEND_ITEMS.map(item => (
          <span key={item.key} className="inline-flex items-center gap-1.5">
            <NodeStatusBadge dot={item.dot} label={t(($) => $[item.key])} />
            {t(($) => $[item.descKey])}
          </span>
        ))}
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]">
        <LogicalNodeList
          onBindNode={node => setBindState({ node, preselectedPhysicalId: null })}
          onEditNode={node => setEditTarget(node)}
          onDeleteNode={node => openConfirm({ kind: 'delete', node })}
          onUnbindNode={node => openConfirm({ kind: 'unbind', node })}
        />
        <PhysicalNodePool
          onBindPhysical={physical => setBindState({ node: null, preselectedPhysicalId: physical.physical_node_id })}
        />
      </div>

      {/* 条件挂载：每次打开都是全新表单（eslint set-state-in-effect 约束下表单态只在挂载时初始化） */}
      {createOpen && (
        <CreateNodeDialog
          open
          existingNodeIds={nodes.map(node => node.node_id)}
          onClose={() => setCreateOpen(false)}
        />
      )}
      {editTarget && (
        <EditNodeDialog
          open
          node={editTarget}
          onClose={() => setEditTarget(null)}
        />
      )}
      {bindState && (
        <BindNodeDialog
          open
          node={bindState.node}
          preselectedPhysicalId={bindState.preselectedPhysicalId}
          onClose={() => setBindState(null)}
        />
      )}
      <ConfirmDialog
        open={confirmState !== null}
        title={confirmState ? t(($) => $[CONFIRM_META[confirmState.kind].title]) : ''}
        description={confirmState ? t(($) => $[CONFIRM_META[confirmState.kind].description]) : ''}
        confirmText={confirmState ? t(($) => $[CONFIRM_META[confirmState.kind].confirm]) : ''}
        loading={deleteMutation.isPending || unbindMutation.isPending}
        errorText={confirmError}
        onConfirm={handleConfirmAction}
        onClose={() => setConfirmState(null)}
      />
    </div>
  )
}
