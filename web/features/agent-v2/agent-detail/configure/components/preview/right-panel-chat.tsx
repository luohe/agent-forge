'use client'

import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { Ref } from 'react'
import type { AgentPreviewChatController } from './session-chat-controller'
import type { AppIconType } from '@/types/app'
import { useMemo } from 'react'
import { useAgentPreviewSoulConfig } from '../../hooks'
import { WorkspaceFilesPanel } from '../workspace-files/panel'
import { createPreviewWorkspaceTransport } from '../workspace-files/transport'
import { AgentWorkspaceShell } from '../workspace-files/workspace-shell'
import { AgentPreviewSessionChat } from './agent-preview-session-chat'

type AgentConfigureRightPanelChatProps = {
  agentId: string
  agentName?: string
  agentIcon?: string | null
  agentIconBackground?: string | null
  agentIconType?: AppIconType | null
  agentSoulConfig?: AgentSoulConfig
  sessionId: string | null
  controllerRef?: Ref<AgentPreviewChatController>
  onSessionIdChange: (sessionId: string) => void
}

export function AgentConfigureRightPanelChat({
  agentId,
  agentName,
  agentIcon,
  agentIconBackground,
  agentIconType,
  agentSoulConfig,
  sessionId,
  controllerRef,
  onSessionIdChange,
}: AgentConfigureRightPanelChatProps) {
  const previewAgentSoulConfig = useAgentPreviewSoulConfig(agentSoulConfig)
  const workspaceTransport = useMemo(() => createPreviewWorkspaceTransport(agentId), [agentId])

  return (
    <AgentWorkspaceShell
      conversation={(sidebarCollapsed, active) => (
        <AgentPreviewSessionChat
          agentId={agentId}
          agentName={agentName}
          agentIcon={agentIcon}
          agentIconBackground={agentIconBackground}
          agentIconType={agentIconType}
          agentSoulConfig={previewAgentSoulConfig}
          sessionId={sessionId}
          active={active}
          sidebarCollapsed={sidebarCollapsed}
          controllerRef={controllerRef}
          onSessionIdChange={onSessionIdChange}
        />
      )}
      files={(sidebarCollapsed) => (
        <WorkspaceFilesPanel transport={workspaceTransport} sidebarCollapsed={sidebarCollapsed} />
      )}
    />
  )
}
