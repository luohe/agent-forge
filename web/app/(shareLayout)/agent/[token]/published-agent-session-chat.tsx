'use client'

import { useMemo, useState } from 'react'
import { useWebAppStore } from '@/context/web-app-context'
import { AgentSessionChat } from '@/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat'
import { NodeMaintenanceNotice } from '@/features/agent-v2/agent-detail/configure/components/preview/node-maintenance-notice'
import { createPublishedSessionManagementTransport } from '@/features/agent-v2/agent-detail/configure/components/preview/session-management/transport'
import { createPublishedSessionTransport } from '@/features/agent-v2/agent-detail/configure/components/preview/session-transport'
import { usePublishedRuntimeAvailability } from '@/features/agent-v2/agent-detail/configure/components/preview/use-runtime-availability'
import { WorkspaceFilesPanel } from '@/features/agent-v2/agent-detail/configure/components/workspace-files/panel'
import { createPublishedWorkspaceTransport } from '@/features/agent-v2/agent-detail/configure/components/workspace-files/transport'
import { AgentWorkspaceShell } from '@/features/agent-v2/agent-detail/configure/components/workspace-files/workspace-shell'
import { useGetWebAppInfo } from '@/service/use-share'

// Published wrapper: binds the web-app published transport for the current share
// (memoized so the session hook keeps a stable reference) and reads the agent's
// display metadata from the web-app site info (the published app IS the web app,
// so no extra agent fetch). A pure session chat — no workspace panel, no legacy
// chat-messages — reusing the runtime-agnostic AgentSessionChat.
export function PublishedAgentSessionChat() {
  const shareCode = useWebAppStore((s) => s.shareCode)
  const { data: appInfo } = useGetWebAppInfo()
  const site = appInfo?.site
  const cacheIdentity = shareCode ?? ''
  const sessionTransport = useMemo(
    () => createPublishedSessionTransport(cacheIdentity),
    [cacheIdentity],
  )
  const managementTransport = useMemo(
    () => createPublishedSessionManagementTransport(cacheIdentity),
    [cacheIdentity],
  )
  const workspaceTransport = useMemo(
    () => createPublishedWorkspaceTransport(cacheIdentity),
    [cacheIdentity],
  )
  // Published sessions are not addressed by a URL param; the hook picks the most
  // recent stored session (or creates one) once the instance is probed.
  const [sessionId, setSessionId] = useState<string | null>(null)
  const availability = usePublishedRuntimeAvailability(cacheIdentity)

  if (availability.data?.available === false && availability.data.reason === 'node_maintenance')
    return <NodeMaintenanceNotice />

  return (
    <AgentWorkspaceShell
      conversation={(sidebarCollapsed, active) => (
        <AgentSessionChat
          transport={sessionTransport}
          managementTransport={managementTransport}
          agentName={site?.title}
          agentIcon={site?.icon}
          agentIconBackground={site?.icon_background}
          agentIconType={site?.icon_type}
          sessionId={sessionId}
          active={active}
          sidebarCollapsed={sidebarCollapsed}
          onSessionIdChange={setSessionId}
        />
      )}
      files={(sidebarCollapsed) => (
        <WorkspaceFilesPanel transport={workspaceTransport} sidebarCollapsed={sidebarCollapsed} />
      )}
    />
  )
}
