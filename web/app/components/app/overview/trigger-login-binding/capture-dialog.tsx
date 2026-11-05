'use client'

import type {
  TriggerLoginBindingEligibilityRow,
  TriggerLoginBindingEntity,
  TriggerLoginBindingPreviewResponse,
  TriggerLoginBindingUserExpiresPolicy,
} from './types'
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
  useConfirmRecaptureTriggerLoginBinding,
  useConfirmTriggerLoginBinding,
  usePreviewRecaptureTriggerLoginBinding,
  usePreviewTriggerLoginBinding,
} from '@/service/trigger-login-bindings'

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
type RemainingDuration = { unit: 'days'; value: number } | { unit: 'hours'; value: number }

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
 * Runs the preview mutation once per (row.tool_id, row.registered_domain, row.binding_id)
 * as soon as the dialog opens. State transitions happen **only inside `.then/.catch`/async
 * continuations** so the `set-state-in-effect` rule stays happy — the initial render already
 * treats the state as `loading` via `useState`'s initial value, and the effect never fires
 * a synchronous setState.
 *
 * `kickoffPreview` is the unified caller-supplied entry point: it picks preview for create
 * and preview-recapture for re-authorize, so this hook doesn't need to know which path.
 */
function usePreviewKickoffEffect(args: {
  open: boolean
  row: TriggerLoginBindingEligibilityRow | null
  kickoffPreview: (
    row: TriggerLoginBindingEligibilityRow,
  ) => Promise<TriggerLoginBindingPreviewResponse>
  fallbackErrorCopy: string
  setPreview: React.Dispatch<React.SetStateAction<PreviewState>>
}) {
  const { open, row, kickoffPreview, fallbackErrorCopy, setPreview } = args
  // Keep the latest invocation inputs in a ref so the kickoff effect only subscribes to
  // dialog-relevant primitives (`open`, row identity fields) and re-fires only when those
  // change, not on every render. This avoids double-fetching the preview while satisfying
  // `exhaustive-deps`.
  const latestRef = React.useRef({ row, kickoffPreview, fallbackErrorCopy, setPreview })
  latestRef.current = { row, kickoffPreview, fallbackErrorCopy, setPreview }

  const rowToolId = row?.tool_id
  const rowRegisteredDomain = row?.registered_domain
  const rowBindingId = row?.current_binding?.id

  React.useEffect(() => {
    if (!open || !rowToolId || !rowRegisteredDomain) return
    const currentRow = latestRef.current.row
    if (!currentRow) return
    let cancelled = false
    const { kickoffPreview, fallbackErrorCopy, setPreview } = latestRef.current
    kickoffPreview(currentRow)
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
  }, [open, rowToolId, rowRegisteredDomain, rowBindingId])
}

