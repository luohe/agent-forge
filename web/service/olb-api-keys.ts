/**
 * olb-(offline_login_binding 管理用)API key 数据层 (app-remote-login-binding v3.5, 决策 1/10).
 *
 * Console surface is REST-shaped but the generated `@/service/client` contract does not yet
 * carry the `type`/`name` create payload or the `type` list field, so we drive `@/service/base`
 * (ky + token refresh + CSRF + structured error toast) directly, following the same
 * feature-adapter precedent as `offline-login-bindings.ts`(待 contracts 重新生成后迁移
 * 到 generated consoleQuery;届时 `OlbApiKeyItem` 与 `ApiKeyItem` 对齐)。
 *
 * 与 `app-` key 共用同一个 resource 端点(`/apps/{app_id}/api-keys`),按 `type` 分区:
 *
 * - list: `GET ?type=offline_login_binding`,后端按 type 精确过滤(API Key 弹窗默认只 app-);
 * - create: POST body `{ type, name? }`,后端按 type 定前缀(`olb-`)/ 上限(2 把)/ 默认命名;
 * - delete: `/apps/<id>/api-keys/<key_id>` DELETE (同一端点同时覆盖 app-/olb-)。
 *
 * Security invariant: 完整 token 只在 create 响应里出现一次。组件展示后不得写入
 * localStorage / 长期 query cache —— 展示态留在调用方局部 state。
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- Generated consoleQuery lacks the v3 type/name payload surface; this adapter is the public boundary for olb- key REST calls until the contract is regenerated.
import { del, get, post } from '@/service/base'

export const OLB_API_KEY_TYPE = 'offline_login_binding'

/** 决策 10:每 App 最多 2 把(老 key 在跑 + 新 key 轮换上线)。 */
export const OLB_API_KEY_LIMIT = 2

/** Wire item — 与后端 `ApiKeyItem` 对齐(v3 list/create/delete 共用模型)。 */
export type OlbApiKeyItem = {
  id: string
  /** list 响应里 olb- token 已被 mask(决策 10);create 响应里是完整 token(仅此一次)。 */
  token: string
  type: string
  name: string | null
  last_used_at: number | null
  created_at: number | null
}

type OlbApiKeysListResponse = { data: OlbApiKeyItem[] }

const NAME_SPACE = 'olb-api-keys'

export const olbApiKeysQueryKey = (appId: string) => [NAME_SPACE, 'list', appId] as const

/** 当前 App 的 olb- key 列表(后端按 `?type=` 过滤,前端再兜一层 type 检查)。 */
export const useOlbApiKeys = (appId: string | undefined) => {
  return useQuery<OlbApiKeyItem[]>({
    queryKey: olbApiKeysQueryKey(appId ?? ''),
    queryFn: async () => {
      const response = await get<OlbApiKeysListResponse>(
        `/apps/${appId}/api-keys?type=${OLB_API_KEY_TYPE}`,
      )
      return response.data.filter((key) => key.type === OLB_API_KEY_TYPE)
    },
    enabled: Boolean(appId),
    staleTime: 5_000,
  })
}

type CreateOlbApiKeyArgs = { appId: string; name?: string }

/**
 * 颁发 olb- key。成功返回含**完整 token** 的 key 对象(仅此一次)。
 * `name` 空串按“未命名”处理(后端自动命名)。
 */
export const useCreateOlbApiKey = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'create'],
    mutationFn: ({ appId, name }: CreateOlbApiKeyArgs) => {
      const trimmed = name?.trim()
      return post<OlbApiKeyItem>(`/apps/${appId}/api-keys`, {
        body: { type: OLB_API_KEY_TYPE, ...(trimmed ? { name: trimmed } : {}) },
      })
    },
    onSettled: (_data, _error, { appId }) => {
      queryClient.invalidateQueries({ queryKey: olbApiKeysQueryKey(appId) })
    },
  })
}

type DeleteOlbApiKeyArgs = { appId: string; apiKeyId: string }

/** 删除 olb- key;删除后远程通路立即失效(ApiToken cache 同步 invalid)。 */
export const useDeleteOlbApiKey = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete'],
    mutationFn: ({ appId, apiKeyId }: DeleteOlbApiKeyArgs) =>
      del(`/apps/${appId}/api-keys/${apiKeyId}`),
    onSettled: (_data, _error, { appId }) => {
      queryClient.invalidateQueries({ queryKey: olbApiKeysQueryKey(appId) })
    },
  })
}

export type OlbApiKeyError = { code?: string; message?: string }

/**
 * 从 `@/service/base` 抛出的 `Response` 里取 wire `code` / `message`(如 400
 * `max_keys_exceeded`、400 `invalid_param`)。非 Response 错误返回 `null`。
 */
export const parseOlbApiKeyError = async (error: unknown): Promise<OlbApiKeyError | null> => {
  if (!(error instanceof Response)) return null
  try {
    const body = (await error.clone().json()) as { code?: unknown; message?: unknown }
    return {
      code: typeof body?.code === 'string' ? body.code : undefined,
      message: typeof body?.message === 'string' ? body.message : undefined,
    }
  } catch {
    return {}
  }
}
