/**
 * Bulk-login-binding data layer (app-bulk-login-binding, M5 service-side).
 *
 * The console surface is REST-shaped but the generated `@/service/client` contract does not yet
 * carry these paths, so we drive `@/service/base` (ky + token refresh + CSRF + structured error
 * toast) directly from this feature-scoped service module. UI components consume the hooks
 * through this module and never import `@/service/base` themselves.
 *
 * v2 (ADR 决策 8/9, contract §12): per-row policy is sourced from each binding row
 * (`BulkAuthorizeItem` — submitted by the authorize modal); the saved config shrinks to the
 * single live field `enabled_remote` (`GET/PUT /apps/<app_id>/login-binding-bulk-config`),
 * edited by a switch inside the authorize modal.
 *
 * On bulk success (including partial failure) we invalidate the two eligibility query
 * prefixes (per-scope views owned by `offline-login-bindings.ts` / `trigger-login-bindings.ts`)
 * but NEVER the config key — bulk authorize does not change the config.
 *
 * Security invariant: payloads never carry plaintext cookies, headers, tokens, or
 * `user_credentials`. The forward path relies on the browser's ambient `Cookie:` header being
 * attached by `@/service/base` (`credentials: 'include'`).
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for bulk-login-binding REST calls until the generated console client exposes these paths.
import { get, post, put } from '@/service/base'
import { offlineLoginBindingEligibilityKey } from '@/service/offline-login-bindings'
import { triggerLoginBindingEligibilityKey } from '@/service/trigger-login-bindings'

const NAME_SPACE = 'bulk-login-binding'

// Wire types — mirrors 05-接口与数据契约/app-bulk-login-binding.md §4.1 / §4.2 and the backend
// encoders (`_serialize_config` / `_serialize_bulk_result`). Additive changes to the backend
// wire shape must land in the contract doc first.

export type BulkLoginBindingPolicy = 'follow_cookie' | 'custom_days'

export type BulkLoginBindingConfig = {
  id: string
  tenant_id: string
  app_id: string
  /** v2 冻结字段:响应保持全字段形状,前端不再消费其下发语义 (contract §12.1 §12.3). */
  default_expires_policy: BulkLoginBindingPolicy
  custom_days: number | null
  enabled: boolean
  /** v2 唯一活字段:远程调用入口开关 (ADR 决策 9)。 */
  enabled_remote: boolean
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

/** v2 payload (contract §12.1): 仅 enabled_remote 单字段, StrictBool 拒绝非 JSON bool。 */
export type BulkLoginBindingConfigPayload = {
  enabled_remote: boolean
}

export type BulkAuthorizeScopeType = 'service_api' | 'trigger'

/** POST bulk-authorize 的行项 (contract §12.2): scope × tool × domain × 行内策略。 */
export type BulkAuthorizeItem = {
  scope_type: BulkAuthorizeScopeType
  scope_id: string
  tool_id: string
  registered_domain: string
  declaration_type: 'forward' | 'exchange'
  user_expires_policy: BulkLoginBindingPolicy
  /** policy=custom_days 时必填 (1..90),否则必须为 null/省略(与后端联合校验同规则)。 */
  custom_days?: number | null
}

/** 行内策略选择 —— bulk 提交行与失败列表重试共用的最小形状。 */
export type BulkAuthorizePolicyChoice = {
  user_expires_policy: BulkLoginBindingPolicy
  custom_days: number | null
}

/** scope × tool × domain 的行标识:授权弹窗提交项与失败明细行共用同一 key 形状。 */
export const bulkRowKey = (row: {
  scope_type: BulkAuthorizeScopeType
  scope_id: string
  tool_id: string
  registered_domain: string
}) => `${row.scope_type}:${row.scope_id}:${row.tool_id}:${row.registered_domain}`

export type BulkAuthorizeFailureReason =
  | 'missing_cookie'
  | 'ssrf_blocked'
  | 'target_rejected'
  | 'target_unreachable'
  | 'internal_error'

export type BulkAuthorizeRowSuccess = {
  scope_type: BulkAuthorizeScopeType
  scope_id: string
  tool_id: string
  tool_title: string
  registered_domain: string
  binding_id: string
  effective_expires_at: number
}

export type BulkAuthorizeRowFailure = {
  scope_type: BulkAuthorizeScopeType
  scope_id: string
  tool_id: string
  tool_title: string
  registered_domain: string
  reason_code: BulkAuthorizeFailureReason | string
  message: string
}

export type BulkAuthorizeResult = {
  summary: {
    total_rows: number
    succeeded: number
    failed: number
    duration_ms: number
  }
  succeeded: BulkAuthorizeRowSuccess[]
  failed: BulkAuthorizeRowFailure[]
}

