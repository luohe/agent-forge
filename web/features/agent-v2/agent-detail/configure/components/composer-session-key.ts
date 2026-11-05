// The Composer draft is remounted whenever this key changes (used as
// `key={...}` on the composer content). Only include signals that SHOULD reset
// the in-progress draft:
//   - agentId: switching to a different agent
//   - composerHydrationState: initial data arriving (unavailable -> loaded)
//
// It must NOT include the active config snapshot id: every autosave creates a new
// snapshot (agent_roster_service.save_composer) and flips active_config_snapshot_id,
// so keying on it remounts the Composer on every save and wipes the user's
// in-progress edits (a race that manifests intermittently).
export function buildComposerSessionKey({
  agentId,
  composerHydrationState,
}: {
  agentId: string
  composerHydrationState: 'unavailable' | 'loaded'
}): string {
  return `${agentId}:${composerHydrationState}`
}
