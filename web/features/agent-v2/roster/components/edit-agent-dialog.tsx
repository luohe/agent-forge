'use client'

/* oxlint-disable eslint-react/set-state-in-effect */
import type { AgentAppDetailResponse, AgentUpdatePayload } from '@dify/contracts/api/console/agent/types.gen'
import type { AgentFormValues } from './agent-form'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Field, FieldControl, FieldError, FieldLabel } from '@langgenius/dify-ui/field'
import { Form } from '@langgenius/dify-ui/form'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { toast } from '@langgenius/dify-ui/toast'
import { useMutation } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { consoleQuery } from '@/service/client'

type EditAgentDialogProps = {
  agent: AgentAppDetailResponse
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function EditAgentDialog({ agent, open, onOpenChange }: EditAgentDialogProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const [name, setName] = useState(agent.name)
  const [description, setDescription] = useState(agent.description)
  const [role, setRole] = useState(agent.role)
  const updateAgentMutation = useMutation(consoleQuery.agent.byAgentId.patch.mutationOptions())

  // Re-seed the editable fields from the latest agent identity whenever the dialog
  // opens, so stale edits from a previous session don't leak in and a refetch that
  // happened while the dialog was closed is reflected.
  useEffect(() => {
    if (!open) return
    setName(agent.name)
    setDescription(agent.description)
    setRole(agent.role)
  }, [open, agent])

  const nodeDisplayName = agent.node?.display_name ?? agent.node?.node_id

  const handleSubmit = (formValues: AgentFormValues) => {
    const trimmedName = formValues.name?.trim() ?? ''
    const trimmedRole = formValues.role?.trim() ?? ''
    if (updateAgentMutation.isPending) return

    const body = {
      name: trimmedName,
      description: formValues.description?.trim() ?? '',
      role: trimmedRole,
    } satisfies AgentUpdatePayload

    updateAgentMutation.mutate(
      {
        body,
        params: {
          agent_id: agent.id,
        },
      },
      {
        onSuccess: () => {
          toast.success(t(($) => $['roster.editSuccess']))
          onOpenChange(false)
        },
        onError: () => {
          toast.error(t(($) => $['roster.editFailed']))
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange} disablePointerDismissal>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-[520px] flex-col overflow-hidden! p-0!">
        <DialogCloseButton />
        <div className="shrink-0 pt-6 pr-14 pb-3 pl-6">
          <DialogTitle className="title-2xl-semi-bold text-text-primary">
            {t(($) => $['roster.editDialog.title'])}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {t(($) => $['roster.editDialog.description'])}
          </DialogDescription>
        </div>
        <Form<AgentFormValues> className="min-h-0 flex-1" onFormSubmit={handleSubmit}>
          <div className="space-y-5 px-6 py-3">
            <div className="flex gap-3">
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
                  maxLength={255}
                  onValueChange={setName}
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
              <Field name="role" className="min-w-0 flex-1">
                <FieldLabel>
                  {t(($) => $['roster.createForm.roleLabel'])}
                  <span className="ml-1 system-xs-regular text-text-tertiary">
                    {tCommon(($) => $['label.optional'])}
                  </span>
                </FieldLabel>
                <FieldControl
                  autoComplete="off"
                  maxLength={255}
                  onValueChange={setRole}
                  placeholder={t(($) => $['roster.createForm.rolePlaceholder'])}
                  value={role}
                />
              </Field>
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
                onValueChange={setDescription}
                placeholder={t(($) => $['roster.createForm.descriptionPlaceholder'])}
                value={description}
              />
            </Field>
            <div>
              <div className="w-fit py-1 text-text-secondary system-sm-medium">
                {t(($) => $['roster.createForm.nodeLabel'])}
              </div>
              <div className="flex h-9 items-center gap-2 rounded-lg border border-transparent bg-components-input-bg-disabled px-3 system-sm-regular text-components-input-text-filled-disabled">
                <span aria-hidden className="i-ri-lock-2-line size-3.5 shrink-0 text-text-tertiary" />
                <span className="truncate">
                  {nodeDisplayName ?? t(($) => $['roster.editForm.nodeUnbound'])}
                </span>
              </div>
              <div className="mt-1 system-xs-regular text-text-tertiary">
                {t(($) => $['roster.editForm.nodeLocked'])}
              </div>
            </div>
          </div>
          <div className="flex shrink-0 justify-end gap-2 px-6 pt-5 pb-6">
            <Button
              type="button"
              className="min-w-18"
              onClick={() => onOpenChange(false)}
              disabled={updateAgentMutation.isPending}
            >
              {tCommon(($) => $['operation.cancel'])}
            </Button>
            <Button
              type="submit"
              variant="primary"
              className="min-w-18"
              loading={updateAgentMutation.isPending}
            >
              {tCommon(($) => $['operation.save'])}
            </Button>
          </div>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
