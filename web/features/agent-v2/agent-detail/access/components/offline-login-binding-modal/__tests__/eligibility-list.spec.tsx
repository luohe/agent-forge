import type { OfflineLoginBindingEligibilityRow, OfflineLoginBindingEntity } from '../types'
import { render, screen } from '@testing-library/react'
import * as React from 'react'
import { resolveBindingBadge } from '../badge'
import { EligibilityRow } from '../eligibility-row'
import { normalizeServiceApiScopeRows } from '../scope-filter'

const NOW_SECONDS = 1_800_000_000
const ORIGINAL_DATE_NOW = Date.now

const buildBinding = (
  overrides: Partial<OfflineLoginBindingEntity>,
): OfflineLoginBindingEntity => ({
  id: 'b-1',
  tenant_id: 't-1',
  app_id: 'a-1',
  scope_type: 'service_api',
  scope_id: 'a-1',
  account_id: 'acct-1',
  account_name: null,
  account_email: null,
  registered_domain: 'example.com',
  capture_source: 'forward',
  credential_hint: 'tho***xyz',
  item_expires_at: NOW_SECONDS + 60,
  user_expires_policy: 'follow_cookie',
  custom_days: null,
  effective_expires_at: NOW_SECONDS + 60,
  actual_cookie_ttl_seconds: 60,
  was_capped: false,
  status: 'active',
  revoked_at: null,
  revoked_reason: null,
  last_used_at: null,
  created_at: '2026-10-25T08:00:00Z',
  updated_at: '2026-10-25T08:00:00Z',
  ...overrides,
})

const buildRow = (
  overrides: Partial<OfflineLoginBindingEligibilityRow>,
): OfflineLoginBindingEligibilityRow => ({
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

beforeEach(() => {
  Date.now = () => NOW_SECONDS * 1000
})

afterEach(() => {
  Date.now = ORIGINAL_DATE_NOW
})

describe('resolveBindingBadge thresholds (TRD §badge)', () => {
  it('returns "revoked" for status=revoked regardless of remaining time', () => {
    const binding = buildBinding({ status: 'revoked', effective_expires_at: NOW_SECONDS + 86_400 })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'gray', key: 'revoked' })
  })

  it('returns "expired" for status=expired regardless of remaining time', () => {
    const binding = buildBinding({ status: 'expired', effective_expires_at: NOW_SECONDS + 86_400 })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'red', key: 'expired' })
  })

  it('returns "expired" when remaining seconds are 0 (boundary is inclusive at 0)', () => {
    const binding = buildBinding({ status: 'active', effective_expires_at: NOW_SECONDS })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'red', key: 'expired' })
  })

  it('returns "expired" when remaining is negative', () => {
    const binding = buildBinding({ status: 'active', effective_expires_at: NOW_SECONDS - 1 })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'red', key: 'expired' })
  })

  it('returns "urgent" when remaining <= 3 hours', () => {
    const binding = buildBinding({ status: 'active', effective_expires_at: NOW_SECONDS + 3 * 3600 })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'orange', key: 'urgent' })
  })

  it('returns "aboutToExpire" when remaining is between 3 hours and 24 hours', () => {
    const binding = buildBinding({
      status: 'active',
      effective_expires_at: NOW_SECONDS + 12 * 3600,
    })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'yellow', key: 'aboutToExpire' })
  })

  it('returns "aboutToExpire" at the 24-hour boundary (inclusive)', () => {
    const binding = buildBinding({
      status: 'active',
      effective_expires_at: NOW_SECONDS + 24 * 3600,
    })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'yellow', key: 'aboutToExpire' })
  })

  it('returns "normal" when remaining is strictly greater than 24 hours', () => {
    const binding = buildBinding({
      status: 'active',
      effective_expires_at: NOW_SECONDS + 24 * 3600 + 1,
    })
    expect(resolveBindingBadge(binding)).toEqual({ tone: 'green', key: 'normal' })
  })
})

