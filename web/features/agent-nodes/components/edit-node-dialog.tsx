'use client'

import type { LogicalNodeView } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogCloseButton, DialogContent, DialogDescription, DialogTitle } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { toast } from '@langgenius/dify-ui/toast'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useUpdateAgentNode } from '../hooks/use-node-mutations'

export type EditNodeDialogProps = {
  open: boolean
  node: LogicalNodeView | null
  onClose: () => void
}

export function EditNodeDialog({ open, node, onClose }: EditNodeDialogProps) {
  const baseId = useId()
  const { t } = useTranslation('agentNodes')
  const { t: tCommon } = useTranslation('common')
  const updateMutation = useUpdateAgentNode()

  // 表单态只在挂载时从 node 初始化（页面按条件挂载该对话框，node 变化即重挂载）
  const [displayName, setDisplayName] = useState(node?.display_name ?? '')
  const [allowedTenants, setAllowedTenants] = useState(node?.allowed_tenants ?? '')
  const [maxApps, setMaxApps] = useState(node?.max_apps === null || node == null ? '' : String(node.max_apps))
  const [maxAppsError, setMaxAppsError] = useState<string | null>(null)

  const handleSubmit = () => {
    if (!node || updateMutation.isPending) return
    const text = maxApps.trim()
    let parsedMaxApps: number | null = null
    if (text !== '') {
      const parsed = Number(text)
      if (!Number.isInteger(parsed) || parsed <= 0) {
        setMaxAppsError(t(($) => $['create.errorMaxAppsInvalid']))
        return
      }
      parsedMaxApps = parsed
    }
    setMaxAppsError(null)

    updateMutation.mutate(
      {
        nodeId: node.node_id,
        payload: {
          display_name: displayName.trim(),
          allowed_tenants: allowedTenants.trim(),
          max_apps: parsedMaxApps,
        },
      },
      {
        onSuccess: () => onClose(),
        onError: () => toast.error(t(($) => $['edit.failed'])),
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
            {t(($) => $['edit.title'])}
          </DialogTitle>
          <DialogDescription className="sr-only">{t(($) => $['edit.title'])}</DialogDescription>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pb-2">
          {/* node_id 创建后不可改（交互 §3.1），只读回显 */}
          <div className="block">
            <label htmlFor={`${baseId}-node-id`} className="mb-1 block system-sm-medium text-text-secondary">
              {t(($) => $['create.nodeIdLabel'])}
            </label>
            <Input id={`${baseId}-node-id`} value={node?.node_id ?? ''} disabled readOnly />
          </div>
          <div className="block">
            <label htmlFor={`${baseId}-display-name`} className="mb-1 block system-sm-medium text-text-secondary">
              {t(($) => $['create.displayNameLabel'])}
            </label>
            <Input id={`${baseId}-display-name`} value={displayName} onValueChange={setDisplayName} autoComplete="off" />
          </div>
          <div className="block">
            <label htmlFor={`${baseId}-allowed-tenants`} className="mb-1 block system-sm-medium text-text-secondary">
              {t(($) => $['create.allowedTenantsLabel'])}
            </label>
            <Input
              id={`${baseId}-allowed-tenants`}
              value={allowedTenants}
              onValueChange={setAllowedTenants}
              placeholder={t(($) => $['create.allowedTenantsPlaceholder'])}
              autoComplete="off"
            />
          </div>
          <div className="block">
            <label htmlFor={`${baseId}-max-apps`} className="mb-1 block system-sm-medium text-text-secondary">
              {t(($) => $['create.maxAppsLabel'])}
            </label>
            <Input
              id={`${baseId}-max-apps`}
              value={maxApps}
              onValueChange={(value) => {
                setMaxApps(value)
                setMaxAppsError(null)
              }}
              placeholder={t(($) => $['create.maxAppsPlaceholder'])}
              inputMode="numeric"
              autoComplete="off"
            />
            {maxAppsError && (
              <span role="alert" className="mt-1 block system-xs-regular text-text-destructive">
                {maxAppsError}
              </span>
            )}
          </div>
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-divider-subtle px-6 py-4">
          <Button size="medium" onClick={onClose} disabled={updateMutation.isPending}>
            {tCommon(($) => $['operation.cancel'])}
          </Button>
          <Button size="medium" variant="primary" loading={updateMutation.isPending} onClick={handleSubmit}>
            {t(($) => $['edit.submit'])}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
