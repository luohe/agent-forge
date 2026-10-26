/**
 * trigger-conversation-strategy 纯函数级测试。
 *
 * 不渲染 UI;只验证 conversationStrategyFromTrigger / conversationStrategyToPatch
 * 这两个数据进出函数。template 的"≥2 有效 source 才带"规则是关键不变量。
 */
import {
  conversationStrategyFromTrigger,
  conversationStrategyToPatch,
} from '../index'

const WEBHOOK = 'trigger-webhook' as const
const SCHEDULE = 'trigger-schedule' as const

describe('conversationStrategyFromTrigger', () => {
  it('returns defaults when backing columns are null', () => {
    const v = conversationStrategyFromTrigger({})
    expect(v.mode).toBe('none')
    expect(v.continuityWindow).toBeNull()
    expect(v.extractor.sources).toEqual([])
    expect(v.extractor.fallback).toBe('new_session')
  })

  it('preserves mode / window / extractor verbatim', () => {
    const v = conversationStrategyFromTrigger({
      conversation_key_mode: 'extract',
      continuity_window_seconds: 900,
      conversation_key_extractor: {
        sources: [{ type: 'body', path: 'user.id' }],
        fallback: 'trigger',
        template: '{1}',
      },
    })
    expect(v.mode).toBe('extract')
    expect(v.continuityWindow).toBe(900)
    expect(v.extractor.template).toBe('{1}')
    expect(v.extractor.sources).toEqual([{ type: 'body', path: 'user.id' }])
  })
})

describe('conversationStrategyToPatch', () => {
  it('non-webhook trigger: extractor is always cleared', () => {
    const patch = conversationStrategyToPatch(SCHEDULE, {
      mode: 'extract',
      extractor: {
        sources: [{ type: 'body', path: 'user.id' }],
        fallback: 'new_session',
      },
      continuityWindow: null,
    })
    expect(patch.conversation_key_extractor).toBeNull()
    expect(patch.conversation_key_mode).toBe('extract')
  })

  it('webhook: empty sources are filtered before send', () => {
    const patch = conversationStrategyToPatch(WEBHOOK, {
      mode: 'extract',
      extractor: {
        sources: [
          { type: 'body', path: '' }, // 空 path → 丢
          { type: 'body', path: 'user.id' },
          { type: 'query', name: 'tid' },
        ],
        fallback: 'new_session',
      },
      continuityWindow: null,
    })
    expect(patch.conversation_key_extractor?.sources).toEqual([
      { type: 'body', path: 'user.id' },
      { type: 'query', name: 'tid' },
    ])
  })

  it('webhook: template is included only when ≥2 valid sources and tpl is non-empty', () => {
    // 1 个有效 source + template → 不带
    const fewSources = conversationStrategyToPatch(WEBHOOK, {
      mode: 'extract',
      extractor: {
        sources: [{ type: 'body', path: 'user.id' }],
        fallback: 'new_session',
        template: '{1}:{2}',
      },
      continuityWindow: null,
    })
    expect(fewSources.conversation_key_extractor?.template).toBeUndefined()

    // 2 个有效 source + template → 带上
    const twoSources = conversationStrategyToPatch(WEBHOOK, {
      mode: 'extract',
      extractor: {
        sources: [
          { type: 'body', path: 'user.id' },
          { type: 'body', path: 'repo.id' },
        ],
        fallback: 'trigger',
        template: '{1}:{2}',
      },
      continuityWindow: null,
    })
    expect(twoSources.conversation_key_extractor?.template).toBe('{1}:{2}')
    expect(twoSources.conversation_key_extractor?.fallback).toBe('trigger')

    // 2 个有效 source + 空白 template → 不带
    const blankTemplate = conversationStrategyToPatch(WEBHOOK, {
      mode: 'extract',
      extractor: {
        sources: [
          { type: 'body', path: 'user.id' },
          { type: 'body', path: 'repo.id' },
        ],
        fallback: 'new_session',
        template: '   ',
      },
      continuityWindow: null,
    })
    expect(blankTemplate.conversation_key_extractor?.template).toBeUndefined()
  })

  it('window: 0 / null 都序列化为 null(后端兜底 1800)', () => {
    const zeroWindow = conversationStrategyToPatch(WEBHOOK, {
      mode: 'trigger',
      extractor: { sources: [], fallback: 'new_session' },
      continuityWindow: 0,
    })
    expect(zeroWindow.continuity_window_seconds).toBeNull()

    const goodWindow = conversationStrategyToPatch(WEBHOOK, {
      mode: 'trigger',
      extractor: { sources: [], fallback: 'new_session' },
      continuityWindow: 900,
    })
    expect(goodWindow.continuity_window_seconds).toBe(900)
  })
})
