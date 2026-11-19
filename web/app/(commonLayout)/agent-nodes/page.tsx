'use client'
import { useTranslation } from 'react-i18next'
import { NodeManagementPage } from '@/features/agent-nodes/components/node-management-page'
import useDocumentTitle from '@/hooks/use-document-title'

export default function AgentNodesPage() {
  const { t } = useTranslation('agentNodes')
  useDocumentTitle(t(($) => $.documentTitle))
  return <NodeManagementPage />
}
