'use client'

import type { AgentConfigureSaveState } from '../use-agent-configure-sync'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { useTranslation } from 'react-i18next'

/**
 * Presents the autosave lifecycle in the configure panel's fixed action slot.
 * Autosave owns the actual persistence; this component only mirrors its state so
 * the user always knows whether the config they are debugging is saved. `error`
 * keeps the dirty edits and offers a manual retry because autosave otherwise only
 * retries on the next edit.
 */

type AgentConfigureSaveStatusProps = {
  saveState: AgentConfigureSaveState
  onRetry: () => void
}

export function AgentConfigureSaveStatus({ saveState, onRetry }: AgentConfigureSaveStatusProps) {
  const { t } = useTranslation('agentV2')

  if (saveState === 'error') {
    return (
      <div className="flex items-center gap-1.5" role="status">
        <StatusDot size="small" status="error" />
        <span className="system-xs-regular text-text-destructive">
          {t(($) => $['agentDetail.configure.saveStatus.error'])}
        </span>
        <button
          type="button"
          onClick={onRetry}
          className="rounded-md px-1 system-xs-medium text-text-accent hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          {t(($) => $['agentDetail.configure.saveStatus.retry'])}
        </button>
      </div>
    )
  }

  if (saveState === 'saving') {
    return (
      <div className="flex items-center gap-1.5 system-xs-regular text-text-tertiary" role="status">
        <span aria-hidden className="i-ri-loader-4-line size-3.5 animate-spin text-text-accent" />
        <span>{t(($) => $['agentDetail.configure.saveStatus.saving'])}</span>
      </div>
    )
  }

  if (saveState === 'dirty') {
    return (
      <div className="flex items-center gap-1.5" role="status">
        <StatusDot size="small" status="warning" />
        <span className="system-xs-regular text-text-tertiary">
          {t(($) => $['agentDetail.configure.saveStatus.dirty'])}
        </span>
      </div>
    )
  }

  return (
    <div className="flex items-center gap-1.5" role="status">
      <StatusDot size="small" status="success" />
      <span className="system-xs-regular text-text-tertiary">
        {t(($) => $['agentDetail.configure.saveStatus.clean'])}
      </span>
    </div>
  )
}
