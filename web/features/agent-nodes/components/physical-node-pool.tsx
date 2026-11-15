'use client'

import type { PhysicalNodeView } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { useTranslation } from 'react-i18next'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'

export type PhysicalNodePoolProps = {
  onBindPhysical: (physical: PhysicalNodeView) => void
}

/** 右栏：真实节点资源池（交互 §1：只展示资源维度，不含业务配置）。 */
export function PhysicalNodePool({ onBindPhysical }: PhysicalNodePoolProps) {
  const { t } = useTranslation('agentNodes')
  const { data, isPending } = usePhysicalNodePool()
  const physicalNodes = data?.physical_nodes ?? []

  return (
    <section aria-label={t(($) => $['pool.title'])} className="min-w-0">
      <h2 className="system-md-semibold text-text-primary">{t(($) => $['pool.title'])}</h2>
      {isPending
        ? (
            <p className="mt-3 system-sm-regular text-text-tertiary">{t(($) => $['pool.loading'])}</p>
          )
        : physicalNodes.length === 0
          ? (
              <p className="mt-3 rounded-xl border border-dashed border-divider-deep p-6 text-center system-sm-regular text-text-tertiary">
                {t(($) => $['pool.empty'])}
              </p>
            )
          : (
              <ul className="mt-3 flex flex-col gap-3">
                {physicalNodes.map(physical => (
                  <li
                    key={physical.physical_node_id}
                    className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4"
                  >
                    <div className="flex items-center gap-1.5">
                      <StatusDot status={physical.heartbeat_alive ? 'success' : 'warning'} size="small" aria-hidden="true" />
                      <span className="system-sm-semibold truncate text-text-primary">{physical.physical_node_id}</span>
                    </div>
                    <div className="mt-2 flex flex-col gap-1 system-xs-regular text-text-tertiary">
                      <span className="truncate">
                        {t(($) => $['card.internalUrl'])}
                        {': '}
                        {physical.internal_url ?? t(($) => $['card.none'])}
                      </span>
                      <span>
                        {t(($) => $['card.heartbeat'])}
                        {': '}
                        {physical.heartbeat_alive ? t(($) => $['card.heartbeatNormal']) : t(($) => $['card.heartbeatLost'])}
                      </span>
                      <span>
                        {t(($) => $['card.diskFree'])}
                        {': '}
                        {physical.disk_free_pct === null ? t(($) => $['card.none']) : `${physical.disk_free_pct}%`}
                      </span>
                    </div>
                    <div className="mt-3">
                      <Button
                        variant="secondary"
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
    </section>
  )
}
