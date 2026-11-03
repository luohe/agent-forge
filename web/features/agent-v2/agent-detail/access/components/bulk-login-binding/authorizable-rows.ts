'use client'

import type { BulkAuthorizeRowSettings } from './settings-store'
import type {
  BulkAuthorizePolicyChoice,
  BulkAuthorizeScopeType,
  BulkLoginBindingPolicy,
} from '@/service/bulk-login-binding'
import { useOfflineLoginBindingEligibility } from '@/service/offline-login-bindings'
import { useTriggerLoginBindingEligibilityMany } from '@/service/trigger-login-bindings'
import { useAppTriggers } from '@/service/use-tools'

/**
 * 行级可授权单元 (scope × tool × registered_domain) 的取数与草稿解析 (v2.2 抽出共享:
 * 设置弹窗与主按钮直接执行消费同一份 rows / draft 规则,保证两处行为一致)。
 *
 * 取数复用既有 eligibility query key:弹窗 `enabled=open` 懒加载,主按钮 `enabled=true`
 * 跟随 access 页面板共用缓存(不引入额外请求)。
 */

export const MIN_CUSTOM_DAYS = 1
export const MAX_CUSTOM_DAYS = 90
export const DEFAULT_CUSTOM_DAYS = 30

/** 行内可授权单元 (scope × tool × registered_domain),两类 eligibility 行归一后的形状。 */
export type AuthorizableRow = {
  scope_type: BulkAuthorizeScopeType
  scope_id: string
  /** trigger 行的展示标题;service_api 恒 undefined。 */
  scopeTitle: string | undefined
  tool_id: string
  tool_title: string
  registered_domain: string
  declaration_type: 'forward' | 'exchange'
  cookie_natural_ttl_seconds: number | null
  currentBinding: BulkAuthorizePolicyChoice | null
}

/**
 * follow_cookie 置灰 ⇔ 「forward 且浏览器侧无法解析 Cookie 自然寿命」。
 * exchange 行乐观放开 (v2.1): 寿命只能在捕获时确定 —— 目标站给出 Expires 就用真值,
 * 未给出时后端按 1 天降级 (custom_days 行则以用户天数兜底),捕获失败不会让行失败。
 * 选中 follow_cookie 的 exchange 行以行内 caption 告知该降级语义。
 */
export const canFollowCookie = (row: AuthorizableRow): boolean =>
  row.declaration_type === 'exchange' || row.cookie_natural_ttl_seconds != null

/** 聚合 service_api + 全部 trigger 的 eligibility。service_api 行在前,trigger 行按 useAppTriggers 顺序。 */
export function useAuthorizableRows(appId: string, options: { enabled: boolean }) {
  const { enabled } = options
  const serviceEligibility = useOfflineLoginBindingEligibility(appId, { enabled })
  const triggersQuery = useAppTriggers(appId, { enabled })
  const triggers = triggersQuery.data?.data ?? []
  const triggerEligibilities = useTriggerLoginBindingEligibilityMany(
    appId,
    triggers.map((trigger) => trigger.id),
    { enabled },
  )
  const ready =
    serviceEligibility.data !== undefined &&
    triggersQuery.data !== undefined &&
    triggerEligibilities.every((query) => query.data !== undefined)
  const loadFailed =
    serviceEligibility.isError ||
    triggersQuery.isError ||
    triggerEligibilities.some((query) => query.isError)

  const rows: AuthorizableRow[] = ready
    ? [
        ...(serviceEligibility.data?.data ?? []).map((row) => ({
          scope_type: 'service_api' as const,
          scope_id: appId,
          scopeTitle: undefined,
          tool_id: row.tool_id,
          tool_title: row.tool_title,
          registered_domain: row.registered_domain,
          declaration_type: row.declaration_type,
          cookie_natural_ttl_seconds: row.cookie_natural_ttl_seconds,
          currentBinding: row.current_binding
            ? {
                user_expires_policy: row.current_binding.user_expires_policy,
                custom_days: row.current_binding.custom_days,
              }
            : null,
        })),
        ...triggers.flatMap((trigger, index) =>
          (triggerEligibilities[index]?.data?.data ?? []).map((row) => ({
            scope_type: 'trigger' as const,
            scope_id: trigger.id,
            scopeTitle: trigger.title,
            tool_id: row.tool_id,
            tool_title: row.tool_title,
            registered_domain: row.registered_domain,
            declaration_type: row.declaration_type,
            cookie_natural_ttl_seconds: row.cookie_natural_ttl_seconds,
            currentBinding: row.current_binding
              ? {
                  user_expires_policy: row.current_binding.user_expires_policy,
                  custom_days: row.current_binding.custom_days,
                }
              : null,
          })),
        ),
      ]
    : []

  return { rows, ready, loadFailed }
}

