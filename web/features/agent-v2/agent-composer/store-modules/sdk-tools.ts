import type { ConfiguredPermissionMode } from '../form-state'
import { atom } from 'jotai'
import {
  DEFAULT_NOT_AUTO_APPROVED,
  defaultAutoApprovedVisibleTools,
  VISIBLE_TOOL_NAMES,
} from '../builtin-tools'
import { agentComposerDraftAtom } from '../store'

// `sdkAllowedTools === undefined` means "no whitelist → backend default tool set".
// The stored list only ever names *visible* tools — hidden/dependency tools are
// resolved by the backend at launch and never enter this whitelist. We surface
// `undefined` as "every visible tool enabled" so the UI shows all boxes checked
// by default, and the user narrows the set by unchecking.
function enabledVisibleTools(allowed: string[] | undefined): Set<string> {
  if (allowed === undefined) return new Set(VISIBLE_TOOL_NAMES)
  return new Set(allowed)
}

function normalizeVisibleTools(enabled: Set<string>): string[] | undefined {
  const isFullSet = VISIBLE_TOOL_NAMES.every((name) => enabled.has(name))
  if (isFullSet) return undefined
  return VISIBLE_TOOL_NAMES.filter((name) => enabled.has(name))
}

// undefined means the derived default (enabled visible tools minus the dangerous
// set). An explicit list is kept only when it differs from that default.
function normalizeAutoApproved(
  enabled: ReadonlySet<string>,
  approved: readonly string[],
): string[] | undefined {
  const approvedSet = new Set(approved)
  const ordered = VISIBLE_TOOL_NAMES.filter((name) => enabled.has(name) && approvedSet.has(name))
  const derived = defaultAutoApprovedVisibleTools(enabled)
  const isDefault =
    ordered.length === derived.length && ordered.every((name, index) => name === derived[index])
  return isDefault ? undefined : ordered
}

export const agentComposerEnabledToolsAtom = atom((get): Set<string> => {
  return enabledVisibleTools(get(agentComposerDraftAtom).sdkAllowedTools)
})

export const agentComposerAutoApprovedToolsAtom = atom((get): Set<string> => {
  const draft = get(agentComposerDraftAtom)
  const enabled = enabledVisibleTools(draft.sdkAllowedTools)
  if (draft.sdkAutoApprovedTools === undefined)
    return new Set(defaultAutoApprovedVisibleTools(enabled))
  return new Set(draft.sdkAutoApprovedTools.filter((name) => enabled.has(name)))
})

export const agentComposerPermissionModeAtom = atom(
  (get): ConfiguredPermissionMode => get(agentComposerDraftAtom).permissionMode ?? 'default',
)

export const toggleAgentComposerToolAtom = atom(null, (get, set, toolName: string) => {
  const draft = get(agentComposerDraftAtom)
  const enabled = enabledVisibleTools(draft.sdkAllowedTools)
  const turningOn = !enabled.has(toolName)
  if (turningOn) enabled.add(toolName)
  else enabled.delete(toolName)

  let sdkAutoApprovedTools = draft.sdkAutoApprovedTools
  if (sdkAutoApprovedTools !== undefined) {
    const approved = sdkAutoApprovedTools.filter((name) => enabled.has(name))
    if (turningOn && !DEFAULT_NOT_AUTO_APPROVED.has(toolName)) approved.push(toolName)
    sdkAutoApprovedTools = normalizeAutoApproved(enabled, approved)
  }

  set(agentComposerDraftAtom, {
    ...draft,
    sdkAllowedTools: normalizeVisibleTools(enabled),
    sdkAutoApprovedTools,
  })
})

export const toggleAgentComposerAutoApprovedToolAtom = atom(null, (get, set, toolName: string) => {
  const draft = get(agentComposerDraftAtom)
  const enabled = enabledVisibleTools(draft.sdkAllowedTools)
  if (!enabled.has(toolName)) return
  const current =
    draft.sdkAutoApprovedTools === undefined
      ? defaultAutoApprovedVisibleTools(enabled)
      : draft.sdkAutoApprovedTools.filter((name) => enabled.has(name))
  const next = new Set(current)
  if (next.has(toolName)) next.delete(toolName)
  else next.add(toolName)
  set(agentComposerDraftAtom, {
    ...draft,
    sdkAutoApprovedTools: normalizeAutoApproved(enabled, [...next]),
  })
})

export const setAgentComposerPermissionModeAtom = atom(
  null,
  (get, set, mode: ConfiguredPermissionMode) => {
    set(agentComposerDraftAtom, { ...get(agentComposerDraftAtom), permissionMode: mode })
  },
)
