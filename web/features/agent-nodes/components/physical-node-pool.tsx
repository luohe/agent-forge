'use client'

import type { PhysicalNodeView } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { useTranslation } from 'react-i18next'
import { formatFileSize } from '@/utils/format'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'
import { NodeStatusBadge } from './logical-node-card'

export type PhysicalNodePoolProps = {
  onBindPhysical: (physical: PhysicalNodeView) => void
}

/** 右栏：真实节点资源池（交互 §1：只展示资源维度，不含业务配置）。 */
export function PhysicalNodePool({ onBindPhysical }: PhysicalNodePoolProps) {
  const { t } = useTranslation('agentNodes')
  const { data, isPending } = usePhysicalNodePool()
  const physicalNodes = data?.physical_nodes ?? []

  return (
    <section
      aria-label={t(($) => $['pool.title'])}
      className="min-w-0 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg"
    >
      <div className="flex items-center justify-between gap-3 border-b border-divider-subtle px-4 py-3">
        <h2 className="system-md-semibold text-text-primary">{t(($) => $['pool.title'])}</h2>
        {!isPending && (
          <span className="system-xs-regular tabular-nums text-text-tertiary">
            {t(($) => $['status.unbound'])}
            {' '}
            {physicalNodes.length}
          </span>
        )}
      </div>
      <div className="p-3">
        {isPending
          ? (
              <p className="system-sm-regular text-text-tertiary">{t(($) => $['pool.loading'])}</p>
            )
          : physicalNodes.length === 0
            ? (
                <p className="rounded-xl border border-dashed border-divider-deep p-6 text-center system-sm-regular text-text-tertiary">
                  {t(($) => $['pool.empty'])}
                </p>
              )
            : (
                <ul className="flex flex-col gap-3">
                  {physicalNodes.map(physical => (
                    <li
                      key={physical.physical_node_id}
                      className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-4"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <NodeStatusBadge
                          dot={physical.heartbeat_alive ? 'success' : 'warning'}
                          label={physical.heartbeat_alive ? t(($) => $['status.online']) : t(($) => $['status.offline'])}
                        />
                        <span className="truncate font-mono system-xs-regular text-text-secondary">{physical.physical_node_id}</span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 system-xs-regular text-text-tertiary">
                        <span className="truncate">{physical.internal_url ?? t(($) => $['card.none'])}</span>
                        <span>
                          {t(($) => $['card.diskFree'])}
                          {' '}
                          <span className="system-xs-medium text-text-secondary">
                            {physical.disk_free_gb === null ? t(($) => $['card.none']) : formatFileSize(physical.disk_free_gb * 1024 ** 3)}
                          </span>
                        </span>
                      </div>
                      <div className="mt-3">
                        <Button
                          variant="primary"
                          size="small"
                          disabled={physical.internal_url === null}
                          title={physical.internal_url === null ? t(($) => $['bind.internalUrlMissing']) : undefined}
                          onClick={() => onBindPhysical(physical)}
                        >
                          {t(($) => $['pool.bindTo'])}
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
      </div>
    </section>
  )
}
