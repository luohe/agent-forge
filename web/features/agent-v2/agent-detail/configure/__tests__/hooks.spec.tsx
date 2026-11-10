import { renderHook } from '@testing-library/react'
import { createStore, Provider as JotaiProvider } from 'jotai'
import type { PropsWithChildren } from 'react'
import type { ModelConfigEntry } from '@/service/use-model-configs'
import { useAgentConfigureModelOptions } from '../hooks'

const modelConfigsMock = vi.hoisted(() => ({
  entries: [] as ModelConfigEntry[],
}))

const defaultModelMock = vi.hoisted(() => ({
  model: undefined as unknown,
}))

vi.mock('@/service/use-model-configs', () => ({
  useModelConfigs: () => ({ data: modelConfigsMock.entries }),
}))

vi.mock('@/app/components/header/account-setting/model-provider-page/hooks', () => ({
  useDefaultModel: () => ({ data: defaultModelMock.model }),
}))

function wrapper({ children }: PropsWithChildren) {
  return <JotaiProvider store={createStore()}>{children}</JotaiProvider>
}

function entry(overrides: Partial<ModelConfigEntry>): ModelConfigEntry {
  return {
    id: 'cfg-1',
    name: 'glm-prod',
    model_type: 'llm',
    litellm_provider: 'openai',
    model: 'GLM-5.2',
    api_base: null,
    has_api_key: true,
    extra_header_keys: [],
    default_model_parameters: null,
    model_info: null,
    is_active: true,
    created_at: 1730000000,
    updated_at: 1730000000,
    ...overrides,
  } as ModelConfigEntry
}

describe('useAgentConfigureModelOptions', () => {
  beforeEach(() => {
    modelConfigsMock.entries = []
    defaultModelMock.model = undefined
  })

  it('hides disabled entries from the selector (contract §7)', () => {
    modelConfigsMock.entries = [
      entry({ id: 'cfg-active', name: 'active-llm', is_active: true }),
      entry({ id: 'cfg-disabled', name: 'disabled-llm', is_active: false }),
    ]

    const { result } = renderHook(() => useAgentConfigureModelOptions(), { wrapper })

    expect(result.current.modelConfigEntries.map(e => e.id)).toEqual(['cfg-active'])
  })

  it('resolves the default model pointer against the full entry list, including disabled ones', () => {
    modelConfigsMock.entries = [entry({ id: 'cfg-disabled', name: 'disabled-llm', is_active: false })]
    defaultModelMock.model = {
      model: 'disabled-llm',
      provider: { provider: 'openai' },
    }

    const { result } = renderHook(() => useAgentConfigureModelOptions(), { wrapper })

    expect(result.current.modelConfigEntries).toEqual([])
    expect(result.current.currentModel?.credential_ref).toEqual({ type: 'model_config', id: 'cfg-disabled' })
  })
})
