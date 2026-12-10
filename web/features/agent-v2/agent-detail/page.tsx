'use client'

import type { AgentDetailSectionKey } from './section'
import { AgentAccessPage } from './access/page'
import { AgentConfigurePage } from './configure/page'
import { AgentSkillsPage } from './skills/page'

type AgentDetailPageProps = {
  agentId: string
  section: AgentDetailSectionKey
}

export function AgentDetailPage({ agentId, section }: AgentDetailPageProps) {
  if (section === 'access') return <AgentAccessPage agentId={agentId} />

  if (section === 'configure') return <AgentConfigurePage agentId={agentId} />

  if (section === 'skills') return <AgentSkillsPage agentId={agentId} />

  return null
}
