import type { I18nKeysWithPrefix } from '@/types/i18n'

// Claude Code built-in tools exposed to editors as the sdk.allowed_tools whitelist.
//
// ⚠️ MUST stay aligned (entry-by-entry) with the backend authoritative list at
// api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py ALL_TOOLS. There is no
// generated contract for this set (the OpenAPI export is stale and regenerating
// currently prunes live agent routes), so the two lists are kept in sync by hand.
// If you add/remove a tool here, mirror it in ALL_TOOLS.
//
// Three tiers control how a tool surfaces and ships:
//   - visible (neither flag): rendered as a checkbox; the user picks these, and
//     the stored whitelist is expressed purely in terms of them.
//   - hidden: never rendered. Either always-on (todo Task*) or dragged in as a
//     `dependencies` entry of a visible tool. The backend expands these at launch.
//   - disabled: never rendered and never launched (reverse channel / MCP wiring
//     not built yet). Carried here only so the frontend and backend lists match.
type BuiltinToolName =
  | 'Read'
  | 'Write'
  | 'Edit'
  | 'Grep'
  | 'Glob'
  | 'Bash'
  | 'WebSearch'
  | 'WebFetch'
  | 'Agent'
  | 'TaskCreate'
  | 'TaskUpdate'
  | 'TaskGet'
  | 'TaskList'
  | 'Monitor'
  | 'TaskOutput'
  | 'TaskStop'
  | 'AskUserQuestion'
  | 'EnterPlanMode'
  | 'ListMcpResourcesTool'
  | 'ReadMcpResourceTool'
  | 'ExitPlanMode'

type ToolLabelKey = I18nKeysWithPrefix<
  'agentV2',
  'agentDetail.configure.advancedSettings.toolWhitelist.tools.'
>

type VisibleBuiltinTool = {
  name: BuiltinToolName
  // Rendered in the whitelist, so a label and icon are required.
  labelKey: ToolLabelKey
  icon: string
  // Tools that can reach the shell / network — flagged so the UI can warn when
  // combined with an unrestricted permission mode.
  dangerous?: boolean
  // Hidden tools a visible tool drags in when enabled (mirrors the backend
  // dependency table).
  dependencies?: readonly BuiltinToolName[]
  hidden?: false
  disabled?: false
}

type NonVisibleBuiltinTool = {
  name: BuiltinToolName
  // Never rendered: `hidden` ships at launch (always-on or as a dependency),
  // `disabled` never ships. Neither carries a label or icon.
  hidden?: boolean
  disabled?: boolean
}

export type BuiltinTool = VisibleBuiltinTool | NonVisibleBuiltinTool

// Background task management pulled in by any tool that can spawn background work.
const BACKGROUND_TASK_TOOLS = ['Monitor', 'TaskOutput', 'TaskStop'] as const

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
    dependencies: BACKGROUND_TASK_TOOLS,
  },
  {
    name: 'WebSearch',
    icon: 'i-ri-global-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.WebSearch',
    dangerous: true,
  },
  {
    name: 'WebFetch',
    icon: 'i-ri-links-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.WebFetch',
    dangerous: true,
  },
  {
    name: 'Agent',
    icon: 'i-ri-robot-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.Agent',
    dependencies: BACKGROUND_TASK_TOOLS,
  },
  // Hidden, always-on: the agent's own todo tracking (replaces the deprecated
  // TodoWrite; SDK v2.1.142+ uses these Task* tools instead). Never stored in a
  // whitelist — the backend injects them into every launch (ALL_TOOLS
  // _ALWAYS_ON_TOOLS), so narrowing the whitelist never removes them.
  { name: 'TaskCreate', hidden: true },
  { name: 'TaskUpdate', hidden: true },
  { name: 'TaskGet', hidden: true },
  { name: 'TaskList', hidden: true },
  // Hidden, dependency-only: background task management for shell/subagent runs.
  { name: 'Monitor', hidden: true },
  { name: 'TaskOutput', hidden: true },
  { name: 'TaskStop', hidden: true },
  {
    name: 'AskUserQuestion',
    icon: 'i-ri-question-answer-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.AskUserQuestion',
  },
  {
    name: 'EnterPlanMode',
    icon: 'i-ri-draft-line',
    labelKey: 'agentDetail.configure.advancedSettings.toolWhitelist.tools.EnterPlanMode',
    dependencies: ['ExitPlanMode'],
  },
  { name: 'ExitPlanMode', hidden: true },
  // Disabled: parity-only, never launched until MCP resource wiring is available.
  { name: 'ListMcpResourcesTool', disabled: true },
  { name: 'ReadMcpResourceTool', disabled: true },
] as const

export const BUILTIN_TOOL_NAMES: BuiltinToolName[] = BUILTIN_TOOLS.map((tool) => tool.name)

// Tools the whitelist UI renders and the user toggles. The stored whitelist is
// expressed purely in terms of these; hidden/disabled tools never enter it.
export const VISIBLE_TOOLS: readonly VisibleBuiltinTool[] = BUILTIN_TOOLS.filter(
  (tool): tool is VisibleBuiltinTool => !tool.hidden && !tool.disabled,
)

export const VISIBLE_TOOL_NAMES: BuiltinToolName[] = VISIBLE_TOOLS.map((tool) => tool.name)

// Visible tools left out of the default SDK auto-approve subset. Must match
// claude_agent_sdk_runtime._DANGEROUS_TOOLS. ExitPlanMode is in that set too,
// but it is hidden and never shown in this editor.
export const DEFAULT_NOT_AUTO_APPROVED: ReadonlySet<string> = new Set([
  'Write',
  'Edit',
  'Bash',
  'WebSearch',
  'WebFetch',
  'Agent',
  'AskUserQuestion',
])

export function defaultAutoApprovedVisibleTools(enabled: ReadonlySet<string>): string[] {
  return VISIBLE_TOOL_NAMES.filter(
    (name) => enabled.has(name) && !DEFAULT_NOT_AUTO_APPROVED.has(name),
  )
}
