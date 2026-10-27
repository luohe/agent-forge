import type { QueryKey, UseQueryOptions } from '@tanstack/react-query'
import type {
  Collection,
  CollectionProviderType,
  MCPServerDetail,
  Tool,
} from '@/app/components/tools/types'
import type {
  RAGRecommendedPlugins,
  ToolWithProvider,
} from '@/app/components/workflow-shared/types'
import type { AppIconType } from '@/types/app'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CollectionType } from '@/app/components/tools/types'
import { del, get, post, put } from './base'
import { useInvalid } from './use-base'

const NAME_SPACE = 'tools'

const useAllToolProvidersKey = [NAME_SPACE, 'allToolProviders']
export const useAllToolProviders = (enabled = true) => {
  return useQuery<Collection[]>({
    queryKey: useAllToolProvidersKey,
    queryFn: () => get<Collection[]>('/workspaces/current/tool-providers'),
    enabled,
  })
}

export const useInvalidateAllToolProviders = () => {
  return useInvalid(useAllToolProvidersKey)
}

const useAllBuiltInToolsKey = [NAME_SPACE, 'builtIn']
export const useAllBuiltInTools = (enabled = true) => {
  return useQuery<ToolWithProvider[]>({
    queryKey: useAllBuiltInToolsKey,
    queryFn: () => get<ToolWithProvider[]>('/workspaces/current/tools/builtin'),
    enabled,
  })
}

export const useInvalidateAllBuiltInTools = () => {
  return useInvalid(useAllBuiltInToolsKey)
}

const useAllCustomToolsKey = [NAME_SPACE, 'customTools']
export const useAllCustomTools = (enabled = true) => {
  return useQuery<ToolWithProvider[]>({
    queryKey: useAllCustomToolsKey,
    queryFn: () => get<ToolWithProvider[]>('/workspaces/current/tools/api'),
    enabled,
  })
}

export const useInvalidateAllCustomTools = () => {
  return useInvalid(useAllCustomToolsKey)
}

const useAllWorkflowToolsKey = [NAME_SPACE, 'workflowTools']
export const useAllWorkflowTools = (enabled = true) => {
  return useQuery<ToolWithProvider[]>({
    queryKey: useAllWorkflowToolsKey,
    queryFn: () => get<ToolWithProvider[]>('/workspaces/current/tools/workflow'),
    enabled,
  })
}

export const useInvalidateAllWorkflowTools = () => {
  return useInvalid(useAllWorkflowToolsKey)
}

const useAllMCPToolsKey = [NAME_SPACE, 'MCPTools']
export const useAllMCPTools = (enabled = true) => {
  return useQuery<ToolWithProvider[]>({
    queryKey: useAllMCPToolsKey,
    queryFn: () => get<ToolWithProvider[]>('/workspaces/current/tools/mcp'),
    enabled,
  })
}

export const useInvalidateAllMCPTools = () => {
  return useInvalid(useAllMCPToolsKey)
}

const useInvalidToolsKeyMap: Partial<Record<CollectionProviderType, QueryKey>> = {
  [CollectionType.builtIn]: useAllBuiltInToolsKey,
  [CollectionType.custom]: useAllCustomToolsKey,
  [CollectionType.workflow]: useAllWorkflowToolsKey,
  [CollectionType.mcp]: useAllMCPToolsKey,
}
export const useInvalidToolsByType = (type?: CollectionProviderType) => {
  const queryKey = type ? useInvalidToolsKeyMap[type] : undefined
  return useInvalid(queryKey)
}

export const useCreateMCP = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'create-mcp'],
    mutationFn: (payload: {
      name: string
      server_url: string
      icon_type: AppIconType
      icon: string
      icon_background?: string | null
      server_identifier: string
      authentication?: {
        client_id?: string
        client_secret?: string
      }
      timeout?: number
      sse_read_timeout?: number
      headers?: Record<string, string>
      identity_mode?: 'off' | 'idp_token'
    }) => {
      return post<ToolWithProvider>('workspaces/current/tool-provider/mcp', {
        body: {
          ...payload,
        },
      })
    },
  })
}

