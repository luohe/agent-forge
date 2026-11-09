import type { ModelConfigEntry } from '@/service/use-model-configs'
import { describe, expect, it } from 'vitest'
import { buildExtraHeadersPayload } from '../model-config-form'
import { resolveSelectedEntry } from '../model-config-select'

const entry = (overrides: Partial<ModelConfigEntry>): ModelConfigEntry => ({
  id: overrides.id ?? 'mc-1',
  name: overrides.name ?? 'Prod GLM',
  model_type: overrides.model_type ?? 'llm',
  litellm_provider: overrides.litellm_provider ?? 'openai',
  model: overrides.model ?? 'GLM-5.2',
  api_base: overrides.api_base ?? null,
  has_api_key: overrides.has_api_key ?? true,
  extra_header_keys: overrides.extra_header_keys ?? [],
  default_model_parameters: overrides.default_model_parameters ?? null,
  model_info: overrides.model_info ?? null,
  is_active: overrides.is_active ?? true,
  created_at: overrides.created_at ?? 0,
  updated_at: overrides.updated_at ?? 0,
  ...overrides,
})

describe('buildExtraHeadersPayload', () => {
  it('creates: submits every non-empty-key row', () => {
    expect(
      buildExtraHeadersPayload(
        [
          { key: 'APP-Code', value: 'Dify2025' },
          { key: '', value: 'ignored' },
        ],
        false,
        [],
      ),
    ).toEqual({ 'APP-Code': 'Dify2025' })
  })

  it('edits: keeps an existing key whose row value is blank', () => {
    expect(
      buildExtraHeadersPayload([{ key: 'APP-Code', value: '' }], true, ['APP-Code']),
    ).toBeUndefined()
  })

  it('edits: a removed row is sent as an empty-string deletion', () => {
    expect(buildExtraHeadersPayload([], true, ['APP-Code', 'X-Trace'])).toEqual({
      'APP-Code': '',
      'X-Trace': '',
    })
  })

  it('edits: changed rows override, untouched rows stay', () => {
    expect(
      buildExtraHeadersPayload(
        [
          { key: 'APP-Code', value: '' },
          { key: 'X-Trace', value: 't-2' },
        ],
        true,
        ['APP-Code', 'X-Trace'],
      ),
    ).toEqual({ 'X-Trace': 't-2' })
  })
})

describe('resolveSelectedEntry', () => {
  const entries = [
    entry({ id: 'mc-1', litellm_provider: 'openai', model: 'GLM-5.2', name: 'Prod GLM' }),
    entry({ id: 'mc-2', litellm_provider: 'anthropic', model: 'claude-sonnet-4', name: 'Sonnet' }),
    entry({ id: 'mc-3', litellm_provider: 'openai', model: 'GLM-5.2', name: 'Staging GLM' }),
  ]

  it('prefers credential_ref.id over provider+model matching', () => {
    expect(
      resolveSelectedEntry(entries, {
        provider: 'openai',
        model: 'GLM-5.2',
        credential_ref: { type: 'model_config', id: 'mc-3' },
      })?.id,
    ).toBe('mc-3')
  })

  it('falls back to provider+model when the ref id is unknown', () => {
    expect(
      resolveSelectedEntry(entries, {
        provider: 'anthropic',
        model: 'claude-sonnet-4',
        credential_ref: { type: 'model_config', id: 'gone' },
      })?.id,
    ).toBe('mc-2')
  })

  it('resolves the default-model pointer shape (model = entry name) via name match only when id is present', () => {
    // ADR-7 重定向：默认模型 GET 返回 model=条目 name，provider+model 匹配会落空。
    expect(
      resolveSelectedEntry(entries, { provider: 'openai', model: 'Prod GLM' }),
    ).toBeUndefined()
  })

  it('returns undefined for no value', () => {
    expect(resolveSelectedEntry(entries, undefined)).toBeUndefined()
  })
})
