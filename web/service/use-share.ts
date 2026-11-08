import type { FormData as HumanInputFormData } from '@/app/(humanInputLayout)/form/[token]/form'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  AppSourceType,
  fetchAppInfo,
  fetchAppMeta,
  fetchAppParams,
  getAppAccessModeByAppCode,
  getHumanInputForm,
  submitHumanInputForm,
} from './share'

const NAME_SPACE = 'webapp'

type ShareQueryOptions = {
  enabled?: boolean
  refetchOnWindowFocus?: boolean
  refetchOnReconnect?: boolean
}

export const shareQueryKeys = {
  appInfo: [NAME_SPACE, 'appInfo'] as const,
  appParams: [NAME_SPACE, 'appParams'] as const,
  appMeta: [NAME_SPACE, 'appMeta'] as const,
  appAccessMode: [NAME_SPACE, 'appAccessMode'] as const,
  humanInputForm: (token: string) => [NAME_SPACE, 'humanInputForm', token] as const,
}

// Structured error for the share bootstrap requests. The raw transport rejects
// HTTP failures with a `Response`, so the queries unwrap the body into a typed
// error carrying the backend `code`/`message`/`status` — letting the share
// layout render the app-offline state instead of leaking the raw HTTP error.
export class ShareRequestError extends Error {
  code: string
  status: number

  constructor(code: string, message: string, status: number) {
    super(message)
    this.name = 'ShareRequestError'
    this.code = code
    this.status = status
  }
}

const parseShareRequestError = async (error: unknown): Promise<never> => {
  if (error instanceof Response) {
    let code = 'unknown'
    let message = error.statusText || 'Request failed'
    try {
      const data = (await error.clone().json()) as { code?: string; message?: string }
      code = data.code ?? code
      message = data.message ?? message
    } catch {
      // Non-JSON error body; keep the status text fallback.
    }
    throw new ShareRequestError(code, message, error.status)
  }
  throw error
}

export const useGetWebAppInfo = () => {
  return useQuery({
    queryKey: shareQueryKeys.appInfo,
    queryFn: async () => {
      try {
        return await fetchAppInfo()
      } catch (error) {
        return parseShareRequestError(error)
      }
    },
  })
}

export const useGetWebAppParams = () => {
  return useQuery({
    queryKey: shareQueryKeys.appParams,
    queryFn: async () => {
      try {
        return await fetchAppParams(AppSourceType.webApp)
      } catch (error) {
        return parseShareRequestError(error)
      }
    },
  })
}

export const useGetWebAppMeta = () => {
  return useQuery({
    queryKey: shareQueryKeys.appMeta,
    queryFn: async () => {
      try {
        return await fetchAppMeta(AppSourceType.webApp)
      } catch (error) {
        return parseShareRequestError(error)
      }
    },
  })
}

// WebApp access mode drives the share-layout login gate: non-public modes force a
// sign-in before the anonymous passport is fetched. Read from the share code —
// stored in react-query only, no persisted cache.
export const useGetWebAppAccessModeByCode = (code: string | null) => {
  return useQuery({
    queryKey: [...shareQueryKeys.appAccessMode, code],
    queryFn: () => getAppAccessModeByAppCode(code!),
    enabled: !!code,
    staleTime: 0,
    gcTime: 0,
  })
}

export class HumanInputFormError extends Error {
  code: string
  status: number

  constructor(code: string, message: string, status: number) {
    super(message)
    this.name = 'HumanInputFormError'
    this.code = code
    this.status = status
  }
}

export const useGetHumanInputForm = (token: string, options: ShareQueryOptions = {}) => {
  const { enabled = true, refetchOnReconnect, refetchOnWindowFocus } = options
  return useQuery<HumanInputFormData, HumanInputFormError>({
    queryKey: shareQueryKeys.humanInputForm(token),
    queryFn: async () => {
      try {
        return await getHumanInputForm(token)
      } catch (error) {
        const response = error as Response
        if (response.status && response.json) {
          const errorData = (await response.json()) as { code: string; message: string }
          throw new HumanInputFormError(errorData.code, errorData.message, response.status)
        }
        throw error
      }
    },
    enabled: enabled && !!token,
    refetchOnReconnect,
    refetchOnWindowFocus,
    retry: false,
  })
}

type SubmitHumanInputFormParams = {
  token: string
  data: {
    inputs: Record<string, unknown>
    action: string
  }
}

export const useSubmitHumanInputForm = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'submit-human-input-form'],
    mutationFn: ({ token, data }: SubmitHumanInputFormParams) => {
      return submitHumanInputForm(token, data)
    },
  })
}
