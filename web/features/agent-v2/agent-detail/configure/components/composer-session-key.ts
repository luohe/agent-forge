// The Composer draft is remounted whenever this key changes (used as
// `key={...}` on AgentComposerProvider). Only include signals that SHOULD reset
// the in-progress draft:
//   - agentId: switching to a different agent
//   - composerHydrationState: initial data arriving (unavailable -> loaded)
//   - composerRebaseRevision: an explicit rebase (rebaseAgentConfigureComposerAtom)
//
// It must NOT include the active config snapshot id: every autosave creates a new
// snapshot (agent_roster_service.save_composer) and flips active_config_snapshot_id,
// so keying on it remounts the Composer on every save and wipes the user's
// in-progress edits (a race that manifests intermittently). Version viewing, when
// wired up, should drive remounts via selectedVersionId / composerRebaseRevision —
// never by putting the snapshot id back here.
export function buildComposerSessionKey({
  agentId,
  composerHydrationState,
  composerRebaseRevision,
}: {
  agentId: string
  composerHydrationState: 'unavailable' | 'loaded'
  composerRebaseRevision: number
}): string {
  return `${agentId}:${composerHydrationState}:${composerRebaseRevision}`
}
