import { atom } from 'jotai'
import { VISIBLE_TOOL_NAMES } from '../builtin-tools'
import { agentComposerDraftAtom } from '../store'

// The whitelist the user is *editing*, normalized to the set of enabled tools.
// Storage convention (matches backend claude_agent_sdk_runtime.build_options):
// `sdkAllowedTools === undefined` means "no whitelist → backend default tool set".
// The stored list only ever names *visible* tools — hidden/dependency tools are
// resolved by the backend at launch and never enter this whitelist. We surface
// `undefined` as "every visible tool enabled" so the UI shows all boxes checked
// by default, and the user narrows the set by unchecking.
export const agentComposerEnabledToolsAtom = atom((get): Set<string> => {
  const allowed = get(agentComposerDraftAtom).sdkAllowedTools
  if (allowed === undefined) return new Set(VISIBLE_TOOL_NAMES)
  return new Set(allowed)
})

// Toggle one tool on/off. Re-normalizes back to `undefined` whenever the result
// is the full visible set, so the saved config never carries a redundant full
// list (keeping "full set" and "explicit list of all tools" from drifting apart).
export const toggleAgentComposerToolAtom = atom(null, (get, set, toolName: string) => {
  const draft = get(agentComposerDraftAtom)
  const enabled = new Set(
    draft.sdkAllowedTools === undefined ? VISIBLE_TOOL_NAMES : draft.sdkAllowedTools,
  )

  if (enabled.has(toolName)) enabled.delete(toolName)
  else enabled.add(toolName)

  const isFullSet = VISIBLE_TOOL_NAMES.every((name) => enabled.has(name))
  const next = isFullSet ? undefined : VISIBLE_TOOL_NAMES.filter((name) => enabled.has(name))

  set(agentComposerDraftAtom, { ...draft, sdkAllowedTools: next })
})
