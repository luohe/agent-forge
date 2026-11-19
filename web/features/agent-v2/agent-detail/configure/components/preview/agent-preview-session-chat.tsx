'use client'

import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { Ref } from 'react'
import type { AgentPreviewChatController } from './session-chat-controller'
import type { AppIconType } from '@/types/app'
import { useMemo } from 'react'
import { ModelTypeEnum } from '@/app/components/header/account-setting/model-provider-page/declarations'
import { useModelListAndDefaultModel } from '@/app/components/header/account-setting/model-provider-page/hooks'
import { AgentSessionChat } from './agent-session-chat'
import { createPreviewSessionManagementTransport } from './session-management/transport'
import { createPreviewSessionTransport } from './session-transport'

type AgentPreviewSessionChatProps = {
  agentId: string
  agentName?: string
  agentIcon?: string | null
  agentIconBackground?: string | null
  agentIconType?: AppIconType | null
  agentSoulConfig?: AgentSoulConfig
  sessionId: string | null
  disabled?: boolean
  active?: boolean
  sidebarCollapsed?: boolean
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
  active,
  sidebarCollapsed,
  controllerRef,
  onSessionIdChange,
}: AgentPreviewSessionChatProps) {
  const transport = useMemo(() => createPreviewSessionTransport(agentId), [agentId])
  const managementTransport = useMemo(
    () => createPreviewSessionManagementTransport(agentId),
    [agentId],
  )
  const { modelList, defaultModel } = useModelListAndDefaultModel(ModelTypeEnum.textGeneration)
  const fallbackModel = defaultModel
    ? { provider: defaultModel.provider.provider, model: defaultModel.model }
    : undefined

  return (
    <AgentSessionChat
      transport={transport}
      managementTransport={managementTransport}
      agentName={agentName}
      agentIcon={agentIcon}
      agentIconBackground={agentIconBackground}
      agentIconType={agentIconType}
      agentSoulConfig={agentSoulConfig}
      sessionId={sessionId}
      disabled={disabled}
      active={active}
      sidebarCollapsed={sidebarCollapsed}
      controllerRef={controllerRef}
      onSessionIdChange={onSessionIdChange}
      modelList={modelList}
      fallbackModel={fallbackModel}
    />
  )
}
