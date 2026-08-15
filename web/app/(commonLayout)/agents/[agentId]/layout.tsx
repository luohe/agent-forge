import type { ReactNode } from 'react'
import { AgentDetailLayout } from '@/features/agent-v2/agent-detail/layout'

export default async function AgentDetailLayoutRoute({
  children,
  params,
}: {
  children: ReactNode
  params: Promise<{ agentId: string }>
}) {
  const { agentId } = await params
  return <AgentDetailLayout agentId={agentId}>{children}</AgentDetailLayout>
}
