'use client'

import { ScopeProvider } from 'jotai-scope'
import { useTranslation } from 'react-i18next'
import { AgentConfigureComposerScope } from './components/composer-session'
import { AgentConfigurePageLoading } from './components/page-loading'
import { useAgentConfigureData } from './hooks'
import { agentConfigureScopedAtoms } from './state'

type AgentConfigurePageProps = {
  agentId: string
}

export function AgentConfigurePage({ agentId }: AgentConfigurePageProps) {
  return (
    <ScopeProvider key={agentId} atoms={agentConfigureScopedAtoms} name="AgentConfigure">
      <AgentConfigurePageContent agentId={agentId} />
    </ScopeProvider>
  )
}

function AgentConfigurePageContent({ agentId }: AgentConfigurePageProps) {
  const { t } = useTranslation('agentV2')
  const configureData = useAgentConfigureData(agentId)

  if (configureData.isPending) {
    return <AgentConfigurePageLoading label={t(($) => $['agentDetail.sections.configure'])} />
  }

  return <AgentConfigureComposerScope agentId={agentId} configureData={configureData} />
}
