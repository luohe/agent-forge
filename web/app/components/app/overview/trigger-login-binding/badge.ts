/**
 * Pure badge-classification logic for the trigger-login-binding eligibility rows.
 *
 * Thresholds from TRD §UI §2 (decision 5):
 *   status=revoked            → gray  "已撤销"
 *   status=expired            → red   "已过期"
 *   remaining <= 0            → red   "已过期"
 *   remaining <= 3 hours      → orange"紧急"
 *   remaining <= 24 hours     → yellow"即将过期"
 *   remaining > 24 hours      → green "正常"
 *
 * `now` is always UTC epoch seconds (`Date.now()/1000`) so the boundary is timezone-safe.
 */
import type { TriggerLoginBindingEntity } from './types'

export type BadgeTone = 'green' | 'yellow' | 'orange' | 'red' | 'gray'

export type BindingBadgeState = {
  tone: BadgeTone
  key: 'normal' | 'aboutToExpire' | 'urgent' | 'expired' | 'revoked'
}

const SECONDS_PER_HOUR = 3_600
const URGENT_THRESHOLD_SECONDS = 3 * SECONDS_PER_HOUR
const ABOUT_TO_EXPIRE_THRESHOLD_SECONDS = 24 * SECONDS_PER_HOUR

const utcNowSeconds = () => Math.floor(Date.now() / 1000)

/**
 * 「仍有效」的授权 = 未撤销、未过期、且剩余时间 > 0。
 * 计数类 UI (如按入口管理的 N/N 已授权) 必须用它,与徽标分类同一语义,避免
 * revoked/expired binding 仍被 current_binding 非空判定计入「已授权」。
 */
export const isLoginBindingUsable = (binding: TriggerLoginBindingEntity): boolean => {
  if (binding.status === 'revoked' || binding.status === 'expired') return false
  return binding.effective_expires_at > utcNowSeconds()
}

export const resolveBindingBadge = (binding: TriggerLoginBindingEntity): BindingBadgeState => {
  if (binding.status === 'revoked') return { tone: 'gray', key: 'revoked' }
  if (binding.status === 'expired') return { tone: 'red', key: 'expired' }

  const remaining = binding.effective_expires_at - utcNowSeconds()
  if (remaining <= 0) return { tone: 'red', key: 'expired' }
  if (remaining <= URGENT_THRESHOLD_SECONDS) return { tone: 'orange', key: 'urgent' }
  if (remaining <= ABOUT_TO_EXPIRE_THRESHOLD_SECONDS)
    return { tone: 'yellow', key: 'aboutToExpire' }
  return { tone: 'green', key: 'normal' }
}

export const BADGE_TONE_CLASS: Record<BadgeTone, string> = {
  green:
    'border-components-badge-status-light-success-halo bg-state-success-hover text-text-success',
  yellow:
    'border-components-badge-status-light-warning-halo bg-state-warning-hover text-text-warning',
  orange: 'border-text-warning-secondary bg-state-warning-active text-text-warning-secondary',
  red: 'border-components-badge-status-light-error-halo bg-state-destructive-hover text-text-destructive',
  gray: 'border-divider-subtle bg-text-quaternary/10 text-text-tertiary',
}
