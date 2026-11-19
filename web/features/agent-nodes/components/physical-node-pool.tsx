'use client'

import type { PhysicalNodeView } from '../models'
import { useEffect, useRef, useState } from 'react'
import { Button } from '@langgenius/dify-ui/button'
import { useTranslation } from 'react-i18next'
import { formatFileSize } from '@/utils/format'
import { useQueryClient } from '@tanstack/react-query'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'
import { agentNodePhysicalPoolKey, useWipePhysicalNode } from '@/service/agent-node-mgmt'
import { get } from '@/service/base'
import { NodeStatusBadge } from './logical-node-card'
import { ConfirmDialog } from './confirm-dialog'

export type PhysicalNodePoolProps = {
  onBindPhysical: (physical: PhysicalNodeView) => void
}

type WipeProgress = {
  nodeId: string
  totalDirs: number
  removedDirs: number
}

/** 右栏：真实节点资源池（交互 §1：只展示资源维度，不含业务配置）。 */
export function PhysicalNodePool({ onBindPhysical }: PhysicalNodePoolProps) {
  const { t } = useTranslation('agentNodes')
  const { data, isPending } = usePhysicalNodePool()
  const physicalNodes = data?.physical_nodes ?? []
  const wipe = useWipePhysicalNode()
  const queryClient = useQueryClient()
  const [wipeTarget, setWipeTarget] = useState<PhysicalNodeView | null>(null)
  const [wipeProgress, setWipeProgress] = useState<WipeProgress | null>(null)
  const pullTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // wiper 启动后备份拉取状态 (2s → 4s → 8s → 16s → 32s → 60s 封顶, 用户朝拭的中态)。节点完成
  // 时把状态 key 删掉(完即删); 控制面 status.running=false 时此条抵触.
  useEffect(() => {
    if (!wipeProgress) return
    const nodeId = wipeProgress.nodeId
    let cancelled = false
    let intervalMs = 2000

    const poll = async () => {
      if (cancelled) return
      try {
        const status = await get<{ running: boolean; removed_dirs?: number; total_dirs?: number }>(
          `/agent-nodes/mgmt/physical/${encodeURIComponent(nodeId)}/wipe-status`,
        )
        if (cancelled) return
        if (!status.running) {
          setWipeProgress(null)
          queryClient.invalidateQueries({ queryKey: agentNodePhysicalPoolKey })
          return
        }
        setWipeProgress((prev) =>
          prev && prev.nodeId === nodeId
            ? {
                ...prev,
                removedDirs: status.removed_dirs ?? prev.removedDirs,
                totalDirs: status.total_dirs ?? prev.totalDirs,
              }
            : prev,
        )
      } catch {
        // 控制面/节点瞬断: 下轮再拉
      }
      if (!cancelled) {
        pullTimerRef.current = setTimeout(poll, intervalMs)
        intervalMs = Math.min(intervalMs * 2, 60_000)
      }
    }

    poll()
    return () => {
      cancelled = true
      if (pullTimerRef.current) clearTimeout(pullTimerRef.current)
      pullTimerRef.current = null
    }
  }, [wipeProgress?.nodeId, queryClient])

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
                <>
                <ul className="flex flex-col gap-3">
                  {physicalNodes.map((physical) => {
                    const wipingThis = wipeProgress?.nodeId === physical.physical_node_id
                    return (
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
                        {wipingThis
                          ? (
                              <div className="mt-3 flex items-center gap-2 rounded-lg border border-dashed border-divider-deep px-3 py-2 system-xs-regular text-text-tertiary">
                                <span aria-hidden className="i-ri-loader-4-line size-3.5 animate-spin text-text-accent" />
                                {t(($) => $['pool.wiping'])}
                                {' '}
                                <span className="tabular-nums text-text-secondary">
                                  {wipeProgress.removedDirs}
                                  /
                                  {wipeProgress.totalDirs}
                                </span>
                              </div>
                            )
                          : (
                              <div className="mt-3 flex items-center gap-2">
                                <Button
                                  variant="primary"
                                  size="small"
                                  disabled={physical.internal_url === null}
                                  title={physical.internal_url === null ? t(($) => $['bind.internalUrlMissing']) : undefined}
                                  onClick={() => onBindPhysical(physical)}
                                >
                                  {t(($) => $['pool.bindTo'])}
                                </Button>
                                <Button
                                  variant="destructive"
                                  size="small"
                                  disabled={physical.internal_url === null}
                                  title={physical.internal_url === null ? t(($) => $['bind.internalUrlMissing']) : undefined}
                                  onClick={() => setWipeTarget(physical)}
                                >
                                  {t(($) => $['pool.wipeApps'])}
                                </Button>
                              </div>
                            )}
                      </li>
                    )
                  })}
                </ul>
                {wipeTarget && (
                  <ConfirmDialog
                    open
                    title={t(($) => $['pool.wipeTitle'], { name: wipeTarget.physical_node_id })}
                    description={t(($) => $['pool.wipeDesc'])}
                    confirmText={t(($) => $['pool.wipeConfirm'])}
                    loading={wipe.isPending}
                    errorText={wipe.isError ? (wipe.error as Error).message : null}
                    onConfirm={() => {
                      const target = wipeTarget.physical_node_id
                      wipe.mutate(target, {
                        onSuccess: (payload) => {
                          setWipeTarget(null)
                          setWipeProgress({
                            nodeId: target,
                            totalDirs: payload.total_dirs,
                            removedDirs: 0,
                          })
                        },
                      })
                    }}
                    onClose={() => setWipeTarget(null)}
                  />
                )}
                </>
              )}
      </div>
    </section>
  )
}