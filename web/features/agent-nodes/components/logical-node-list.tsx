'use client'

import type { LogicalNodeView } from '../models'
import { useTranslation } from 'react-i18next'
import { useNodeMgmtList } from '../hooks/use-node-mgmt-list'
import { LogicalNodeCard } from './logical-node-card'

export type LogicalNodeListProps = {
  onBindNode: (node: LogicalNodeView) => void
  onEditNode: (node: LogicalNodeView) => void
  onDeleteNode: (node: LogicalNodeView) => void
  onUnbindNode: (node: LogicalNodeView) => void
}

export function LogicalNodeList({ onBindNode, onEditNode, onDeleteNode, onUnbindNode }: LogicalNodeListProps) {
  const { t } = useTranslation('agentNodes')
  const { data, isPending } = useNodeMgmtList()
  const nodes = data?.nodes ?? []

  return (
    <section
      aria-label={t(($) => $['logicalList.title'])}
      className="min-w-0 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg"
    >
      <div className="flex items-center justify-between gap-3 border-b border-divider-subtle px-4 py-3">
        <h2 className="system-md-semibold text-text-primary">{t(($) => $['logicalList.title'])}</h2>
        {!isPending && (
          <span className="system-xs-regular tabular-nums text-text-tertiary">{nodes.length}</span>
        )}
      </div>
      <div className="p-3">
        {isPending
          ? (
              <p className="system-sm-regular text-text-tertiary">{t(($) => $['logicalList.loading'])}</p>
            )
          : nodes.length === 0
            ? (
                <p className="rounded-xl border border-dashed border-divider-deep p-6 text-center system-sm-regular text-text-tertiary">
                  {t(($) => $['logicalList.empty'])}
                </p>
              )
            : (
                <ul className="flex flex-col gap-3">
                  {nodes.map(node => (
                    <LogicalNodeCard
                      key={node.node_id}
                      node={node}
                      onBind={onBindNode}
                      onEdit={onEditNode}
                      onDelete={onDeleteNode}
                      onUnbind={onUnbindNode}
                    />
                  ))}
                </ul>
              )}
      </div>
    </section>
  )
}