export const useUpdateMCP = ({ onSuccess }: { onSuccess?: () => void }) => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'update-mcp'],
    mutationFn: (payload: {
      name: string
      server_url: string
      icon_type: AppIconType
      icon: string
      icon_background?: string | null
      provider_id: string
      server_identifier: string
      authentication?: {
        client_id?: string
        client_secret?: string
      }
      timeout?: number
      sse_read_timeout?: number
      headers?: Record<string, string>
      identity_mode?: 'off' | 'idp_token'
    }) => {
      return put('workspaces/current/tool-provider/mcp', {
        body: {
          ...payload,
        },
      })
    },
    onSuccess,
  })
}

export const useDeleteMCP = ({ onSuccess }: { onSuccess?: () => void }) => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete-mcp'],
    mutationFn: (id: string) => {
      return del('/workspaces/current/tool-provider/mcp', {
        body: {
          provider_id: id,
        },
      })
    },
    onSuccess,
  })
}

export const useAuthorizeMCP = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'authorize-mcp'],
    mutationFn: (payload: { provider_id: string }) => {
      return post<{ result?: string; authorization_url?: string }>(
        '/workspaces/current/tool-provider/mcp/auth',
        {
          body: payload,
        },
      )
    },
  })
}

export const useMCPTools = (providerID: string) => {
  return useQuery({
    enabled: !!providerID,
    queryKey: [NAME_SPACE, 'get-MCP-provider-tool', providerID],
    queryFn: () =>
      get<{ tools: Tool[] }>(`/workspaces/current/tool-provider/mcp/tools/${providerID}`),
  })
}
export const useInvalidateMCPTools = () => {
  const queryClient = useQueryClient()
  return (providerID: string) => {
    queryClient.invalidateQueries({
      queryKey: [NAME_SPACE, 'get-MCP-provider-tool', providerID],
    })
  }
}

export const useUpdateMCPTools = () => {
  return useMutation({
    mutationFn: (providerID: string) =>
      get<{ tools: Tool[] }>(`/workspaces/current/tool-provider/mcp/update/${providerID}`),
  })
}

export const useMCPServerDetail = (appID: string, enabled = true) => {
  return useQuery<MCPServerDetail>({
    queryKey: [NAME_SPACE, 'MCPServerDetail', appID],
    queryFn: () => get<MCPServerDetail>(`/apps/${appID}/server`),
    enabled,
  })
}

export const useInvalidateMCPServerDetail = () => {
  const queryClient = useQueryClient()
  return (appID: string) => {
    queryClient.invalidateQueries({
      queryKey: [NAME_SPACE, 'MCPServerDetail', appID],
    })
  }
}

export const useCreateMCPServer = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'create-mcp-server'],
    mutationFn: (payload: {
      appID: string
      description?: string
      parameters?: Record<string, string>
    }) => {
      const { appID, ...rest } = payload
      return post(`apps/${appID}/server`, {
        body: {
          ...rest,
        },
      })
    },
  })
}

export const useUpdateMCPServer = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'update-mcp-server'],
    mutationFn: (payload: {
      appID: string
      id: string
      description?: string
      status?: string
      parameters?: Record<string, string>
    }) => {
      const { appID, ...rest } = payload
      return put(`apps/${appID}/server`, {
        body: {
          ...rest,
        },
      })
    },
  })
}

export const useRefreshMCPServerCode = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'refresh-mcp-server-code'],
    mutationFn: (appID: string) => {
      return get<MCPServerDetail>(`apps/${appID}/server/refresh`)
    },
  })
}

export const useBuiltinTools = (providerName: string) => {
  return useQuery({
    enabled: !!providerName,
    queryKey: [NAME_SPACE, 'builtin-provider-tools', providerName],
    queryFn: () => get<Tool[]>(`/workspaces/current/tool-provider/builtin/${providerName}/tools`),
  })
}

const useRAGRecommendedPluginListKey = [NAME_SPACE, 'rag-recommended-plugins']

export const useRAGRecommendedPlugins = (type: 'tool' | 'datasource' | 'all' = 'all') => {
  return useQuery<RAGRecommendedPlugins>({
    queryKey: [...useRAGRecommendedPluginListKey, type],
    queryFn: () =>
      get<RAGRecommendedPlugins>('/rag/pipelines/recommended-plugins', {
        params: {
          type,
        },
      }),
  })
}

