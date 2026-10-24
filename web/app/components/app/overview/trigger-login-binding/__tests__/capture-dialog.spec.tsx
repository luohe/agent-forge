import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import * as React from 'react'
import { CaptureDialog } from '../capture-dialog'
import { parseTriggerLoginBindingError } from '@/service/trigger-login-bindings'
import type { TriggerLoginBindingEligibilityRow } from '../types'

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

const buildRow = (overrides: Partial<TriggerLoginBindingEligibilityRow>): TriggerLoginBindingEligibilityRow => ({
  tool_id: 'tool-1',
  tool_title: 'Sample tool',
  tool_index: 0,
  registered_domain: 'example.com',
  declaration_type: 'forward',
  cookie_name: 'thor',
  current_binding: null,
  ...overrides,
})

const createFn = vi.fn()
const recaptureFn = vi.fn()

vi.mock('@/service/trigger-login-bindings', async () => {
  const actual = await vi.importActual<typeof import('@/service/trigger-login-bindings')>(
    '@/service/trigger-login-bindings',
  )
  return {
    ...actual,
    useCreateTriggerLoginBinding: () => ({ mutateAsync: createFn, isPending: false }),
    useRecaptureTriggerLoginBinding: () => ({ mutateAsync: recaptureFn, isPending: false }),
  }
})

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

describe('CaptureDialog form semantics (TRD §capture-dialog)', () => {
  beforeEach(() => {
    createFn.mockReset()
    recaptureFn.mockReset()
  })

  it('shows forward warning when declaration_type is forward', () => {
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
  })

  it('hides forward warning when declaration_type is exchange', () => {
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
  })

  it('disables submit when policy=custom_days and days is empty', () => {
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('enables submit when policy=custom_days and days is a valid integer', () => {
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '7' } })
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).not.toBeDisabled()
  })

  it('disables submit when policy=follow_cookie but custom_days is filled', () => {
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '7' } })
    fireEvent.click(screen.getByTestId('policy-follow-cookie'))
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('disables submit when custom_days exceeds 90', () => {
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '91' } })
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('disables submit when custom_days contains decimals', () => {
    render(
      <CaptureDialog
        appId="a-1"
        triggerId="tr-1"
        row={buildRow({})}
        open
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByTestId('policy-custom-days'))
    fireEvent.change(screen.getByTestId('custom-days-input'), { target: { value: '1.5' } })
    const submit = screen.getByTestId('capture-dialog-submit')
    expect(submit).toBeDisabled()
  })

  it('shows the conflict copy when create fails with `already_exists`', async () => {
    createFn.mockRejectedValueOnce(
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
    // policy=follow_cookie + custom_days empty → submit enabled.
    fireEvent.click(screen.getByTestId('capture-dialog-submit'))
    await waitFor(() => {
      expect(screen.getByTestId('capture-dialog-error')).toBeInTheDocument()
    })
  })
})
