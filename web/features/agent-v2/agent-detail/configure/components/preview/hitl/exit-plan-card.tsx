import type { PendingInteraction } from '../session-command-state'
import type { ResolveInteractionBody } from '../session-transport'
import { Button } from '@langgenius/dify-ui/button'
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
  if (!payload) return null

  const disabled = response.submitting || response.readonly || response.failed
  const readonlyLabel =
    response.readonlyReason === 'already-resolved'
      ? t(($) => $['agentDetail.configure.preview.hitl.alreadyResolved'])
      : t(($) => $['agentDetail.configure.preview.hitl.authorityTransferred'])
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
        <>
          <Button
            disabled={disabled}
            onClick={() => void response.respond({ kind: 'exit_plan', behavior: 'deny' })}
          >
            {t(($) => $['agentDetail.configure.preview.hitl.plan.keepPlanning'])}
          </Button>
          <Button
            variant="primary"
            loading={response.submitting}
            disabled={response.readonly || response.failed}
            onClick={() => void response.respond({ kind: 'exit_plan', behavior: 'allow' })}
          >
            {t(($) => $['agentDetail.configure.preview.hitl.plan.accept'])}
          </Button>
        </>
      }
    >
      <div className="max-h-60 overflow-y-auto rounded-lg bg-background-section p-3">
        <Markdown content={payload.plan} className="text-sm! leading-5!" />
      </div>
    </HitlCardShell>
  )
}
