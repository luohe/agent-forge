'use client'

import type { ReactNode } from 'react'
import type { ModelConfigEntry } from '@/service/use-model-configs'
import type { AgentComposerModel } from '@/features/agent-v2/agent-composer/form-state'
import { cn } from '@langgenius/dify-ui/cn'
import { ScrollArea } from '@langgenius/dify-ui/scroll-area'
import { useTranslation } from 'react-i18next'
import { AgentOrchestrateAddActionsProvider } from './add-actions'
import { AgentAdvancedSettings } from './advanced'
import { AgentOrchestrateBottomActions } from './bottom-actions'
import { AgentOrchestrateHeader } from './header'
import { AgentKnowledgeRetrieval } from './knowledge'
import { AgentModelField } from './model-config/field'
import { AgentPromptEditor } from './prompt-editor'
import { AgentConfigurePublishBar } from './publish-bar'
import { AgentOrchestrateReadOnlyContext } from './read-only-context'
import { AgentSkills } from './skills'
import { AgentTools } from './tools'

type AgentOrchestratePanelProps = {
  agentId: string
  currentModel?: AgentComposerModel
  modelConfigEntries: ModelConfigEntry[]
  isPublishing?: boolean
  className?: string
  readOnly?: boolean
  showHeader?: boolean
  headerAction?: ReactNode
  bottomAction?: ReactNode
  onSelectModel: (model: AgentComposerModel) => void
  onPublish?: () => void | Promise<void>
}

export function AgentOrchestratePanel({
  agentId,
  currentModel,
  modelConfigEntries,
  isPublishing,
  className,
  readOnly = false,
  showHeader = true,
  headerAction,
  bottomAction,
  onSelectModel,
  onPublish,
}: AgentOrchestratePanelProps) {
  const { t } = useTranslation('agentV2')
  const orchestrateHeadingId = 'agent-configure-orchestrate-heading'
  const orchestrateLabel = t(($) => $['agentDetail.configure.title'])
  const orchestrateBottomAction = bottomAction ?? (
    <AgentConfigurePublishBar agentId={agentId} isPublishing={isPublishing} onPublish={onPublish} />
  )
  const hasBottomAction = !!orchestrateBottomAction

  return (
    <div
      className={cn(
        'relative flex max-w-140 min-w-90 flex-[0_0_min(41.08280255%,560px)] flex-col overflow-hidden rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg',
        className,
      )}
    >
      {showHeader && (
        <AgentOrchestrateHeader headingId={orchestrateHeadingId} trailingAction={headerAction} />
      )}

      <AgentOrchestrateReadOnlyContext value={readOnly}>
        <div aria-readonly={readOnly} className="flex min-h-0 flex-1 flex-col">
          <ScrollArea
            className="min-h-0 flex-1 overflow-hidden"
            label={showHeader ? undefined : orchestrateLabel}
            slotClassNames={{
              viewport: 'overscroll-contain',
              content: cn('min-h-full px-4 py-3', hasBottomAction && 'pb-20'),
              scrollbar: hasBottomAction ? 'z-20' : undefined,
            }}
          >
            <AgentOrchestrateAddActionsProvider>
              <AgentModelField
                currentModel={currentModel}
                modelConfigEntries={modelConfigEntries}
                onSelect={onSelectModel}
              />
              <AgentPromptEditor />
              <AgentTools />
              <AgentSkills agentId={agentId} />
              <AgentKnowledgeRetrieval />
              <AgentAdvancedSettings />
            </AgentOrchestrateAddActionsProvider>
          </ScrollArea>
        </div>
      </AgentOrchestrateReadOnlyContext>

      {orchestrateBottomAction ? (
        <AgentOrchestrateBottomActions shrinkOnOpen={!bottomAction}>
          {orchestrateBottomAction}
        </AgentOrchestrateBottomActions>
      ) : null}
    </div>
  )
}
