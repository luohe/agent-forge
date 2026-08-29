'use client'

import type { SessionSummary, SessionTransport } from './session-transport'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { previewSessionTransport } from './session-transport'

export type SessionListProps = {
  agentId: string
  activeSessionId: string | null
  transport?: SessionTransport
  onSelect: (sessionId: string) => void
}

export function AgentPreviewSessionList({
  agentId,
  activeSessionId,
  transport = previewSessionTransport,
  onSelect,
}: SessionListProps) {
  const { t } = useTranslation('agentV2')
  const [sessions, setSessions] = useState<SessionSummary[]>([])

  useEffect(() => {
    let cancelled = false
    transport
      .listSessions(agentId)
      .then((items) => {
        if (!cancelled) setSessions(items)
      })
      // Listing failure is non-fatal: fall back to an empty list.
      .catch(() => {
        if (!cancelled) setSessions([])
      })
    return () => {
      cancelled = true
    }
  }, [agentId, transport])

  if (sessions.length === 0)
    return (
      <div className="px-3 py-2 body-xs-regular text-text-tertiary">
        {t(($) => $['agentDetail.configure.preview.sessionList.empty'])}
      </div>
    )

  return (
    <ul className="flex flex-col gap-0.5 p-1">
      {sessions.map((s) => (
        <li key={s.session_id}>
          <button
            type="button"
            onClick={() => onSelect(s.session_id)}
            aria-current={s.session_id === activeSessionId}
            className="flex w-full items-center truncate rounded-md px-2 py-1.5 text-left system-sm-regular text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden aria-[current=true]:bg-state-accent-active aria-[current=true]:text-text-accent"
          >
            <span className="truncate">{s.session_id}</span>
          </button>
        </li>
      ))}
    </ul>
  )
}
