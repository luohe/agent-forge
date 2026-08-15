import { AgentDetailPage } from '@/features/agent-v2/agent-detail/page'
import { notFound } from '@/next/navigation'

export default async function AgentDetailSectionPage({
  params,
}: {
  params: Promise<{ agentId: string; section: string }>
}) {
  const { agentId, section } = await params

  if (section !== 'configure') notFound()

  return <AgentDetailPage agentId={agentId} section={section} />
}
