import type {
  OfflineLoginBindingConfirmPayload,
  OfflineLoginBindingCreatePayload,
  OfflineLoginBindingEligibilityListResponse,
  OfflineLoginBindingEntity,
  OfflineLoginBindingErrorCode,
  OfflineLoginBindingPreviewPayload,
  OfflineLoginBindingPreviewResponse,
  OfflineLoginBindingRecaptureConfirmPayload,
  OfflineLoginBindingRecapturePayload,
  OfflineLoginBindingRevokeResponse,
} from '@/features/agent-v2/agent-detail/access/components/offline-login-binding-modal/types'
/**
 * Offline-login-binding data layer (Service API scope, service-side).
 *
 * The console surface is REST-shaped but the generated `@/service/client` contract does not yet
 * carry these paths, so we drive `@/service/base` (ky + token refresh + CSRF + structured error
 * toast) directly from this feature-scoped service module. UI components consume the hooks
 * through this module and never import `@/service/base` themselves.
 *
 * ALL mutations invalidate `offlineLoginBindingEligibilityKey(appId)` — eligibility is the
 * derived view the UI renders.
 *
 * Security invariant (decision 5.5 + contract §3): payloads never carry plaintext cookies,
 * headers, tokens, or `user_credentials`. The forward path relies on the browser's ambient
 * `Cookie:` header being attached by `@/service/base` (`credentials: 'include'`).
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for offline-login-binding REST calls until the generated console client exposes these paths.
import { del, get, post } from '@/service/base'

const NAME_SPACE = 'offline-login-binding'

export const offlineLoginBindingEligibilityKey = (appId: string) =>
  [`${NAME_SPACE}-eligibility`, appId] as const

type OfflineLoginBindingEligibilityQueryOptions = {
  enabled?: boolean
}

export const useOfflineLoginBindingEligibility = (
  appId: string | undefined,
  options?: OfflineLoginBindingEligibilityQueryOptions,
) => {
  return useQuery<OfflineLoginBindingEligibilityListResponse>({
    queryKey: offlineLoginBindingEligibilityKey(appId ?? ''),
    queryFn: () =>
      get<OfflineLoginBindingEligibilityListResponse>(
        `/apps/${appId}/offline-login-bindings/eligibility`,
      ),
    enabled: !!appId && (options?.enabled ?? true),
    staleTime: 5_000,
  })
}

const useInvalidateEligibility = () => {
  const queryClient = useQueryClient()
  return (appId: string) =>
    queryClient.invalidateQueries({
      queryKey: offlineLoginBindingEligibilityKey(appId),
    })
}

type CreateBindingArgs = {
  appId: string
  payload: OfflineLoginBindingCreatePayload
}

export const useCreateOfflineLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'create'],
    mutationFn: ({ appId, payload }: CreateBindingArgs) =>
      post<OfflineLoginBindingEntity>(`/apps/${appId}/offline-login-bindings`, {
        body: payload,
      }),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId)
    },
  })
}

type PreviewBindingArgs = {
  appId: string
  payload: OfflineLoginBindingPreviewPayload
}

/**
 * Two-step authorization step 1: ask the backend to run the capture immediately and stage
 * the result in Redis (5 min TTL, single use). Returns a `preview_token` and the cookie's
 * natural lifetime so the dialog can render expiry-policy warnings before the user confirms.
 *
 * Does NOT invalidate eligibility on settlement — nothing has been persisted yet.
 */
export const usePreviewOfflineLoginBinding = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'preview'],
    mutationFn: ({ appId, payload }: PreviewBindingArgs) =>
      post<OfflineLoginBindingPreviewResponse>(`/apps/${appId}/offline-login-bindings/preview`, {
        body: payload,
      }),
  })
}

type ConfirmBindingArgs = {
  appId: string
  payload: OfflineLoginBindingConfirmPayload
}

/**
 * Two-step authorization step 2: consume the `preview_token` once, persist the binding
 * to PG, and return the entity (which carries `actual_cookie_ttl_seconds` + `was_capped`
 * so the UI can render the "configured but shorter than requested" toast).
 */
