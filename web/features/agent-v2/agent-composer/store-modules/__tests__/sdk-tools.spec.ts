import { createStore } from 'jotai'
import { describe, expect, it } from 'vitest'
import {
  VISIBLE_TOOL_NAMES,
  DEFAULT_NOT_AUTO_APPROVED,
  defaultAutoApprovedVisibleTools,
} from '../../builtin-tools'
import { defaultAgentSoulConfigFormState } from '../../form-state'
import { agentComposerDraftAtom } from '../../store'
import {
  agentComposerAutoApprovedToolsAtom,
  agentComposerEnabledToolsAtom,
  agentComposerPermissionModeAtom,
  setAgentComposerPermissionModeAtom,
  toggleAgentComposerAutoApprovedToolAtom,
  toggleAgentComposerToolAtom,
} from '../sdk-tools'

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

  it('shows the current auto-approve default until the user changes it', () => {
    const store = freshStore()
    const enabled = store.get(agentComposerEnabledToolsAtom)

    expect(store.get(agentComposerAutoApprovedToolsAtom)).toEqual(
      new Set(defaultAutoApprovedVisibleTools(enabled)),
    )
    expect(store.get(agentComposerDraftAtom).sdkAutoApprovedTools).toBeUndefined()
    expect(store.get(agentComposerAutoApprovedToolsAtom).has('Read')).toBe(true)
    expect(store.get(agentComposerAutoApprovedToolsAtom).has('Bash')).toBe(false)
    for (const name of DEFAULT_NOT_AUTO_APPROVED) {
      expect(store.get(agentComposerAutoApprovedToolsAtom).has(name)).toBe(false)
    }
  })

  it('keeps an explicit auto-approve list when the user includes a tool that asks by default', () => {
    const store = freshStore()
    store.set(toggleAgentComposerAutoApprovedToolAtom, 'Bash')

    expect(store.get(agentComposerDraftAtom).sdkAutoApprovedTools).toEqual(
      expect.arrayContaining(['Read', 'Bash']),
    )
    expect(store.get(agentComposerAutoApprovedToolsAtom).has('Bash')).toBe(true)
  })

  it('returns to the derived auto-approve default after the extra tool is removed', () => {
    const store = freshStore()
    store.set(toggleAgentComposerAutoApprovedToolAtom, 'Bash')
    store.set(toggleAgentComposerAutoApprovedToolAtom, 'Bash')

    expect(store.get(agentComposerDraftAtom).sdkAutoApprovedTools).toBeUndefined()
  })

  it('drops an auto-approved tool when that tool is turned off', () => {
    const store = freshStore()
    store.set(agentComposerDraftAtom, {
      ...defaultAgentSoulConfigFormState,
      sdkAutoApprovedTools: ['Read', 'Bash'],
    })

    store.set(toggleAgentComposerToolAtom, 'Bash')

    expect(store.get(agentComposerDraftAtom).sdkAutoApprovedTools).toEqual(['Read'])
    expect(store.get(agentComposerAutoApprovedToolsAtom).has('Bash')).toBe(false)
  })

  it('stores dontAsk as the launch permission mode', () => {
    const store = freshStore()
    expect(store.get(agentComposerPermissionModeAtom)).toBe('default')

    store.set(setAgentComposerPermissionModeAtom, 'dontAsk')

    expect(store.get(agentComposerDraftAtom).permissionMode).toBe('dontAsk')
    expect(store.get(agentComposerPermissionModeAtom)).toBe('dontAsk')
  })
})
