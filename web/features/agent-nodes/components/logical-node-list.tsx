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
    <section aria-label={t(($) => $['logicalList.title'])} className="min-w-0">
      <h2 className="system-md-semibold text-text-primary">{t(($) => $['logicalList.title'])}</h2>
      {isPending
        ? (
            <p className="mt-3 system-sm-regular text-text-tertiary">{t(($) => $['logicalList.loading'])}</p>
          )
        : nodes.length === 0
          ? (
              <p className="mt-3 rounded-xl border border-dashed border-divider-deep p-6 text-center system-sm-regular text-text-tertiary">
                {t(($) => $['logicalList.empty'])}
              </p>
            )
          : (
              <ul className="mt-3 flex flex-col gap-3">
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
    </section>
  )
}
