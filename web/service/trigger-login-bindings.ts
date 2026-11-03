import type {
  TriggerLoginBindingConfirmPayload,
  TriggerLoginBindingCreatePayload,
  TriggerLoginBindingEligibilityListResponse,
  TriggerLoginBindingEntity,
  TriggerLoginBindingErrorCode,
  TriggerLoginBindingPreviewPayload,
  TriggerLoginBindingPreviewResponse,
  TriggerLoginBindingRecaptureConfirmPayload,
  TriggerLoginBindingRecapturePayload,
  TriggerLoginBindingRevokeResponse,
} from '@/app/components/app/overview/trigger-login-binding/types'
/**
 * Trigger-login-binding data layer (service-side).
 *
 * The console surface is REST-shaped but the generated `@/service/client` contract does not yet
 * carry these paths, so we drive `@/service/base` (ky + token refresh + CSRF + structured error
 * toast) directly from this feature-scoped service module. UI components consume the hooks
 * through this module and never import `@/service/base` themselves.
 *
 * ALL mutations invalidate `triggerLoginBindingEligibilityKey(appId, triggerId)` — eligibility
 * is the derived view the UI renders. We never invalidate `useAppTriggers` here: bindings do
 * not change the trigger row itself.
 *
 * Security invariant (decision 5.5 + contract §3): payloads never carry plaintext cookies,
 * headers, tokens, or `user_credentials`. The forward path relies on the browser's ambient
 * `Cookie:` header being attached by `@/service/base` (`credentials: 'include'`).
 */
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for trigger-login-binding REST calls until the generated console client exposes these paths.
import { del, get, post } from '@/service/base'

const NAME_SPACE = 'trigger-login-binding'

export const triggerLoginBindingEligibilityKey = (appId: string, triggerId: string) =>
  [`${NAME_SPACE}-eligibility`, appId, triggerId] as const

type TriggerLoginBindingEligibilityQueryOptions = {
  enabled?: boolean
}

export const useTriggerLoginBindingEligibility = (
  appId: string | undefined,
  triggerId: string | undefined,
  options?: TriggerLoginBindingEligibilityQueryOptions,
) => {
  return useQuery<TriggerLoginBindingEligibilityListResponse>({
    queryKey: triggerLoginBindingEligibilityKey(appId ?? '', triggerId ?? ''),
    queryFn: () =>
      get<TriggerLoginBindingEligibilityListResponse>(
        `/apps/${appId}/triggers/${triggerId}/login-binding-eligibility`,
      ),
    enabled: !!appId && !!triggerId && (options?.enabled ?? true),
    staleTime: 5_000,
  })
}

/**
 * Batch variant for the bulk-authorize modal (app-bulk-login-binding v2): fetches the
 * eligibility of every trigger in parallel. Reuses the same query keys as
 * `useTriggerLoginBindingEligibility`, so warm panel caches satisfy this query and bulk
 * invalidation refetches both.
 */
export const useTriggerLoginBindingEligibilityMany = (
  appId: string | undefined,
  triggerIds: string[],
  options?: TriggerLoginBindingEligibilityQueryOptions,
) => {
  return useQueries({
    queries: triggerIds.map((triggerId) => ({
      queryKey: triggerLoginBindingEligibilityKey(appId ?? '', triggerId),
      queryFn: () =>
        get<TriggerLoginBindingEligibilityListResponse>(
          `/apps/${appId}/triggers/${triggerId}/login-binding-eligibility`,
        ),
      enabled: !!appId && (options?.enabled ?? true),
      staleTime: 5_000,
    })),
  })
}

const useInvalidateEligibility = () => {
  const queryClient = useQueryClient()
  return (appId: string, triggerId: string) =>
    queryClient.invalidateQueries({
      queryKey: triggerLoginBindingEligibilityKey(appId, triggerId),
    })
}

type CreateBindingArgs = {
  appId: string
  triggerId: string
  payload: TriggerLoginBindingCreatePayload
}

export const useCreateTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'create'],
    mutationFn: ({ appId, triggerId, payload }: CreateBindingArgs) =>
      post<TriggerLoginBindingEntity>(`/apps/${appId}/triggers/${triggerId}/login-bindings`, {
        body: payload,
      }),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId, variables.triggerId)
    },
  })
}

type PreviewBindingArgs = {
  appId: string
  triggerId: string
  payload: TriggerLoginBindingPreviewPayload
}

