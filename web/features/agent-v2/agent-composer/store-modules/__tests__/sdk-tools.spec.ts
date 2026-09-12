import { createStore } from 'jotai'
import { describe, expect, it } from 'vitest'
import { VISIBLE_TOOL_NAMES } from '../../builtin-tools'
import { defaultAgentSoulConfigFormState } from '../../form-state'
import { agentComposerDraftAtom } from '../../store'
import { agentComposerEnabledToolsAtom, toggleAgentComposerToolAtom } from '../sdk-tools'

const freshStore = () => {
  const store = createStore()
  store.set(agentComposerDraftAtom, defaultAgentSoulConfigFormState)
  return store
}

describe('agent composer sdk-tools store', () => {
  it('exposes plan mode as one configurable tool', () => {
    expect(VISIBLE_TOOL_NAMES).toEqual(expect.arrayContaining(['AskUserQuestion', 'EnterPlanMode']))
    expect(VISIBLE_TOOL_NAMES).not.toContain('ExitPlanMode')
  })

  it('treats undefined whitelist as every visible tool enabled', () => {
    const store = freshStore()
    expect(store.get(agentComposerEnabledToolsAtom)).toEqual(new Set(VISIBLE_TOOL_NAMES))
  })

  it('unchecking one tool narrows to an explicit list of the rest', () => {
    const store = freshStore()
    store.set(toggleAgentComposerToolAtom, 'Bash')

    const draft = store.get(agentComposerDraftAtom)
    expect(draft.sdkAllowedTools).toEqual(VISIBLE_TOOL_NAMES.filter((n) => n !== 'Bash'))
    expect(store.get(agentComposerEnabledToolsAtom).has('Bash')).toBe(false)
  })

  it('re-checking the last missing tool normalizes back to undefined (full set)', () => {
    const store = freshStore()
    store.set(toggleAgentComposerToolAtom, 'Bash') // narrow
    store.set(toggleAgentComposerToolAtom, 'Bash') // restore full set

    expect(store.get(agentComposerDraftAtom).sdkAllowedTools).toBeUndefined()
  })

  it('building a whitelist up from empty ends at undefined when full', () => {
    const store = freshStore()
    store.set(agentComposerDraftAtom, { ...defaultAgentSoulConfigFormState, sdkAllowedTools: [] })

    for (const name of VISIBLE_TOOL_NAMES) store.set(toggleAgentComposerToolAtom, name)

    expect(store.get(agentComposerDraftAtom).sdkAllowedTools).toBeUndefined()
  })

  it('enabling one tool from an empty whitelist keeps an explicit single-item list', () => {
    const store = freshStore()
    store.set(agentComposerDraftAtom, { ...defaultAgentSoulConfigFormState, sdkAllowedTools: [] })

    store.set(toggleAgentComposerToolAtom, 'Read')

    expect(store.get(agentComposerDraftAtom).sdkAllowedTools).toEqual(['Read'])
  })
})