export function CaptureDialog({ appId, triggerId, row, open, onClose }: CaptureDialogProps) {
  const { t, i18n } = useTranslation()
  const initialPolicy: TriggerLoginBindingUserExpiresPolicy =
    row?.current_binding?.user_expires_policy ?? 'follow_cookie'
  // 只在生效策略是 custom_days 时回填天数 — 存量脏数据 (follow_cookie + custom_days 非空)
  // 不允许在打开弹窗时就把「跟随自然寿命」的保存按钮锁死 (输入框 disabled 时无处清空)。
  const initialCustomDays =
    initialPolicy === 'custom_days' && row?.current_binding?.custom_days != null
      ? String(row.current_binding.custom_days)
      : ''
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

  const { mutateAsync: confirmBinding, isPending: confirmPending } = useConfirmTriggerLoginBinding()
  const { mutateAsync: confirmRecaptureBinding, isPending: confirmRecapturePending } =
    useConfirmRecaptureTriggerLoginBinding()
  const { mutateAsync: previewBinding } = usePreviewTriggerLoginBinding()
  const { mutateAsync: previewRecaptureBinding } = usePreviewRecaptureTriggerLoginBinding()

  // 统一的 preview kickoff — create 走 preview,recapture 走 preview-recapture;
  // 两者返回的 PreviewResponse 同构,后续 UI 不再需要 isRecapture 分支。
  const kickoffPreview = React.useCallback(
    async (targetRow: TriggerLoginBindingEligibilityRow) => {
      if (targetRow.current_binding) {
        return previewRecaptureBinding({
          appId,
          bindingId: targetRow.current_binding.id,
        })
      }
      return previewBinding({
        appId,
        triggerId,
        payload: {
          tool_id: targetRow.tool_id,
          declaration_type: targetRow.declaration_type,
          registered_domain: targetRow.registered_domain,
        },
      })
    },
    [appId, triggerId, previewBinding, previewRecaptureBinding],
  )

  usePreviewKickoffEffect({
    open,
    row,
    kickoffPreview,
    fallbackErrorCopy: t(($) => $['overview.triggerInfo.loginBinding.dialog.previewError'], {
      ns: 'appOverview',
    }),
    setPreview,
  })

  const retryPreview = () => {
    if (!row) return
    setPreview({ state: 'loading' })
    kickoffPreview(row)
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
  // create 和 recapture 都依赖 preview,只有 preview.state === 'ready' 才能判定;
  // 还没拿到数据时 natural_ttl=null 是"未知"而不是"确知没有",不能据此禁用
  // (否则 dialog 一打开就先触发 auto-reset,preview ready 后状态错乱)。
  const isForwardDeclaration = row?.declaration_type === 'forward'
  const previewValueForDisable = preview.state === 'ready' ? preview.value : null
  const naturalTtlForDisable = previewValueForDisable?.cookie_natural_ttl_seconds ?? null
  const followCookieDisabled =
    previewValueForDisable !== null &&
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

  const pending = confirmPending || confirmRecapturePending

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
        entity.user_expires_policy === 'custom_days'
          ? (entity.custom_days ?? actualDays)
          : actualDays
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
    if (preview.state !== 'ready') return
    setErrorMessage(null)

    try {
      if (isRecapture && row.current_binding) {
        const entity = await confirmRecaptureBinding({
          appId,
          triggerId,
          bindingId: row.current_binding.id,
          payload: {
            preview_token: preview.value.preview_token,
            user_expires_policy: policy,
            custom_days: policy === 'custom_days' ? customDaysNumber : null,
          },
        })
        notifySuccess(entity)
      } else {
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
  // 新授权 + 重授权都依赖 preview 接口,不再按 isRecapture 区分:
  // - 新授权: preview 接口在不写库的前提下探测目标站点,返回真实自然寿命 (决策 4 UX 透明化)
  // - 重授权: preview-recapture 返回的同构数据,只是后续 confirm 走 UPDATE 而不是 INSERT
  const previewReady = preview.state === 'ready' ? preview.value : null
  const previewLoading = preview.state === 'loading'
  const previewError = preview.state === 'error' ? preview.message : null

  // ─── cookie 自然寿命 (决策 4 UX 透明化) ───
  const naturalTtlSeconds = previewReady?.cookie_natural_ttl_seconds ?? null
  const naturalExpiresAt = previewReady?.cookie_natural_expires_at ?? null
  const naturalDays =
    naturalTtlSeconds != null ? Math.max(1, Math.floor(naturalTtlSeconds / SECONDS_PER_DAY)) : null
  const naturalDuration =
    naturalTtlSeconds != null ? formatRemainingDuration(naturalTtlSeconds) : null
  const customDaysExceedsNatural =
    naturalTtlSeconds != null &&
    customDaysNumber !== null &&
    Number.isInteger(customDaysNumber) &&
    customDaysNumber > 0 &&
    customDaysNumber * SECONDS_PER_DAY > naturalTtlSeconds

  const submitDisabledReason = (() => {
    if (pending) return 'pending'
    if (!canSubmit) return 'invalid-form'
    if (previewReady === null) return 'preview-loading'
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

          {/* forward 但拿不到自然寿命 (no JWT exp, no default) → 决策 B 退化分支 */}
          {previewReady !== null && isForward && naturalExpiresAt == null && (
            <div
              className="rounded-md border border-divider-subtle bg-components-panel-bg p-3 system-xs-regular text-text-secondary"
              data-testid="capture-dialog-forward-lifetime-unknown"
            >
              {t(($) => $['overview.triggerInfo.loginBinding.dialog.forwardLifetimeUnknown'], {
                ns: 'appOverview',
              })}
            </div>
          )}

          {/* exchange 全是 session cookie → 决策 C 退化分支 */}
          {previewReady !== null && !isForward && previewReady.cookie_is_session === true && (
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
                  onChange={() => {
                    setPolicy('follow_cookie')
                    // follow_cookie 提交时 custom_days 恒为 null; 切单选即清空,
                    // 否则残留值会让 canSubmit 锁死保存按钮 (输入框 disabled 无处清空)。
                    setCustomDays('')
                  }}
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
                      {t(
                        ($) => $['overview.triggerInfo.loginBinding.dialog.followCookieDisabled'],
                        {
                          ns: 'appOverview',
                        },
                      )}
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
              <span
                className="system-2xs-regular text-text-destructive"
                data-testid="custom-days-error"
              >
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
