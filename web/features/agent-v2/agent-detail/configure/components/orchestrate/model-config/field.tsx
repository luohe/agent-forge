'use client'

import type { Model } from '@/app/components/header/account-setting/model-provider-page/declarations'
import type { AgentComposerModel } from '@/features/agent-v2/agent-composer/form-state'
import { Field, FieldLabel } from '@langgenius/dify-ui/field'
import { useTranslation } from 'react-i18next'
import ModelSelector from '@/app/components/header/account-setting/model-provider-page/model-selector'
import { isAgentCompatibleModel, isAgentSuggestedModel } from '../../../model-compatibility'
import { useAgentOrchestrateReadOnly } from '../read-only-context'

type AgentModelFieldProps = {
  currentModel?: AgentComposerModel
  textGenerationModelList: Model[]
  onSelect: (model: AgentComposerModel) => void
}

export function AgentModelField({
  currentModel,
  textGenerationModelList,
  onSelect,
}: AgentModelFieldProps) {
  const { t } = useTranslation('agentV2')
  const readOnly = useAgentOrchestrateReadOnly()

  return (
    <Field name="model" className="gap-1 pb-4">
      <FieldLabel className="py-0 system-sm-semibold-uppercase! text-text-secondary">
        {t(($) => $['agentDetail.configure.model.label'])}
      </FieldLabel>
      <div className="relative h-8 min-w-0">
        {readOnly ? (
          <div className="flex h-8 w-full min-w-0 items-center rounded-lg bg-components-input-bg-disabled px-3 system-sm-regular text-components-input-text-filled">
            <span className="truncate">{currentModel?.model}</span>
          </div>
        ) : (
          // Sampling parameters (temperature/top_p/…) are intentionally NOT exposed:
          // the Claude Agent SDK runs the Claude Code CLI, which does not take
          // classic completion params, so the runtime drops them on injection
          // (决策 4). Showing a settings entry that silently no-ops misleads editors,
          // so only the model selector is rendered.
          <div className="flex h-8 min-w-0 items-center overflow-hidden rounded-lg">
            <ModelSelector
              defaultModel={currentModel}
              modelList={textGenerationModelList}
              triggerClassName="h-8! w-full [&_.i-ri-arrow-down-s-line]:hidden"
              popupClassName="w-(--anchor-width) max-w-[min(var(--anchor-width),var(--available-width),calc(100vw-32px))]"
              providerSettingsSource="agent"
              showModelMeta={false}
              modelPredicate={isAgentCompatibleModel}
              modelSuggestionPredicate={isAgentSuggestedModel}
              onSelect={onSelect}
            />
          </div>
        )}
      </div>
    </Field>
  )
}
