import type { PendingInteraction } from '../session-command-state'
import type { ResolveInteractionBody } from '../session-transport'
import { AskQuestionCard } from './ask-question-card'
import { ExitPlanCard } from './exit-plan-card'
import { ToolPermissionCard } from './tool-permission-card'

export type HitlInteractionPanelProps = {
  interactions: PendingInteraction[]
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>
}

export function HitlInteractionPanel({
  interactions,
  respondInteraction,
}: HitlInteractionPanelProps) {
  const interaction = interactions[0]
  if (!interaction) return null

  return (
    <div className="overflow-hidden rounded-2xl border border-divider-regular bg-background-default shadow-xl shadow-shadow-shadow-5">
      <div className="max-h-[min(60vh,34rem)] overflow-y-auto p-2">
        {interaction.kind === 'tool_permission' ? (
          <ToolPermissionCard
            key={interaction.requestId}
            interaction={interaction}
            respondInteraction={respondInteraction}
          />
        ) : interaction.kind === 'ask_question' ? (
          <AskQuestionCard
            key={interaction.requestId}
            interaction={interaction}
            respondInteraction={respondInteraction}
          />
        ) : (
          <ExitPlanCard
            key={interaction.requestId}
            interaction={interaction}
            respondInteraction={respondInteraction}
          />
        )}
      </div>
    </div>
  )
}
