/**
 * 独立模型配置库 console hooks（agent-model-config ADR-9，契约 agent-model-config-api §1-7）。
 *
 * - secret 值绝不过 console 面：DTO 只有 has_api_key / extra_header_keys。
 * - 错误以 Response 机身透出：code 见契约错误表（invalid_model_config / model_config_not_found /
 *   model_config_name_conflict / model_config_in_use / model_endpoint_unsafe /
 *   model_provider_unavailable / invalid_model_type），提取走 extractModelConfigError。
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { del, get, patch, post, put } from './base'

export type ModelConfigEntry = {
  id: string
  name: string
  model_type: string
  litellm_provider: string
  model: string
  api_base: string | null
  has_api_key: boolean
  extra_header_keys: string[]
  default_model_parameters: Record<string, unknown> | null
  model_info: Record<string, unknown> | null
  is_active: boolean
  created_at: number
  updated_at: number
}

export type ModelConfigCreatePayload = {
  name: string
  model_type: ModelConfigModelType
  litellm_provider: string
  model: string
  api_base?: string | null
  api_key: string
  extra_headers?: Record<string, string>
  default_model_parameters?: Record<string, unknown>
  model_info?: Record<string, unknown>
}

export type ModelConfigUpdatePayload = {
  name?: string
  model_type?: ModelConfigModelType
  litellm_provider?: string
  model?: string
  api_base?: string | null
  api_key?: string
  extra_headers?: Record<string, string>
  default_model_parameters?: Record<string, unknown>
  model_info?: Record<string, unknown>
  is_active?: boolean
}

export type ModelConfigErrorBody = {
  code: string
  message: string
  status: number
  references?: Array<Record<string, unknown>>
}

/** 从 request() reject 出的 Response 中解析契约错误本体；非 Response 直接兜底。 */
export const extractModelConfigError = async (error: unknown): Promise<ModelConfigErrorBody> => {
  if (error instanceof Response) {
    try {
      const data = (await error.clone().json()) as ModelConfigErrorBody
      return {
        code: data.code ?? 'unknown',
        message: data.message ?? '',
        status: data.status ?? error.status,
        references: data.references,
      }
    } catch {
      return { code: 'unknown', message: '', status: error.status }
    }
  }
  if (error && typeof error === 'object' && 'code' in error)
    return error as ModelConfigErrorBody
  return { code: 'unknown', message: String(error ?? ''), status: 0 }
}

/**
 * 后端 ModelType 的 6 类值（下划线形态）。注意与旧 ModelTypeEnum
 * 的连字符形态（text-embedding）不同——契约 §1 model_type 校验按后端枚举走。
 */
export type ModelConfigModelType =
  | 'llm'
  | 'text_embedding'
  | 'rerank'
  | 'speech2text'
  | 'tts'
  | 'moderation'

const NAME_SPACE = 'model-configs'
const BASE_URL = '/workspaces/current/model-configs'

export const modelConfigListKey = (modelType?: ModelConfigModelType) => [NAME_SPACE, 'list', modelType ?? 'all']

/**
 * 条目列表（契约 §1，数组直出）。`modelType` 为 6 类 ModelType 值之一，缺省全量。
 */
export const useModelConfigs = (modelType?: ModelConfigModelType, enabled = true) => {
  return useQuery<ModelConfigEntry[]>({
    enabled,
    queryKey: modelConfigListKey(modelType),
    queryFn: () => get<ModelConfigEntry[]>(`${BASE_URL}${modelType ? `?model_type=${modelType}` : ''}`),
  })
}

/** 单条详情（契约 §3）。 */
export const useModelConfig = (configId: string, enabled = true) => {
  return useQuery<ModelConfigEntry>({
    enabled: enabled && !!configId,
    queryKey: [NAME_SPACE, 'detail', configId],
    queryFn: () => get<ModelConfigEntry>(`${BASE_URL}/${configId}`),
  })
}

const listKeyPrefix = [NAME_SPACE]

export const useCreateModelConfig = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: ModelConfigCreatePayload) => post<ModelConfigEntry>(BASE_URL, { body: payload }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: listKeyPrefix }),
  })
}

export const useUpdateModelConfig = (configId: string) => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: ModelConfigUpdatePayload) => put<ModelConfigEntry>(`${BASE_URL}/${configId}`, { body: payload }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: listKeyPrefix }),
  })
}

export const useDeleteModelConfig = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (configId: string) => del<{ result: string }>(`${BASE_URL}/${configId}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: listKeyPrefix }),
  })
}

/** 启停（契约 §7）：active=true → enable，false → disable。 */
export const useToggleModelConfig = (configId: string) => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (active: boolean) =>
      patch<{ result: string }>(`${BASE_URL}/${configId}/${active ? 'enable' : 'disable'}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: listKeyPrefix }),
  })
}

/** 探测（契约 §6）：最小真实调用，失败时 Response 机身带 litellm 错误族摘要。 */
export const useValidateModelConfig = () => {
  return useMutation({
    mutationFn: (configId: string) => post<{ result: string }>(`${BASE_URL}/${configId}/validate`),
  })
}
