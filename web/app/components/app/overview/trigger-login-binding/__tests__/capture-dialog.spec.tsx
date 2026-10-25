import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import * as React from 'react'
import { CaptureDialog } from '../capture-dialog'
import { parseTriggerLoginBindingError } from '@/service/trigger-login-bindings'
import type {
  TriggerLoginBindingEligibilityRow,
  TriggerLoginBindingEntity,
  TriggerLoginBindingPreviewResponse,
} from '../types'

const createMockResponseError = (body: {
  code: string
  message?: string
  cookie_name?: string
  detail?: string
}) => ({
  json: async () => body,
})

describe('parseTriggerLoginBindingError', () => {
  it('returns null when the thrown value is not a Response-like', async () => {
    expect(await parseTriggerLoginBindingError(new Error('boom'))).toBeNull()
    expect(await parseTriggerLoginBindingError(null)).toBeNull()
    expect(await parseTriggerLoginBindingError('oops')).toBeNull()
  })

  it('parses the structured error envelope', async () => {
    const err = createMockResponseError({
      code: 'missing_cookie',
      message: 'Cookie `thor` is missing',
      cookie_name: 'thor',
    })
    const parsed = await parseTriggerLoginBindingError(err)
    expect(parsed?.code).toBe('missing_cookie')
    expect(parsed?.cookieName).toBe('thor')
  })

  it('parses detail for target_login_failed', async () => {
    const err = createMockResponseError({
      code: 'target_login_failed',
      message: 'Target site rejected the configuration',
      detail: 'otp invalid',
    })
    const parsed = await parseTriggerLoginBindingError(err)
    expect(parsed?.detail).toBe('otp invalid')
  })
})

const NOW_SECONDS = 1_800_000_000

const buildBinding = (
  overrides: Partial<TriggerLoginBindingEntity>,
): TriggerLoginBindingEntity => ({
  id: 'b-1',
  tenant_id: 't-1',
  app_id: 'a-1',
  trigger_id: 'tr-1',
  account_id: 'acct-1',
  account_name: null,
  account_email: null,
  registered_domain: 'example.com',
  capture_source: 'forward',
  credential_hint: 'tho***xyz',
  item_expires_at: NOW_SECONDS + 7 * 86_400,
  user_expires_policy: 'follow_cookie',
  custom_days: null,
  effective_expires_at: NOW_SECONDS + 7 * 86_400,
  actual_cookie_ttl_seconds: 7 * 86_400,
  was_capped: false,
  status: 'active',
  revoked_at: null,
  revoked_reason: null,
  last_used_at: null,
  created_at: '2026-10-25T08:00:00Z',
  updated_at: '2026-10-25T08:00:00Z',
  ...overrides,
})

const buildRow = (overrides: Partial<TriggerLoginBindingEligibilityRow>): TriggerLoginBindingEligibilityRow => ({
  tool_id: 'tool-1',
  tool_title: 'Sample tool',
  tool_index: 0,
  registered_domain: 'example.com',
  declaration_type: 'forward',
  cookie_name: 'thor',
  cookie_natural_ttl_seconds: null,
  cookie_natural_expires_at: null,
  current_binding: null,
  ...overrides,
})

const confirmFn = vi.fn()
const recaptureFn = vi.fn()
const previewFn = vi.fn<() => Promise<TriggerLoginBindingPreviewResponse>>()
const recapturePreviewFn = vi.fn<() => Promise<TriggerLoginBindingPreviewResponse>>()

vi.mock('@/service/trigger-login-bindings', async () => {
  const actual = await vi.importActual<typeof import('@/service/trigger-login-bindings')>(
    '@/service/trigger-login-bindings',
  )
  return {
    ...actual,
    useConfirmTriggerLoginBinding: () => ({ mutateAsync: confirmFn, isPending: false }),
    usePreviewTriggerLoginBinding: () => ({ mutateAsync: previewFn, isPending: false }),
    usePreviewRecaptureTriggerLoginBinding: () => ({ mutateAsync: recapturePreviewFn, isPending: false }),
    useConfirmRecaptureTriggerLoginBinding: () => ({ mutateAsync: recaptureFn, isPending: false }),
  }
})

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

