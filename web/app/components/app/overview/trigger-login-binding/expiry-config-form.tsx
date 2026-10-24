'use client'

/**
 * Re-shapes an existing binding's user-driven expiry policy (frontend TRD §UI §4).
 *
 * Only renders the policy radio trio plus the optional `custom_days` input — the
 * contract §4.4 PATCH endpoint expects exactly `{ user_expires_policy, custom_days }`,
 * so we never send anything else. Submit is disabled whenever policy and
 * `custom_days` disagree (mirrors server-side validation, prevents useless
 * round-trips).
 */
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { toast } from '@langgenius/dify-ui/toast'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import {
  parseTriggerLoginBindingError,
  useUpdateTriggerLoginBinding,
} from '@/service/trigger-login-bindings'
import type {
  TriggerLoginBindingEligibilityRow,
  TriggerLoginBindingUserExpiresPolicy,
} from './types'

type ExpiryConfigDialogProps = {
  appId: string
  triggerId: string
  row: TriggerLoginBindingEligibilityRow | null
  open: boolean
  onClose: () => void
}

const MAX_CUSTOM_DAYS = 90

export function ExpiryConfigDialog({
  appId,
  triggerId,
  row,
  open,
  onClose,
}: ExpiryConfigDialogProps) {
  const { t } = useTranslation()
  // Reset with `key` from the parent instead of an in-component `useEffect`-based reset —
  // same pattern as `CaptureDialog`, required by `eslint-react/set-state-in-effect`.
  const initialPolicy: TriggerLoginBindingUserExpiresPolicy =
    row?.current_binding?.user_expires_policy ?? 'follow_cookie'
  const initialCustomDays =
    row?.current_binding?.custom_days != null ? String(row.current_binding.custom_days) : ''
  const [policy, setPolicy] = React.useState<TriggerLoginBindingUserExpiresPolicy>(initialPolicy)
  const [customDays, setCustomDays] = React.useState<string>(initialCustomDays)
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null)

  const { mutateAsync: updateBinding, isPending } = useUpdateTriggerLoginBinding()

  const customDaysNumber = customDays.trim() === '' ? null : Number(customDays)
  const customDaysValid =
    customDaysNumber !== null &&
    Number.isInteger(customDaysNumber) &&
    customDaysNumber >= 1 &&
    customDaysNumber <= MAX_CUSTOM_DAYS

  const canSubmit = React.useMemo(() => {
    if (policy === 'custom_days') return customDaysValid
    return customDays.trim() === ''
  }, [policy, customDays, customDaysValid])

  const handleSubmit = async () => {
    if (!row?.current_binding || !canSubmit) return
    setErrorMessage(null)
    try {
      await updateBinding({
        appId,
        triggerId,
        bindingId: row.current_binding.id,
        payload: {
          user_expires_policy: policy,
          custom_days: policy === 'custom_days' ? customDaysNumber : null,
        },
      })
      toast.success(
        t(($) => $['overview.triggerInfo.loginBinding.expiry.updated'], { ns: 'appOverview' }),
      )
      onClose()
    } catch (err) {
      const parsed = await parseTriggerLoginBindingError(err)
      setErrorMessage(
        parsed?.message ??
          t(($) => $['overview.triggerInfo.loginBinding.error.transportFailed'], {
            ns: 'appOverview',
          }),
      )
    }
  }

  if (!row?.current_binding) return null

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <div className="system-md-semibold text-text-primary">
            {t(($) => $['overview.triggerInfo.loginBinding.expiry.title'], { ns: 'appOverview' })}
          </div>
          <div className="system-xs-regular text-text-tertiary">
            {row.registered_domain}
          </div>

          <div className="flex flex-col gap-2">
            <label className="flex items-center gap-2 system-sm-regular text-text-primary">
              <input
                type="radio"
                name="expiry-policy"
                checked={policy === 'follow_cookie'}
                onChange={() => setPolicy('follow_cookie')}
                data-testid="expiry-policy-follow-cookie"
              />
              {t(($) => $['overview.triggerInfo.loginBinding.expiry.followCookie'], {
                ns: 'appOverview',
              })}
            </label>

            <label className="flex items-center gap-2 system-sm-regular text-text-primary">
              <input
                type="radio"
                name="expiry-policy"
                checked={policy === 'custom_days'}
                onChange={() => setPolicy('custom_days')}
                data-testid="expiry-policy-custom-days"
              />
              <span className="flex items-center gap-2">
                {t(($) => $['overview.triggerInfo.loginBinding.expiry.customDays'], {
                  ns: 'appOverview',
                })}
                <Input
                  value={customDays}
                  onChange={(e) => setCustomDays(e.target.value)}
                  placeholder="7"
                  className="w-20"
                  type="number"
                  min={1}
                  max={MAX_CUSTOM_DAYS}
                  disabled={policy !== 'custom_days'}
                  data-testid="expiry-custom-days-input"
                />
              </span>
            </label>

            <label className="flex items-center gap-2 system-sm-regular text-text-primary">
              <input
                type="radio"
                name="expiry-policy"
                checked={policy === 'max_cap'}
                onChange={() => setPolicy('max_cap')}
                data-testid="expiry-policy-max-cap"
              />
              {t(($) => $['overview.triggerInfo.loginBinding.expiry.maxCap'], {
                ns: 'appOverview',
              })}
            </label>
          </div>

          {errorMessage && (
            <div
              className="rounded-md border border-state-destructive-border bg-state-destructive-hover p-3 system-xs-regular text-text-destructive"
              data-testid="expiry-dialog-error"
            >
              {errorMessage}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose} disabled={isPending}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </Button>
            <Button
              variant="primary"
              disabled={!canSubmit || isPending}
              onClick={handleSubmit}
              loading={isPending}
              data-testid="expiry-submit"
            >
              {t(($) => $['operation.save'], { ns: 'common' })}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
