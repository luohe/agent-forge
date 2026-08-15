'use client'

import { useTranslation } from 'react-i18next'

/**
 * Debug history stays pinned to the config snapshot it ran against, so once the
 * config is saved while a conversation already has answers, the saved change only
 * takes effect on a fresh conversation. This notice keeps the existing history
 * visible (non-destructive) and offers the explicit "start new session" action,
 * which resets the conversation the same way the Restart control does — the next
 * message then runs on the newly saved config.
 */

type AgentConfigurePendingSessionNoticeProps = {
  onStartNewSession: () => void
}

export function AgentConfigurePendingSessionNotice({
  onStartNewSession,
}: AgentConfigurePendingSessionNoticeProps) {
  const { t } = useTranslation('agentV2')

  return (
    <div
      role="status"
      className="mx-3 mt-2 flex items-center gap-2 rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg-blur px-3 py-2"
    >
      <span aria-hidden className="i-ri-information-2-line size-4 shrink-0 text-text-accent" />
      <span className="min-w-0 flex-1 system-xs-regular text-text-secondary">
        {t(($) => $['agentDetail.configure.pendingNewSession.message'])}
      </span>
      <button
        type="button"
        onClick={onStartNewSession}
        className="shrink-0 rounded-md px-1.5 py-0.5 system-xs-medium text-text-accent hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
      >
        {t(($) => $['agentDetail.configure.pendingNewSession.startNewSession'])}
      </button>
    </div>
  )
}
