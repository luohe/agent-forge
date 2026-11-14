// Keyset-paginated catalog reader. Plain React state (no react-query), matching
// the existing preview list. Debounces `q` inside the hook, dedups by id on
// load-more, and guards against stale responses overwriting a newer query.
//
// Pagination errors surface as the `error` code string so callers can map them
// to the contract's error→UI table (invalid_session_cursor → reload first page).

import { useCallback, useEffect, useRef, useState } from 'react'
import type { SessionManagementTransport } from './transport'
import type { CatalogQuery, SessionCounts, SessionSummary } from './types'

const INVALID_CURSOR = 'invalid_session_cursor'
const DEFAULT_LIMIT = 50

export type UseSessionCatalogParams = {
  status: 'active' | 'archived'
  q?: string
  groupId?: string | 'ungrouped'
  unread?: boolean
  limit?: number
  // When false, no request is issued (lazy partitions such as Archived).
  enabled?: boolean
}

export type UseSessionCatalogResult = {
  items: SessionSummary[]
  counts: SessionCounts | null
  nextCursor: string | null
  hasMore: boolean
  isLoading: boolean
  isLoadingMore: boolean
  error: string | null
  reload: () => void
  loadMore: () => void
}

function dedupeById(previous: SessionSummary[], incoming: SessionSummary[]): SessionSummary[] {
  const seen = new Set(previous.map((item) => item.id))
  const merged = [...previous]
  for (const item of incoming) {
    if (seen.has(item.id)) continue
    seen.add(item.id)
    merged.push(item)
  }
  return merged
}

export function useSessionCatalog(
  transport: SessionManagementTransport,
  params: UseSessionCatalogParams,
): UseSessionCatalogResult {
  const { status, groupId, unread, limit = DEFAULT_LIMIT, enabled = true } = params
  const q = (params.q ?? '').trim()

  const [debouncedQ, setDebouncedQ] = useState(q)
  const [items, setItems] = useState<SessionSummary[]>([])
  const [counts, setCounts] = useState<SessionCounts | null>(null)
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [isLoading, setIsLoading] = useState(true)
  const [isLoadingMore, setIsLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)

  // Debounce the search term so every keystroke does not fire a request.
  useEffect(() => {
    if (q === debouncedQ) return
    const timer = window.setTimeout(() => setDebouncedQ(q), 300)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q])

  const requestIdRef = useRef(0)

  const buildQuery = useCallback(
    (cursor?: string): CatalogQuery => ({
      q: debouncedQ || undefined,
      status,
      group_id: groupId,
      unread,
      limit,
      cursor,
    }),
    [debouncedQ, status, groupId, unread, limit],
  )

  // First-page fetch: reset state whenever the query shape changes.
  useEffect(() => {
    if (!enabled) {
      setIsLoading(false)
      return
    }
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    setError(null)

    transport
      .listCatalog(buildQuery())
      .then((page) => {
        if (requestId !== requestIdRef.current) return
        setItems(page.items)
        setCounts(page.counts)
        setNextCursor(page.next_cursor)
        setHasMore(page.has_more)
        setIsLoading(false)
      })
      .catch((err: unknown) => {
        if (requestId !== requestIdRef.current) return
        setItems([])
        setNextCursor(null)
        setHasMore(false)
        setError(err instanceof Error ? (err as { code?: string }).code ?? 'unavailable' : 'unavailable')
        setIsLoading(false)
      })
  }, [transport, buildQuery, reloadToken, enabled])

  const loadMore = useCallback(() => {
    if (!nextCursor || isLoadingMore) return
    const requestId = ++requestIdRef.current
    setIsLoadingMore(true)
    setError(null)

    transport
      .listCatalog(buildQuery(nextCursor))
      .then((page) => {
        if (requestId !== requestIdRef.current) return
        setItems((previous) => dedupeById(previous, page.items))
        setCounts(page.counts)
        setNextCursor(page.next_cursor)
        setHasMore(page.has_more)
        setIsLoadingMore(false)
      })
      .catch((err: unknown) => {
        if (requestId !== requestIdRef.current) return
        const code = err instanceof Error ? (err as { code?: string }).code ?? 'unavailable' : 'unavailable'
        // A stale keyset cursor means the list shifted under us — restart from
        // the first page rather than surfacing a dead-end error.
        if (code === INVALID_CURSOR) {
          setNextCursor(null)
          setIsLoadingMore(false)
          setReloadToken((token) => token + 1)
          return
        }
        setError(code)
        setIsLoadingMore(false)
      })
  }, [transport, buildQuery, nextCursor, isLoadingMore])

  const reload = useCallback(() => setReloadToken((token) => token + 1), [])

  return { items, counts, nextCursor, hasMore, isLoading, isLoadingMore, error, reload, loadMore }
}
