'use client'

import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { Ref } from 'react'
import type { AgentPreviewChatController } from './session-chat-controller'
import type { AppIconType } from '@/types/app'
import { useMemo } from 'react'
import { ModelTypeEnum } from '@/app/components/header/account-setting/model-provider-page/declarations'
import { useModelListAndDefaultModel } from '@/app/components/header/account-setting/model-provider-page/hooks'
import { useTranslation } from 'react-i18next'
import { AgentSessionChat } from './agent-session-chat'
import { useRuntimeAvailability } from './use-runtime-availability'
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

/** 节点维护态占位（A 方案 A4）:"节点维护中"占位顶替聊天区, TT round 小 bribery banner。 */
function NodeMaintenanceNotice() {
  const { t } = useTranslation('agentV2')
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
      <span aria-hidden className="i-ri-tools-line size-8 text-text-tertiary" />
      <p className="system-md-semibold text-text-primary">
        {t(($) => $['agentDetail.configure.preview.nodeMaintenanceTitle'])}
      </p>
      <p className="system-sm-regular text-text-tertiary">
        {t(($) => $['agentDetail.configure.preview.nodeMaintenanceDescription'])}
      </p>
    </div>
  )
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
  const availability = useRuntimeAvailability(agentId)
  const transport = useMemo(() => createPreviewSessionTransport(agentId), [agentId])
  const managementTransport = useMemo(
    () => createPreviewSessionManagementTransport(agentId),
    [agentId],
  )
  const { modelList, defaultModel } = useModelListAndDefaultModel(ModelTypeEnum.textGeneration)
  const fallbackModel = defaultModel
    ? { provider: defaultModel.provider.provider, model: defaultModel.model }
    : undefined

  // A 方案 A4: 维护下线的聊天入口直接替换成占位, 不装载会话/transport 接入链路
  if (availability.data?.available === false && availability.data.reason === 'node_maintenance') {
    return <NodeMaintenanceNotice />
  }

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