export const useConfirmOfflineLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'confirm'],
    mutationFn: ({ appId, payload }: ConfirmBindingArgs) =>
      post<OfflineLoginBindingEntity>(`/apps/${appId}/offline-login-bindings/confirm`, {
        body: payload,
      }),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId)
    },
  })
}

type RecaptureBindingArgs = {
  appId: string
  bindingId: string
  payload?: OfflineLoginBindingRecapturePayload
}

export const useRecaptureOfflineLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'recapture'],
    mutationFn: ({ appId, bindingId, payload }: RecaptureBindingArgs) =>
      post<OfflineLoginBindingEntity>(
        `/apps/${appId}/offline-login-bindings/${bindingId}/recapture`,
        { body: payload ?? {} },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId)
    },
  })
}

type PreviewRecaptureBindingArgs = {
  appId: string
  bindingId: string
}

/**
 * Two-step recapture step 1: probe the target site (forward cookies / exchange)
 * without writing PG, stash the capture in Redis under a 5-min preview_token,
 * return the real natural TTL so the dialog can render expiry options.
 *
 * Mirrors `usePreviewOfflineLoginBinding` for the create path; the difference is
 * that the backend UPDATEs the same binding row on confirm (recapture semantics)
 * instead of INSERTing a new one.
 */
export const usePreviewRecaptureOfflineLoginBinding = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'recapture-preview'],
    mutationFn: ({ appId, bindingId }: PreviewRecaptureBindingArgs) =>
      post<OfflineLoginBindingPreviewResponse>(
        `/apps/${appId}/offline-login-bindings/${bindingId}/recapture-preview`,
        { body: {} },
      ),
  })
}

type ConfirmRecaptureBindingArgs = {
  appId: string
  bindingId: string
  payload: OfflineLoginBindingRecaptureConfirmPayload
}

/**
 * Two-step recapture step 2: consume the preview_token once, UPDATE the same
 * binding row (binding_id unchanged, wrapped_capture / TTL fields refreshed,
 * revoked_* cleared). Replaces the legacy single-shot `useRecaptureOfflineLoginBinding`.
 */
export const useConfirmRecaptureOfflineLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'recapture-confirm'],
    mutationFn: ({ appId, bindingId, payload }: ConfirmRecaptureBindingArgs) =>
      post<OfflineLoginBindingEntity>(
        `/apps/${appId}/offline-login-bindings/${bindingId}/recapture-confirm`,
        { body: payload },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId)
    },
  })
}

type RevokeBindingArgs = {
  appId: string
  bindingId: string
}

export const useRevokeOfflineLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'revoke'],
    mutationFn: ({ appId, bindingId }: RevokeBindingArgs) =>
      post<OfflineLoginBindingRevokeResponse>(
        `/apps/${appId}/offline-login-bindings/${bindingId}/revoke`,
        { body: {} },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId)
    },
  })
}

export const useDeleteOfflineLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete'],
    mutationFn: ({ appId, bindingId }: RevokeBindingArgs) =>
      del<OfflineLoginBindingRevokeResponse>(`/apps/${appId}/offline-login-bindings/${bindingId}`),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId)
    },
  })
}

export type ParsedOfflineLoginBindingError = {
  code?: OfflineLoginBindingErrorCode | string
  message?: string
  cookieName?: string
  detail?: string
}

type ErrorLike = {
  json?: () => Promise<unknown>
}

/**
 * Reads `code`, `message`, and the optional `cookie_name` / `detail` payload out of a thrown
 * `Response` (the shape `@/service/base` rejects with). Returns `null` when the thrown value
 * is not a parsed error envelope.
 */
export const parseOfflineLoginBindingError = async (
  error: unknown,
): Promise<ParsedOfflineLoginBindingError | null> => {
  if (!error || typeof error !== 'object') return null
  const err = error as ErrorLike
  if (typeof err.json !== 'function') return null
  try {
    const body = (await err.json()) as {
      code?: string
      message?: string
      cookie_name?: string
      detail?: string
    }
    return {
      code: body?.code,
      message: body?.message,
      cookieName: body?.cookie_name,
      detail: body?.detail,
    }
  } catch {
    return null
  }
}
