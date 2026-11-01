/**
 * 前端防御:Service API 管理面只消费 `scope_type === 'service_api'` 的绑定。
 *
 * 后端已在查询层按 `_SCOPE = service_api` 过滤(controller 决策 1),这里是渲染前
 * 的最后一道防线——拿到 scope 不符的 `current_binding` 时,把该行降级为「未授权」
 * 槽位继续渲染,而不是整条丢弃,让用户可以直接重新授权覆盖。历史脏数据未带
 * `scope_type` 键时按 service_api 处理(不过滤),交由后端数据语义兜底。
 */
import type { OfflineLoginBindingEligibilityRow } from './types'

export const normalizeServiceApiScopeRows = (
  rows: OfflineLoginBindingEligibilityRow[],
): OfflineLoginBindingEligibilityRow[] => {
  return rows.map((row) => {
    const binding = row.current_binding
    if (binding === null) return row
    const scopeType: unknown = binding.scope_type
    if (scopeType !== 'service_api' && scopeType !== undefined) {
      return { ...row, current_binding: null }
    }
    return row
  })
}
