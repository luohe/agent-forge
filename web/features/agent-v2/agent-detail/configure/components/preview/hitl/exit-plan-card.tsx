import type { PendingInteraction } from '../session-command-state'
import type { ResolveInteractionBody } from '../session-transport'
import { Button } from '@langgenius/dify-ui/button'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Markdown } from '@/app/components/base/markdown'
import { HitlCardShell } from './hitl-card-shell'
import { getExitPlanPayload } from './payload'
import { useInteractionResponse } from './use-interaction-response'

export type ExitPlanCardProps = {
  interaction: PendingInteraction
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>
}

export function ExitPlanCard({ interaction, respondInteraction }: ExitPlanCardProps) {
  const { t } = useTranslation('agentV2')
  const payload = getExitPlanPayload(interaction)
  const response = useInteractionResponse(interaction.requestId, respondInteraction)
  const [feedback, setFeedback] = useState('')
  if (!payload) return null

  const disabled = response.submitting || response.readonly || response.failed
  const readonlyLabel =
    response.readonlyReason === 'already-resolved'
      ? t(($) => $['agentDetail.configure.preview.hitl.alreadyResolved'])
      : t(($) => $['agentDetail.configure.preview.hitl.authorityTransferred'])
  const approve = (permissionMode: 'default' | 'acceptEdits') =>
    response.respond({
      kind: 'exit_plan',
      behavior: 'allow',
      permission_mode: permissionMode,
    })
  const keepPlanning = (message = '') =>
    response.respond({ kind: 'exit_plan', behavior: 'deny', message })

  return (
    <HitlCardShell
      icon="i-ri-draft-line"
      eyebrow={t(($) => $['agentDetail.configure.preview.hitl.plan.eyebrow'])}
      title={t(($) => $['agentDetail.configure.preview.hitl.plan.title'])}
      readonly={response.readonly}
      readonlyLabel={readonlyLabel}
      errorMessage={
        response.failed ? t(($) => $['agentDetail.configure.preview.hitl.submitFailed']) : undefined
      }
      onRetry={response.failed ? response.retry : undefined}
      retryLabel={t(($) => $['agentDetail.configure.preview.hitl.retry'])}
      actions={
        <div className="flex w-full flex-col gap-2">
          <Button
            variant="primary"
            loading={response.submitting}
            disabled={response.readonly || response.failed}
            onClick={() => void approve('acceptEdits')}
          >
            {t(($) => $['agentDetail.configure.preview.hitl.plan.acceptAutoEdits'])}
          </Button>
          <Button disabled={disabled} onClick={() => void approve('default')}>
            {t(($) => $['agentDetail.configure.preview.hitl.plan.acceptManualEdits'])}
          </Button>
          <Button disabled={disabled} onClick={() => void keepPlanning()}>
            {t(($) => $['agentDetail.configure.preview.hitl.plan.keepPlanning'])}
          </Button>
          <div className="mt-1 border-t border-divider-subtle pt-2">
            <label
              className="mb-1 block system-xs-medium text-text-secondary"
              htmlFor={`hitl-plan-feedback-${interaction.requestId}`}
            >
              {t(($) => $['agentDetail.configure.preview.hitl.plan.feedback'])}
            </label>
            <div className="flex items-end gap-2">
              <textarea
                id={`hitl-plan-feedback-${interaction.requestId}`}
                value={feedback}
                disabled={disabled}
                onChange={(event) => setFeedback(event.target.value)}
                placeholder={t(
                  ($) => $['agentDetail.configure.preview.hitl.plan.feedbackPlaceholder'],
                )}
                className="min-h-16 min-w-0 flex-1 resize-y rounded-lg border border-divider-regular bg-background-default px-3 py-2 body-sm-regular text-text-primary outline-hidden placeholder:text-text-quaternary focus:border-components-input-border-active"
              />
              <Button
                disabled={disabled || !feedback.trim()}
                onClick={() => void keepPlanning(feedback.trim())}
              >
                {t(($) => $['agentDetail.configure.preview.hitl.plan.sendFeedback'])}
              </Button>
            </div>
          </div>
        </div>
      }
    >
      <div className="max-h-60 overflow-y-auto rounded-lg bg-background-section p-3">
        <Markdown content={payload.plan} className="text-sm! leading-5!" />
      </div>
    </HitlCardShell>
  )
}
