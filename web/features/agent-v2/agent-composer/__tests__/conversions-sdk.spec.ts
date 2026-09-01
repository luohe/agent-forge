import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { AgentSoulConfigWithSdk } from '../form-state'
import { describe, expect, it } from 'vitest'
import { agentSoulConfigToFormState, formStateToAgentSoulConfig } from '../conversions'
import { defaultAgentSoulConfigFormState } from '../form-state'

describe('agent composer sdk.allowed_tools round-trip', () => {
  it('writes formState.sdkAllowedTools into sdk.allowed_tools', () => {
    const result = formStateToAgentSoulConfig({
      formState: { ...defaultAgentSoulConfigFormState, sdkAllowedTools: ['Read', 'Grep'] },
    }) as AgentSoulConfigWithSdk

    expect(result.sdk?.allowed_tools).toEqual(['Read', 'Grep'])
  })

  it('omits allowed_tools when no whitelist is set (undefined = full tool set)', () => {
    const result = formStateToAgentSoulConfig({
      formState: { ...defaultAgentSoulConfigFormState, sdkAllowedTools: undefined },
    }) as AgentSoulConfigWithSdk

    expect(result.sdk?.allowed_tools).toBeUndefined()
  })

  it('preserves other backend-injected sdk fields when writing the whitelist', () => {
    const baseConfig = {
      sdk: { permission_mode: 'default', effort: 'high', max_turns: 200 },
    } as unknown as AgentSoulConfig

    const result = formStateToAgentSoulConfig({
      baseConfig,
      formState: { ...defaultAgentSoulConfigFormState, sdkAllowedTools: ['Bash'] },
    }) as AgentSoulConfigWithSdk

    expect(result.sdk?.allowed_tools).toEqual(['Bash'])
    expect(result.sdk?.permission_mode).toBe('default')
    expect(result.sdk?.effort).toBe('high')
    expect(result.sdk?.max_turns).toBe(200)
  })

  it('reads sdk.allowed_tools back into formState.sdkAllowedTools', () => {
    const config = {
      sdk: { allowed_tools: ['Read', 'Write'] },
    } as unknown as AgentSoulConfig

    const formState = agentSoulConfigToFormState(config)

    expect(formState.sdkAllowedTools).toEqual(['Read', 'Write'])
  })

  it('reads back undefined when config carries no sdk whitelist', () => {
    const formState = agentSoulConfigToFormState({} as AgentSoulConfig)

    expect(formState.sdkAllowedTools).toBeUndefined()
  })
})
