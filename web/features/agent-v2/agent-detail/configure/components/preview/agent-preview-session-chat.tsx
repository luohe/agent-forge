'use client'

import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { Ref } from 'react'
import type { AgentPreviewChatController } from './session-chat-controller'
import type { AppIconType } from '@/types/app'
import { useMemo } from 'react'
import { AgentSessionChat } from './agent-session-chat'
import { createPreviewSessionTransport } from './session-transport'

export type AgentPreviewSessionChatProps = {
  agentId: string
  agentName?: string
  agentIcon?: string | null
  agentIconBackground?: string | null
  agentIconType?: AppIconType | null
  agentSoulConfig?: AgentSoulConfig
  sessionId: string | null
  disabled?: boolean
  controllerRef?: Ref<AgentPreviewChatController>
  onSessionIdChange?: (sessionId: string) => void
}

// Preview wrapper: binds the Console preview transport for this agent (memoized
// so the session hook keeps a stable reference) and hands the runtime-agnostic
// AgentSessionChat the display metadata. Behavior is unchanged from before the
// transport was extracted — this is the thin Preview edge of the shared runtime.
export function AgentPreviewSessionChat({
  agentId,
  agentName,
  agentIcon,
  agentIconBackground,
  agentIconType,
  agentSoulConfig,
  sessionId,
  disabled,
  controllerRef,
  onSessionIdChange,
}: AgentPreviewSessionChatProps) {
  const transport = useMemo(() => createPreviewSessionTransport(agentId), [agentId])

  return (
    <AgentSessionChat
      transport={transport}
      agentName={agentName}
      agentIcon={agentIcon}
      agentIconBackground={agentIconBackground}
      agentIconType={agentIconType}
      agentSoulConfig={agentSoulConfig}
      sessionId={sessionId}
      disabled={disabled}
      controllerRef={controllerRef}
      onSessionIdChange={onSessionIdChange}
    />
  )
}
