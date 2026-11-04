/**
 * Bulk-login-binding data layer — v3.5 (app-remote-login-binding, 决策 12).
 *
 * v3.5 形态:一键授权按 scope 粒度无 body 调用(`POST .../bulk-authorize/{service-api|triggers}`),
 * `useScopeBulkAuthorize` 是唯一新增入口。generated `@/service/client` 契约尚未覆盖该路径,
 * 沿用本族模块的 `@/service/base` adapter 先例(与 `offline-login-bindings.ts` 相同),
 * 待 contracts 重新生成后迁移。
 *
 * 以下 v2 导出(items body 形态 / config GET-PUT hooks)仅服务旧的
 * `components/bulk-login-binding/` 聚合卡,随目录删除(Stage C3)一并移除 ——
 * 这些符号均已标 `@deprecated`,新代码禁止消费。
 *
 * Security invariant: payloads never carry plaintext cookies, headers, tokens, or
 * `user_credentials`. The forward path relies on the browser's ambient `Cookie:` header.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- Feature-scoped adapter until the generated console client carries these paths.
import { get, post, put } from '@/service/base'
import { offlineLoginBindingEligibilityKey } from '@/service/offline-login-bindings'
import { triggerLoginBindingEligibilityKey } from '@/service/trigger-login-bindings'

const NAME_SPACE = 'bulk-login-binding'

// Wire types — mirrors 05-接口与数据契约/app-bulk-login-binding.md §4.1 / §4.2 and the backend
// encoders (`_serialize_config` / `_serialize_bulk_result`). Additive changes to the backend
// wire shape must land in the contract doc first.

/** @deprecated v3.5 删除 — 仅服务旧聚合卡(Stage C3 移除) */
export type BulkLoginBindingPolicy = 'follow_cookie' | 'custom_days'

/** @deprecated v3.5 删除 — console config GET/PUT 已随决策 12 下线 */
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

/** @deprecated v3.5 删除 — console config GET/PUT 已随决策 12 下线 */
export type BulkLoginBindingConfigPayload = {
  enabled_remote: boolean
}

export type BulkAuthorizeScopeType = 'service_api' | 'trigger'

/** @deprecated v3.5 删除 — items body 形态下线,行由后端按 scope 展开 */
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

/** @deprecated v3.5 删除 — 行内策略交由行内 binding 状态决策 */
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

// ── v3.5 (决策 12): scope 级一键授权 ─────────────────────────────────────

/** 前端按钮语义的 scope;URL 段与响应行里的 `scope_type` 按此映射。 */
export type BulkAuthorizeScopeKind = 'service_api' | 'trigger'

const SCOPE_SLUG: Record<BulkAuthorizeScopeKind, string> = {
  service_api: 'service-api',
  trigger: 'triggers',
}

export type ScopeBulkAuthorizeArgs = { appId: string; kind: BulkAuthorizeScopeKind }

/**
 * Scope 一键授权(决策 12):无 body,后端按 scope 当前 eligibility 全量展开;
 * 行策略 = 有 binding 沿用、新行 follow_cookie。
 *
 * 成功(含部分失败 200)只失效本 scope 的 eligibility 前缀。
 * 空 scope → 400 `invalid_param`(不走平均失败的 `failed[]` 路径),由调用方 toast。
 */
export const useScopeBulkAuthorize = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'scope-authorize'],
    mutationFn: ({ appId, kind }: ScopeBulkAuthorizeArgs) =>
      post<BulkAuthorizeResult>(
        `/apps/${appId}/offline-login-bindings/bulk-authorize/${SCOPE_SLUG[kind]}`,
      ),
    onSuccess: (_result, { appId, kind }) => {
      queryClient.invalidateQueries({
        queryKey:
          kind === 'service_api'
            ? [offlineLoginBindingEligibilityKey(appId)[0]]
            : [triggerLoginBindingEligibilityKey(appId, '')[0]],
      })
    },
  })
}

/** @deprecated v3.5 删除 — console config GET/PUT 已随决策 12 下线 */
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
/** @deprecated v3.5 删除 — console config GET 已随决策 12 下线 */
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
/** @deprecated v3.5 删除 — console config PUT 已随决策 12 下线 */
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
/** @deprecated v3.5 删除 — items body 形态下线,改用 {@link useScopeBulkAuthorize} */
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
