// Lightweight sidebar UI state that is NOT persisted: which group/system
// partitions are open, and the in-flight draft session (uuid4 only, no
// Catalog row yet). Kept deliberately small — the Catalog and the Runner remain
// the sources of truth; this is just view state.
//
// EVERY partition (custom groups, 未分组, 已归档) starts COLLAPSED: the
// sidebar opens quiet and each header click expands its own partition. The
// `open` set therefore holds EXPANDED keys (not collapsed ones).

import { useCallback, useState } from 'react'

export type PartitionKey = string | 'ungrouped' | 'archived'

export type DraftSession = {
  id: string
  groupId: string | null
}

export type SessionListState = {
  open: ReadonlySet<PartitionKey>
  toggleCollapse: (key: PartitionKey) => void
  expanded: (key: PartitionKey) => boolean
  draft: DraftSession | null
  setDraft: (draft: DraftSession | null) => void
}

export function useSessionListState(): SessionListState {
  const [open, setOpen] = useState<ReadonlySet<PartitionKey>>(() => new Set())
  const [draft, setDraft] = useState<DraftSession | null>(null)

  const toggleCollapse = useCallback((key: PartitionKey) => {
    setOpen((previous) => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])

  const expanded = useCallback((key: PartitionKey) => open.has(key), [open])

  return { open, toggleCollapse, expanded, draft, setDraft }
}
