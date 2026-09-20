import type {
  Model,
  ModelItem,
} from '@/app/components/header/account-setting/model-provider-page/declarations'
import {
  ConfigurationMethodEnum,
  ModelStatusEnum,
  ModelTypeEnum,
} from '@/app/components/header/account-setting/model-provider-page/declarations'
import { isAgentCompatibleModel, isAgentSuggestedModel } from '../model-compatibility'

const createModel = (provider: string): Model => ({
  provider,
  icon_small: { en_US: '', zh_Hans: '' },
  label: { en_US: provider, zh_Hans: provider },
  models: [],
  status: ModelStatusEnum.active,
})

const createModelItem = (model: string): ModelItem => ({
  model,
  label: { en_US: model, zh_Hans: model },
  model_type: ModelTypeEnum.textGeneration,
  fetch_from: ConfigurationMethodEnum.predefinedModel,
  status: ModelStatusEnum.active,
  model_properties: {},
  load_balancing_enabled: false,
})

describe('isAgentCompatibleModel', () => {
  it.each([
    ['langgenius/anthropic/anthropic', 'claude-3-haiku-20240307'],
    ['langgenius/openai/openai', 'gpt-4o-mini'],
    ['langgenius/google/gemini', 'gemini-2.5-flash-lite'],
    ['custom/provider', 'future-model-with-an-unrecognized-name'],
  ])('keeps every provider model selectable for backend validation', (provider, model) => {
    expect(isAgentCompatibleModel(createModel(provider), createModelItem(model))).toBe(true)
  })
})

describe('isAgentSuggestedModel', () => {
  it('continues to mark recommendations without filtering other models', () => {
    const provider = createModel('any-provider')

    expect(isAgentSuggestedModel(provider, createModelItem('gpt-5.5'))).toBe(true)
    expect(isAgentSuggestedModel(provider, createModelItem('Claude Sonnet 4.6'))).toBe(true)
    expect(isAgentSuggestedModel(provider, createModelItem('other-model'))).toBe(false)
  })
})
