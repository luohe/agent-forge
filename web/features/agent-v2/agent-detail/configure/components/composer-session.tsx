'use client'

import type { useAgentConfigureData } from '../hooks'
import type { AgentPreviewChatController } from './preview/session-chat-controller'
import type { AppIconType } from '@/types/app'
import { useAtomValue, useSetAtom } from 'jotai'
import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { agentSoulConfigToFormState } from '@/features/agent-v2/agent-composer/conversions'
import { AgentComposerProvider } from '@/features/agent-v2/agent-composer/provider'
import { isComposerSaveResponse, useAgentConfigureModelOptions } from '../hooks'
import { agentConfigureRightPanelSessionIdAtom, agentConfigureShowChatFeaturesAtom } from '../state'
import { useAgentConfigureSync } from '../use-agent-configure-sync'
import { buildComposerSessionKey } from './composer-session-key'
import { AgentOrchestratePanel } from './orchestrate'
import { AgentConfigurePageLoading } from './page-loading'
import { AgentChatFeaturesPanel } from './preview/chat-features-panel'
import { AgentPreviewHeader } from './preview/header'
import { AgentConfigureRightPanelChat } from './preview/right-panel-chat'
import { AgentConfigureSaveStatus } from './save-status'
import { AgentConfigurePreviewSurface, AgentConfigureWorkspace } from './workspace'

export function AgentConfigureComposerScope({
  agentId,
  configureData,
}: {
  agentId: string
  configureData: ReturnType<typeof useAgentConfigureData>
}) {
  const { t } = useTranslation('agentV2')
  const { composerQuery, agentSoulConfig } = configureData

  // `data` can be the save response (`snapshot_id` / `version` / `runtime_ready`)
  // with no `agent_soul`. Mounting the composer from that payload would show an
  // empty form and autosave it. Wait until the soul itself is present.
  if (composerQuery.isSuccess && isComposerSaveResponse(composerQuery.data)) {
    return <AgentConfigurePageLoading label={t(($) => $['agentDetail.sections.configure'])} />
  }

  const composerHydrationState = agentSoulConfig === undefined ? 'unavailable' : 'loaded'
  const composerSessionKey = buildComposerSessionKey({ agentId, composerHydrationState })

  return (
    <AgentComposerProvider initialDraft={agentSoulConfigToFormState(agentSoulConfig)}>
      <AgentConfigurePageComposerContent
        key={composerSessionKey}
        agentId={agentId}
        configureData={configureData}
      />
    </AgentComposerProvider>
  )
}

function AgentConfigurePageComposerContent({
  agentId,
  configureData,
}: {
  agentId: string
  configureData: ReturnType<typeof useAgentConfigureData>
}) {
  const { agentQuery, composerQuery, agentSoulConfig } = configureData
  const agentIconType = agentQuery.data?.icon_type as AppIconType | null | undefined
  const rightPanelChatControllerRef = useRef<AgentPreviewChatController>(null)
  const rightPanelSessionId = useAtomValue(agentConfigureRightPanelSessionIdAtom)
  const setRightPanelSessionId = useSetAtom(agentConfigureRightPanelSessionIdAtom)
  const showChatFeatures = useAtomValue(agentConfigureShowChatFeaturesAtom)
  const setShowChatFeatures = useSetAtom(agentConfigureShowChatFeaturesAtom)
  const { currentModel, setConfigureModel, modelConfigEntries } =
    useAgentConfigureModelOptions()
  const isComposerEditable = composerQuery.isSuccess
  const { isPublishing, publishDraft, saveDraft, saveState } = useAgentConfigureSync({
    agentId,
    agentName: agentQuery.data?.name,
    baseConfig: agentSoulConfig,
    currentModel,
    enabled: isComposerEditable,
  })

  const restartCurrentChat = () => {
    rightPanelChatControllerRef.current?.restart?.()
    setRightPanelSessionId(null)
  }

  return (
    <AgentConfigureWorkspace
      aria-busy={agentQuery.isFetching}
      leftPanel={
        <AgentOrchestratePanel
          agentId={agentId}
          currentModel={currentModel}
          modelConfigEntries={modelConfigEntries}
          isPublishing={isPublishing}
          readOnly={!composerQuery.isSuccess}
          headerAction={
            isComposerEditable ? (
              <AgentConfigureSaveStatus
                saveState={saveState}
                onRetry={() => {
                  void saveDraft().catch(() => undefined)
                }}
              />
            ) : undefined
          }
          onSelectModel={setConfigureModel}
          onPublish={publishDraft}
        />
      }
      rightPanel={
        <AgentConfigurePreviewSurface
          header={
            <AgentPreviewHeader
              isChatFeaturesOpen={showChatFeatures}
              onToggleChatFeatures={() => setShowChatFeatures((open) => !open)}
              chatFeaturesDisabled
              onRefresh={restartCurrentChat}
              refreshDisabled={!rightPanelSessionId}
            />
          }
          chat={
            <AgentConfigureRightPanelChat
              agentId={agentId}
              agentIcon={agentQuery.data?.icon}
              agentIconBackground={agentQuery.data?.icon_background}
              agentIconType={agentIconType}
              agentName={agentQuery.data?.name}
              agentSoulConfig={agentSoulConfig}
              controllerRef={rightPanelChatControllerRef}
              sessionId={rightPanelSessionId}
              onSessionIdChange={setRightPanelSessionId}
            />
          }
        />
      }
      sidePanels={
        <AgentChatFeaturesPanel
          show={showChatFeatures}
          appFeatures={agentSoulConfig?.app_features}
          onClose={() => setShowChatFeatures(false)}
        />
      }
    />
  )
}
