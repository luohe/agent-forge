import type { AgentPreviewChatConfig } from '../chat-config'
import { getAgentRuntimeMissingRequirements } from '../chat-readiness'

function buildConfig(overrides: {
  provider?: string
  name?: string
  prePrompt?: string
}): AgentPreviewChatConfig {
  return {
    pre_prompt: overrides.prePrompt ?? 'You are helpful.',
    model: {
      provider: overrides.provider ?? 'openai',
      name: overrides.name ?? 'gpt-4',
    },
  } as AgentPreviewChatConfig
}

describe('getAgentRuntimeMissingRequirements', () => {
  it('reports nothing missing when the config has a model and a prompt', () => {
    expect(getAgentRuntimeMissingRequirements(buildConfig({}))).toEqual([])
  })

  it('reports a missing model when the provider or model name is blank', () => {
    expect(getAgentRuntimeMissingRequirements(buildConfig({ provider: '' }))).toEqual(['model'])
    expect(getAgentRuntimeMissingRequirements(buildConfig({ name: '' }))).toEqual(['model'])
  })

  it('reports a missing prompt when the system prompt is blank or whitespace', () => {
    expect(getAgentRuntimeMissingRequirements(buildConfig({ prePrompt: '   ' }))).toEqual([
      'prompt',
    ])
  })

  it('reports both when neither a model nor a prompt is configured', () => {
    expect(
      getAgentRuntimeMissingRequirements(buildConfig({ provider: '', prePrompt: '' })),
    ).toEqual(['model', 'prompt'])
  })
})
