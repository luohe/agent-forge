import { atom } from 'jotai'
import { BUILTIN_TOOL_NAMES } from '../builtin-tools'
import { agentComposerDraftAtom } from '../store'

// The whitelist the user is *editing*, normalized to the set of enabled tools.
// Storage convention (matches backend claude_agent_sdk_runtime.build_options):
// `sdkAllowedTools === undefined` means "no whitelist → full built-in tool set".
// We surface that as "every tool enabled" so the UI shows all boxes checked by
// default, and the user narrows the set by unchecking.
export const agentComposerEnabledToolsAtom = atom((get): Set<string> => {
  const allowed = get(agentComposerDraftAtom).sdkAllowedTools
  if (allowed === undefined) return new Set(BUILTIN_TOOL_NAMES)
  return new Set(allowed)
})

// Toggle one tool on/off. Re-normalizes back to `undefined` whenever the result
// is the full set, so the saved config never carries a redundant full list
// (keeping "full set" and "explicit list of all tools" from drifting apart).
export const toggleAgentComposerToolAtom = atom(null, (get, set, toolName: string) => {
  const draft = get(agentComposerDraftAtom)
  const enabled = new Set(
    draft.sdkAllowedTools === undefined ? BUILTIN_TOOL_NAMES : draft.sdkAllowedTools,
  )

  if (enabled.has(toolName)) enabled.delete(toolName)
  else enabled.add(toolName)

  const isFullSet = BUILTIN_TOOL_NAMES.every((name) => enabled.has(name))
  const next = isFullSet ? undefined : BUILTIN_TOOL_NAMES.filter((name) => enabled.has(name))

  set(agentComposerDraftAtom, { ...draft, sdkAllowedTools: next })
})
