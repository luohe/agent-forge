import type { BulkLoginBindingConfig } from '@/service/bulk-login-binding'
import { toast } from '@langgenius/dify-ui/toast'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkConfigModal } from '../bulk-config-modal'

const upsertFn = vi.fn()
let mockConfig: BulkLoginBindingConfig | null = null

vi.mock('@/service/bulk-login-binding', async () => {
  const actual = await vi.importActual<typeof import('@/service/bulk-login-binding')>(
    '@/service/bulk-login-binding',
  )
  return {
    ...actual,
    useBulkLoginBindingConfig: () => ({ data: mockConfig }),
    useUpsertBulkLoginBindingConfig: () => ({ mutateAsync: upsertFn, isPending: false }),
  }
})

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

const buildConfig = (overrides: Partial<BulkLoginBindingConfig>): BulkLoginBindingConfig => ({
  id: 'cfg-1',
  tenant_id: 't-1',
  app_id: 'app-1',
  default_expires_policy: 'follow_cookie',
  custom_days: null,
  enabled: true,
  enabled_remote: false,
  updated_by: 'user-1',
  created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z',
  ...overrides,
})

const radioByName = (nameFragment: RegExp) => screen.getByRole('radio', { name: nameFragment })
const daysField = () =>
  screen.getByLabelText(/bulkLoginBinding.configModal.customDaysLabel/) as HTMLInputElement

describe('BulkConfigModal (⚙ 一键授权配置 Modal)', () => {
  beforeEach(() => {
    mockConfig = null
    upsertFn.mockReset()
    vi.clearAllMocks()
  })

  it('GET 404 (data=null) → 空白默认表单:follow_cookie 选中,天数字段禁用且为空', () => {
    render(<BulkConfigModal appId="app-1" open onOpenChange={vi.fn()} />)

    expect(radioByName(/policyFollowCookie/)).toHaveAttribute('aria-checked', 'true')
    expect(daysField()).toBeDisabled()
    expect(daysField().value).toBe('')
  })

  it('GET 200 custom_days=30 → 回显已有配置', async () => {
    mockConfig = buildConfig({ default_expires_policy: 'custom_days', custom_days: 30 })
    render(<BulkConfigModal appId="app-1" open onOpenChange={vi.fn()} />)

    await waitFor(() => {
      expect(radioByName(/policyCustomDays/)).toHaveAttribute('aria-checked', 'true')
    })
    expect(daysField()).not.toBeDisabled()
    expect(daysField().value).toBe('30')
  })

  it('切回 follow_cookie → 清空并禁用天数字段', async () => {
    const user = userEvent.setup()
    mockConfig = buildConfig({ default_expires_policy: 'custom_days', custom_days: 30 })
    render(<BulkConfigModal appId="app-1" open onOpenChange={vi.fn()} />)
    await waitFor(() => {
      expect(daysField().value).toBe('30')
    })

    await user.click(radioByName(/policyFollowCookie/))

    expect(daysField().value).toBe('')
    expect(daysField()).toBeDisabled()
  })

  it('policy=custom_days 但天数为空 → 保存被 inline 校验拦截,不发请求', async () => {
    const user = userEvent.setup()
    mockConfig = buildConfig({ default_expires_policy: 'follow_cookie' })
    render(<BulkConfigModal appId="app-1" open onOpenChange={vi.fn()} />)
    await waitFor(() => {
      expect(radioByName(/policyFollowCookie/)).toHaveAttribute('aria-checked', 'true')
    })

    await user.click(radioByName(/policyCustomDays/))
    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.configModal.save/ }))

    expect(screen.getByRole('alert')).toHaveTextContent(/invalidCustomDays/)
    expect(upsertFn).not.toHaveBeenCalled()
  })

  it('保存 follow_cookie → payload 清空 custom_days,toast 成功并关闭 Modal', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    upsertFn.mockResolvedValue({})
    render(<BulkConfigModal appId="app-1" open onOpenChange={onOpenChange} />)
    await waitFor(() => {
      expect(radioByName(/policyFollowCookie/)).toHaveAttribute('aria-checked', 'true')
    })

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.configModal.save/ }))

    await waitFor(() => {
      expect(upsertFn).toHaveBeenCalledWith({
        appId: 'app-1',
        payload: { default_expires_policy: 'follow_cookie', custom_days: null },
      })
    })
    expect(toast.success).toHaveBeenCalledWith(
      expect.stringContaining('bulkLoginBinding.configModal.saved'),
    )
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('保存 custom_days=30 → payload 携带天数', async () => {
    const user = userEvent.setup()
    mockConfig = buildConfig({ default_expires_policy: 'custom_days', custom_days: 30 })
    upsertFn.mockResolvedValue({})
    render(<BulkConfigModal appId="app-1" open onOpenChange={vi.fn()} />)
    await waitFor(() => {
      expect(daysField().value).toBe('30')
    })

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.configModal.save/ }))

    await waitFor(() => {
      expect(upsertFn).toHaveBeenCalledWith({
        appId: 'app-1',
        payload: { default_expires_policy: 'custom_days', custom_days: 30 },
      })
    })
  })
})
