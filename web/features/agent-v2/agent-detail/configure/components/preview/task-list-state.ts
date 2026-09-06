import type { ToolInvocation } from './session-command-state'

export type PreviewTaskStatus = 'pending' | 'in_progress' | 'completed'

export type PreviewTask = {
  id: string
  subject: string
  description?: string
  activeForm?: string
  status: PreviewTaskStatus
  owner?: string
  blocks: string[]
  blockedBy: string[]
}

export type TaskListProjection = {
  tasks: PreviewTask[]
  handledToolUseIds: string[]
  anchorToolUseId?: string
}

const TASK_TOOL_NAMES = new Set(['TaskCreate', 'TaskUpdate', 'TaskGet', 'TaskList'])
const TASK_STATUSES = new Set<PreviewTaskStatus>(['pending', 'in_progress', 'completed'])
const TASK_LIST_LINE = /^#(\S+)\s+\[(pending|in_progress|completed)\]\s+(\S.*)$/
const TASK_GET_PREFIX = 'Task #'
const TASK_GET_FIELD_NAMES = new Set([
  'status',
  'description',
  'active form',
  'owner',
  'blocks',
  'blocked by',
])
const TASK_ID_PATTERNS = [/Task\s+#?(\S+)\s+created/i, /task\s+(?:with\s+)?ID\s+#?(\S+)/i, /#(\S+)/]

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asString(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() !== '' ? value : undefined
}

function asStringArray(value: unknown): string[] | undefined {
  return Array.isArray(value) && value.every((item) => typeof item === 'string') ? value : undefined
}

function asStatus(value: unknown): PreviewTaskStatus | undefined {
  return typeof value === 'string' && TASK_STATUSES.has(value as PreviewTaskStatus)
    ? (value as PreviewTaskStatus)
    : undefined
}

function taskFromRecord(value: unknown): PreviewTask | null {
  const record = asRecord(value)
  if (!record) return null
  const id = asString(record.id)
  const subject = asString(record.subject)
  if (!id || !subject) return null
  return {
    id,
    subject,
    description: asString(record.description),
    activeForm: asString(record.activeForm),
    status: asStatus(record.status) ?? 'pending',
    owner: asString(record.owner),
    blocks: asStringArray(record.blocks) ?? [],
    blockedBy: asStringArray(record.blockedBy) ?? [],
  }
}

function structuredTask(invocation: ToolInvocation): PreviewTask | null {
  const result = asRecord(invocation.structuredResult)
  return result ? taskFromRecord(result.task) : null
}

function structuredTasks(invocation: ToolInvocation): PreviewTask[] | null {
  const result = asRecord(invocation.structuredResult)
  if (!result || !Array.isArray(result.tasks)) return null
  const tasks = result.tasks.map(taskFromRecord)
  return tasks.every((task): task is PreviewTask => task !== null) ? tasks : null
}

function createdTaskId(invocation: ToolInvocation): string | null {
  const result = asRecord(invocation.structuredResult)
  const task = result ? asRecord(result.task) : null
  const structuredId = task ? asString(task.id) : undefined
  if (structuredId) return structuredId
  if (typeof invocation.result !== 'string') return null
  for (const pattern of TASK_ID_PATTERNS) {
    const match = invocation.result.match(pattern)
    if (match?.[1]) return match[1]
  }
  return null
}

function parseTaskGetText(value: unknown): PreviewTask | null {
  if (typeof value !== 'string') return null
  const lines = value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  const header = lines[0]
  if (!header?.toLowerCase().startsWith(TASK_GET_PREFIX.toLowerCase())) return null
  const separator = header.indexOf(':', TASK_GET_PREFIX.length)
  if (separator < 0) return null
  const id = header.slice(TASK_GET_PREFIX.length, separator).trim()
  const subject = header.slice(separator + 1).trim()
  if (!id || !subject) return null

  const fields = new Map<string, string>()
  for (const line of lines.slice(1)) {
    const fieldSeparator = line.indexOf(':')
    if (fieldSeparator < 0) continue
    const field = line.slice(0, fieldSeparator).trim().toLowerCase()
    if (TASK_GET_FIELD_NAMES.has(field)) fields.set(field, line.slice(fieldSeparator + 1).trim())
  }
  const status = asStatus(fields.get('status'))
  if (!status) return null

  return {
    id,
    subject,
    description: asString(fields.get('description')),
    activeForm: asString(fields.get('active form')),
    status,
    owner: asString(fields.get('owner')),
    blocks:
      fields
        .get('blocks')
        ?.split(',')
        .map((id) => id.trim())
        .filter(Boolean) ?? [],
    blockedBy:
      fields
        .get('blocked by')
        ?.split(',')
        .map((id) => id.trim())
        .filter(Boolean) ?? [],
  }
}

function parseTaskListText(value: unknown): PreviewTask[] | null {
  if (typeof value !== 'string') return null
  const lines = value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  if (lines.length === 0) return null
  const tasks: Array<PreviewTask | null> = lines.map((line) => {
    const match = line.match(TASK_LIST_LINE)
    if (!match) return null
    return {
      id: match[1]!,
      subject: match[3]!,
      status: match[2] as PreviewTaskStatus,
      blocks: [],
      blockedBy: [],
    } satisfies PreviewTask
  })
  return tasks.every((task): task is PreviewTask => task !== null) ? tasks : null
}

function upsertTask(tasks: Map<string, PreviewTask>, incoming: PreviewTask): void {
  const current = tasks.get(incoming.id)
  tasks.set(incoming.id, {
    ...current,
    ...incoming,
    description: incoming.description ?? current?.description,
    activeForm: incoming.activeForm ?? current?.activeForm,
    owner: incoming.owner ?? current?.owner,
    blocks: incoming.blocks.length > 0 ? incoming.blocks : (current?.blocks ?? []),
    blockedBy: incoming.blockedBy.length > 0 ? incoming.blockedBy : (current?.blockedBy ?? []),
  })
}

function applyTaskCreate(tasks: Map<string, PreviewTask>, invocation: ToolInvocation): boolean {
  const id = createdTaskId(invocation)
  const subject = asString(invocation.args?.subject) ?? structuredTask(invocation)?.subject
  if (!id || !subject) return false
  upsertTask(tasks, {
    id,
    subject,
    description: asString(invocation.args?.description),
    activeForm: asString(invocation.args?.activeForm),
    status: 'pending',
    blocks: [],
    blockedBy: [],
  })
  return true
}

function applyTaskUpdate(tasks: Map<string, PreviewTask>, invocation: ToolInvocation): boolean {
  const id = asString(invocation.args?.taskId)
  if (!id || invocation.isError) return false
  const status = asString(invocation.args?.status)
  if (status === 'deleted') {
    tasks.delete(id)
    return true
  }
  const current = tasks.get(id)
  const subject = asString(invocation.args?.subject) ?? current?.subject
  if (!subject) return false
  tasks.set(id, {
    id,
    subject,
    description: asString(invocation.args?.description) ?? current?.description,
    activeForm: asString(invocation.args?.activeForm) ?? current?.activeForm,
    status: asStatus(status) ?? current?.status ?? 'pending',
    owner: asString(invocation.args?.owner) ?? current?.owner,
    blocks: [
      ...new Set([
        ...(current?.blocks ?? []),
        ...(asStringArray(invocation.args?.addBlocks) ?? []),
      ]),
    ],
    blockedBy: [
      ...new Set([
        ...(current?.blockedBy ?? []),
        ...(asStringArray(invocation.args?.addBlockedBy) ?? []),
      ]),
    ],
  })
  return true
}

function applyTaskGet(tasks: Map<string, PreviewTask>, invocation: ToolInvocation): boolean {
  const task = structuredTask(invocation) ?? parseTaskGetText(invocation.result)
  if (!task) return false
  upsertTask(tasks, task)
  return true
}

function applyTaskList(tasks: Map<string, PreviewTask>, invocation: ToolInvocation): boolean {
  const snapshot = structuredTasks(invocation) ?? parseTaskListText(invocation.result)
  if (!snapshot) return false
  const previous = new Map(tasks)
  tasks.clear()
  for (const task of snapshot) {
    const current = previous.get(task.id)
    if (current) tasks.set(task.id, current)
    upsertTask(tasks, task)
  }
  return true
}

export function isTaskTool(name: string): boolean {
  return TASK_TOOL_NAMES.has(name)
}

export function projectTaskList(invocations: ToolInvocation[]): TaskListProjection {
  const tasks = new Map<string, PreviewTask>()
  const handledToolUseIds: string[] = []
  let anchorToolUseId: string | undefined

  for (const invocation of invocations) {
    if (!isTaskTool(invocation.name) || invocation.status === 'running' || invocation.isError)
      continue
    const applied =
      invocation.name === 'TaskCreate'
        ? applyTaskCreate(tasks, invocation)
        : invocation.name === 'TaskUpdate'
          ? applyTaskUpdate(tasks, invocation)
          : invocation.name === 'TaskGet'
            ? applyTaskGet(tasks, invocation)
            : applyTaskList(tasks, invocation)
    if (applied) {
      handledToolUseIds.push(invocation.toolUseId)
      anchorToolUseId = invocation.toolUseId
    }
  }

  return { tasks: [...tasks.values()], handledToolUseIds, anchorToolUseId }
}
