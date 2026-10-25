'use client'

/**
 * First-authorize → preview → confirm binding dialog (two-step authorization).
 *
 * Step 1 (preview): as soon as the dialog opens, the dialog asks the backend to capture
 * the credentials into Redis (5 min TTL, single-use `preview_token`). Both forward and
 * exchange go through the same endpoint — forward reads the browser's ambient `Cookie:`
 * header without an extra HTTP call, exchange invokes `perform_login_exchange` server-side
 * but does NOT write anything to PG (decision 4 UX 透明化: user must see the real cookie
 * lifetime *before* they pick an expiry policy).
 *
 * Step 2 (confirm): the user picks an expiry policy, the dialog POSTs the `preview_token`
 * plus policy tuple to `/confirm`; backend persists the binding and consumes the token
 * (decision 5.5 + 7 + 8). The response entity includes `actual_cookie_ttl_seconds` +
 * `was_capped` so the UI can render the "configured but shorter than requested" toast.
 *
 * Re-authorize (`row.current_binding !== null`) keeps the legacy single-shot recapture
 * path — the existing binding is the source of truth for prior credentials, and the
 * form's responsibility is to refresh the credentials via a single POST; no preview
 * token is needed.
 *
 * The form never collects plaintext credentials: forward relies on the browser's ambient
 * `Cookie:` header (decision 5.5); exchange runs entirely server-side. The only fields
 * the form authors are the user expiry policy tuple (`user_expires_policy`,
 * `custom_days`), gated by the validation rule that mirrors contract §4.2:
 * `custom_days` required iff policy is `custom_days`, otherwise it MUST be `null`
 * (Pydantic `extra='forbid'` rejects the wire shape otherwise).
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
  useConfirmTriggerLoginBinding,
  usePreviewTriggerLoginBinding,
  useRecaptureTriggerLoginBinding,
} from '@/service/trigger-login-bindings'
import type {
  TriggerLoginBindingEligibilityRow,
  TriggerLoginBindingEntity,
  TriggerLoginBindingPreviewResponse,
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
const SECONDS_PER_DAY = 86_400
const SECONDS_PER_HOUR = 3_600

const formatDate = (epochSeconds: number, locale: string) => {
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

/**
 * Cookie 自然寿命对应的人类可读剩余时长(决策 4 UX 透明化补充):
 * - ≥24h → 整天数(向下取整,1 天起)
 * - <24h → 小时数(1 位小数,避免 0.6 天被前端 floor 后伪造成"剩余 1 天")
 */
type RemainingDuration =
  | { unit: 'days'; value: number }
  | { unit: 'hours'; value: number }

const formatRemainingDuration = (ttlSeconds: number): RemainingDuration => {
  if (ttlSeconds >= SECONDS_PER_DAY) {
    const days = Math.max(1, Math.floor(ttlSeconds / SECONDS_PER_DAY))
    return { unit: 'days', value: days }
  }
  // 不足 24 小时用小时表达,保 1 位小数以避免 15.11h 被 round 成"15"再被解读成"远多于半天"
  const hours = Math.max(0.1, Math.round((ttlSeconds / SECONDS_PER_HOUR) * 10) / 10)
  return { unit: 'hours', value: hours }
}

type PreviewState =
  | { state: 'loading' }
  | { state: 'ready'; value: TriggerLoginBindingPreviewResponse }
  | { state: 'error'; message: string }

/**
 * Runs the preview mutation once per (row.tool_id, row.registered_domain) as soon as the
 * dialog opens. State transitions happen **only inside `.then/.catch`/async continuations**
 * so the `set-state-in-effect` rule stays happy — the initial render already treats the
 * state as `loading` via `useState`'s initial value, and the effect never fires a
 * synchronous setState.
 */
