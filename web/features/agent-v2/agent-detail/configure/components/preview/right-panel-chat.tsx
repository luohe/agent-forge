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
import { NodeMaintenanceNotice } from './node-maintenance-notice'
import { useRuntimeAvailability } from './use-runtime-availability'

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
  const availability = useRuntimeAvailability(agentId)

  // A 方案 A4: 维护下线把整个工作区(聊天 + 文件)一起占位, 而不是只挡聊天面板
  if (availability.data?.available === false && availability.data.reason === 'node_maintenance')
    return <NodeMaintenanceNotice />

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
