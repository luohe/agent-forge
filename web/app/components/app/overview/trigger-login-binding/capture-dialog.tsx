'use client'

/**
 * First-authorize -> capture-forward | capture-exchange binding dialog.
 *
 * The form never collects plaintext credentials: forward relies on the browser's ambient
 * `Cookie:` header (decision 5.5); exchange happens entirely on the backend through the
 * previously registered userToken. The only fields the form authors are the user expiry
 * policy tuple (`user_expires_policy`, `custom_days`), gated by the validation rule that
 * mirrors contract §4.2: `custom_days` required iff policy is `custom_days`, otherwise
 * it MUST be `null` (Pydantic `extra='forbid'` rejects the wire shape otherwise).
 *
 * Errors map the backend's stable `code` to the localized copy defined by frontend TRD
 * §capture-dialog §错误处理.
 */
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { toast } from '@langgenius/dify-ui/toast'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import {
  parseTriggerLoginBindingError,
  useCreateTriggerLoginBinding,
  useRecaptureTriggerLoginBinding,
} from '@/service/trigger-login-bindings'
import type {
  TriggerLoginBindingEligibilityRow,
  TriggerLoginBindingUserExpiresPolicy,
} from './types'

type CaptureDialogProps = {
  appId: string
  triggerId: string
  row: TriggerLoginBindingEligibilityRow | null
  open: boolean
  onClose: () => void
}

const MAX_CUSTOM_DAYS = 90

