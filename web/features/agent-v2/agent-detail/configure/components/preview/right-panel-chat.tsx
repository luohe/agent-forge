'use client'

import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { AgentConfigureConversationIds, AgentConfigureRightPanelMode } from '../../state'
import type { AgentChatRuntimeProps } from './chat-runtime'
import { useMemo } from 'react'
import { useAgentPreviewSoulConfig } from '../../hooks'
import { WorkspaceFilesPanel } from '../workspace-files/panel'
import { createPreviewWorkspaceTransport } from '../workspace-files/transport'
import { AgentWorkspaceShell } from '../workspace-files/workspace-shell'
import { AgentPreviewSessionChat } from './agent-preview-session-chat'
import { AgentBuildChat } from './build-chat'

// The shared right-panel props: everything the Build runtime accepts except the
// mode-specific wiring the panel derives itself. Build forwards these verbatim;
// Preview reads the subset the App runtime session chat needs.
type RightPanelForwardedProps = Omit<
  AgentChatRuntimeProps,
  | 'draftType'
  | 'inputPlaceholder'
  | 'renderEmptyState'
  | 'sendButtonLabel'
  | 'sendMessage'
  | 'agentSoulConfig'
  | 'conversationId'
  | 'onConversationComplete'
  | 'onConversationIdChange'
>

export function AgentConfigureRightPanelChat({
  agentSoulConfig,
  conversationIds,
  mode,
  onConversationComplete,
  onConversationIdChange,
  ...props
}: RightPanelForwardedProps & {
  agentSoulConfig?: AgentSoulConfig
  conversationIds: AgentConfigureConversationIds
  mode: AgentConfigureRightPanelMode
  onConversationComplete?: (
    mode: AgentConfigureRightPanelMode,
    conversationId: string,
    workflowRunId?: string,
  ) => void
  onConversationIdChange: (mode: AgentConfigureRightPanelMode, conversationId: string) => void
}) {
  const previewAgentSoulConfig = useAgentPreviewSoulConfig(agentSoulConfig)
  const workspaceTransport = useMemo(
    () => createPreviewWorkspaceTransport(props.agentId),
    [props.agentId],
  )
  const conversationId = conversationIds[mode]
  const handleConversationIdChange = (newConversationId: string) => {
    onConversationIdChange(mode, newConversationId)
  }
  const handleConversationComplete = (completedConversationId: string, workflowRunId?: string) => {
    onConversationComplete?.(mode, completedConversationId, workflowRunId)
  }

  return mode === 'build' ? (
    <AgentBuildChat
      {...props}
      conversationId={conversationId}
      agentSoulConfig={previewAgentSoulConfig}
      onConversationComplete={handleConversationComplete}
      onConversationIdChange={handleConversationIdChange}
    />
  ) : (
    <AgentWorkspaceShell
      conversation={(sidebarCollapsed, active) => (
        <AgentPreviewSessionChat
          agentId={props.agentId}
          agentName={props.agentName}
          agentIcon={props.agentIcon}
          agentIconBackground={props.agentIconBackground}
          agentIconType={props.agentIconType}
          agentSoulConfig={previewAgentSoulConfig}
          sessionId={conversationId}
          disabled={props.disabled}
          active={active}
          sidebarCollapsed={sidebarCollapsed}
          controllerRef={props.controllerRef}
          onSessionIdChange={handleConversationIdChange}
        />
      )}
      files={(sidebarCollapsed) => (
        <WorkspaceFilesPanel
          transport={workspaceTransport}
          readOnly={props.disabled}
          sidebarCollapsed={sidebarCollapsed}
        />
      )}
    />
  )
}
