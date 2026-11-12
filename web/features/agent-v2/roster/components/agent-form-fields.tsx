import type { AgentNodePlacementItem } from '@dify/contracts/api/console/agent-nodes/types.gen'
import type { AgentIconSelection } from './agent-form'
import { Field, FieldControl, FieldError, FieldLabel } from '@langgenius/dify-ui/field'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
} from '@langgenius/dify-ui/select'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useTranslation } from 'react-i18next'
import AppIcon from '@/app/components/base/app-icon'
import { isAgentNodeSelectable } from '@/service/agent-nodes'

type AgentNodeOption = Pick<
  AgentNodePlacementItem,
  'node_id' | 'display_name' | 'online' | 'heartbeat_alive' | 'remaining_slots' | 'disk_free_gb'
>

type AgentFormFieldsProps = {
  description: string
  diskMinFreeGb: number
  icon: AgentIconSelection
  iconAriaLabel: string
  name: string
  nodeId: string
  nodes: AgentNodeOption[]
  nodesPending: boolean
  onDescriptionChange: (description: string) => void
  onIconClick: () => void
  onNameChange: (name: string) => void
  onNodeChange: (nodeId: string) => void
  onRoleChange: (role: string) => void
  role: string
}

export function AgentFormFields({
  description,
  diskMinFreeGb,
  icon,
  iconAriaLabel,
  name,
  nodeId,
  nodes,
  nodesPending,
  onDescriptionChange,
  onIconClick,
  onNameChange,
  onNodeChange,
  onRoleChange,
  role,
}: AgentFormFieldsProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const selectableNodes = nodes.filter((node) => isAgentNodeSelectable(node, diskMinFreeGb))
  const selectedNode = nodes.find((node) => node.node_id === nodeId)
  const slotsLabel = (node: AgentNodeOption) => {
    if (node.remaining_slots === null || node.remaining_slots === undefined)
      return t(($) => $['roster.createForm.nodeSlotsUnlimited'])

    return t(($) => $['roster.createForm.nodeSlotsLeft'], { count: node.remaining_slots })
  }
  const unavailableLabel = (node: AgentNodeOption) => {
    if (!node.online) return t(($) => $['roster.createForm.nodeStatusOffline'])
    if (!node.heartbeat_alive) return t(($) => $['roster.createForm.nodeStatusUnhealthy'])
    if (diskMinFreeGb > 0 && (node.disk_free_gb ?? 0) < diskMinFreeGb)
      return t(($) => $['roster.createForm.nodeStatusDiskLow'])
    return t(($) => $['roster.createForm.nodeStatusFull'])
  }

  return (
    <div className="space-y-5 px-6 py-3">
      <div className="flex items-end gap-4 pb-2">
        <button
          type="button"
          aria-label={iconAriaLabel}
          className="shrink-0 rounded-full outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid"
          onClick={onIconClick}
        >
          <AppIcon
            size="xxl"
            rounded
            className="size-16 cursor-pointer"
            iconType={icon.type === 'link' ? 'image' : icon.type}
            icon={icon.type === 'emoji' ? icon.icon : undefined}
            background={icon.type === 'emoji' ? icon.background : undefined}
            imageUrl={icon.type === 'emoji' ? undefined : icon.url}
          />
        </button>
        <div className="flex min-w-0 flex-1 gap-3 pb-1">
          <Field
            name="name"
            className="relative min-w-0 flex-1"
            validate={(value) => {
              if (typeof value === 'string' && value.length > 0 && !value.trim())
                return t(($) => $['roster.createForm.nameRequired'])

              return null
            }}
          >
            <FieldLabel>{t(($) => $['roster.createForm.nameLabel'])}</FieldLabel>
            <FieldControl
              autoComplete="off"
              // oxlint-disable-next-line jsx-a11y/no-autofocus -- Agent roster dialogs open from explicit commands, and the name field is the primary editable control.
              autoFocus
              maxLength={255}
              onValueChange={onNameChange}
              placeholder={t(($) => $['roster.createForm.namePlaceholder'])}
              required
              value={name}
            />
            <div className="absolute top-full left-0 mt-1">
              <FieldError match="valueMissing">
                {t(($) => $['roster.createForm.nameRequired'])}
              </FieldError>
              <FieldError match="customError" />
            </div>
          </Field>
          <Field name="role" className="relative min-w-0 flex-1">
            <FieldLabel>
              {t(($) => $['roster.createForm.roleLabel'])}
              <span className="ml-1 system-xs-regular text-text-tertiary">
                {tCommon(($) => $['label.optional'])}
              </span>
            </FieldLabel>
            <FieldControl
              autoComplete="off"
              maxLength={255}
              onValueChange={onRoleChange}
              placeholder={t(($) => $['roster.createForm.rolePlaceholder'])}
              value={role}
            />
          </Field>
        </div>
      </div>
      <Field name="description">
        <FieldLabel>
          {t(($) => $['roster.createForm.descriptionLabel'])}
          <span className="ml-1 system-xs-regular text-text-tertiary">
            {tCommon(($) => $['label.optional'])}
          </span>
        </FieldLabel>
        <Textarea
          autoComplete="off"
          className="h-20 resize-none"
          onValueChange={onDescriptionChange}
          placeholder={t(($) => $['roster.createForm.descriptionPlaceholder'])}
          value={description}
        />
      </Field>
      <Field name="node_id" className="relative">
        <FieldLabel>{t(($) => $['roster.createForm.nodeLabel'])}</FieldLabel>
        {nodesPending ? (
          <div className="flex h-9 items-center px-3 system-sm-regular text-text-tertiary">
            {t(($) => $['roster.createForm.nodeLoading'])}
          </div>
        ) : nodes.length === 0 ? (
          <div className="flex h-9 items-center px-3 system-sm-regular text-text-tertiary">
            {t(($) => $['roster.createForm.nodeEmpty'])}
          </div>
        ) : (
          <Select
            value={nodeId}
            onValueChange={(nextValue) => {
              if (nextValue) onNodeChange(nextValue)
            }}
          >
            <SelectTrigger
              aria-label={t(($) => $['roster.createForm.nodeLabel'])}
              className="h-9 w-full justify-between px-3 system-sm-regular"
            >
              {selectedNode ? (
                <span className="flex min-w-0 items-center gap-2">
                  <span className="truncate">{selectedNode.display_name}</span>
                  <span className="shrink-0 system-xs-regular text-text-tertiary">
                    {slotsLabel(selectedNode)}
                  </span>
                </span>
              ) : (
                <span className="system-sm-regular text-components-input-text-placeholder">
                  {selectableNodes.length > 0
                    ? t(($) => $['roster.createForm.nodePlaceholder'])
                    : t(($) => $['roster.createForm.nodeEmpty'])}
                </span>
              )}
            </SelectTrigger>
            <SelectContent
              placement="bottom-start"
              sideOffset={4}
              popupClassName="w-(--anchor-width)"
              listProps={{ 'aria-label': t(($) => $['roster.createForm.nodeLabel']) }}
            >
              {nodes.map((node) => {
                const selectable = isAgentNodeSelectable(node, diskMinFreeGb)
                return (
                  <SelectItem
                    key={node.node_id}
                    value={node.node_id}
                    disabled={!selectable}
                    className="system-sm-regular"
                  >
                    <SelectItemText>
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="truncate">{node.display_name}</span>
                        <span className="shrink-0 system-xs-regular text-text-tertiary">
                          {selectable ? slotsLabel(node) : unavailableLabel(node)}
                        </span>
                      </span>
                    </SelectItemText>
                    <SelectItemIndicator />
                  </SelectItem>
                )
              })}
            </SelectContent>
          </Select>
        )}
      </Field>
    </div>
  )
}