function usePreviewKickoffEffect(args: {
  open: boolean
  isRecapture: boolean
  row: TriggerLoginBindingEligibilityRow | null
  appId: string
  triggerId: string
  previewBinding: (args: {
    appId: string
    triggerId: string
    payload: {
      tool_id: string
      declaration_type: TriggerLoginBindingPreviewResponse['capture_source']
      registered_domain: string
    }
  }) => Promise<TriggerLoginBindingPreviewResponse>
  fallbackErrorCopy: string
  setPreview: React.Dispatch<React.SetStateAction<PreviewState>>
}) {
  const {
    open,
    isRecapture,
    row,
    appId,
    triggerId,
    previewBinding,
    fallbackErrorCopy,
    setPreview,
  } = args
  // Keep the latest invocation inputs in a ref so the kickoff effect only subscribes to
  // dialog-relevant primitives (`open`, `row.tool_id`, `row.registered_domain`,
  // `isRecapture`) and re-fires only when those change, not on every render. This avoids
  // double-fetching the preview while satisfying `exhaustive-deps`.
  const latestRef = React.useRef({
    row,
    appId,
    triggerId,
    previewBinding,
    fallbackErrorCopy,
    setPreview,
  })
  latestRef.current = {
    row,
    appId,
    triggerId,
    previewBinding,
    fallbackErrorCopy,
    setPreview,
  }

  const rowToolId = row?.tool_id
  const rowRegisteredDomain = row?.registered_domain
  const rowDeclarationType = row?.declaration_type

  React.useEffect(() => {
    if (!open || !rowToolId || !rowRegisteredDomain || !rowDeclarationType || isRecapture)
      return
    let cancelled = false
    const { appId, triggerId, previewBinding, fallbackErrorCopy, setPreview } = latestRef.current
    previewBinding({
      appId,
      triggerId,
      payload: {
        tool_id: rowToolId,
        declaration_type: rowDeclarationType,
        registered_domain: rowRegisteredDomain,
      },
    })
      .then((resp) => {
        if (cancelled) return
        setPreview({ state: 'ready', value: resp })
      })
      .catch(async (err) => {
        if (cancelled) return
        const parsed = await parseTriggerLoginBindingError(err)
        setPreview({
          state: 'error',
          message: parsed?.message ?? fallbackErrorCopy,
        })
      })
    return () => {
      cancelled = true
    }
  }, [open, rowToolId, rowRegisteredDomain, rowDeclarationType, isRecapture])
}

