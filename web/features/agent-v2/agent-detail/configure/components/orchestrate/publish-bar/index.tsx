'use client'

import type { Hotkey } from '@tanstack/react-hotkeys'
import { useMemo, useState } from 'react'
import { Button } from '@langgenius/dify-ui/button'
import { Kbd, KbdGroup } from '@langgenius/dify-ui/kbd'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { formatForDisplay, useHotkey } from '@tanstack/react-hotkeys'
import { useQuery } from '@tanstack/react-query'
import { useAtomValue } from 'jotai'
import { useTranslation } from 'react-i18next'
import { agentSoulConfigToFormState } from '@/features/agent-v2/agent-composer/conversions'
import { agentComposerDraftAtom, isAgentComposerDirtyAtom } from '@/features/agent-v2/agent-composer/store'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import { consoleQuery } from '@/service/client'
import { diffInstalledSkills } from '../skills/skill-diff'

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
  const [confirmOpen, setConfirmOpen] = useState(false)
  const draft = useAtomValue(agentComposerDraftAtom)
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
  const skillChanges = useMemo(() => {
    const snapshot = composerQuery.data?.active_config_snapshot
    const publishedSkills = agentSoulConfigToFormState(
      snapshot && typeof snapshot === 'object'
        ? (snapshot as Parameters<typeof agentSoulConfigToFormState>[0])
        : undefined,
    ).skills
    return diffInstalledSkills(draft.skills, publishedSkills)
  }, [composerQuery.data?.active_config_snapshot, draft.skills])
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
    if (!canPublish) return
    // Version-only switches are already summarized in the publish bar; confirm only for add/remove.
    const needsConfirm = skillChanges.some((change) => change.kind !== 'changed')
    if (needsConfirm) {
      setConfirmOpen(true)
      return
    }
    void handlePublishRequest().catch(() => undefined)
  }

  const confirmPublish = () => {
    setConfirmOpen(false)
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
    <>
      <div className="pointer-events-auto w-full overflow-hidden rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-blur shadow-lg shadow-shadow-shadow-5 backdrop-blur-[5px]">
        {skillChanges.length > 0 && hasLocalChanges ? (
          <div className="border-b border-divider-subtle px-3 py-2 system-xs-regular text-text-tertiary">
            <div className="mb-1 system-xs-medium text-text-secondary">
              {t(($) => $['agentDetail.configure.publishBar.skillChanges'])}
            </div>
            <ul className="space-y-0.5">
              {skillChanges.map((change) => (
                <li key={`${change.kind}:${change.name}`}>
                  {change.kind === 'added'
                    ? t(($) => $['agentDetail.configure.publishBar.skillAdded'], {
                        name: change.name,
                        version: change.toVersion ?? '—',
                      })
                    : null}
                  {change.kind === 'removed'
                    ? t(($) => $['agentDetail.configure.publishBar.skillRemoved'], {
                        name: change.name,
                        version: change.fromVersion ?? '—',
                      })
                    : null}
                  {change.kind === 'changed'
                    ? t(($) => $['agentDetail.configure.publishBar.skillChanged'], {
                        name: change.name,
                        from: change.fromVersion ?? '—',
                        to: change.toVersion ?? '—',
                      })
                    : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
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
      <AlertDialog
        open={confirmOpen}
        onOpenChange={(next) => {
          if (!next) setConfirmOpen(false)
        }}
      >
        <AlertDialogContent>
          <div className="px-6 pt-6 pb-3">
            <AlertDialogTitle className="w-full title-2xl-semi-bold text-text-primary">
              {t(($) => $['agentDetail.configure.publishBar.confirmTitle'])}
            </AlertDialogTitle>
            <AlertDialogDescription className="mt-2 w-full system-xs-regular whitespace-pre-wrap text-text-tertiary">
              {skillChanges
                .map((change) => {
                  if (change.kind === 'added')
                    return t(($) => $['agentDetail.configure.publishBar.skillAdded'], {
                      name: change.name,
                      version: change.toVersion ?? '—',
                    })
                  if (change.kind === 'removed')
                    return t(($) => $['agentDetail.configure.publishBar.skillRemoved'], {
                      name: change.name,
                      version: change.fromVersion ?? '—',
                    })
                  return t(($) => $['agentDetail.configure.publishBar.skillChanged'], {
                    name: change.name,
                    from: change.fromVersion ?? '—',
                    to: change.toVersion ?? '—',
                  })
                })
                .join('\n')}
            </AlertDialogDescription>
          </div>
          <AlertDialogActions>
            <AlertDialogCancelButton>
              {t(($) => $['agentDetail.configure.publishBar.confirmCancel'])}
            </AlertDialogCancelButton>
            <AlertDialogConfirmButton onClick={confirmPublish}>
              {t(($) => $['agentDetail.configure.publishBar.confirmPublish'])}
            </AlertDialogConfirmButton>
          </AlertDialogActions>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
