import type { AgentDetailSectionKey } from '@/features/agent-v2/agent-detail/section'
import { AgentDetailPage } from '@/features/agent-v2/agent-detail/page'
import { notFound } from '@/next/navigation'

// Sections wired to the Claude Agent runtime. logs/monitoring were removed
// during the post-refactor cleanup; they return when agent-detail-observability
// rebuilds their runtime-native data source.
const ENABLED_SECTIONS = new Set<AgentDetailSectionKey>(['configure', 'skills', 'access'])

function isEnabledSection(section: string): section is AgentDetailSectionKey {
  return ENABLED_SECTIONS.has(section as AgentDetailSectionKey)
}

export default async function AgentDetailSectionPage({
  params,
}: {
  params: Promise<{ agentId: string; section: string }>
}) {
  const { agentId, section } = await params

  if (!isEnabledSection(section)) notFound()

  return <AgentDetailPage agentId={agentId} section={section} />
}
