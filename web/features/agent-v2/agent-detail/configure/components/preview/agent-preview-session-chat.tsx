'use client'

import type { AppendMessage } from '@assistant-ui/react'
import type { AgentIconType } from '@dify/contracts/api/console/agent/types.gen'
import type { Ref } from 'react'
import type { AgentPreviewChatController } from './chat-conversation'
import type { UseAgentSessionResult } from './hooks/use-agent-session'
import type { FileEntity } from '@/app/components/base/file-uploader/types'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { useCallback, useImperativeHandle } from 'react'
import { useTranslation } from 'react-i18next'
import AppIcon from '@/app/components/base/app-icon'
import { useAgentSession } from './hooks/use-agent-session'
import { toThreadMessageLike } from './preview-message-converter'
import { PreviewThread } from './preview-thread'
import { AgentPreviewSessionList } from './session-list'

// The App runtime session is unusable for sending in these states; the panel
// shows a notice + retry instead of a live composer.
const DEGRADED_STATUSES = new Set(['unavailable', 'maintenance'])

export type AgentPreviewSessionChatProps = {
  agentId: string
  agentName?: string
  agentIcon?: string | null
  agentIconBackground?: string | null
  agentIconType?: AgentIconType | null
  sessionId: string | null
  disabled?: boolean
  controllerRef?: Ref<AgentPreviewChatController>
  onSessionIdChange?: (sessionId: string) => void
}

function EmptyState({
  agentName,
  agentIcon,
  agentIconBackground,
  agentIconType,
}: Pick<
  AgentPreviewSessionChatProps,
  'agentName' | 'agentIcon' | 'agentIconBackground' | 'agentIconType'
>) {
  const { t } = useTranslation('agentV2')
  const imageUrl = agentIconType === 'image' || agentIconType === 'link' ? agentIcon : undefined
  const iconType = imageUrl ? 'image' : agentIconType

  return (
    <div className="flex flex-col items-center px-12 pt-2 text-center">
      <AppIcon
        size="xxl"
        rounded
        iconType={iconType}
        icon={agentIcon ?? undefined}
        background={agentIconBackground}
        imageUrl={imageUrl}
        className="bg-background-default"
      />
      <div className="mt-3 max-w-full truncate font-serif text-lg text-[var(--color-preview-fg)]">
        {agentName || t(($) => $['agentDetail.configure.preview.empty.defaultAgentName'])}
      </div>
      <div className="mt-4 flex items-center gap-2 font-serif text-2xl text-[var(--color-preview-fg)]">
        <span
          aria-hidden
          className="i-ri-sparkling-fill size-6 text-[var(--color-preview-accent)]"
        />
        {t(($) => $['agentDetail.configure.preview.empty.prompt'])}
      </div>
      <p className="mt-2 max-w-full body-md-regular text-[var(--color-preview-muted)]">
        {t(($) => $['agentDetail.configure.preview.empty.description'])}
      </p>
    </div>
  )
}

function DegradedNotice({
  status,
  onRetry,
}: {
  status: 'unavailable' | 'maintenance'
  onRetry: () => void
}) {
  const { t } = useTranslation('agentV2')
  const description =
    status === 'maintenance'
      ? t(($) => $['agentDetail.configure.preview.maintenance.description'])
      : t(($) => $['agentDetail.configure.preview.unavailable.description'])

  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-12 text-center">
      <div className="system-md-medium text-text-secondary">
        {t(($) => $['agentDetail.configure.preview.unavailable.title'])}
      </div>
      <p className="max-w-100 body-md-regular text-text-tertiary">{description}</p>
      {status !== 'maintenance' && (
        <button
          type="button"
          onClick={onRetry}
          className="flex items-center gap-1 rounded-lg px-3 py-2 system-sm-medium text-text-accent hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          {t(($) => $['agentDetail.configure.preview.unavailable.retry'])}
        </button>
      )}
    </div>
  )
}

function CreatingNotice() {
  const { t } = useTranslation('agentV2')
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-12 text-center">
      <span aria-hidden className="i-ri-loader-4-line size-6 animate-spin text-text-tertiary" />
      <div className="system-md-medium text-text-secondary">
        {t(($) => $['agentDetail.configure.preview.initializing.title'])}
      </div>
      <p className="max-w-100 body-md-regular text-text-tertiary">
        {t(($) => $['agentDetail.configure.preview.initializing.description'])}
      </p>
    </div>
  )
}

