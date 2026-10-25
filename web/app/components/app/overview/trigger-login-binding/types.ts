// Wire contract types for the trigger-login-binding console surface.
//
// Shape mirrors `docs/action/需求开发/05-接口与数据契约/trigger-login-binding.md` §4.2 / §4.3 / §4.5
// and the frontend TRD `trigger-login-binding-frontend.md` §契约对齐. The console surface does
// not yet expose a generated contract via `@/service/client`, so these are the canonical
// client-side types until the schema is published into `@dify/contracts`. NEVER extend them
// with additional credential fields — `wrapped_capture` and `user_credentials` are
// non-negotiable exclusions (decision 5.5 + contract §7.1).

export type TriggerLoginBindingDeclarationType = 'forward' | 'exchange'

export type TriggerLoginBindingUserExpiresPolicy = 'follow_cookie' | 'custom_days'

export type TriggerLoginBindingStatus = 'active' | 'revoked' | 'expired'

export type TriggerLoginBindingRevokedReason =
  | 'manual'
  | 'logout'
  | 'account_inactive'
  | 'policy_shrink'
  | 'cap_floor'

export type TriggerLoginBindingEntity = {
  id: string
  tenant_id: string
  app_id: string
  trigger_id: string
  account_id: string
  account_name: string | null
  account_email: string | null
  registered_domain: string
  capture_source: TriggerLoginBindingDeclarationType
  credential_hint: string
  item_expires_at: number
  user_expires_policy: TriggerLoginBindingUserExpiresPolicy
  custom_days: number | null
  effective_expires_at: number
  /** cookie 自身的自然寿命(`item_expires_at - created_at`),秒;决策 4 UX 透明化用 */
  actual_cookie_ttl_seconds: number | null
  /** 用户配的天数是否被三层 min 压到(决策 4);仅 custom_days 可能为 true */
  was_capped: boolean
  status: TriggerLoginBindingStatus
  revoked_at: string | null
  revoked_reason: TriggerLoginBindingRevokedReason | null
  last_used_at: string | null
  created_at: string
  updated_at: string
}

export type TriggerLoginBindingEligibilityRow = {
  tool_id: string
  tool_title: string
  tool_index: number
  registered_domain: string
  declaration_type: TriggerLoginBindingDeclarationType
  cookie_name: string | null
  /** forward 类型且当前请求带该 cookie 时返回 JWT exp / fallback ttl 推出的秒数;否则 null */
  cookie_natural_ttl_seconds: number | null
  /** 同上,自然寿命到期 epoch 秒;否则 null */
  cookie_natural_expires_at: number | null
  current_binding: TriggerLoginBindingEntity | null
}

export type TriggerLoginBindingEligibilityListResponse = {
  data: TriggerLoginBindingEligibilityRow[]
  total: number
}

export type TriggerLoginBindingCreatePayload = {
  registered_domain: string
  tool_id: string
  declaration_type: TriggerLoginBindingDeclarationType
  user_expires_policy: TriggerLoginBindingUserExpiresPolicy
  custom_days?: number | null
}

export type TriggerLoginBindingPreviewPayload = {
  tool_id: string
  declaration_type: TriggerLoginBindingDeclarationType
  registered_domain: string
}

export type TriggerLoginBindingPreviewResponse = {
  preview_token: string
  capture_source: TriggerLoginBindingDeclarationType
  registered_domain: string
  /**
   * 仅 recapture-preview 返回 — 标识这次 preview 是为哪条 binding 签发的,
   * confirm 时同样要带上以便 controller 与 URL 路径双重匹配。
   */
  binding_id?: string
  cookie_natural_ttl_seconds: number | null
  cookie_natural_expires_at: number | null
  /**
   * 后端在 exchange 时探测到 session cookie(无 Expires / Max-Age)时置 true;
   * 此时 `cookie_natural_ttl_seconds` 不可信,前端禁用 follow_cookie(决策 C)。
   * forward / not-applicable 时为 null 或 false。
   */
  cookie_is_session?: boolean | null
  items_summary: { kind: string; name: string }[]
}

export type TriggerLoginBindingConfirmPayload = {
  preview_token: string
  user_expires_policy: TriggerLoginBindingUserExpiresPolicy
  custom_days?: number | null
}

export type TriggerLoginBindingRecapturePayload = {
  user_expires_policy?: TriggerLoginBindingUserExpiresPolicy
  custom_days?: number | null
}

/**
 * 两步重授权 (recapture-preview → recapture-confirm) 第 2 步 payload。
 * 与 TriggerLoginBindingConfirmPayload 同形,但走 recapture-confirm 路径;
 * service 端 UPDATE 同行而不是 INSERT 新行 (决策: recapture 保持 UPDATE 语义)。
 */
export type TriggerLoginBindingRecaptureConfirmPayload = {
  preview_token: string
  user_expires_policy: TriggerLoginBindingUserExpiresPolicy
  custom_days?: number | null
}

export type TriggerLoginBindingUpdatePayload = {
  user_expires_policy: TriggerLoginBindingUserExpiresPolicy
  custom_days?: number | null
}

export type TriggerLoginBindingRevokeResponse = {
  id: string
  status: TriggerLoginBindingStatus
  revoked_at: string
  revoked_reason: TriggerLoginBindingRevokedReason
}

// Stable machine-readable error codes emitted by the console surface. The UI maps
// them to localized strings — never retry on the raw `message`, only the `code`.
export type TriggerLoginBindingErrorCode =
  | 'missing_cookie'
  | 'target_login_failed'
  | 'target_login_transport_failed'
  | 'unauthorized'
  | 'already_exists'
  | 'invalid_input'
  | 'no_user_token'
  | 'not_found'
  | 'forbidden'
  | 'provider_invoke_error'

export type TriggerLoginBindingErrorBody = {
  code: TriggerLoginBindingErrorCode | string
  message: string
  status: number
  cookie_name?: string
  detail?: string
}
