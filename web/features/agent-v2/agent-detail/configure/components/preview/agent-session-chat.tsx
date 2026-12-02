'use client'

import type { AppendMessage } from '@assistant-ui/react'
import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { Ref } from 'react'
import type { PreviewSystemNotice, UseAgentSessionResult } from './hooks/use-agent-session'
import type { AgentPreviewChatController } from './session-chat-controller'
import type { SubscribeAppEventsArgs } from './session-management/app-events'
import type { SessionManagementTransport } from './session-management/transport'
import type { SessionTransport } from './session-transport'
import type {
  DefaultModel,
  Model,
} from '@/app/components/header/account-setting/model-provider-page/declarations'
import type { AppIconType } from '@/types/app'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { toast } from '@langgenius/dify-ui/toast'
import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import AppIcon from '@/app/components/base/app-icon'
import { useChatAttachments } from './attachments/use-chat-attachments'
import { HitlInteractionPanel } from './hitl/hitl-interaction-panel'
import { RuntimeControls } from './hitl/runtime-controls'
import { useAgentSession } from './hooks/use-agent-session'
import { toThreadMessageLike } from './preview-message-converter'
import { PreviewThread } from './preview-thread'
import { SessionSidebar } from './session-management/session-sidebar'
import { useAppRuntimeEvents } from './session-management/use-app-runtime-events'
import { projectTaskList } from './task-list-state'

// The App runtime session is unusable for sending in these states; the panel
// shows a notice + retry instead of a live composer.
const DEGRADED_STATUSES = new Set(['unavailable', 'maintenance'])
const IDLE_INPUT_PLACEHOLDER = 'Message…'
const RUNNING_INPUT_PLACEHOLDER = 'Queue another message…'
// System notices are informational ("glance and gone"): auto-dismiss each from
// the header banner after this long. The underlying systemNotices array is
// never mutated (init notices still feed the permission label) — this only
// hides them from the banner.
const SYSTEM_NOTICE_DISMISS_MS = 6000

const PERMISSION_LABELS: Record<string, string> = {
  default: 'Default',
  plan: 'Plan',
  acceptEdits: 'Accept edits',
}

function capitalizeLabel(value?: string): string | undefined {
  if (!value) return undefined
  return `${value.charAt(0).toUpperCase()}${value.slice(1)}`
}

function getSessionPermissionLabel(systemNotices: PreviewSystemNotice[]): string | undefined {
  for (let index = systemNotices.length - 1; index >= 0; index -= 1) {
    const notice = systemNotices[index]
    if (!notice || notice.type !== 'init') continue
    const permissionMode = notice.data.permissionMode ?? notice.data.permission_mode
    return typeof permissionMode === 'string' ? PERMISSION_LABELS[permissionMode] : undefined
  }
  return undefined
}

