'use client'

/**
 * Renders one `(tool, registered_domain)` authorization slot inside the trigger's
 * "Login state" panel. Shows the declaration-type chip, the binding status badge
 * colored by the `effective_expires_at - now` thresholds from TRD §UI §2, a
 * humanized expiry timestamp, and a per-row action menu.
 *
 * The badge classification logic lives in `./badge` so the file stays
 * fast-refresh-safe (`react/only-export-components`).
 */
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import { BADGE_TONE_CLASS, resolveBindingBadge } from './badge'
import type { TriggerLoginBindingEligibilityRow, TriggerLoginBindingEntity } from './types'

const SECONDS_PER_DAY = 86_400
const SECONDS_PER_HOUR = 3_600

const utcNowSeconds = () => Math.floor(Date.now() / 1000)

const formatRemaining = (
  binding: TriggerLoginBindingEntity,
  t: ReturnType<typeof useTranslation>['t'],
) => {
  const remaining = binding.effective_expires_at - utcNowSeconds()
  if (remaining <= 0) {
    return t(($) => $['overview.triggerInfo.loginBinding.badge.expired'], { ns: 'appOverview' })
  }
  if (remaining >= SECONDS_PER_DAY) {
    const days = Math.floor(remaining / SECONDS_PER_DAY)
    return t(($) => $['overview.triggerInfo.loginBinding.badge.remainingDays'], {
      ns: 'appOverview',
      days,
    })
  }
  const hours = Math.max(1, Math.floor(remaining / SECONDS_PER_HOUR))
  return t(($) => $['overview.triggerInfo.loginBinding.badge.remainingHours'], {
    ns: 'appOverview',
    hours,
  })
}

