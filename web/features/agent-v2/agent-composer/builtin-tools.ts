import type { I18nKeysWithPrefix } from '@/types/i18n'

// Claude Code built-in tools exposed to editors as the sdk.allowed_tools whitelist.
//
// ⚠️ MUST stay aligned with the backend authoritative list at
// api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:61 (ALL_TOOLS).
// There is no generated contract for this set (the OpenAPI export is stale and
// regenerating currently prunes live agent routes), so the two lists are kept in
// sync by hand. If you add/remove a tool here, mirror it in ALL_TOOLS.
type BuiltinToolName = 'Read' | 'Write' | 'Edit' | 'Grep' | 'Glob' | 'Bash' | 'WebSearch'

export type BuiltinTool = {
  name: BuiltinToolName
  icon: string
  labelKey: I18nKeysWithPrefix<
    'agentV2',
    'agentDetail.configure.advancedSettings.toolWhitelist.tools.'
  >
  // Tools that can reach the shell / network — flagged so the UI can warn when
  // combined with an unrestricted permission mode.
  dangerous?: boolean
}

export const BUILTIN_TOOLS: readonly BuiltinTool[] = [
  {
    name: 'Read',
    icon: 'i-ri-file-text-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Read',
  },
  {
    name: 'Write',
    icon: 'i-ri-file-edit-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Write',
  },
  {
    name: 'Edit',
    icon: 'i-ri-edit-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Edit',
  },
  {
    name: 'Grep',
    icon: 'i-ri-search-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Grep',
  },
  {
    name: 'Glob',
    icon: 'i-ri-folder-search-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Glob',
  },
  {
    name: 'Bash',
    icon: 'i-ri-terminal-box-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Bash',
    dangerous: true,
  },
  {
    name: 'WebSearch',
    icon: 'i-ri-global-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.WebSearch',
    dangerous: true,
  },
] as const

export const BUILTIN_TOOL_NAMES: BuiltinToolName[] = BUILTIN_TOOLS.map((tool) => tool.name)
