'use client'

import type { ReactNode } from 'react'
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogCloseButton, DialogContent, DialogDescription, DialogTitle } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { toast } from '@langgenius/dify-ui/toast'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import { useCreateAgentNode } from '../hooks/use-node-mutations'

export type CreateNodeDialogProps = {
  open: boolean
  /** 现有逻辑节点的 node_id 列表（新建重名即时校验用）。 */
  existingNodeIds: string[]
  onClose: () => void
}

type CreateFieldKey = 'create.nodeIdLabel' | 'create.displayNameLabel' | 'create.allowedTenantsLabel' | 'create.maxAppsLabel'

function FieldRow({
  fieldId,
  label,
  children,
  error,
}: {
  fieldId: string
  label: string
  children: ReactNode
  error?: string | null
}) {
  return (
    <div className="block">
      <label htmlFor={fieldId} className="mb-1 block system-sm-medium text-text-secondary">
        {label}
      </label>
      {children}
      {error && (
        <span role="alert" className="mt-1 block system-xs-regular text-text-destructive">
          {error}
        </span>
      )}
    </div>
  )
}

export function CreateNodeDialog({ open, existingNodeIds, onClose }: CreateNodeDialogProps) {
  const baseId = useId()
  const { t } = useTranslation('agentNodes')
  const { t: tCommon } = useTranslation('common')
  const createMutation = useCreateAgentNode()

  const [nodeId, setNodeId] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [allowedTenants, setAllowedTenants] = useState('')
  const [maxApps, setMaxApps] = useState('')
  const [submitted, setSubmitted] = useState(false)
  const [serverNodeIdError, setServerNodeIdError] = useState<string | null>(null)
  const [maxAppsError, setMaxAppsError] = useState<string | null>(null)

  const validateNodeId = (value: string): string | null => {
    const trimmed = value.trim()
    if (!trimmed) return t(($) => $['create.errorNodeIdRequired'])
    if (trimmed.length > 255) return t(($) => $['create.errorNodeIdTooLong'])
    if (existingNodeIds.includes(trimmed)) return t(($) => $['create.errorNodeIdConflict'])
    return null
  }

  // 即时校验：非空输入立即提示超长/重名；必填错误在提交后展示
  const clientNodeIdError = nodeId === '' && !submitted ? null : validateNodeId(nodeId)
  const nodeIdError = clientNodeIdError ?? serverNodeIdError

  const parseMaxApps = (): number | null | undefined => {
    const text = maxApps.trim()
    if (text === '') return null
    const parsed = Number(text)
    if (!Number.isInteger(parsed) || parsed <= 0) return undefined
    return parsed
  }

  const handleSubmit = () => {
    setSubmitted(true)
    if (validateNodeId(nodeId)) return

    const parsedMaxApps = parseMaxApps()
    if (parsedMaxApps === undefined) {
      setMaxAppsError(t(($) => $['create.errorMaxAppsInvalid']))
      return
    }
    setMaxAppsError(null)
    if (createMutation.isPending) return

    createMutation.mutate(
      {
        node_id: nodeId.trim(),
        display_name: displayName.trim(),
        allowed_tenants: allowedTenants.trim(),
        max_apps: parsedMaxApps,
      },
      {
        onSuccess: () => onClose(),
        onError: (error) => {
          void (async () => {
            const parsed = await parseNodeMgmtError(error)
            if (parsed?.code === 'node_id_conflict') {
              // 重名内联提示并保留输入（交互 §7）
              setServerNodeIdError(t(($) => $['create.errorNodeIdConflict']))
            }
            else {
              toast.error(t(($) => $['create.failed']))
            }
          })()
        },
      },
    )
  }

  const fieldLabel = (key: CreateFieldKey) => t(($) => $[key])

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
            {t(($) => $['create.title'])}
          </DialogTitle>
          <DialogDescription className="sr-only">{t(($) => $['create.title'])}</DialogDescription>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pb-2">
          <FieldRow fieldId={`${baseId}-node-id`} label={fieldLabel('create.nodeIdLabel')} error={nodeIdError}>
            <Input
              id={`${baseId}-node-id`}
              value={nodeId}
              onValueChange={(value) => {
                setNodeId(value)
                setServerNodeIdError(null)
              }}
              maxLength={256}
              autoComplete="off"
            />
          </FieldRow>
          <FieldRow fieldId={`${baseId}-display-name`} label={fieldLabel('create.displayNameLabel')}>
            <Input id={`${baseId}-display-name`} value={displayName} onValueChange={setDisplayName} autoComplete="off" />
          </FieldRow>
          <FieldRow fieldId={`${baseId}-allowed-tenants`} label={fieldLabel('create.allowedTenantsLabel')}>
            <Input
              id={`${baseId}-allowed-tenants`}
              value={allowedTenants}
              onValueChange={setAllowedTenants}
              placeholder={t(($) => $['create.allowedTenantsPlaceholder'])}
              autoComplete="off"
            />
          </FieldRow>
          <FieldRow fieldId={`${baseId}-max-apps`} label={fieldLabel('create.maxAppsLabel')} error={maxAppsError}>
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
          </FieldRow>
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-divider-subtle px-6 py-4">
          <Button size="medium" onClick={onClose} disabled={createMutation.isPending}>
            {tCommon(($) => $['operation.cancel'])}
          </Button>
          <Button size="medium" variant="primary" loading={createMutation.isPending} onClick={handleSubmit}>
            {t(($) => $['create.submit'])}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