export type RowDraft = {
  selected: boolean
  policy: BulkLoginBindingPolicy
  customDays: number | null
}

/**
 * 初始值回源行 current_binding (TRD §8.2);follow_cookie 不可选时在初始化阶段收敛为
 * custom_days —— 与 capture-dialog 的防御性 auto-reset 等价,只是这里的可选性由静态
 * 行数据决定(不做逐行 preview),无需运行期 effect。
 */
export function initialDraft(row: AuthorizableRow): RowDraft {
  const bindingDays =
    row.currentBinding?.user_expires_policy === 'custom_days'
      ? row.currentBinding.custom_days
      : null
  if (!canFollowCookie(row)) {
    return { selected: true, policy: 'custom_days', customDays: bindingDays ?? DEFAULT_CUSTOM_DAYS }
  }
  const policy = row.currentBinding?.user_expires_policy ?? 'follow_cookie'
  return {
    selected: true,
    policy,
    customDays: policy === 'custom_days' ? (bindingDays ?? DEFAULT_CUSTOM_DAYS) : null,
  }
}

/**
 * 行静态草稿与已保存行级设置 (v2.2 localStorage) 的合并规则,被设置弹窗的表单初始化与
 * 主按钮直接执行共用:
 *
 * - 有保存值时,selected / policy / customDays 一律以保存值为准(上次点击时用户对
 *   current_binding 的显式编辑也是权威意图,不应被 binding 回改默默覆盖);
 * - follow_cookie 在保存后变成不可选(如浏览器侧失去自然寿命)→ 收敛 custom_days;
 * - custom_days 无可用天数时回退默认值;follow_cookie 恒 customDays=null。
 */
export function resolveRowDraft(
  row: AuthorizableRow,
  saved: BulkAuthorizeRowSettings | undefined,
): RowDraft {
  const base = initialDraft(row)
  if (!saved) return base
  const policy =
    saved.policy === 'follow_cookie' && !canFollowCookie(row) ? 'custom_days' : saved.policy
  let customDays: number | null = null
  if (policy === 'custom_days')
    customDays = saved.customDays ?? base.customDays ?? DEFAULT_CUSTOM_DAYS
  return { selected: saved.selected, policy, customDays }
}

export const isValidDays = (days: number | null): boolean =>
  days != null && Number.isInteger(days) && days >= MIN_CUSTOM_DAYS && days <= MAX_CUSTOM_DAYS

/** 把行集合成 v2 授权 items 的公共收敛点(弹窗提交与按钮直发共用,scope 一致性靠它收敛)。 */
export function rowItemsOf(selected: ReadonlyArray<{ row: AuthorizableRow; draft: RowDraft }>) {
  return selected.map(({ row, draft }) => ({
    scope_type: row.scope_type,
    scope_id: row.scope_id,
    tool_id: row.tool_id,
    registered_domain: row.registered_domain,
    declaration_type: row.declaration_type,
    user_expires_policy: draft.policy,
    custom_days: draft.policy === 'custom_days' ? draft.customDays : null,
  }))
}

export const draftedRowsFor = (
  rows: ReadonlyArray<AuthorizableRow>,
  settingsFor: (row: AuthorizableRow) => BulkAuthorizeRowSettings | undefined,
): ReadonlyArray<{ row: AuthorizableRow; draft: RowDraft }> =>
  rows.map((row) => ({ row, draft: resolveRowDraft(row, settingsFor(row)) }))