export function AgentPreviewSessionChat({
  agentId,
  agentName,
  agentIcon,
  agentIconBackground,
  agentIconType,
  sessionId,
  disabled,
  controllerRef,
  onSessionIdChange,
}: AgentPreviewSessionChatProps) {
  const { t } = useTranslation('agentV2')
  const session: UseAgentSessionResult = useAgentSession({
    agentId,
    sessionId,
    onSessionIdChange,
  })
  const { messages, instanceStatus, isRunning, canSend, sendMessage, stop, refresh } = session

  const handleSend = useCallback(
    (message: string, files?: FileEntity[]) => {
      if (disabled || !canSend) return
      void sendMessage({
        text: message,
        files: (files ?? []).map((f) => ({ path: f.id ?? '', name: f.name ?? '' })),
      })
    },
    [disabled, canSend, sendMessage],
  )

  // ExternalStore bridge: our self-owned messages/isRunning drive the runtime;
  // onNew forwards the composer's text to our SSE send (attachments arrive in
  // Phase 2). convertMessage is the stable module-level converter (TRD §4.3/§6).
  const onNew = useCallback(
    async (message: AppendMessage) => {
      const text = message.content
        .filter((part): part is { type: 'text'; text: string } => part.type === 'text')
        .map((part) => part.text)
        .join('')
      handleSend(text)
    },
    [handleSend],
  )

  const runtime = useExternalStoreRuntime({
    messages,
    isRunning,
    onNew,
    onCancel: async () => stop(),
    convertMessage: toThreadMessageLike,
  })

  useImperativeHandle(
    controllerRef,
    () => ({
      send: (message: string, files?: FileEntity[]) => handleSend(message, files),
      stop,
      restart: () => void refresh(),
    }),
    [handleSend, stop, refresh],
  )

  if (DEGRADED_STATUSES.has(instanceStatus)) {
    return (
      <div className="relative flex h-full min-h-0 flex-col overflow-hidden">
        <DegradedNotice
          status={instanceStatus as 'unavailable' | 'maintenance'}
          onRetry={() => void refresh()}
        />
      </div>
    )
  }

  if (instanceStatus === 'initializing') {
    return (
      <div className="relative flex h-full min-h-0 flex-col overflow-hidden">
        <CreatingNotice />
      </div>
    )
  }

  const isEmpty = messages.length === 0
  const agentDisplayName =
    agentName || t(($) => $['agentDetail.configure.preview.empty.defaultAgentName'])

  return (
    <div className="relative flex h-full min-h-0 flex-col overflow-hidden">
      <div className="flex shrink-0 items-center justify-end px-3 pt-2">
        <Popover>
          <PopoverTrigger
            aria-label={t(($) => $['agentDetail.configure.preview.sessionList.title'])}
            className="flex items-center gap-1 rounded-md border-0 bg-transparent px-2 py-1 system-xs-medium text-text-tertiary outline-hidden hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid"
          >
            <span aria-hidden className="i-ri-chat-history-line size-4" />
            {t(($) => $['agentDetail.configure.preview.sessionList.title'])}
          </PopoverTrigger>
          <PopoverContent
            placement="bottom-end"
            sideOffset={2}
            popupClassName="w-64 rounded-xl bg-components-panel-bg py-1 shadow-lg"
          >
            <AgentPreviewSessionList
              agentId={agentId}
              activeSessionId={sessionId}
              onSelect={(nextSessionId) => onSessionIdChange?.(nextSessionId)}
            />
          </PopoverContent>
        </Popover>
      </div>
      <div className="min-h-0 flex-1">
        <AssistantRuntimeProvider runtime={runtime}>
          <PreviewThread
            inputDisabled={disabled || !canSend}
            inputPlaceholder={t(($) => $['agentDetail.configure.preview.inputPlaceholder'], {
              name: agentDisplayName,
            })}
            emptyState={
              isEmpty ? (
                <div className="flex min-h-0 flex-1 items-center justify-center">
                  <EmptyState
                    agentName={agentName}
                    agentIcon={agentIcon}
                    agentIconBackground={agentIconBackground}
                    agentIconType={agentIconType}
                  />
                </div>
              ) : undefined
            }
          />
        </AssistantRuntimeProvider>
      </div>
    </div>
  )
}
