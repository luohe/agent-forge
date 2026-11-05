import { describe, expect, it } from 'vitest'
import { buildComposerSessionKey } from '../composer-session-key'

describe('buildComposerSessionKey', () => {
  const base = {
    agentId: 'agent-1',
    composerHydrationState: 'loaded' as const,
  }

  it('is stable across autosaves (snapshot id is intentionally not part of the key)', () => {
    // Every autosave creates a new active_config_snapshot id. The key must NOT
    // change on save, or the Composer remounts and wipes in-progress edits.
    // The function has no snapshot-id input at all, so two calls with identical
    // remount signals must produce the same key regardless of how many saves ran.
    expect(buildComposerSessionKey(base)).toBe(buildComposerSessionKey(base))
    expect(buildComposerSessionKey(base)).toBe('agent-1:loaded')
  })

  it('changes when switching agents', () => {
    expect(buildComposerSessionKey({ ...base, agentId: 'agent-2' })).not.toBe(
      buildComposerSessionKey(base),
    )
  })

  it('changes when composer data first hydrates (unavailable -> loaded)', () => {
    expect(buildComposerSessionKey({ ...base, composerHydrationState: 'unavailable' })).not.toBe(
      buildComposerSessionKey({ ...base, composerHydrationState: 'loaded' }),
    )
  })
})
