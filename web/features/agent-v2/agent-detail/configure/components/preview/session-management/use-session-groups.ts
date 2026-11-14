// Group list + counts reader. Fetches once on mount and exposes `reload` for
// post-mutation refresh. Plain React state (no react-query).

import { useCallback, useEffect, useRef, useState } from 'react'
import type { SessionManagementTransport } from './transport'
import type { SessionCounts, SessionGroup } from './types'

export type UseSessionGroupsResult = {
  groups: SessionGroup[]
  counts: SessionCounts | null
  isLoading: boolean
  error: string | null
  reload: () => void
}

export function useSessionGroups(transport: SessionManagementTransport): UseSessionGroupsResult {
  const [groups, setGroups] = useState<SessionGroup[]>([])
  const [counts, setCounts] = useState<SessionCounts | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const requestIdRef = useRef(0)

  useEffect(() => {
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    setError(null)

    transport
      .listGroups()
      .then((result) => {
        if (requestId !== requestIdRef.current) return
        setGroups(result.items)
        setCounts(result.counts)
        setIsLoading(false)
      })
      .catch((err: unknown) => {
        if (requestId !== requestIdRef.current) return
        setError(err instanceof Error ? (err as { code?: string }).code ?? 'unavailable' : 'unavailable')
        setIsLoading(false)
      })
  }, [transport, reloadToken])

  const reload = useCallback(() => setReloadToken((token) => token + 1), [])

  return { groups, counts, isLoading, error, reload }
}