export function CaptureDialog({ appId, triggerId, row, open, onClose }: CaptureDialogProps) {
  const { t, i18n } = useTranslation()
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

  // ─── Step-1 preview state (new authorization only) ───
  // Initial `preview.state === 'loading'` so the first render already shows the spinner
  // while the effect kicks off the preview request; the "reset with key" pattern (parent
  // passes a fresh key per row) means this hook only fires once per (tool_id, domain).
  const [preview, setPreview] = React.useState<PreviewState>({ state: 'loading' })

  const { mutateAsync: confirmBinding, isPending: confirmPending } =
    useConfirmTriggerLoginBinding()
  const { mutateAsync: recaptureBinding, isPending: recapturePending } =
    useRecaptureTriggerLoginBinding()
  const { mutateAsync: previewBinding } = usePreviewTriggerLoginBinding()

  usePreviewKickoffEffect({
    open,
    isRecapture,
    row,
    appId,
    triggerId,
    previewBinding,
    fallbackErrorCopy: t(($) => $['overview.triggerInfo.loginBinding.dialog.previewError'], {
      ns: 'appOverview',
    }),
    setPreview,
  })

  const retryPreview = () => {
    if (!row) return
    setPreview({ state: 'loading' })
    previewBinding({
      appId,
      triggerId,
      payload: {
        tool_id: row.tool_id,
        declaration_type: row.declaration_type,
        registered_domain: row.registered_domain,
      },
    })
      .then((resp) => {
        setPreview({ state: 'ready', value: resp })
      })
      .catch(async (err) => {
        const parsed = await parseTriggerLoginBindingError(err)
        setPreview({
          state: 'error',
          message:
            parsed?.message ??
            t(($) => $['overview.triggerInfo.loginBinding.dialog.previewError'], {
              ns: 'appOverview',
            }),
        })
      })
  }

  const customDaysNumber = customDays.trim() === '' ? null : Number(customDays)
  const customDaysValid =
    customDaysNumber !== null &&
    Number.isInteger(customDaysNumber) &&
    customDaysNumber >= 1 &&
    customDaysNumber <= MAX_CUSTOM_DAYS

  // follow_cookie 禁用条件收敛(决策 B + 决策 C):
  // - forward + 无 JWT(natural_ttl=null)→ cookie 自然寿命不可知,follow_cookie 等价于"跟随一个未知量"
  // - exchange + preview cookie_is_session=true → session cookie 无 Expires,自然寿命也不可知
  // - recapture 路径不拿 preview,退化为 natural_ttl=null 判定
  // 新授权路径必须等 preview 结束才能判定 — 还没拿到数据时 natural_ttl=null 是"未知"而不是
  // "确知没有",不能据此禁用 (否则 dialog 一打开就先触发 auto-reset,preview ready 后状态错乱)。
  // 后续 radio / canSubmit / auto-reset effect 都共用这一个 flag。注意 row 可能为 null
  // (dialog 即将关闭时),因此所有访问走可选链;null 时视为"不禁用"。
  const isForwardDeclaration = row?.declaration_type === 'forward'
  const previewValueForDisable = !isRecapture && preview.state === 'ready' ? preview.value : null
  const naturalTtlForDisable = isRecapture
    ? row?.cookie_natural_ttl_seconds ?? null
    : previewValueForDisable?.cookie_natural_ttl_seconds ?? null
  const followCookieDisabled = isRecapture
    ? naturalTtlForDisable === null &&
      // recapture 用 row 数据;forward/exchange 都按"无自然寿命"判定 (决策 C 退化路径)
      row !== null
    : previewValueForDisable !== null &&
      ((isForwardDeclaration && naturalTtlForDisable === null) ||
        (!isForwardDeclaration && previewValueForDisable.cookie_is_session === true))

  // 防御性 auto-reset:如果用户已选 follow_cookie 而条件变成 disabled(例如 dialog
  // 初次打开时 current_binding.user_expires_policy === 'follow_cookie' 但后端返回
  // cookie_is_session=true,或 forward 时浏览器 cookie 没有 JWT exp),把表单拉回
  // custom_days 保持数据一致。UI 已 disabled,此 effect 仅同步两份状态。
  React.useEffect(() => {
    if (followCookieDisabled && policy === 'follow_cookie') {
      // eslint-disable-next-line eslint-react/set-state-in-effect
      setPolicy('custom_days')
    }
  }, [followCookieDisabled, policy])

  const canSubmit = React.useMemo(() => {
    // follow_cookie 被禁用时,无论其他字段如何都不能提交(双保险,radio 本身已 disabled)。
    if (policy === 'follow_cookie' && followCookieDisabled) return false
    if (policy === 'custom_days') return customDaysValid
    // follow_cookie: custom_days must be empty (decision 4 + contract §4.2).
    return customDays.trim() === ''
  }, [policy, customDays, customDaysValid, followCookieDisabled])

  const pending = confirmPending || recapturePending

  const mapErrorCodeToMessage = (
    code: string | undefined,
    opts: { cookieName?: string; detail?: string; message?: string },
  ): string => {
    switch (code) {
      case 'missing_cookie':
        return t(($) => $['overview.triggerInfo.loginBinding.error.missingCookie'], {
          ns: 'appOverview',
          cookieName: opts.cookieName ?? '',
        })
      case 'target_login_failed':
        return t(($) => $['overview.triggerInfo.loginBinding.error.targetLoginFailed'], {
          ns: 'appOverview',
          message: opts.detail ?? opts.message ?? '',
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

  const notifySuccess = (entity: TriggerLoginBindingEntity | undefined) => {
    // was_capped === true → 显示 "被压至 cookie 自然寿命" toast;
    // 否则回退到默认 capture.success / recapture.success 文案。
    if (entity && entity.was_capped && entity.actual_cookie_ttl_seconds != null) {
      const actualDays = Math.max(1, Math.floor(entity.actual_cookie_ttl_seconds / SECONDS_PER_DAY))
      const userDays =
        entity.user_expires_policy === 'custom_days' ? entity.custom_days ?? actualDays : actualDays
      toast.success(
        t(($) => $['overview.triggerInfo.loginBinding.capture.wasCappedToast'], {
          ns: 'appOverview',
          actual: actualDays,
          user: userDays,
        }),
      )
      return
    }
    toast.success(
      isRecapture
        ? t(($) => $['overview.triggerInfo.loginBinding.recapture.success'], {
            ns: 'appOverview',
          })
        : t(($) => $['overview.triggerInfo.loginBinding.capture.success'], {
            ns: 'appOverview',
          }),
    )
  }

  const handleSubmit = async () => {
    if (!row || !canSubmit) return
    setErrorMessage(null)

    try {
      if (isRecapture && row.current_binding) {
        const entity = await recaptureBinding({
          appId,
          triggerId,
          bindingId: row.current_binding.id,
          payload: {
            user_expires_policy: policy,
            custom_days: policy === 'custom_days' ? customDaysNumber : null,
          },
        })
        notifySuccess(entity)
      } else {
        if (preview.state !== 'ready') return
        const entity = await confirmBinding({
          appId,
          triggerId,
          payload: {
            preview_token: preview.value.preview_token,
            user_expires_policy: policy,
            custom_days: policy === 'custom_days' ? customDaysNumber : null,
          },
        })
        notifySuccess(entity)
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

  // Preview FSM 状态展开 — 让 preview-loading / preview-error / ready 三种状态用同一变量表达
  const previewReady = !isRecapture && preview.state === 'ready' ? preview.value : null
  const previewLoading = !isRecapture && preview.state === 'loading'
  const previewError = !isRecapture && preview.state === 'error' ? preview.message : null

  // ─── cookie 自然寿命 (决策 4 UX 透明化) ───
  // 新授权: 由 preview 接口返回 (真实 capture 后服务端算的 item_expires_at);
  // 重授权: 沿用既有 row.cookie_natural_ttl_seconds 字段。
  const naturalTtlSeconds = isRecapture
    ? row.cookie_natural_ttl_seconds
    : previewReady?.cookie_natural_ttl_seconds ?? null
  const naturalExpiresAt = isRecapture
    ? row.cookie_natural_expires_at
    : previewReady?.cookie_natural_expires_at ?? null
  const naturalDays =
    naturalTtlSeconds != null ? Math.max(1, Math.floor(naturalTtlSeconds / SECONDS_PER_DAY)) : null
  const naturalDuration = naturalTtlSeconds != null ? formatRemainingDuration(naturalTtlSeconds) : null
  const customDaysExceedsNatural =
    naturalTtlSeconds != null &&
    customDaysNumber !== null &&
    Number.isInteger(customDaysNumber) &&
    customDaysNumber > 0 &&
    customDaysNumber * SECONDS_PER_DAY > naturalTtlSeconds

  const submitDisabledReason = (() => {
    if (pending) return 'pending'
    if (!canSubmit) return 'invalid-form'
    if (!isRecapture && previewReady === null) return 'preview-loading'
    return null
  })()

  // 把精确时长字符串拼成 {{duration}} 变量,再传给主模板(顶层平铺风格,
  // 见 .claude/rules/web/i18n里的标准写法示例 apikey-info-panel)。
  const naturalDurationLabel =
    naturalDuration === null
      ? null
      : naturalDuration.unit === 'days'
        ? t(($) => $['overview.triggerInfo.loginBinding.lifetime.days'], {
            ns: 'appOverview',
            days: naturalDuration.value,
          })
        : t(($) => $['overview.triggerInfo.loginBinding.lifetime.hours'], {
            ns: 'appOverview',
            hours: naturalDuration.value,
          })

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <div className="system-md-semibold text-text-primary">
            {t(($) => $[titleKey as 'overview.triggerInfo.loginBinding.dialog.authorizeTitle'], {
              ns: 'appOverview',
              domain: row.registered_domain,
            })}
          </div>

          <div className="system-xs-regular text-text-tertiary">
            {t(($) => $['overview.triggerInfo.loginBinding.dialog.viaTool'], {
              ns: 'appOverview',
              tool: row.tool_title || row.tool_id,
              decl: row.declaration_type,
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

          {/* preview 状态条 — 仅新建授权显示 */}
          {previewLoading && (
            <div
              className="rounded-md border border-divider-subtle bg-components-panel-bg p-3 system-xs-regular text-text-secondary"
              data-testid="capture-dialog-preview-loading"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.previewLoading'], {
                ns: 'appOverview',
              })}
            </div>
          )}
          {previewError !== null && (
            <div
              className="flex items-center justify-between gap-2 rounded-md border border-state-destructive-border bg-state-destructive-hover p-3 system-xs-regular text-text-destructive"
              data-testid="capture-dialog-preview-error"
            >
              <span>{previewError}</span>
              <Button size="small" variant="secondary" onClick={retryPreview}>
                {t(($) => $['overview.triggerInfo.loginBinding.dialog.retry'], {
                  ns: 'appOverview',
                })}
              </Button>
            </div>
          )}
          {previewReady !== null && naturalExpiresAt != null && naturalDurationLabel != null && (
            <div
              className="rounded-md border border-divider-subtle bg-components-panel-bg p-3 system-xs-regular text-text-secondary"
              data-testid={
                isForward ? 'capture-dialog-forward-lifetime' : 'capture-dialog-exchange-lifetime'
              }
            >
              {isForward
                ? t(($) => $['overview.triggerInfo.loginBinding.dialog.previewLifetime'], {
                    ns: 'appOverview',
                    duration: naturalDurationLabel,
                    date: formatDate(naturalExpiresAt, i18n.language),
                  })
                : t(($) => $['overview.triggerInfo.loginBinding.dialog.exchangeLifetimeGot'], {
                    ns: 'appOverview',
                    duration: naturalDurationLabel,
                    date: formatDate(naturalExpiresAt, i18n.language),
                  })}
            </div>
          )}

          {/* recapture 路径的 lifetime 提示保持原状 (决策 4 UX 透明化, 已有 binding) */}
          {isRecapture && isForward && naturalExpiresAt != null && naturalDurationLabel != null && (
            <div
              className="rounded-md border border-divider-subtle bg-components-panel-bg p-3 system-xs-regular text-text-secondary"
              data-testid="capture-dialog-forward-lifetime"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.forwardNaturalLifetime'], {
                ns: 'appOverview',
                duration: naturalDurationLabel,
                date: formatDate(naturalExpiresAt, i18n.language),
              })}
            </div>
          )}

          {isRecapture && isForward && naturalExpiresAt == null && (
            <div
              className="rounded-md border border-divider-subtle bg-components-panel-bg p-3 system-xs-regular text-text-secondary"
              data-testid="capture-dialog-forward-lifetime-unknown"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.forwardLifetimeUnknown'], {
                ns: 'appOverview',
              })}
            </div>
          )}

          {isRecapture && !isForward && (
            <div
              className="rounded-md border border-divider-subtle bg-components-panel-bg p-3 system-xs-regular text-text-secondary"
              data-testid="capture-dialog-exchange-hint"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.exchangeLifetimeHint'], {
                ns: 'appOverview',
              })}
            </div>
          )}

          {isForward && (
            <div
              className="rounded-md border border-text-warning-secondary bg-state-warning-hover p-3 system-xs-regular text-text-warning-secondary"
              data-testid="capture-dialog-forward-warning"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.forwardWarn'], {
                ns: 'appOverview',
                domain: row.registered_domain,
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
              <label
                className={
                  followCookieDisabled
                    ? 'flex cursor-not-allowed items-center gap-2 system-sm-regular text-text-primary opacity-50'
                    : 'flex items-center gap-2 system-sm-regular text-text-primary'
                }
              >
                <input
                  type="radio"
                  name="expires-policy"
                  value="follow_cookie"
                  checked={policy === 'follow_cookie'}
                  onChange={() => setPolicy('follow_cookie')}
                  disabled={followCookieDisabled}
                  data-testid="policy-follow-cookie"
                />
                <span>
                  {t(($) => $['overview.triggerInfo.loginBinding.expiry.followCookie'], {
                    ns: 'appOverview',
                  })}
                  {isForward && !followCookieDisabled && naturalDuration != null && (
                    <span className="text-text-tertiary">
                      {' '}
                      (
                      {naturalDuration.unit === 'days'
                        ? t(($) => $['overview.triggerInfo.loginBinding.badge.remainingDays'], {
                            ns: 'appOverview',
                            days: naturalDuration.value,
                          })
                        : t(($) => $['overview.triggerInfo.loginBinding.badge.remainingHours'], {
                            ns: 'appOverview',
                            hours: naturalDuration.value,
                          })}
                      )
                    </span>
                  )}
                  {followCookieDisabled && (
                    <span
                      className="text-text-warning-secondary"
                      data-testid="follow-cookie-disabled-hint"
                    >
                      {' '}
                      (
                      {t(($) => $['overview.triggerInfo.loginBinding.dialog.followCookieDisabled'], {
                        ns: 'appOverview',
                      })}
                      )
                    </span>
                  )}
                </span>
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
            </div>

            {policy === 'custom_days' && !customDaysValid && customDays.trim() !== '' && (
              <span className="system-2xs-regular text-text-destructive" data-testid="custom-days-error">
                {t(($) => $['overview.triggerInfo.loginBinding.expiry.customDaysInvalid'], {
                  ns: 'appOverview',
                  max: MAX_CUSTOM_DAYS,
                })}
              </span>
            )}

            {policy === 'custom_days' && customDaysExceedsNatural && naturalDays != null && (
              <span
                className="system-2xs-regular text-text-destructive"
                data-testid="custom-days-exceeds-natural"
              >
                {t(($) => $['overview.triggerInfo.loginBinding.expiry.exceedsNaturalLifetime'], {
                  ns: 'appOverview',
                  naturalDays,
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
              disabled={submitDisabledReason !== null}
              onClick={handleSubmit}
              loading={pending || previewLoading}
              data-testid="capture-dialog-submit"
              data-disabled-reason={submitDisabledReason ?? undefined}
            >
              {t(($) => $['operation.save'], { ns: 'common' })}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