export const useInvalidateRAGRecommendedPlugins = () => {
  const queryClient = useQueryClient()
  return (type: 'tool' | 'datasource' | 'all' = 'all') => {
    queryClient.invalidateQueries({
      queryKey: [...useRAGRecommendedPluginListKey, type],
    })
  }
}

// trigger-session-continuity P1: 会话策略 patch。字段缺席=不改(PATCH);
// 显式 null=清空/归位默认("none" 亦归位默认 mode)。
export type ConversationStrategyPatch = {
  conversation_key_mode?: 'none' | 'trigger' | 'extract' | null
  conversation_key_extractor?: {
    sources: Array<{
      type: 'body' | 'header' | 'query'
      path?: string
      name?: string
    }>
    fallback?: 'none' | 'trigger' | 'new_session'
    template?: string
  } | null
  continuity_window_seconds?: number | null
}

// App Triggers API hooks
export type AppTrigger = {
  id: string
  trigger_type: 'trigger-webhook' | 'trigger-schedule' | 'trigger-plugin'
  title: string
  provider_name: string | null
  status: 'enabled' | 'disabled' | 'unauthorized' | 'rate_limited'
  created_at: number | null
  updated_at: number | null
  // owning source row id (schedule plan / webhook / plugin trigger)
  source_id?: string | null
  // webhook source fields
  webhook_url?: string | null
  webhook_debug_url?: string | null
  // schedule source fields
  cron_expression?: string | null
  timezone?: string | null
  mode?: 'cron' | 'visual' | null
  frequency?: 'hourly' | 'daily' | 'weekly' | 'monthly' | null
  visual_config?: {
    on_minute?: number
    time?: string
    weekdays?: string[]
    monthly_days?: (number | 'last')[]
  } | null
  next_run_at?: number | null
  // trigger prompt (webhook + schedule + plugin)
  prompt?: string | null
  // plugin trigger single-event scope (null/absent = listen to all events)
  event_name?: string | null
  // trigger-session-continuity P1: 会话策略(backend None=默认值)
  conversation_key_mode?: 'none' | 'trigger' | 'extract' | null
  conversation_key_extractor?: ConversationStrategyPatch['conversation_key_extractor']
  continuity_window_seconds?: number | null
}

export const useAppTriggers = (
  appId: string | undefined,
  options?: Omit<UseQueryOptions<{ data: AppTrigger[] }>, 'queryKey' | 'queryFn'>,
) => {
  return useQuery<{ data: AppTrigger[] }>({
    queryKey: [NAME_SPACE, 'app-triggers', appId],
    queryFn: () => get<{ data: AppTrigger[] }>(`/apps/${appId}/triggers`),
    enabled: !!appId,
    ...options, // Merge additional options while maintaining backward compatibility
  })
}

export const useInvalidateAppTriggers = () => {
  const queryClient = useQueryClient()
  return (appId: string) => {
    queryClient.invalidateQueries({
      queryKey: [NAME_SPACE, 'app-triggers', appId],
    })
  }
}

export const useUpdateTriggerStatus = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'update-trigger-status'],
    mutationFn: (payload: { appId: string; triggerId: string; enableTrigger: boolean }) => {
      const { appId, triggerId, enableTrigger } = payload
      return post<AppTrigger>(`/apps/${appId}/trigger-enable`, {
        body: {
          trigger_id: triggerId,
          enable_trigger: enableTrigger,
        },
      })
    },
  })
}

export const useCreateSchedule = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'create-schedule'],
    mutationFn: (payload: {
      appId: string
      title?: string
      mode?: 'cron' | 'visual'
      cronExpression?: string
      timezone?: string
      frequency?: 'hourly' | 'daily' | 'weekly' | 'monthly'
      visualConfig?: {
        on_minute?: number
        time?: string
        weekdays?: string[]
        monthly_days?: (number | 'last')[]
      }
      prompt?: string
    }) => {
      const { appId, title, mode, cronExpression, timezone, frequency, visualConfig, prompt } =
        payload
      return post<AppTrigger>(`/apps/${appId}/triggers/schedule`, {
        body: {
          title,
          mode,
          cron_expression: cronExpression,
          timezone,
          frequency,
          visual_config: visualConfig,
          prompt,
        },
      })
    },
  })
}