const formatExpiryDate = (epochSeconds: number, locale: string) => {
  try {
    return new Date(epochSeconds * 1000).toLocaleString(locale, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return new Date(epochSeconds * 1000).toISOString()
  }
}

const revokedReasonKey: Record<string, string> = {
  manual: 'overview.triggerInfo.loginBinding.revokedReason.manual',
  logout: 'overview.triggerInfo.loginBinding.revokedReason.logout',
  account_inactive: 'overview.triggerInfo.loginBinding.revokedReason.accountInactive',
  policy_shrink: 'overview.triggerInfo.loginBinding.revokedReason.policyShrink',
  cap_floor: 'overview.triggerInfo.loginBinding.revokedReason.capFloor',
}

type EligibilityRowProps = {
  row: TriggerLoginBindingEligibilityRow
  onAuthorize: (row: TriggerLoginBindingEligibilityRow) => void
  onAdjust: (row: TriggerLoginBindingEligibilityRow) => void
  onRevoke: (row: TriggerLoginBindingEligibilityRow) => void
  onRecapture: (row: TriggerLoginBindingEligibilityRow) => void
}

export function EligibilityRow({
  row,
  onAuthorize,
  onAdjust,
  onRevoke,
  onRecapture,
}: EligibilityRowProps) {
  const { t, i18n } = useTranslation()
  const binding = row.current_binding
  const badge = binding ? resolveBindingBadge(binding) : null
  const isActionable = binding !== null && badge?.key !== 'revoked'

  const reAuthorizePrimary =
    binding !== null && (badge?.key === 'expired' || badge?.key === 'revoked')

  return (
    <div
      className="flex flex-col gap-2 rounded-lg border border-divider-subtle bg-components-panel-bg p-3"
      data-testid={`eligibility-row-${row.tool_id}-${row.registered_domain}`}
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate system-sm-semibold text-text-primary">
              {row.tool_title || row.tool_id}
            </span>
            <span
              data-testid={`decl-${row.declaration_type}`}
              className={cn(
                'inline-flex items-center rounded border px-1.5 py-0.5 system-2xs-regular',
                row.declaration_type === 'forward'
                  ? 'border-transparent bg-state-accent-hover text-text-accent'
                  : 'border-transparent bg-state-warning-hover text-text-warning',
              )}
            >
              {row.declaration_type === 'forward'
                ? t(($) => $['overview.triggerInfo.loginBinding.decl.forward'], {
                    ns: 'appOverview',
                  })
                : t(($) => $['overview.triggerInfo.loginBinding.decl.exchange'], {
                    ns: 'appOverview',
                  })}
            </span>
          </div>
          <div className="mt-1 truncate system-xs-regular text-text-tertiary">
            {row.registered_domain}
          </div>
        </div>

        {binding && badge && (
          <div className="flex flex-col items-end gap-1 text-right">
            <Tooltip>
              <TooltipTrigger
                render={
                  <span
                    data-testid={`badge-${badge.key}`}
                    className={cn(
                      'inline-flex items-center rounded border px-2 py-0.5 system-2xs-regular',
                      BADGE_TONE_CLASS[badge.tone],
                    )}
                  >
                    {t(($) => $[`overview.triggerInfo.loginBinding.badge.${badge.key}`], {
                      ns: 'appOverview',
                    })}
                  </span>
                }
              />
              {badge.key === 'revoked' && binding.revoked_reason && (
                <TooltipContent>
                  {t(
                    ($) =>
                      $[
                        revokedReasonKey[
                          String(binding.revoked_reason)
                        ] as 'overview.triggerInfo.loginBinding.revokedReason.manual'
                      ],
                    { ns: 'appOverview' },
                  )}
                </TooltipContent>
              )}
            </Tooltip>
            <div className="system-2xs-regular text-text-quaternary">
              {formatExpiryDate(binding.effective_expires_at, i18n.language)}
            </div>
            <div className="system-2xs-regular text-text-quaternary" data-testid="remaining">
              {formatRemaining(binding, t)}
            </div>
            {binding.was_capped && binding.actual_cookie_ttl_seconds != null && (
              <div
                className="system-2xs-regular text-text-quaternary"
                data-testid="binding-capped-annotation"
              >
                {t(($) => $['overview.triggerInfo.loginBinding.badge.capped'], {
                  ns: 'appOverview',
                  actualDays: Math.max(
                    1,
                    Math.floor(binding.actual_cookie_ttl_seconds / SECONDS_PER_DAY),
                  ),
                })}
              </div>
            )}
            {(binding.account_name || binding.account_email) && (
              <div className="system-2xs-regular text-text-quaternary">
                {t(($) => $['overview.triggerInfo.loginBinding.configuredBy'], {
                  ns: 'appOverview',
                  account: binding.account_name ?? '',
                  email: binding.account_email ?? '',
                })}
              </div>
            )}
            {binding.credential_hint && (
              <div className="system-2xs-regular text-text-quaternary">
                {t(($) => $['overview.triggerInfo.loginBinding.credentialHint'], {
                  ns: 'appOverview',
                  hint: binding.credential_hint,
                })}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="flex items-center justify-end gap-2">
        {!binding && (
          <Button
            size="small"
            variant="primary"
            data-testid="action-authorize"
            onClick={() => onAuthorize(row)}
          >
            {t(($) => $['overview.triggerInfo.loginBinding.action.authorize'], {
              ns: 'appOverview',
            })}
          </Button>
        )}
        {binding && reAuthorizePrimary && (
          <Button
            size="small"
            variant="primary"
            data-testid="action-recapture"
            onClick={() => onRecapture(row)}
          >
            {t(($) => $['overview.triggerInfo.loginBinding.action.rebind'], {
              ns: 'appOverview',
            })}
          </Button>
        )}
        {binding && !reAuthorizePrimary && (
          <>
            <Button
              size="small"
              variant="secondary-accent"
              data-testid="action-recapture-secondary"
              onClick={() => onRecapture(row)}
            >
              {t(($) => $['overview.triggerInfo.loginBinding.action.rebind'], {
                ns: 'appOverview',
              })}
            </Button>
            {isActionable && (
              <Button
                size="small"
                variant="secondary"
                data-testid="action-adjust"
                onClick={() => onAdjust(row)}
              >
                {t(($) => $['overview.triggerInfo.loginBinding.action.adjustExpiry'], {
                  ns: 'appOverview',
                })}
              </Button>
            )}
            <Button
              size="small"
              variant="secondary"
              tone="destructive"
              data-testid="action-revoke"
              onClick={() => onRevoke(row)}
            >
              {t(($) => $['overview.triggerInfo.loginBinding.action.revoke'], {
                ns: 'appOverview',
              })}
            </Button>
          </>
        )}
      </div>
    </div>
  )
}
