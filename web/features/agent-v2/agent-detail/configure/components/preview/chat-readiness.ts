import type { AgentPreviewChatConfig } from './chat-config'

/**
 * Console-side mirror of the backend runnable gate
 * (`_ensure_active_config_runnable`): a debug run is dispatched with the draft
 * that autosave persists, and the backend fails closed unless that config has a
 * selected model and a non-blank system prompt. Computing the same requirement
 * here lets the preview disable Send before a doomed request and name what is
 * still missing, instead of surfacing a server error after the fact.
 */

export type AgentRuntimeMissingRequirement = 'model' | 'prompt'

export function getAgentRuntimeMissingRequirements(
  config: AgentPreviewChatConfig,
): AgentRuntimeMissingRequirement[] {
  const missing: AgentRuntimeMissingRequirement[] = []

  if (!config.model.provider || !config.model.name) missing.push('model')
  if (!config.pre_prompt.trim()) missing.push('prompt')

  return missing
}
