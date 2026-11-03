import { act, renderHook, waitFor } from '@testing-library/react'

const STORAGE_KEY = 'bulk-login-binding:authorize-settings'

const storedBlob = (rows: Record<string, unknown>, overrides: Record<string, unknown> = {}) =>
  JSON.stringify({ version: 1, byApp: { 'app-1': rows }, ...overrides })

describe('settings-store (v2.2 行级设置本地持久化)', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('无存档 → undefined(主按钮据此回退开设置弹窗)', async () => {
    const { useBulkAuthorizeSettings } = await import('../settings-store')
    const { result } = renderHook(() => useBulkAuthorizeSettings('app-1'))
    expect(result.current).toBeUndefined()
  })

  it('合法存档 → Map 化消费', async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      storedBlob({
        'service_api:app-1:tool-1:alpha.io': {
          selected: true,
          policy: 'custom_days',
          customDays: 7,
        },
      }),
    )
    const { useBulkAuthorizeSettings } = await import('../settings-store')
    const { result } = renderHook(() => useBulkAuthorizeSettings('app-1'))
    expect(result.current?.get('service_api:app-1:tool-1:alpha.io')).toEqual({
      selected: true,
      policy: 'custom_days',
      customDays: 7,
    })
  })

  it('存档 JSON 损坏 → undefined(deserializer 兜底,不让脏存储阻断交互)', async () => {
    window.localStorage.setItem(STORAGE_KEY, '{broken json')
    const { useBulkAuthorizeSettings } = await import('../settings-store')
    const { result } = renderHook(() => useBulkAuthorizeSettings('app-1'))
    expect(result.current).toBeUndefined()
  })

  it('版本不识别的存档 → undefined', async () => {
    window.localStorage.setItem(STORAGE_KEY, storedBlob({}, { version: 2 }))
    const { useBulkAuthorizeSettings } = await import('../settings-store')
    const { result } = renderHook(() => useBulkAuthorizeSettings('app-1'))
    expect(result.current).toBeUndefined()
  })

  it('条目级校验: 形状/范围非法的 entry 被丢弃,全部损坏 → undefined', async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      storedBlob({
        'row-ok': { selected: true, policy: 'follow_cookie', customDays: null },
        'row-bad-policy': { selected: true, policy: 'max_cap', customDays: null },
        'row-bad-days': { selected: true, policy: 'custom_days', customDays: 91 },
        'row-bad-type': 'nope',
      }),
    )
    const { useBulkAuthorizeSettings } = await import('../settings-store')

    const { result } = renderHook(() => useBulkAuthorizeSettings('app-1'))
    expect(result.current?.size).toBe(1)
    expect(result.current?.has('row-ok')).toBe(true)

    window.localStorage.setItem(
      STORAGE_KEY,
      storedBlob({
        'row-bad-policy': { selected: true, policy: 'nope', customDays: null },
      }),
    )
    const { result: result2 } = renderHook(() => useBulkAuthorizeSettings('app-1'))
    expect(result2.current).toBeUndefined()
  })

  it('save → 同一订阅链路读回新设置(主按钮按下时拿到的即最新值)', async () => {
    const { useBulkAuthorizeSettings, useSaveBulkAuthorizeSettings } =
      await import('../settings-store')
    const { result } = renderHook(() => ({
      settings: useBulkAuthorizeSettings('app-1'),
      save: useSaveBulkAuthorizeSettings(),
    }))
    expect(result.current.settings).toBeUndefined()

    act(() => {
      result.current.save(
        'app-1',
        new Map([
          [
            'service_api:app-1:tool-1:alpha.io',
            { selected: true, policy: 'custom_days', customDays: 3 },
          ],
        ]),
      )
    })

    await waitFor(() => {
      expect(result.current.settings?.get('service_api:app-1:tool-1:alpha.io')).toEqual({
        selected: true,
        policy: 'custom_days',
        customDays: 3,
      })
    })

    // 其他 App 的命名空间隔离:save app-2 不影响 app-1
    act(() => {
      result.current.save(
        'app-2',
        new Map([['k', { selected: false, policy: 'follow_cookie', customDays: null }]]),
      )
    })
    await waitFor(() => {
      expect(result.current.settings?.has('service_api:app-1:tool-1:alpha.io')).toBe(true)
    })
  })
})