export function CaptureDialog({ appId, triggerId, row, open, onClose }: CaptureDialogProps) {
  const { t } = useTranslation()
  const initialPolicy: TriggerLoginBindingUserExpiresPolicy =
    row?.current_binding?.user_expires_policy ?? 'follow_cookie'
  const initialCustomDays =
    row?.current_binding?.custom_days != null ? String(row.current_binding.custom_days) : ''
  const [policy, setPolicy] = React.useState<TriggerLoginBindingUserExpiresPolicy>(initialPolicy)
  const [customDays, setCustomDays] = React.useState<string>(initialCustomDays)
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null)

  // Reset form when the row/door changes. `useEffect` + `setState` triggers
  // `eslint-react/set-state-in-effect`; we use the React-recommended "reset with key"
  // pattern instead — the parent (`eligibility-list.tsx`) passes
  // `key={row ? row.tool_id + row.registered_domain : 'none'}` so each row gets a fresh
  // component instance and freshly computed initial state.
  const isRecapture = row?.current_binding !== null && row?.current_binding !== undefined

  const { mutateAsync: createBinding, isPending: createPending } = useCreateTriggerLoginBinding()
  const { mutateAsync: recaptureBinding, isPending: recapturePending } =
    useRecaptureTriggerLoginBinding()

  const customDaysNumber = customDays.trim() === '' ? null : Number(customDays)
  const customDaysValid =
    customDaysNumber !== null &&
    Number.isInteger(customDaysNumber) &&
    customDaysNumber >= 1 &&
    customDaysNumber <= MAX_CUSTOM_DAYS

  const canSubmit = React.useMemo(() => {
    if (policy === 'custom_days') return customDaysValid
    // follow_cookie / max_cap: custom_days must be empty (decision 4 + contract §4.2).
    return customDays.trim() === ''
  }, [policy, customDays, customDaysValid])

  const pending = createPending || recapturePending

  const mapErrorCodeToMessage = (
    code: string | undefined,
    opts: { cookieName?: string; detail?: string; message?: string },
  ): string => {
    switch (code) {
      case 'missing_cookie':
        return t(($) => $['overview.triggerInfo.loginBinding.error.missingCookie'], {
          ns: 'appOverview',
          params: { cookieName: opts.cookieName ?? '' },
        })
      case 'target_login_failed':
        return t(($) => $['overview.triggerInfo.loginBinding.error.targetLoginFailed'], {
          ns: 'appOverview',
          params: { message: opts.detail ?? opts.message ?? '' },
        })
      case 'target_login_transport_failed':
        return t(($) => $['overview.triggerInfo.loginBinding.error.transportFailed'], {
          ns: 'appOverview',
        })
      case 'unauthorized':
        return t(($) => $['overview.triggerInfo.loginBinding.error.unauthorized'], {
          ns: 'appOverview',
        })
      case 'already_exists':
        return t(($) => $['overview.triggerInfo.loginBinding.error.conflict'], {
          ns: 'appOverview',
        })
      default:
        return opts.message ?? t(($) => $['api.actionFailed'], { ns: 'common' })
    }
  }

  const handleSubmit = async () => {
    if (!row || !canSubmit) return
    setErrorMessage(null)

    try {
      if (isRecapture && row.current_binding) {
        await recaptureBinding({
          appId,
          triggerId,
          bindingId: row.current_binding.id,
          payload: {
            user_expires_policy: policy,
            custom_days: policy === 'custom_days' ? customDaysNumber : null,
          },
        })
        toast.success(
          t(($) => $['overview.triggerInfo.loginBinding.recapture.success'], {
            ns: 'appOverview',
          }),
        )
      } else {
        await createBinding({
          appId,
          triggerId,
          payload: {
            registered_domain: row.registered_domain,
            tool_id: row.tool_id,
            declaration_type: row.declaration_type,
            user_expires_policy: policy,
            custom_days: policy === 'custom_days' ? customDaysNumber : null,
          },
        })
        toast.success(
          t(($) => $['overview.triggerInfo.loginBinding.capture.success'], {
            ns: 'appOverview',
          }),
        )
      }
      onClose()
    } catch (err) {
      const parsed = await parseTriggerLoginBindingError(err)
      setErrorMessage(
        mapErrorCodeToMessage(parsed?.code, {
          cookieName: parsed?.cookieName,
          detail: parsed?.detail,
          message: parsed?.message,
        }),
      )
    }
  }

  if (!row) return null

  const isForward = row.declaration_type === 'forward'
  const titleKey = isRecapture
    ? 'overview.triggerInfo.loginBinding.dialog.reauthorizeTitle'
    : 'overview.triggerInfo.loginBinding.dialog.authorizeTitle'

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <div className="system-md-semibold text-text-primary">
            {t(($) => $[titleKey as 'overview.triggerInfo.loginBinding.dialog.authorizeTitle'], {
              ns: 'appOverview',
              params: { domain: row.registered_domain },
            })}
          </div>

          <div className="system-xs-regular text-text-tertiary">
            {t(($) => $['overview.triggerInfo.loginBinding.dialog.viaTool'], {
              ns: 'appOverview',
              params: { tool: row.tool_title || row.tool_id, decl: row.declaration_type },
            })}
          </div>

          <div
            className="rounded-md border border-divider-subtle bg-state-accent-hover p-3 system-xs-regular text-text-secondary"
            data-testid="capture-dialog-info"
          >
            {t(($) => $['overview.triggerInfo.loginBinding.dialog.commonInfo'], {
              ns: 'appOverview',
            })}
          </div>

          {isForward && (
            <div
              className="rounded-md border border-text-warning-secondary bg-state-warning-hover p-3 system-xs-regular text-text-warning-secondary"
              data-testid="capture-dialog-forward-warning"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.forwardWarn'], {
                ns: 'appOverview',
              })}
            </div>
          )}

          <div className="flex flex-col gap-2">
            <label className="block text-xs font-medium text-text-tertiary">
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.expiryLabel'], {
                ns: 'appOverview',
              })}
            </label>

            <div className="flex flex-col gap-2">
              <label className="flex items-center gap-2 system-sm-regular text-text-primary">
                <input
                  type="radio"
                  name="expires-policy"
                  value="follow_cookie"
                  checked={policy === 'follow_cookie'}
                  onChange={() => setPolicy('follow_cookie')}
                  data-testid="policy-follow-cookie"
                />
                {t(($) => $['overview.triggerInfo.loginBinding.expiry.followCookie'], {
                  ns: 'appOverview',
                })}
              </label>

              <label className="flex items-center gap-2 system-sm-regular text-text-primary">
                <input
                  type="radio"
                  name="expires-policy"
                  value="custom_days"
                  checked={policy === 'custom_days'}
                  onChange={() => setPolicy('custom_days')}
                  data-testid="policy-custom-days"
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
                    data-testid="custom-days-input"
                    type="number"
                    min={1}
                    max={MAX_CUSTOM_DAYS}
                    disabled={policy !== 'custom_days'}
                  />
                </span>
              </label>

              <label className="flex items-center gap-2 system-sm-regular text-text-primary">
                <input
                  type="radio"
                  name="expires-policy"
                  value="max_cap"
                  checked={policy === 'max_cap'}
                  onChange={() => setPolicy('max_cap')}
                  data-testid="policy-max-cap"
                />
                {t(($) => $['overview.triggerInfo.loginBinding.expiry.maxCap'], {
                  ns: 'appOverview',
                })}
              </label>
            </div>

            {policy === 'custom_days' && !customDaysValid && customDays.trim() !== '' && (
              <span className="system-2xs-regular text-text-destructive" data-testid="custom-days-error">
                {t(($) => $['overview.triggerInfo.loginBinding.expiry.customDaysInvalid'], {
                  ns: 'appOverview',
                  params: { max: MAX_CUSTOM_DAYS },
                })}
              </span>
            )}
          </div>

          {errorMessage && (
            <div
              className="rounded-md border border-state-destructive-border bg-state-destructive-hover p-3 system-xs-regular text-text-destructive"
              data-testid="capture-dialog-error"
            >
              {errorMessage}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose} disabled={pending}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </Button>
            <Button
              variant="primary"
              disabled={!canSubmit || pending}
              onClick={handleSubmit}
              loading={pending}
              data-testid="capture-dialog-submit"
            >
              {t(($) => $['operation.save'], { ns: 'common' })}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
