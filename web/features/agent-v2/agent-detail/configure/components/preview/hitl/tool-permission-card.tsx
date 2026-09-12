import type { PendingInteraction } from '../session-command-state'
import type { ResolveInteractionBody } from '../session-transport'
import { Button } from '@langgenius/dify-ui/button'
import { useTranslation } from 'react-i18next'
import { HitlCardShell } from './hitl-card-shell'
import { getToolPermissionPayload } from './payload'
import { useInteractionResponse } from './use-interaction-response'

export type ToolPermissionCardProps = {
  interaction: PendingInteraction
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>
}

export function ToolPermissionCard({ interaction, respondInteraction }: ToolPermissionCardProps) {
  const { t } = useTranslation('agentV2')
  const payload = getToolPermissionPayload(interaction)
  const response = useInteractionResponse(interaction.requestId, respondInteraction)
  if (!payload) return null

  const disabled = response.submitting || response.readonly || response.failed
  const readonlyLabel =
    response.readonlyReason === 'already-resolved'
      ? t(($) => $['agentDetail.configure.preview.hitl.alreadyResolved'])
      : t(($) => $['agentDetail.configure.preview.hitl.authorityTransferred'])
  const respond = (behavior: 'allow' | 'deny', interrupt = false) =>
    response.respond({ kind: 'tool_permission', behavior, interrupt })

  return (
    <HitlCardShell
      icon="i-ri-terminal-box-line"
      eyebrow={t(($) => $['agentDetail.configure.preview.hitl.tool.eyebrow'])}
      title={payload.title}
      description={payload.description}
      readonly={response.readonly}
      readonlyLabel={readonlyLabel}
      errorMessage={
        response.failed ? t(($) => $['agentDetail.configure.preview.hitl.submitFailed']) : undefined
      }
      onRetry={response.failed ? response.retry : undefined}
      retryLabel={t(($) => $['agentDetail.configure.preview.hitl.retry'])}
      actions={
        <>
          <Button disabled={disabled} onClick={() => void respond('deny', true)}>
            {t(($) => $['agentDetail.configure.preview.hitl.denyAndStop'])}
          </Button>
          <Button disabled={disabled} onClick={() => void respond('deny')}>
            {t(($) => $['agentDetail.configure.preview.hitl.deny'])}
          </Button>
          <Button
            variant="primary"
            loading={response.submitting}
            disabled={response.readonly || response.failed}
            onClick={() => void respond('allow')}
          >
            {t(($) => $['agentDetail.configure.preview.hitl.allow'])}
          </Button>
        </>
      }
    >
      {payload.blockedPath ? (
        <div className="mb-2 flex items-center gap-1.5 body-xs-regular text-text-warning">
          <span aria-hidden className="i-ri-folder-warning-line size-3.5" />
          <span className="break-all">{payload.blockedPath}</span>
        </div>
      ) : null}
      {Object.keys(payload.toolInput).length > 0 ? (
        <dl className="max-h-36 overflow-y-auto rounded-lg bg-background-section p-2.5 font-mono text-xs leading-5">
          {Object.entries(payload.toolInput).map(([key, value]) => (
            <div key={key} className="grid grid-cols-[minmax(5rem,auto)_1fr] gap-3">
              <dt className="text-text-tertiary">{key}</dt>
              <dd className="min-w-0 break-all text-text-secondary">{value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="body-xs-regular text-text-tertiary">{payload.toolName}</p>
      )}
    </HitlCardShell>
  )
}