/**
 * Two-step authorization step 1: ask the backend to run the capture immediately and stage
 * the result in Redis (5 min TTL, single use). Returns a `preview_token` and the cookie's
 * natural lifetime so the dialog can render expiry-policy warnings before the user confirms.
 *
 * Does NOT invalidate eligibility on settlement — nothing has been persisted yet.
 */
export const usePreviewTriggerLoginBinding = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'preview'],
    mutationFn: ({ appId, triggerId, payload }: PreviewBindingArgs) =>
      post<TriggerLoginBindingPreviewResponse>(
        `/apps/${appId}/triggers/${triggerId}/login-bindings/preview`,
        { body: payload },
      ),
  })
}

type ConfirmBindingArgs = {
  appId: string
  triggerId: string
  payload: TriggerLoginBindingConfirmPayload
}

/**
 * Two-step authorization step 2: consume the `preview_token` once, persist the binding
 * to PG, and return the entity (which carries `actual_cookie_ttl_seconds` + `was_capped`
 * so the UI can render the "configured but shorter than requested" toast).
 */
export const useConfirmTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'confirm'],
    mutationFn: ({ appId, triggerId, payload }: ConfirmBindingArgs) =>
      post<TriggerLoginBindingEntity>(
        `/apps/${appId}/triggers/${triggerId}/login-bindings/confirm`,
        { body: payload },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId, variables.triggerId)
    },
  })
}

type RecaptureBindingArgs = {
  appId: string
  triggerId: string
  bindingId: string
  payload?: TriggerLoginBindingRecapturePayload
}

export const useRecaptureTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'recapture'],
    mutationFn: ({ appId, bindingId, payload }: RecaptureBindingArgs) =>
      post<TriggerLoginBindingEntity>(
        `/apps/${appId}/trigger-login-bindings/${bindingId}/recapture`,
        { body: payload ?? {} },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId, variables.triggerId)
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
 * Mirrors `usePreviewTriggerLoginBinding` for the create path; the difference is
 * that the backend UPDATEs the same binding row on confirm (recapture semantics)
 * instead of INSERTing a new one.
 */
export const usePreviewRecaptureTriggerLoginBinding = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'recapture-preview'],
    mutationFn: ({ appId, bindingId }: PreviewRecaptureBindingArgs) =>
      post<TriggerLoginBindingPreviewResponse>(
        `/apps/${appId}/trigger-login-bindings/${bindingId}/recapture-preview`,
        { body: {} },
      ),
  })
}

type ConfirmRecaptureBindingArgs = {
  appId: string
  triggerId: string
  bindingId: string
  payload: TriggerLoginBindingRecaptureConfirmPayload
}

/**
 * Two-step recapture step 2: consume the preview_token once, UPDATE the same
 * binding row (binding_id unchanged, wrapped_capture / TTL fields refreshed,
 * revoked_* cleared). Replaces the legacy single-shot `useRecaptureTriggerLoginBinding`.
 */
export const useConfirmRecaptureTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'recapture-confirm'],
    mutationFn: ({ appId, bindingId, payload }: ConfirmRecaptureBindingArgs) =>
      post<TriggerLoginBindingEntity>(
        `/apps/${appId}/trigger-login-bindings/${bindingId}/recapture-confirm`,
        { body: payload },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId, variables.triggerId)
    },
  })
}

type RevokeBindingArgs = {
  appId: string
  triggerId: string
  bindingId: string
}

export const useRevokeTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'revoke'],
    mutationFn: ({ appId, bindingId }: RevokeBindingArgs) =>
      post<TriggerLoginBindingRevokeResponse>(
        `/apps/${appId}/trigger-login-bindings/${bindingId}/revoke`,
        { body: {} },
      ),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId, variables.triggerId)
    },
  })
}

export const useDeleteTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete'],
    mutationFn: ({ appId, bindingId }: RevokeBindingArgs) =>
      del<TriggerLoginBindingRevokeResponse>(`/apps/${appId}/trigger-login-bindings/${bindingId}`),
    onSettled: (_data, _error, variables) => {
      invalidate(variables.appId, variables.triggerId)
    },
  })
}

export type ParsedTriggerLoginBindingError = {
  code?: TriggerLoginBindingErrorCode | string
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
export const parseTriggerLoginBindingError = async (
  error: unknown,
): Promise<ParsedTriggerLoginBindingError | null> => {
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