const resolvePreview = (
  overrides: Partial<TriggerLoginBindingPreviewResponse> = {},
  target: 'create' | 'recapture' = 'create',
) => {
  const ttlSec = 7 * 86_400
  const expiresAt = Math.floor(Date.now() / 1000) + ttlSec
  const response: TriggerLoginBindingPreviewResponse = {
    preview_token: 'tok-abc',
    capture_source: 'forward',
    registered_domain: 'example.com',
    cookie_natural_ttl_seconds: ttlSec,
    cookie_natural_expires_at: expiresAt,
    items_summary: [{ kind: 'cookie', name: 'thor' }],
    ...overrides,
  }
  if (target === 'create') {
    previewFn.mockResolvedValue(response)
  } else {
    recapturePreviewFn.mockResolvedValue(response)
  }
  return response
}

describe('CaptureDialog form semantics (TRD §capture-dialog, two-step preview → confirm)', () => {
  beforeEach(() => {
    confirmFn.mockReset()
    recaptureFn.mockReset()
    previewFn.mockReset()
  })

  it('shows forward warning when declaration_type is forward', async () => {
    resolvePreview()
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({ declaration_type: 'forward' })}
        open
        onClose={() => {}}
      />,
    )
    expect(screen.getByTestId('capture-dialog-forward-warning')).toBeInTheDocument()
    // 等 preview 异步结束, 避免污染下一个用例
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
  })

  it('hides forward warning when declaration_type is exchange', async () => {
    resolvePreview({ capture_source: 'exchange' })
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({ declaration_type: 'exchange' })}
        open
        onClose={() => {}}
      />,
    )
    expect(screen.queryByTestId('capture-dialog-forward-warning')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
  })

  it('disables submit until preview resolves (preview-loading state)', async () => {
    let resolveIt: (value: TriggerLoginBindingPreviewResponse) => void = () => {}
    previewFn.mockReturnValue(
      new Promise<TriggerLoginBindingPreviewResponse>((resolve) => {
        resolveIt = resolve
      }),
    )
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    expect(screen.getByTestId('capture-dialog-preview-loading')).toBeInTheDocument()
    // dify-ui Button 通过 aria-disabled + data-disabled 表达 disabled,
    // HTML `disabled` attribute 不一定出现, 因此用 data-disabled-reason 断言.
    expect(screen.getByTestId('capture-dialog-submit')).toHaveAttribute(
      'data-disabled-reason',
      'preview-loading',
    )
    resolveIt({
      preview_token: 'tok-abc',
      capture_source: 'forward',
      registered_domain: 'example.com',
      cookie_natural_ttl_seconds: 7 * 86_400,
      cookie_natural_expires_at: Math.floor(Date.now() / 1000) + 7 * 86_400,
      items_summary: [{ kind: 'cookie', name: 'thor' }],
    })
    await waitFor(() =>
      expect(screen.getByTestId('capture-dialog-submit')).not.toHaveAttribute('data-disabled'),
    )
  })

  it('forward: shows cookie lifetime days + expiry date once preview resolves', async () => {
    const expiresAt = Math.floor(Date.now() / 1000) + 7 * 86_400
    resolvePreview({ cookie_natural_ttl_seconds: 7 * 86_400, cookie_natural_expires_at: expiresAt })
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({ declaration_type: 'forward' })}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => {
      expect(screen.getByTestId('capture-dialog-forward-lifetime')).toBeInTheDocument()
    })
    expect(previewFn).toHaveBeenCalledWith(
      expect.objectContaining({
        appId: 'a-1',
        triggerId: 'tr-1',
        payload: expect.objectContaining({
          tool_id: 'tool-1',
          registered_domain: 'example.com',
        }),
      }),
    )
  })

  it('exchange: shows exchange-specific lifetime copy once preview resolves', async () => {
    const expiresAt = Math.floor(Date.now() / 1000) + 3 * 86_400
    resolvePreview({
      capture_source: 'exchange',
      cookie_natural_ttl_seconds: 3 * 86_400,
      cookie_natural_expires_at: expiresAt,
    })
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({ declaration_type: 'exchange' })}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => {
      expect(screen.getByTestId('capture-dialog-exchange-lifetime')).toBeInTheDocument()
    })
  })

  it('disables submit when policy=custom_days and days is empty', async () => {
    resolvePreview()
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('enables submit when policy=custom_days and days is a valid integer', async () => {
    resolvePreview()
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '7' } })
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).not.toBeDisabled()
  })

  it('disables submit when policy=follow_cookie but custom_days is filled', async () => {
    resolvePreview()
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '7' } })
    fireEvent.click(screen.getByTestId('policy-follow-cookie'))
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('disables submit when custom_days exceeds 90', async () => {
    resolvePreview()
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '91' } })
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('disables submit when custom_days contains decimals', async () => {
    resolvePreview()
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '1.5' } })
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('renders custom-days exceeds natural lifetime warning when days overshoot', async () => {
    // natural lifetime = 7 days; 30 days custom exceeds it → warning must render
    const ttlSec = 7 * 86_400
    resolvePreview({
      cookie_natural_ttl_seconds: ttlSec,
      cookie_natural_expires_at: Math.floor(Date.now() / 1000) + ttlSec,
    })
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '30' } })
    expect(screen.getByTestId('custom-days-exceeds-natural')).toBeInTheDocument()
  })

  it('shows the conflict copy when confirm fails with `already_exists`', async () => {
    resolvePreview()
    confirmFn.mockRejectedValueOnce(
      createMockResponseError({
        code: 'already_exists',
        message: 'A binding already exists',
      }),
    )
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => expect(screen.queryByTestId('capture-dialog-preview-loading')).not.toBeInTheDocument())
    // policy=follow_cookie + custom_days empty → submit enabled.
    fireEvent.click(screen.getByTestId('capture-dialog-submit'))
    await waitFor(() => {
      expect(screen.getByTestId('capture-dialog-error')).toBeInTheDocument()
    })
    expect(confirmFn).toHaveBeenCalledWith(
      expect.objectContaining({
        payload: expect.objectContaining({
          preview_token: 'tok-abc',
          user_expires_policy: 'follow_cookie',
        }),
      }),
    )
  })

  // 决策 B: forward + 浏览器 cookie 无 JWT exp (natural_ttl=null) → follow_cookie 禁用
  it('forward + cookie without JWT exp → follow_cookie radio is disabled', async () => {
    // recapture preview 返回 natural_ttl=null (服务端 forward 拿不到 JWT exp 也不会编兜底)
    const binding = buildBinding({})
    const row = buildRow({
      declaration_type: 'forward',
      current_binding: binding,
    })
    resolvePreview(
      {
        binding_id: binding.id,
        cookie_natural_ttl_seconds: null,
        cookie_natural_expires_at: null,
      },
      'recapture',
    )
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={row}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => {
      const radio = screen.getByTestId('policy-follow-cookie') as HTMLInputElement
      expect(radio).toBeDisabled()
    })
    // disabled hint 出现
    expect(screen.getByTestId('follow-cookie-disabled-hint')).toBeInTheDocument()
  })

  // 决策 B 防御性 auto-reset: 已选 follow_cookie 又遇到 forward+null TTL → 自动切到 custom_days
  it('forward + natural_ttl=null + previously selected follow_cookie → auto-reset to custom_days', async () => {
    // current_binding 中保留 follow_cookie 策略,但 recapture preview 返回 natural_ttl=null
    const binding = buildBinding({ user_expires_policy: 'follow_cookie' })
    const row = buildRow({
      declaration_type: 'forward',
      current_binding: binding,
    })
    resolvePreview(
      {
        binding_id: binding.id,
        cookie_natural_ttl_seconds: null,
        cookie_natural_expires_at: null,
      },
      'recapture',
    )
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={row}
        open
        onClose={() => {}}
      />,
    )
    // 等待 auto-reset effect 触发: follow_cookie 不再是 checked
    await waitFor(() => {
      const followRadio = screen.getByTestId('policy-follow-cookie') as HTMLInputElement
      const customRadio = screen.getByTestId('policy-custom-days') as HTMLInputElement
      expect(followRadio.checked).toBe(false)
      expect(customRadio.checked).toBe(true)
    })
    // 同时 follow_cookie input 是 disabled 状态
    expect(screen.getByTestId('policy-follow-cookie')).toBeDisabled()
  })
})

describe('CaptureDialog recapture branch', () => {
  beforeEach(() => {
    confirmFn.mockReset()
    recaptureFn.mockReset()
    previewFn.mockReset()
    recapturePreviewFn.mockReset()
  })

  it('recapture calls preview-recapture (2-step par with create), not preview', async () => {
    const binding = buildBinding({})
    const row = buildRow({ current_binding: binding })
    recapturePreviewFn.mockResolvedValue(resolvePreview({ binding_id: binding.id }))
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={row}
        open
        onClose={() => {}}
      />,
    )
    await waitFor(() => {
      expect(recapturePreviewFn).toHaveBeenCalledWith({
        appId: 'a-1',
        bindingId: binding.id,
      })
    })
    // create preview 不应被调
    expect(previewFn).not.toHaveBeenCalled()
  })
})
