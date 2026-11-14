// Lightweight sidebar UI state that is NOT persisted: which group/system
// partitions are collapsed, and the in-flight draft session (uuid4 only, no
// Catalog row yet). Kept deliberately small — the Catalog and the Runner remain
// the sources of truth; this is just view state.

import { useCallback, useState } from 'react'

export type PartitionKey = string | 'ungrouped' | 'archived'

export type DraftSession = {
  id: string
  groupId: string | null
}

export type SessionListState = {
  collapsed: ReadonlySet<PartitionKey>
  toggleCollapse: (key: PartitionKey) => void
  expanded: (key: PartitionKey) => boolean
  draft: DraftSession | null
  setDraft: (draft: DraftSession | null) => void
}

export function useSessionListState(): SessionListState {
  const [collapsed, setCollapsed] = useState<ReadonlySet<PartitionKey>>(() => new Set())
  const [draft, setDraft] = useState<DraftSession | null>(null)

  const toggleCollapse = useCallback((key: PartitionKey) => {
    setCollapsed((previous) => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])

  const expanded = useCallback((key: PartitionKey) => !collapsed.has(key), [collapsed])

  return { collapsed, toggleCollapse, expanded, draft, setDraft }
}