describe('normalizeServiceApiScopeRows (前端防御: 只消费 service_api scope)', () => {
  it('keeps rows whose binding is scope_type=service_api untouched', () => {
    const row = buildRow({ current_binding: buildBinding({ scope_type: 'service_api' }) })
    expect(normalizeServiceApiScopeRows([row])).toEqual([row])
  })

  it('keeps rows without binding untouched', () => {
    const row = buildRow({ current_binding: null })
    expect(normalizeServiceApiScopeRows([row])).toEqual([row])
  })

  it('downgrades a foreign-scope binding to the unbound slot', () => {
    const row = buildRow({ current_binding: buildBinding({ scope_type: 'trigger' }) })
    const normalized = normalizeServiceApiScopeRows([row])[0]!
    expect(normalized.current_binding).toBeNull()
    expect(normalized.tool_id).toBe(row.tool_id)
    expect(normalized.registered_domain).toBe(row.registered_domain)
  })

  it('treats a binding without the scope_type key as service_api (legacy rows)', () => {
    const legacyBinding = buildBinding({})
    delete (legacyBinding as Partial<OfflineLoginBindingEntity>).scope_type
    const row = buildRow({ current_binding: legacyBinding })
    const normalized = normalizeServiceApiScopeRows([row])[0]!
    expect(normalized.current_binding).toBe(legacyBinding)
  })
})

describe('EligibilityRow rendering', () => {
  const renderRow = (row: OfflineLoginBindingEligibilityRow) => {
    return render(
      <EligibilityRow
        row={row}
        onAuthorize={() => {}}
        onRevoke={() => {}}
        onRecapture={() => {}}
      />,
    )
  }

  it('renders authorize CTA only when the row has no binding', () => {
    renderRow(buildRow({ current_binding: null }))
    expect(screen.getByTestId('action-authorize')).toBeInTheDocument()
    expect(screen.queryByTestId('action-recapture')).not.toBeInTheDocument()
    expect(screen.queryByTestId('action-revoke')).not.toBeInTheDocument()
  })

  it('omits the authorize CTA when binding is active', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ effective_expires_at: NOW_SECONDS + 50 * 3600 }),
      }),
    )
    expect(screen.queryByTestId('action-authorize')).not.toBeInTheDocument()
  })

  it('renders the green badge for "normal"', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ effective_expires_at: NOW_SECONDS + 50 * 3600 }),
      }),
    )
    expect(screen.getByTestId('badge-normal')).toBeInTheDocument()
  })

  it('renders the yellow badge for "aboutToExpire"', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ effective_expires_at: NOW_SECONDS + 12 * 3600 }),
      }),
    )
    expect(screen.getByTestId('badge-aboutToExpire')).toBeInTheDocument()
  })

  it('renders the orange badge for "urgent"', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ effective_expires_at: NOW_SECONDS + 2 * 3600 }),
      }),
    )
    expect(screen.getByTestId('badge-urgent')).toBeInTheDocument()
  })

  it('renders the red badge for active binding past expiry', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ effective_expires_at: NOW_SECONDS - 1 }),
      }),
    )
    expect(screen.getByTestId('badge-expired')).toBeInTheDocument()
  })

  it('renders the gray badge for revoked binding', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ status: 'revoked', revoked_reason: 'manual' }),
      }),
    )
    expect(screen.getByTestId('badge-revoked')).toBeInTheDocument()
  })

  it('renders the re-authorize primary CTA when expired', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ status: 'expired' }),
      }),
    )
    expect(screen.getByTestId('action-recapture')).toBeInTheDocument()
  })

  it('renders the re-authorize primary CTA when revoked', () => {
    renderRow(
      buildRow({
        current_binding: buildBinding({ status: 'revoked', revoked_reason: 'logout' }),
      }),
    )
    expect(screen.getByTestId('action-recapture')).toBeInTheDocument()
  })

  it('renders the forward declaration block', () => {
    renderRow(buildRow({ declaration_type: 'forward' }))
    expect(screen.getByTestId('decl-forward')).toBeInTheDocument()
    expect(screen.queryByTestId('decl-exchange')).not.toBeInTheDocument()
  })

  it('renders the exchange declaration block', () => {
    renderRow(buildRow({ declaration_type: 'exchange' }))
    expect(screen.getByTestId('decl-exchange')).toBeInTheDocument()
    expect(screen.queryByTestId('decl-forward')).not.toBeInTheDocument()
  })
})
