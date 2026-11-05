'use client'

import type { Hotkey } from '@tanstack/react-hotkeys'
import { Button } from '@langgenius/dify-ui/button'
import { Kbd, KbdGroup } from '@langgenius/dify-ui/kbd'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { formatForDisplay, useHotkey } from '@tanstack/react-hotkeys'
import { useQuery } from '@tanstack/react-query'
import { useAtomValue } from 'jotai'
import { useTranslation } from 'react-i18next'
import { isAgentComposerDirtyAtom } from '@/features/agent-v2/agent-composer/store'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import { consoleQuery } from '@/service/client'

const PUBLISH_AGENT_HOTKEY = 'Mod+Shift+P' satisfies Hotkey

type AgentConfigurePublishState = 'draft' | 'publishing' | 'published' | 'unpublished'

type AgentConfigurePublishBarProps = {
  agentId: string
  isPublishing?: boolean
  onPublish?: () => void | Promise<void>
}

const getActiveSnapshotCreatedAt = (snapshot: { [key: string]: unknown } | null | undefined) => {
  const createdAt = snapshot?.created_at
  return typeof createdAt === 'number' ? createdAt : null
}

function getPublishState({
  activeConfigIsPublished,
  activeSnapshotCreatedAt,
  hasLocalChanges,
  isPublishing,
}: {
  activeConfigIsPublished?: boolean
  activeSnapshotCreatedAt: number | null
  hasLocalChanges: boolean
  isPublishing: boolean
}): AgentConfigurePublishState {
  if (isPublishing) return 'publishing'

  if (hasLocalChanges) return 'unpublished'

  if (activeConfigIsPublished) return 'published'

  if (activeSnapshotCreatedAt === null) return 'draft'

  return 'unpublished'
}

function PublishShortcut() {
  return (
    <KbdGroup aria-hidden>
      {PUBLISH_AGENT_HOTKEY.split('+').map((key) => (
        <Kbd key={key} color="white">
          {formatForDisplay(key)}
        </Kbd>
      ))}
    </KbdGroup>
  )
}

export function AgentConfigurePublishBar({
  agentId,
  isPublishing = false,
  onPublish,
}: AgentConfigurePublishBarProps) {
  const { t } = useTranslation('agentV2')
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const composerQuery = useQuery(
    consoleQuery.agent.byAgentId.composer.get.queryOptions({
      input: {
        params: {
          agent_id: agentId,
        },
      },
    }),
  )
  const activeConfigIsPublished = composerQuery.data?.active_config_is_published
  const activeSnapshotCreatedAt = getActiveSnapshotCreatedAt(
    composerQuery.data?.active_config_snapshot,
  )
  const draftSavedAt = composerQuery.data?.draft?.updated_at
    ? composerQuery.data.draft.updated_at * 1000
    : undefined
  const hasLocalChanges = useAtomValue(isAgentComposerDirtyAtom)
  const publishableState = getPublishState({
    activeConfigIsPublished,
    activeSnapshotCreatedAt,
    hasLocalChanges,
    isPublishing: false,
  })
  const publishState = getPublishState({
    activeConfigIsPublished,
    activeSnapshotCreatedAt,
    hasLocalChanges,
    isPublishing,
  })
  const canPublish =
    composerQuery.isSuccess &&
    !isPublishing &&
    (publishableState === 'draft' || publishableState === 'unpublished')

  const handlePublishRequest = async () => {
    if (!canPublish) return

    await onPublish?.()
  }

  const requestPublish = () => {
    void handlePublishRequest().catch(() => undefined)
  }

  useHotkey(
    PUBLISH_AGENT_HOTKEY,
    (event) => {
      event.preventDefault()
      requestPublish()
    },
    {
      enabled: canPublish,
      ignoreInputs: false,
    },
  )

  const publishedMeta =
    activeSnapshotCreatedAt !== null
      ? t(($) => $['agentDetail.configure.publishBar.publishedAt'], {
          time: formatTimeFromNow(activeSnapshotCreatedAt * 1000),
        })
      : t(($) => $['agentDetail.configure.publishBar.published'])
  const savedMeta = draftSavedAt
    ? t(($) => $['agentDetail.configure.publishBar.savedAt'], {
        time: formatTimeFromNow(draftSavedAt),
      })
    : t(($) => $['agentDetail.configure.publishBar.saved'])
  const stateMeta = {
    draft: {
      actionIcon: null,
      actionLabel: t(($) => $['agentDetail.publish']),
      dotStatus: 'disabled',
      metaLabel: savedMeta,
      showShortcut: true,
      statusLabel: t(($) => $['agentDetail.configure.publishBar.draft']),
    },
    publishing: {
      actionIcon: null,
      actionLabel: t(($) => $['agentDetail.configure.publishBar.publishing']),
      dotStatus: 'disabled',
      metaLabel: savedMeta,
      showShortcut: false,
      statusLabel: t(($) => $['agentDetail.configure.publishBar.draft']),
    },
    published: {
      actionIcon: 'i-ri-check-line',
      actionLabel: t(($) => $['agentDetail.configure.publishBar.published']),
      dotStatus: 'success',
      metaLabel: publishedMeta,
      showShortcut: false,
      statusLabel: t(($) => $['agentDetail.configure.publishBar.upToDate']),
    },
    unpublished: {
      actionIcon: null,
      actionLabel: t(($) => $['agentDetail.configure.publishBar.publishUpdate']),
      dotStatus: 'warning',
      metaLabel: savedMeta,
      showShortcut: true,
      statusLabel: t(($) => $['agentDetail.configure.publishBar.unpublishedChanges']),
    },
  } satisfies Record<
    AgentConfigurePublishState,
    {
      actionIcon: string | null
      actionLabel: string
      dotStatus: 'disabled' | 'success' | 'warning'
      metaLabel: string
      showShortcut: boolean
      statusLabel: string
    }
  >
  const currentStateMeta = stateMeta[publishState]

  return (
    <div className="pointer-events-auto w-full overflow-hidden rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-blur shadow-lg shadow-shadow-shadow-5 backdrop-blur-[5px]">
      <div className="flex w-full min-w-0 items-center justify-between gap-2 p-2">
        <div
          role="status"
          aria-label={`${currentStateMeta.statusLabel}. ${currentStateMeta.metaLabel}`}
          className="flex min-w-0 flex-1 items-center gap-1 px-2 system-xs-regular text-text-tertiary"
        >
          <span className="flex size-4 shrink-0 items-center justify-center">
            <StatusDot size="small" status={currentStateMeta.dotStatus} />
          </span>
          <span className="shrink-0">{currentStateMeta.statusLabel}</span>
          <span aria-hidden className="shrink-0">
            ·
          </span>
          <span className="min-w-0 truncate">{currentStateMeta.metaLabel}</span>
        </div>
        <Button
          type="button"
          variant="primary"
          disabled={!canPublish}
          loading={isPublishing}
          className="h-8 gap-1 rounded-lg px-3"
          onClick={requestPublish}
        >
          {currentStateMeta.actionIcon && (
            <span aria-hidden className={`${currentStateMeta.actionIcon} size-4 shrink-0`} />
          )}
          <span className="shrink-0">{currentStateMeta.actionLabel}</span>
          {currentStateMeta.showShortcut && <PublishShortcut />}
        </Button>
      </div>
    </div>
  )
}
