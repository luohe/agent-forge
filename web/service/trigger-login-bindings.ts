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
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for trigger-login-binding REST calls until the generated console client exposes these paths.
import { del, get, patch, post } from '@/service/base'
import type {
  TriggerLoginBindingCreatePayload,
  TriggerLoginBindingEligibilityListResponse,
  TriggerLoginBindingEntity,
  TriggerLoginBindingErrorCode,
  TriggerLoginBindingRecapturePayload,
  TriggerLoginBindingRevokeResponse,
  TriggerLoginBindingUpdatePayload,
} from '@/app/components/app/overview/trigger-login-binding/types'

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

type UpdateBindingArgs = {
  appId: string
  triggerId: string
  bindingId: string
  payload: TriggerLoginBindingUpdatePayload
}

export const useUpdateTriggerLoginBinding = () => {
  const invalidate = useInvalidateEligibility()
  return useMutation({
    mutationKey: [NAME_SPACE, 'update'],
    mutationFn: ({ appId, bindingId, payload }: UpdateBindingArgs) =>
      patch<TriggerLoginBindingEntity>(
        `/apps/${appId}/trigger-login-bindings/${bindingId}`,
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
      del<TriggerLoginBindingRevokeResponse>(
        `/apps/${appId}/trigger-login-bindings/${bindingId}`,
      ),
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
