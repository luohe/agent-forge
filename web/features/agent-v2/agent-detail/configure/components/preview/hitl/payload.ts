import type { PendingInteraction } from '../session-command-state'

export type ToolPermissionPayload = {
  toolName: string
  title: string
  description?: string
  blockedPath?: string
  toolInput: Record<string, string>
}

export type AskQuestionOption = {
  label: string
  description?: string
}

export type AskQuestion = {
  question: string
  header: string
  options: AskQuestionOption[]
  multiSelect: boolean
}

export type AskQuestionPayload = {
  questions: AskQuestion[]
}

export type ExitPlanPayload = {
  plan: string
}

function stringValue(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined
}

function stringRecord(value: unknown): Record<string, string> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}

  return Object.fromEntries(
    Object.entries(value).filter(
      (entry): entry is [string, string] => typeof entry[1] === 'string',
    ),
  )
}

export function getToolPermissionPayload(
  interaction: PendingInteraction,
): ToolPermissionPayload | null {
  if (interaction.kind !== 'tool_permission') return null

  const { payload } = interaction
  const toolName = stringValue(payload.tool_name) ?? 'Tool'
  return {
    toolName,
    title: stringValue(payload.title) ?? stringValue(payload.display_name) ?? toolName,
    description: stringValue(payload.description),
    blockedPath: stringValue(payload.blocked_path),
    toolInput: stringRecord(payload.tool_input),
  }
}

function getQuestionOption(value: unknown): AskQuestionOption | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const option = value as Record<string, unknown>
  const label = stringValue(option.label)
  if (!label) return null
  return { label, description: stringValue(option.description) }
}

function getQuestion(value: unknown): AskQuestion | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const question = value as Record<string, unknown>
  const text = stringValue(question.question)
  if (!text) return null

  return {
    question: text,
    header: stringValue(question.header) ?? text,
    options: Array.isArray(question.options)
      ? question.options
          .map(getQuestionOption)
          .filter((option): option is AskQuestionOption => !!option)
      : [],
    multiSelect: question.multiSelect === true,
  }
}

export function getAskQuestionPayload(interaction: PendingInteraction): AskQuestionPayload | null {
  if (interaction.kind !== 'ask_question' || !Array.isArray(interaction.payload.questions))
    return null

  const questions = interaction.payload.questions
    .map(getQuestion)
    .filter((question): question is AskQuestion => !!question)
  return questions.length ? { questions } : null
}

export function getExitPlanPayload(interaction: PendingInteraction): ExitPlanPayload | null {
  if (interaction.kind !== 'exit_plan') return null
  // ExitPlanMode can be waiting with an empty tool input. The approval actions
  // still have to render; only the plan body is optional.
  return { plan: stringValue(interaction.payload.plan) ?? '' }
}
