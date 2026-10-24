// Wire contract types for the trigger-login-binding console surface.
//
// Shape mirrors `docs/action/需求开发/05-接口与数据契约/trigger-login-binding.md` §4.2 / §4.3 / §4.5
// and the frontend TRD `trigger-login-binding-frontend.md` §契约对齐. The console surface does
// not yet expose a generated contract via `@/service/client`, so these are the canonical
// client-side types until the schema is published into `@dify/contracts`. NEVER extend them
// with additional credential fields — `wrapped_capture` and `user_credentials` are
// non-negotiable exclusions (decision 5.5 + contract §7.1).

export type TriggerLoginBindingDeclarationType = 'forward' | 'exchange'

export type TriggerLoginBindingUserExpiresPolicy = 'follow_cookie' | 'custom_days' | 'max_cap'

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

export type TriggerLoginBindingRecapturePayload = {
  user_expires_policy?: TriggerLoginBindingUserExpiresPolicy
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
