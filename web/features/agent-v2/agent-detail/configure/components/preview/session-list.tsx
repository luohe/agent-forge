'use client'

import type { SessionSummary, SessionTransport } from './session-transport'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

export type SessionListProps = {
  activeSessionId: string | null
  // Session runtime transport (Preview or Published), binding its own runtime
  // identity internally. Required and referentially stable (memoized by the
  // caller) so the list effect does not refetch on every render.
  transport: SessionTransport
  onSelect: (sessionId: string) => void
  // Bumped by the parent after every turn completes (message_end) to signal
  // "a new session may now be listed". It is only a hint: this component
  // re-fetches on a bump ONLY when the active session is not yet in the list
  // (i.e. it was just created and its first reply arrived). Continuing an
  // already-listed session changes nothing, so a bump there is ignored instead
  // of re-pulling the whole list on every message.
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
  activeSessionId,
  transport,
  onSelect,
  refreshSignal,
}: SessionListProps) {
  const { t } = useTranslation('agentV2')
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [loading, setLoading] = useState(true)

  // Read latest sessions/activeSessionId inside the refresh effect without
  // listing them as deps — depending on activeSessionId would re-fetch on every
  // session switch, re-introducing the backend-consistency race the refreshSignal
  // gate exists to avoid.
  const sessionsRef = useRef(sessions)
  sessionsRef.current = sessions
  const activeSessionIdRef = useRef(activeSessionId)
  activeSessionIdRef.current = activeSessionId
  // Distinguishes a refreshSignal bump (turn completed) from a mount / agent
  // switch: only a real bump applies the "already listed?" gate; mount and agent
  // switch must always load the list from scratch.
  const prevRefreshSignalRef = useRef(refreshSignal)

  useEffect(() => {
    const bumped = refreshSignal !== prevRefreshSignalRef.current
    prevRefreshSignalRef.current = refreshSignal
    // On a bump, skip the fetch when the active session is already listed:
    // continuing an existing session never changes the list. Only a
    // not-yet-listed active session (just created, its first reply just arrived)
    // is worth pulling for.
    if (bumped) {
      const active = activeSessionIdRef.current
      const alreadyListed =
        active !== null && sessionsRef.current.some((s) => s.session_id === active)
      if (alreadyListed) return
    }
    let cancelled = false
    transport
      .listSessions()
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
    // Re-fetch on mount, transport switch, and on a refreshSignal bump — but a
    // bump only fetches when the just-active session is not yet listed (guard
    // above), so continuing an existing session no longer re-pulls the list.
  }, [transport, refreshSignal])

  const groups = useMemo(() => groupSessions(sessions), [sessions])

  const groupLabel = (key: GroupKey): string => {
    if (key === 'today') return t(($) => $['agentDetail.configure.preview.sessionList.group.today'])
    if (key === 'yesterday')
      return t(($) => $['agentDetail.configure.preview.sessionList.group.yesterday'])
    return t(($) => $['agentDetail.configure.preview.sessionList.group.earlier'])
  }

  const handleNew = async () => {
    const { sessionId } = await transport.createSession()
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
