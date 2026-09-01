'use client'

import type { SessionSummary, SessionTransport } from './session-transport'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { previewSessionTransport } from './session-transport'

export type SessionListProps = {
  agentId: string
  activeSessionId: string | null
  transport?: SessionTransport
  onSelect: (sessionId: string) => void
  // Bump to force a re-fetch of the list. The parent increments this after a
  // conversation turn completes (message_end), by which point the backend has
  // the newly-created session listed — fetching earlier (e.g. on activeSessionId
  // change) races the backend's eventual consistency and misses the new session.
  refreshSignal?: number
}

const DAY_MS = 86_400_000

type GroupKey = 'today' | 'yesterday' | 'earlier'

const GROUP_ORDER: GroupKey[] = ['today', 'yesterday', 'earlier']

function startOfTodayMs(): number {
  const n = new Date()
  return new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime()
}

function groupOf(updatedAt: number | undefined, startOfToday: number): GroupKey {
  if (typeof updatedAt !== 'number') return 'earlier'
  if (updatedAt >= startOfToday) return 'today'
  if (updatedAt >= startOfToday - DAY_MS) return 'yesterday'
  return 'earlier'
}

// Group the flat session list into today/yesterday/earlier buckets, each sorted
// most-recent first. Sessions with no timestamp sink to the bottom of "earlier".
function groupSessions(sessions: SessionSummary[]): { key: GroupKey; items: SessionSummary[] }[] {
  const startOfToday = startOfTodayMs()
  const sorted = [...sessions].sort(
    (a, b) =>
      (b.updated_at ?? Number.NEGATIVE_INFINITY) - (a.updated_at ?? Number.NEGATIVE_INFINITY),
  )
  const buckets: Record<GroupKey, SessionSummary[]> = { today: [], yesterday: [], earlier: [] }
  for (const s of sorted) buckets[groupOf(s.updated_at, startOfToday)].push(s)
  return GROUP_ORDER.filter((key) => buckets[key].length > 0).map((key) => ({
    key,
    items: buckets[key],
  }))
}

export function AgentPreviewSessionList({
  agentId,
  activeSessionId,
  transport = previewSessionTransport,
  onSelect,
  refreshSignal,
}: SessionListProps) {
  const { t } = useTranslation('agentV2')
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [loading, setLoading] = useState(true)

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
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
    // Re-fetch on mount, agent switch, and whenever refreshSignal bumps (the
    // parent bumps it after a turn completes, when the backend has the new
    // session listed).
  }, [agentId, transport, refreshSignal])

  const groups = useMemo(() => groupSessions(sessions), [sessions])

  const groupLabel = (key: GroupKey): string => {
    if (key === 'today') return t(($) => $['agentDetail.configure.preview.sessionList.group.today'])
    if (key === 'yesterday')
      return t(($) => $['agentDetail.configure.preview.sessionList.group.yesterday'])
    return t(($) => $['agentDetail.configure.preview.sessionList.group.earlier'])
  }

  const handleNew = async () => {
    const { sessionId } = await transport.createSession(agentId)
    onSelect(sessionId)
  }

  return (
    <div className="flex flex-col gap-1 p-1">
      <button
        type="button"
        onClick={() => void handleNew()}
        className="flex shrink-0 items-center gap-2 rounded-md px-2 py-1.5 text-left system-sm-medium text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
      >
        <span aria-hidden className="i-ri-add-line size-4 shrink-0" />
        <span className="truncate">
          {t(($) => $['agentDetail.configure.preview.sessionList.new'])}
        </span>
      </button>

      {loading ? (
        <div role="status" className="flex items-center px-2 py-2 text-text-tertiary">
          <span aria-hidden className="i-ri-loader-4-line size-4 animate-spin" />
        </div>
      ) : sessions.length === 0 ? (
        <div className="px-3 py-2 body-xs-regular text-text-tertiary">
          {t(($) => $['agentDetail.configure.preview.sessionList.empty'])}
        </div>
      ) : (
        groups.map((group) => (
          <div key={group.key} className="flex flex-col gap-0.5">
            <div className="px-2 pt-2 pb-1 system-2xs-medium-uppercase text-text-quaternary">
              {groupLabel(group.key)}
            </div>
            <ul className="flex flex-col gap-0.5">
              {group.items.map((s) => (
                <li key={s.session_id}>
                  <button
                    type="button"
                    onClick={() => onSelect(s.session_id)}
                    aria-current={s.session_id === activeSessionId}
                    className="flex w-full items-center truncate rounded-md px-2 py-1.5 text-left system-sm-regular text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden aria-[current=true]:bg-state-accent-active aria-[current=true]:text-text-accent"
                  >
                    <span className="truncate">{s.title || s.session_id}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </div>
  )
}
