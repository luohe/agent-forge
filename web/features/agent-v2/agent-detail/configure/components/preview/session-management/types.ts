// Session management wire types (接口契约 §3). Field names intentionally match
// the wire exactly (snake_case), except the summary uses `id` (== SDK session id)
// as the contract specifies. Plain types shared by Preview and Published so no
// surface-specific identity leaks into the display layer.

export type AgentSessionStatus = 'active' | 'archived' | 'deleting'

export type SessionRunStatus = 'idle' | 'running'

export type TranscriptStatus = 'available' | 'missing' | 'corrupt'

export type SessionSummary = {
  id: string
  title: string
  status: AgentSessionStatus
  // display-only: read-only projection of the Node Runner's SessionActor
  // `has_active_run` predicate. Never used to gate a menu item or action.
  run_status: SessionRunStatus
  group_id: string | null
  unread: boolean
  revision: string
  last_activity_at: string
  created_at: string
  updated_at: string
  archived_at: string | null
  auto_archived: boolean | null
  transcript_status: TranscriptStatus
}

export type SessionGroup = {
  id: string
  name: string
  revision: string
  session_count: number
  created_at: string
  updated_at: string
}

export type SessionCounts = {
  active_count: number
  ungrouped_count: number
  archived_count: number
}

export type SessionPage = {
  items: SessionSummary[]
  next_cursor: string | null
  has_more: boolean
  counts: SessionCounts
}

export type SessionGroupList = {
  items: SessionGroup[]
  counts: SessionCounts
}

// Breaking detail shape (契约 §6): { session_id, session, messages }.
// `session` is null for a draft (no Catalog row yet) or a deleted session.
export type SessionDetail = {
  session_id: string
  session: SessionSummary | null
  messages: unknown[]
}

export type CatalogStatus = 'active' | 'archived'

export type CatalogQuery = {
  q?: string
  status?: CatalogStatus
  group_id?: string | 'ungrouped'
  unread?: boolean
  limit?: number
  cursor?: string
}

export type ClearArchivedResult = {
  deleted: number
  skipped_running: number
}

export type NewGroupFromSessionResult = {
  group: SessionGroup
  session: SessionSummary
}

export type CreateSessionResult = {
  session_id: string
}
