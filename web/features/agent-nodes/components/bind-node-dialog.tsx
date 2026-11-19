'use client'

import type { LogicalNodeView } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogCloseButton, DialogContent, DialogDescription, DialogTitle } from '@langgenius/dify-ui/dialog'
import { RadioGroup, RadioItem } from '@langgenius/dify-ui/radio'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import { formatFileSize } from '@/utils/format'
import { useNodeMgmtList } from '../hooks/use-node-mgmt-list'
import { useBindAgentNode } from '../hooks/use-node-mutations'
import { usePhysicalNodePool } from '../hooks/use-physical-node-pool'

export type BindNodeDialogProps = {
  open: boolean
  /** 从逻辑节点卡片打开时为该节点（固定目标）；从资源池卡片打开时为 null（对话框内选逻辑节点）。 */
  node: LogicalNodeView | null
  /** 从资源池「绑定到…」打开时的预选物理节点 id。 */
  preselectedPhysicalId?: string | null
  onClose: () => void
}

export function BindNodeDialog({ open, node, preselectedPhysicalId = null, onClose }: BindNodeDialogProps) {
  const { t } = useTranslation('agentNodes')
  const { t: tCommon } = useTranslation('common')
  const { data: listData } = useNodeMgmtList()
  const { data: poolData } = usePhysicalNodePool()
  const bindMutation = useBindAgentNode()

  // 选中态只在挂载时初始化（页面按条件挂载该对话框；资源池入口预选 preselectedPhysicalId）
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(node?.node_id ?? null)
  const [selectedPhysicalId, setSelectedPhysicalId] = useState<string | null>(preselectedPhysicalId ?? null)
  const [errorText, setErrorText] = useState<string | null>(null)

  const physicalNodes = poolData?.physical_nodes ?? []
  // 从资源池入口进来时，只列未绑定的逻辑节点作为绑定目标
  const unboundLogicalNodes = (listData?.nodes ?? []).filter(item => item.physical_node_id === null)

  const selectedPhysical = physicalNodes.find(item => item.physical_node_id === selectedPhysicalId) ?? null
  const canConfirm
    = !!selectedNodeId
      && !!selectedPhysical
      && selectedPhysical.internal_url !== null
      && !bindMutation.isPending

  const mapError = async (error: unknown) => {
    const parsed = await parseNodeMgmtError(error)
    const codeMap: Record<string, string> = {
      binding_conflict: t(($) => $['bind.errorConflict']),
      physical_node_unavailable: t(($) => $['bind.errorPhysicalUnavailable']),
    }
    setErrorText(parsed?.code ? (codeMap[parsed.code] ?? t(($) => $['bind.failed'])) : null)
    if (!parsed?.code)
      toast.error(t(($) => $['bind.failed']))
  }

  const handleConfirm = () => {
    if (!selectedNodeId || !selectedPhysical?.internal_url) return
    setErrorText(null)
    bindMutation.mutate(
      {
        nodeId: selectedNodeId,
        payload: {
          physical_node_id: selectedPhysical.physical_node_id,
          internal_url: selectedPhysical.internal_url,
        },
      },
      {
        onSuccess: () => onClose(),
        onError: (error) => {
          void mapError(error)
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
          <DialogTitle className="system-md-semibold text-text-primary">
            {t(($) => $['bind.title'])}
          </DialogTitle>
          <DialogDescription className="sr-only">{t(($) => $['bind.title'])}</DialogDescription>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pb-2">
          {!node && (
            <fieldset className="min-w-0">
              <legend className="system-sm-medium text-text-secondary">{t(($) => $['bind.pickLogical'])}</legend>
              {unboundLogicalNodes.length === 0
                ? (
                    <p className="mt-2 rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
                      {t(($) => $['bind.emptyLogical'])}
                    </p>
                  )
                : (
                    <RadioGroup
                      value={selectedNodeId ?? ''}
                      onValueChange={value => setSelectedNodeId(value)}
                      aria-label={t(($) => $['bind.pickLogical'])}
                      className="mt-2 flex-col items-stretch gap-2"
                    >
                      {unboundLogicalNodes.map(item => (
                        <RadioItem
                          key={item.node_id}
                          value={item.node_id}
                          className="flex w-full cursor-pointer items-center gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2 text-left outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid data-checked:border-state-accent-solid data-checked:bg-state-accent-hover"
                        >
                          <span className="min-w-0">
                            <span className="system-sm-medium block truncate text-text-primary">{item.display_name}</span>
                            <span className="system-xs-regular block truncate text-text-tertiary">{item.node_id}</span>
                          </span>
                        </RadioItem>
                      ))}
                    </RadioGroup>
                  )}
            </fieldset>
          )}

          <fieldset className="min-w-0">
            <legend className="system-sm-medium text-text-secondary">{t(($) => $['bind.pickPhysical'])}</legend>
            {physicalNodes.length === 0
              ? (
                  <p className="mt-2 rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
                    {t(($) => $['bind.emptyPhysical'])}
                  </p>
                )
              : (
                  <RadioGroup
                    value={selectedPhysicalId ?? ''}
                    onValueChange={value => setSelectedPhysicalId(value)}
                    aria-label={t(($) => $['bind.pickPhysical'])}
                    className="mt-2 flex-col items-stretch gap-2"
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
                            <span className="system-sm-medium block truncate text-text-primary">{item.physical_node_id}</span>
                            <span className="system-xs-regular block truncate text-text-tertiary">
                              {item.internal_url ?? t(($) => $['card.none'])}
                              {' · '}
                              {t(($) => $['card.diskFree'])}
                              {' '}
                              {item.disk_free_gb === null ? t(($) => $['card.none']) : formatFileSize(item.disk_free_gb * 1024 ** 3)}
                            </span>
                            {missingUrl && (
                              <span className="system-xs-regular block text-text-warning">
                                {t(($) => $['bind.internalUrlMissing'])}
                              </span>
                            )}
                          </span>
                        </RadioItem>
                      )
                    })}
                  </RadioGroup>
                )}
          </fieldset>

          {errorText && (
            <p role="alert" className="system-sm-regular text-text-destructive">
              {errorText}
            </p>
          )}
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-divider-subtle px-6 py-4">
          <Button size="medium" onClick={onClose} disabled={bindMutation.isPending}>
            {tCommon(($) => $['operation.cancel'])}
          </Button>
          <Button size="medium" variant="primary" disabled={!canConfirm} loading={bindMutation.isPending} onClick={handleConfirm}>
            {t(($) => $['bind.confirm'])}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
