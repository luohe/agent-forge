/**
 * Bulk-login-binding data layer — v3.5 (app-remote-login-binding, 决策 12).
 *
 * 一键授权按 scope 粒度无 body 调用(`POST .../bulk-authorize/{service-api|triggers}`),
 * `useScopeBulkAuthorize` 是唯一入口。generated `@/service/client` 契约尚未覆盖该路径,
 * 沿用本族模块的 `@/service/base` adapter 先例(与 `offline-login-bindings.ts` 相同),
 * 待 contracts 重新生成后迁移。
 *
 * v2 的 items body 形态 / config GET-PUT hooks / selections 链路已随
 * `components/bulk-login-binding/` 目录在 v3.5 整体删除。
 *
 * Security invariant: payloads never carry plaintext cookies, headers, tokens, or
 * `user_credentials`. The forward path relies on the browser's ambient `Cookie:` header.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- Feature-scoped adapter until the generated console client carries these paths.
import { post } from '@/service/base'
import { offlineLoginBindingEligibilityKey } from '@/service/offline-login-bindings'
import { triggerLoginBindingEligibilityKey } from '@/service/trigger-login-bindings'

const NAME_SPACE = 'bulk-login-binding'

// Wire types — mirrors 05-接口与数据契约/app-bulk-login-binding.md §4.1 / §4.2 and the backend
// encoders (`_serialize_bulk_result`). Additive changes to the backend wire shape must land in
// the contract doc first.

export type BulkAuthorizeScopeType = 'service_api' | 'trigger'

/** scope × tool × domain 的行标识:请求失败明细行共用同一 key 形状。 */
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

/**
 * `olb-` key 远程一键授权的 service-api 端点路由段 (v3.5 决策 1/10)。
 *
 * 与 console 侧批量授权是同一 scope 的两个 surface:这里的版本前缀 `/v1` 由
 * `app.api_base_url` 提供,故路径只拼路由段 — 别再叠加 `/v1`。
 */
export const SCOPE_BULK_AUTHORIZE_PATH: Record<BulkAuthorizeScopeKind, string> = {
  service_api: `/login-bindings/manage/${SCOPE_SLUG.service_api}/bulk-authorize`,
  trigger: `/login-bindings/manage/${SCOPE_SLUG.trigger}/bulk-authorize`,
}

/** 拼远程一键授权完整 URL;`apiBaseUrl` 缺省时留占位符,供样例展示。 */
export const scopeBulkAuthorizeUrl = (
  apiBaseUrl: string | undefined,
  kind: BulkAuthorizeScopeKind,
) => `${(apiBaseUrl || '<api-base-url>').replace(/\/$/, '')}${SCOPE_BULK_AUTHORIZE_PATH[kind]}`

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