export const useUpdateSchedule = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'update-schedule'],
    mutationFn: (payload: {
      appId: string
      scheduleId: string
      title?: string
      mode?: 'cron' | 'visual'
      cronExpression?: string
      timezone?: string
      frequency?: 'hourly' | 'daily' | 'weekly' | 'monthly'
      visualConfig?: {
        on_minute?: number
        time?: string
        weekdays?: string[]
        monthly_days?: (number | 'last')[]
      }
      prompt?: string
      conversationStrategy?: ConversationStrategyPatch
    }) => {
      const {
        appId,
        scheduleId,
        title,
        mode,
        cronExpression,
        timezone,
        frequency,
        visualConfig,
        prompt,
        conversationStrategy,
      } = payload
      return put<AppTrigger>(`/apps/${appId}/triggers/schedule/${scheduleId}`, {
        body: {
          title,
          mode,
          cron_expression: cronExpression,
          timezone,
          frequency,
          visual_config: visualConfig,
          prompt,
          ...(conversationStrategy ?? {}),
        },
      })
    },
  })
}

export const useDeleteSchedule = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete-schedule'],
    mutationFn: (payload: { appId: string; scheduleId: string }) => {
      const { appId, scheduleId } = payload
      return del<void>(`/apps/${appId}/triggers/schedule/${scheduleId}`)
    },
  })
}

export const useCreateWebhook = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'create-webhook'],
    mutationFn: (payload: { appId: string; title?: string; prompt?: string }) => {
      const { appId, title, prompt } = payload
      return post<AppTrigger>(`/apps/${appId}/triggers/webhook`, {
        body: {
          title,
          prompt,
        },
      })
    },
  })
}

export const useUpdateWebhook = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'update-webhook'],
    mutationFn: (payload: {
      appId: string
      webhookId: string
      title?: string
      prompt?: string
      conversationStrategy?: ConversationStrategyPatch
    }) => {
      const { appId, webhookId, title, prompt, conversationStrategy } = payload
      return put<AppTrigger>(`/apps/${appId}/triggers/webhook/${webhookId}`, {
        body: {
          title,
          prompt,
          ...(conversationStrategy ?? {}),
        },
      })
    },
  })
}

export const useDeleteWebhook = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete-webhook'],
    mutationFn: (payload: { appId: string; webhookId: string }) => {
      const { appId, webhookId } = payload
      return del<void>(`/apps/${appId}/triggers/webhook/${webhookId}`)
    },
  })
}

export const useCreatePluginTrigger = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'create-plugin-trigger'],
    mutationFn: (payload: {
      appId: string
      subscriptionId: string
      title?: string
      prompt: string
      eventName?: string | null
    }) => {
      const { appId, subscriptionId, title, prompt, eventName } = payload
      return post<AppTrigger>(`/apps/${appId}/triggers/plugin`, {
        body: {
          subscription_id: subscriptionId,
          title,
          prompt,
          event_name: eventName || null,
        },
      })
    },
  })
}

export const useUpdatePluginTrigger = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'update-plugin-trigger'],
    mutationFn: (payload: {
      appId: string
      triggerId: string
      title?: string
      prompt?: string
      eventName?: string | null
      conversationStrategy?: ConversationStrategyPatch
    }) => {
      const { appId, triggerId, title, prompt, eventName, conversationStrategy } = payload
      return put<AppTrigger>(`/apps/${appId}/triggers/plugin/${triggerId}`, {
        body: {
          title,
          prompt,
          ...(eventName !== undefined ? { event_name: eventName || null } : {}),
          ...(conversationStrategy ?? {}),
        },
      })
    },
  })
}

export const useDeletePluginTrigger = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete-plugin-trigger'],
    mutationFn: (payload: { appId: string; triggerId: string }) => {
      const { appId, triggerId } = payload
      return del<void>(`/apps/${appId}/triggers/plugin/${triggerId}`)
    },
  })
}