// A short human label for a system notice banner. System notices are secondary
// info (rate limits, conversation resets); we surface the type in a readable
// form rather than minting a full i18n key per SDK subtype.
function describeSystemNotice(
  notice: PreviewSystemNotice,
  t: ReturnType<typeof useTranslation<'agentV2'>>['t'],
): string {
  if (notice.type === 'knowledge_ready')
    return t(($) => $['agentDetail.configure.preview.knowledge.ready'])
  if (notice.type === 'knowledge_failed')
    return t(($) => $['agentDetail.configure.preview.knowledge.failed'])
  const label = notice.type
    .replace(/[._]/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim()
  const summary =
    typeof notice.data.summary === 'string'
      ? notice.data.summary
      : typeof notice.data.message === 'string'
        ? notice.data.message
        : ''
  return summary ? `${label}: ${summary}` : label
}

// Agent presentation metadata shared by both surfaces (Preview reads it from the
// roster agent; Published reads it from the web-app site info). Transport-only —
// no runtime identity leaks into this display type.
type AgentSessionDisplay = {
  agentName?: string
  agentIcon?: string | null
  agentIconBackground?: string | null
  agentIconType?: AppIconType | null
  agentSoulConfig?: AgentSoulConfig
}

export type AgentSessionChatProps = AgentSessionDisplay & {
  // The session runtime transport (Preview or Published). MUST be referentially
  // stable across renders (the caller memoizes the factory result) so the hook
  // does not re-subscribe its events channel on every render.
  transport: SessionTransport
  // The session management transport (catalog / groups / mutations), bound by
  // the caller for the same surface. Drives the sidebar. MUST also be
  // referentially stable (the caller memoizes the factory result).
  managementTransport: SessionManagementTransport
  sessionId: string | null
  disabled?: boolean
  active?: boolean
  sidebarCollapsed?: boolean
  controllerRef?: Ref<AgentPreviewChatController>
  onSessionIdChange?: (sessionId: string) => void
  modelList?: Model[]
  fallbackModel?: DefaultModel
}

function EmptyState({
  agentName,
  agentIcon,
  agentIconBackground,
  agentIconType,
}: Pick<AgentSessionDisplay, 'agentName' | 'agentIcon' | 'agentIconBackground' | 'agentIconType'>) {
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
      <div className="mt-3 max-w-full truncate text-lg text-text-primary">
        {agentName || t(($) => $['agentDetail.configure.preview.empty.defaultAgentName'])}
      </div>
      <div className="mt-4 flex items-center gap-2 text-2xl text-text-primary">
        <span
          aria-hidden
          className="i-ri-sparkling-fill size-6 text-[var(--color-preview-accent)]"
        />
        {t(($) => $['agentDetail.configure.preview.empty.prompt'])}
      </div>
      <p className="mt-2 max-w-full body-md-regular text-text-tertiary">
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

// The runtime-agnostic Agent session chat: SessionSidebar + live thread +
// degraded/initializing/empty states, driven entirely by the injected transport.
// Preview and Published each wrap this with their own memoized transport and
// display metadata; nothing here is aware of agentId, share code, or auth.
export function AgentSessionChat({
  transport,
  managementTransport,
  agentName,
  agentIcon,
  agentIconBackground,
  agentIconType,
  agentSoulConfig,
  sessionId,
  disabled,
  active = true,
  sidebarCollapsed = false,
  controllerRef,
  onSessionIdChange,
  modelList,
  fallbackModel,
}: AgentSessionChatProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const [stoppingSessionIds, setStoppingSessionIds] = useState<ReadonlySet<string>>(() => new Set())
  const [isSubmitting, setIsSubmitting] = useState(false)
  const stoppingSessionIdsRef = useRef<Set<string>>(new Set())
  const attachments = useChatAttachments(transport, sessionId)
  // The group a just-created draft belongs to (client-side memory, 契约 §5.3):
  // carried on the draft's first message so the backend lands the first Catalog
  // row in the right group. Cleared once the first message is sent.
  const [draftGroupId, setDraftGroupId] = useState<string | null>(null)
  // Bumped after each send so the sidebar reloads the catalog: a just-created
  // draft has no catalog row until its first message, and the list should
  // surface it without a manual refresh.
  const [catalogRevision, setCatalogRevision] = useState(0)

  // AppEventBus consumer (TRD §3.3): subscribe to the app-scoped invalidation
  // stream at the agent-panel level (NOT inside the session hook) so switching
  // the active session never tears down/reopens the channel. The subscription
  // thunk is keyed only on `transport` (memoized by the caller), never on
  // `sessionId`. A `session_run_state_changed` event and every channel lifecycle
  // signal (connected/reconnected/visible) both map to a catalog bump — the
  // reconcile-on-(re)open is the consumer's "subscribe-before-reconcile" action
  // (an idempotent re-fetch, never a missed invalidation).
  const subscribeAppEvents = useCallback(
    (callbacks: SubscribeAppEventsArgs) => transport.subscribeAppEvents(callbacks),
    [transport],
  )
  const { onEvent: onAppEvent, onLifecycle: onAppLifecycle } =
    useAppRuntimeEvents(subscribeAppEvents)

  useEffect(() => {
    return onAppLifecycle(() => setCatalogRevision((value) => value + 1))
  }, [onAppLifecycle])

  // Ids of system notices already auto-dismissed from the header banner. The
  // underlying systemNotices array is append-only (never dropped, so init still
  // feeds the permission label); this set hides them from the banner after a
  // short delay so notices read as "glance and gone" rather than piling up.
  const [dismissedNoticeIds, setDismissedNoticeIds] = useState<ReadonlySet<string>>(() => new Set())
  const session: UseAgentSessionResult = useAgentSession({
    sessionId,
    transport,
    onSessionIdChange,
  })
  const {
    messages,
    instanceStatus,
    isRunning,
    canSend,
    sendMessage,
    stop,
    refresh,
    reloadDetail,
    systemNotices,
    pendingInteractions,
    runtimeState,
    respondInteraction,
    setPermissionMode,
    setModel,
  } = session

  const sessionIdRef = useRef(sessionId)
  sessionIdRef.current = sessionId
  const reloadDetailRef = useRef(reloadDetail)
  reloadDetailRef.current = reloadDetail

  useEffect(() => {
    return onAppEvent((event) => {
      if (event.type !== 'session_run_state_changed') return
      setCatalogRevision((value) => value + 1)
      // A webhook/schedule run starts outside this composer. Refresh the open
      // session so its transcript and executing state catch up when the events
      // channel missed `message_accepted`. Other sessions only need the catalog.
      if (event.session_id && event.session_id !== sessionIdRef.current) return
      void reloadDetailRef.current()
    })
  }, [onAppEvent])

  // `run_status` is a read-only projection the sidebar reads from the catalog,
  // and `catalogRevision` is otherwise bumped only after a send — so without
  // this a finished run (or one left idle for a long time) keeps its "running"
  // spinner forever: the run's `message_end`/`agent_stopped` clears `isRunning`
  // but nothing reloads the catalog to pick up the now-idle projection.
  const prevIsRunningRef = useRef(isRunning)
  useEffect(() => {
    if (prevIsRunningRef.current === isRunning) return
    const wasRunning = prevIsRunningRef.current
    prevIsRunningRef.current = isRunning
    if (wasRunning) setCatalogRevision((value) => value + 1)
  }, [isRunning])

  // Switching sessions must also reload the catalog. `run_status` is re-derived
  // from the Node only on a catalog fetch, and the isRunning transition above
  // only observes the ACTIVE session's run: a session whose run finished while
  // it was backgrounded keeps its stale "running" dot until the next fetch. A
  // switch between two idle sessions produces no isRunning transition, so the
  // previously-running session would otherwise never clear its spinner even
  // after the user switches back to it.
  const prevSessionIdRef = useRef(sessionId)
  useEffect(() => {
    if (prevSessionIdRef.current === sessionId) return
    prevSessionIdRef.current = sessionId
    setCatalogRevision((value) => value + 1)
  }, [sessionId])

  const submitMessage = useCallback(
    async (message: string) => {
      if (disabled || !canSend || isSubmitting || !attachments.allUploaded) return
      const uploaded = attachments.items.filter(
        (item) => item.status === 'uploaded' && item.uploadId,
      )
      if (!message.trim() && uploaded.length === 0) return
      setIsSubmitting(true)
      try {
        const sent = await sendMessage({
          text: message,
          uploadIds: uploaded.map((item) => item.uploadId!),
          attachments: uploaded.map(
            ({
              file: _file,
              clientAttachmentId: _id,
              status: _status,
              uploadId: _uploadId,
              error: _error,
              ...item
            }) => item,
          ),
          ...(draftGroupId ? { group_id: draftGroupId } : {}),
        })
        if (sent !== false) {
          setDraftGroupId(null)
          setCatalogRevision((value) => value + 1)
          attachments.transferLocalUrls(uploaded)
          attachments.clear()
        } else throw new Error('send_failed')
      } finally {
        setIsSubmitting(false)
      }
    },
    [disabled, canSend, isSubmitting, attachments, sendMessage, draftGroupId],
  )

  const handleSend = useCallback(
    (message: string) => {
      void submitMessage(message)
    },
    [submitMessage],
  )

  const handleStop = useCallback(async () => {
    const targetSessionId = sessionId
    if (!targetSessionId || stoppingSessionIdsRef.current.has(targetSessionId)) return
    stoppingSessionIdsRef.current.add(targetSessionId)
    setStoppingSessionIds((current) => new Set(current).add(targetSessionId))
    try {
      await stop()
    } catch {
      toast.error(tCommon(($) => $['api.actionFailed']))
    } finally {
      stoppingSessionIdsRef.current.delete(targetSessionId)
      setStoppingSessionIds((current) => {
        const next = new Set(current)
        next.delete(targetSessionId)
        return next
      })
    }
  }, [sessionId, stop, tCommon])

  // ExternalStore bridge: our self-owned messages/isRunning drive the runtime;
  // onNew forwards the composer's text to our SSE send. convertMessage is the
  // stable module-level converter (TRD §4.3/§6).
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

  const taskList = useMemo(
    () =>
      projectTaskList(
        messages.flatMap((message) =>
          message.role === 'assistant' ? (message.toolInvocations ?? []) : [],
        ),
      ),
    [messages],
  )
  const displayedMessages = useMemo(() => {
    const handled = new Set(taskList.handledToolUseIds)
    return messages.flatMap((message) => {
      if (message.role !== 'assistant' || !message.toolInvocations) return [message]
      const toolInvocations = message.toolInvocations.filter((tool) => !handled.has(tool.toolUseId))
      const isTaskListAnchor = message.toolInvocations.some(
        (tool) => tool.toolUseId === taskList.anchorToolUseId,
      )
      const tasks = isTaskListAnchor && taskList.tasks.length > 0 ? taskList.tasks : undefined
      if (toolInvocations.length === 0 && message.content === '' && !tasks) return []
      return [
        {
          ...message,
          toolInvocations: toolInvocations.length > 0 ? toolInvocations : undefined,
          taskList: tasks,
        },
      ]
    })
  }, [messages, taskList])

  const runtime = useExternalStoreRuntime({
    messages: displayedMessages,
    isRunning,
    onNew,
    onCancel: handleStop,
    convertMessage: toThreadMessageLike,
  })

  useImperativeHandle(
    controllerRef,
    () => ({
      send: (message: string) => handleSend(message),
      stop: () => void handleStop(),
      restart: () => void refresh(),
    }),
    [handleSend, handleStop, refresh],
  )

  // init is launch metadata and hook.* is internal plumbing — neither is a
  // user-facing notice, so filter them out of the banner (they still reach the
  // client; this is a rendering choice, not a drop). Then keep only the latest
  // notice per type (a reconnect/refresh can re-emit the same kind repeatedly)
  // and cap the banner so it never floods the header.
  const meaningfulNotices = useMemo(() => {
    const meaningful = (systemNotices ?? []).filter(
      (n) => n.type !== 'init' && !n.type.startsWith('hook.'),
    )
    const latestByType = new Map<string, PreviewSystemNotice>()
    for (const n of meaningful) latestByType.set(n.type, n)
    return [...latestByType.values()].slice(-3)
  }, [systemNotices])
  const visibleSystemNotices = useMemo(
    () => meaningfulNotices.filter((notice) => !dismissedNoticeIds.has(notice.id)),
    [meaningfulNotices, dismissedNoticeIds],
  )

  // Auto-dismiss each notice from the banner a short while after it first
  // appears, so notices read as "glance and gone" instead of piling up.
  // Timers are keyed by notice id and scheduled exactly once per notice, so a
  // later notice arriving (or another dismissing) never resets a countdown.
  const dismissTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map())
  useEffect(() => {
    for (const notice of meaningfulNotices) {
      if (dismissTimersRef.current.has(notice.id)) continue
      const timer = setTimeout(() => {
        dismissTimersRef.current.delete(notice.id)
        setDismissedNoticeIds((prev) => {
          if (prev.has(notice.id)) return prev
          const next = new Set(prev)
          next.add(notice.id)
          return next
        })
      }, SYSTEM_NOTICE_DISMISS_MS)
      dismissTimersRef.current.set(notice.id, timer)
    }
  }, [meaningfulNotices])
  useEffect(() => {
    const timers = dismissTimersRef.current
    return () => {
      for (const timer of timers.values()) clearTimeout(timer)
      timers.clear()
    }
  }, [])

  if (DEGRADED_STATUSES.has(instanceStatus) && messages.length === 0) {
    return (
      <div className="relative flex h-full min-h-0 flex-col overflow-hidden">
        <DegradedNotice
          status={instanceStatus as 'unavailable' | 'maintenance'}
          onRetry={() => void refresh()}
        />
      </div>
    )
  }

  if (instanceStatus === 'initializing' && messages.length === 0) {
    return (
      <div className="relative flex h-full min-h-0 flex-col overflow-hidden">
        <CreatingNotice />
      </div>
    )
  }

  const isEmpty = messages.length === 0
  const modelLabel = agentSoulConfig?.model?.model || undefined
  const effortLabel = capitalizeLabel(agentSoulConfig?.sdk?.effort)
  const permissionLabel = getSessionPermissionLabel(systemNotices ?? [])
  const agentDisplayName =
    agentName || t(($) => $['agentDetail.configure.preview.empty.defaultAgentName'])

  return (
    <div className="relative flex h-full min-h-0 overflow-hidden">
      <aside
        hidden={sidebarCollapsed}
        className={
          sidebarCollapsed
            ? 'hidden'
            : 'flex w-56 shrink-0 flex-col border-r border-divider-subtle bg-background-section'
        }
      >
        <div className="min-h-0 flex-1 overflow-y-auto">
          <SessionSidebar
            transport={managementTransport}
            activeSessionId={sessionId}
            catalogRevision={catalogRevision}
            onSelect={(nextSessionId, nextDraftGroupId) => {
              // `nextDraftGroupId` is present only for a just-created draft:
              // undefined → an existing session (clear any pending draft group),
              // null → a top-level draft (Ungrouped), a group id → a group draft.
              setDraftGroupId(nextDraftGroupId ?? null)
              onSessionIdChange?.(nextSessionId)
            }}
          />
        </div>
      </aside>

      <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
        <div className="flex h-10 shrink-0 items-center border-b border-divider-subtle px-3 system-sm-medium text-text-secondary">
          <span className="truncate">{agentDisplayName}</span>
        </div>
        {visibleSystemNotices.length > 0 && (
          <div className="pointer-events-none absolute inset-x-0 top-10 z-10 border-b border-divider-subtle bg-background-section px-3 py-1.5">
            {visibleSystemNotices.map((notice) => (
              <div
                key={notice.id}
                className="flex items-center gap-1.5 body-xs-regular text-text-tertiary"
              >
                <span aria-hidden className="i-ri-information-line size-3.5 shrink-0" />
                <span className="truncate">{describeSystemNotice(notice, t)}</span>
              </div>
            ))}
          </div>
        )}
        <div className="relative min-h-0 flex-1">
          {active && (
            <AssistantRuntimeProvider runtime={runtime}>
              <PreviewThread
                inputDisabled={disabled || !canSend}
                submitDisabled={isSubmitting || !attachments.allUploaded}
                attachments={attachments.items}
                onAddAttachments={attachments.addFiles}
                onRemoveAttachment={(attachment) =>
                  attachments.remove(attachment.clientAttachmentId)
                }
                onRetryAttachment={(attachment) => attachments.retry(attachment.clientAttachmentId)}
                inputPlaceholder={isRunning ? RUNNING_INPUT_PLACEHOLDER : IDLE_INPUT_PLACEHOLDER}
                modelLabel={modelLabel}
                effortLabel={effortLabel}
                permissionLabel={permissionLabel}
                stopPending={sessionId ? stoppingSessionIds.has(sessionId) : false}
                onSubmit={submitMessage}
                onStop={handleStop}
                sessionId={sessionId}
                transport={transport}
                composerHidden={pendingInteractions.length > 0}
                composerFooter={
                  <RuntimeControls
                    runtimeState={runtimeState}
                    modelList={modelList}
                    fallbackModel={fallbackModel}
                    disabled={disabled}
                    setPermissionMode={setPermissionMode}
                    setModel={setModel}
                  />
                }
                hitlBar={
                  pendingInteractions.length > 0 ? (
                    <HitlInteractionPanel
                      interactions={pendingInteractions}
                      respondInteraction={respondInteraction}
                    />
                  ) : undefined
                }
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
          )}
          {instanceStatus === 'initializing' ? (
            <div className="absolute inset-0 z-20 bg-background-default">
              <CreatingNotice />
            </div>
          ) : DEGRADED_STATUSES.has(instanceStatus) ? (
            <div className="absolute inset-0 z-20 bg-background-default">
              <DegradedNotice
                status={instanceStatus as 'unavailable' | 'maintenance'}
                onRetry={() => void refresh()}
              />
            </div>
          ) : null}
        </div>
      </div>
    </div>
  )
}