export const bulkLoginBindingConfigKey = (appId: string) => [`${NAME_SPACE}-config`, appId] as const

export type ParsedBulkLoginBindingError = {
  code?: string
  message?: string
  status?: number
}

/**
 * Reads `code` / `message` out of a thrown `Response` (the shape `@/service/base` rejects
 * with) and also pipes through the HTTP `status` for code-less envelopes (e.g. 403). Returns
 * `null` when the thrown value is not a parsed error envelope.
 */
export const parseBulkLoginBindingError = async (
  error: unknown,
): Promise<ParsedBulkLoginBindingError | null> => {
  if (!error || typeof error !== 'object') return null
  const err = error as { json?: () => Promise<unknown>; status?: number }
  const status = typeof err.status === 'number' ? err.status : undefined
  if (typeof err.json !== 'function') return status !== undefined ? { status } : null
  try {
    const body = (await err.json()) as { code?: string; message?: string }
    return { code: body?.code, message: body?.message, status }
  } catch {
    return status !== undefined ? { status } : null
  }
}

type BulkLoginBindingConfigQueryOptions = {
  enabled?: boolean
}

/**
 * Saved bulk config for one app. A 404 `bulk_config_not_found` (never configured) is a
 * legitimate state, not an error — the query resolves to `null` so the authorize modal
 * renders its remote-channel switch as off. v2 only consumes `enabled_remote`; the frozen
 * fields ride along per contract §12.1 response shape but are not read.
 */
export const useBulkLoginBindingConfig = (
  appId: string | undefined,
  options?: BulkLoginBindingConfigQueryOptions,
) => {
  return useQuery<BulkLoginBindingConfig | null>({
    queryKey: bulkLoginBindingConfigKey(appId ?? ''),
    queryFn: async () => {
      try {
        return await get<BulkLoginBindingConfig>(`/apps/${appId}/login-binding-bulk-config`)
      } catch (error) {
        const parsed = await parseBulkLoginBindingError(error)
        if (parsed?.code === 'bulk_config_not_found') return null
        throw error
      }
    },
    enabled: !!appId && (options?.enabled ?? true),
    staleTime: 5_000,
  })
}

type UpsertConfigArgs = {
  appId: string
  payload: BulkLoginBindingConfigPayload
}

/**
 * Upsert the saved config (v2: the `enabled_remote` switch). Only the config key is
 * invalidated on settlement — the authorize modal's switch reads the same key.
 */
export const useUpsertBulkLoginBindingConfig = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'upsert-config'],
    mutationFn: ({ appId, payload }: UpsertConfigArgs) =>
      put<BulkLoginBindingConfig>(`/apps/${appId}/login-binding-bulk-config`, { body: payload }),
    onSettled: (_data, _error, variables) => {
      queryClient.invalidateQueries({
        queryKey: bulkLoginBindingConfigKey(variables.appId),
      })
    },
  })
}

type BulkAuthorizeArgs = {
  appId: string
  /** v2 (ADR 决策 8): 选中行 × 行内策略;空数组合法 → 200 total_rows=0。 */
  items: BulkAuthorizeItem[]
}

/**
 * v2 (ADR 决策 8): POST `{items}` —— 每行策略由调用方(授权弹窗)在行内选定,后端不再
 * 读取全局配置下发。
 *
 * On success — including a partially failed run — both eligibility prefixes are invalidated
 * (`offline-login-binding-eligibility` + `trigger-login-binding-eligibility`; TRD 前端 §5,
 * 前缀取自真实 query key factory), so every per-scope panel refetches its fresh badges.
 * The config key is deliberately NOT invalidated: the run never changes config.
 *
 * Whole-run failures surface as thrown `Response`s with wire codes `invalid_param` /
 * `invalid_policy` (400) / `forbidden` (403) — the caller maps them to toasts
 * (`bulk_config_missing` / `bulk_disabled` were retired in v2, contract §12.2).
 */
export const useBulkAuthorizeLoginBindings = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'authorize'],
    mutationFn: ({ appId, items }: BulkAuthorizeArgs) =>
      post<BulkAuthorizeResult>(`/apps/${appId}/offline-login-bindings/bulk-authorize`, {
        body: { items },
      }),
    onSuccess: (_result, variables) => {
      queryClient.invalidateQueries({
        queryKey: [offlineLoginBindingEligibilityKey(variables.appId)[0]],
      })
      queryClient.invalidateQueries({
        queryKey: [triggerLoginBindingEligibilityKey(variables.appId, '')[0]],
      })
    },
  })
}
