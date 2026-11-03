/**
 * Bulk-login-binding data layer (app-bulk-login-binding, M5 service-side).
 *
 * The console surface is REST-shaped but the generated `@/service/client` contract does not yet
 * carry these paths, so we drive `@/service/base` (ky + token refresh + CSRF + structured error
 * toast) directly from this feature-scoped service module. UI components consume the hooks
 * through this module and never import `@/service/base` themselves.
 *
 * Config is separated from the action (ADR 决策 4 / 6): the gear icon manages the saved config
 * (`GET/PUT /apps/<app_id>/login-binding-bulk-config`); the main button is a pure trigger
 * (`POST /apps/<app_id>/offline-login-bindings/bulk-authorize`, empty body — the backend
 * applies the saved config).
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
  default_expires_policy: BulkLoginBindingPolicy
  custom_days: number | null
  enabled: boolean
  /** 一期只读展示,不开放 remote 渠道配置 (ADR 决策 7). */
  enabled_remote: boolean
  updated_by: string
  created_at: string | null
  updated_at: string | null
}

export type BulkLoginBindingConfigPayload = {
  default_expires_policy: BulkLoginBindingPolicy
  /** policy=custom_days 时必填 (1..90),否则必须为 null/省略(与后端 Pydantic 校验同规则). */
  custom_days?: number | null
}

export type BulkAuthorizeScopeType = 'service_api' | 'trigger'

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
 * legitimate state, not an error — the query resolves to `null` so the config modal renders
 * the blank default form and the button tooltip shows the "unconfigured" hint.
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
 * Upsert the saved config. Only the config key is invalidated on settlement — the button's
 * tooltip reads the same key, so it refreshes automatically after a save.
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
}

/**
 * Pure trigger (ADR 决策 4/6): POST with an empty body; the backend applies the saved config.
 *
 * On success — including a partially failed run — both eligibility prefixes are invalidated
 * (`offline-login-binding-eligibility` + `trigger-login-binding-eligibility`; TRD 前端 §5,
 * 前缀取自真实 query key factory), so every per-scope panel refetches its fresh badges.
 * The config key is deliberately NOT invalidated: the run never changes config.
 *
 * Whole-run failures surface as thrown `Response`s with wire codes `bulk_config_missing`
 * (404) / `bulk_disabled` (400) / `forbidden` (403) — the button maps them to toasts.
 */
export const useBulkAuthorizeLoginBindings = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'authorize'],
    mutationFn: ({ appId }: BulkAuthorizeArgs) =>
      post<BulkAuthorizeResult>(`/apps/${appId}/offline-login-bindings/bulk-authorize`, {
        body: {},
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
