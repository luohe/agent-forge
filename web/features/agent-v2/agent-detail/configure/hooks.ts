'use client'

import type { AgentSoulConfig } from '@dify/contracts/api/console/agent/types.gen'
import type { AgentComposerModel } from '@/features/agent-v2/agent-composer/form-state'
import { useQuery } from '@tanstack/react-query'
import { useAtom, useAtomValue } from 'jotai'
import { useEffect, useMemo } from 'react'
import { ModelTypeEnum } from '@/app/components/header/account-setting/model-provider-page/declarations'
import { useDefaultModel } from '@/app/components/header/account-setting/model-provider-page/hooks'
import { agentComposerAppFeaturesAtom } from '@/features/agent-v2/agent-composer/store-modules/app-features'
import { agentComposerModelAtom } from '@/features/agent-v2/agent-composer/store-modules/model'
import { consoleQuery } from '@/service/client'
import { useModelConfigs } from '@/service/use-model-configs'

export function isComposerSaveResponse(data: unknown): boolean {
  return !!data && typeof data === 'object' && !('agent_soul' in data) && 'snapshot_id' in data
}

export function useAgentConfigureData(agentId: string) {
  const agentQuery = useQuery(
    consoleQuery.agent.byAgentId.get.queryOptions({
      input: {
        params: {
          agent_id: agentId,
        },
      },
    }),
  )
  const composerQuery = useQuery(
    consoleQuery.agent.byAgentId.composer.get.queryOptions({
      input: {
        params: {
          agent_id: agentId,
        },
      },
    }),
  )
  const agentSoulConfig = composerQuery.data?.agent_soul
  // A composer save used to replace this cache with `{snapshot_id, version,
  // runtime_ready}`, which has no soul. Keep the page on the loading state and
  // refetch until the real composer payload is back.
  const composerMissingSoul = composerQuery.isSuccess && isComposerSaveResponse(composerQuery.data)
  const { isFetching: isComposerFetching, refetch: refetchComposer } = composerQuery
  useEffect(() => {
    if (!composerMissingSoul || isComposerFetching) return
    void refetchComposer()
  }, [composerMissingSoul, isComposerFetching, refetchComposer])
  const isPending = agentQuery.isPending || composerQuery.isPending || composerMissingSoul

  return {
    agentQuery,
    composerQuery,
    agentSoulConfig,
    isPending,
  }
}

export function useAgentConfigureModelOptions() {
  const [model, setModel] = useAtom(agentComposerModelAtom)
  // 配置库数据源（ADR-9）：Agent 选择器选项 = 配置库活跃 LLM 条目。
  const { data: modelConfigEntries } = useModelConfigs('llm')
  const { data: defaultTextGenerationModel } = useDefaultModel(ModelTypeEnum.textGeneration)

  // 默认模型 GET 已重定向到配置库语义（ADR-7）：model=条目 name、provider=litellm_provider；
  // 反查条目补齐 credential_ref.id；解析失败（兼容期旧数据/条目删除）退化为旧指针形状。
  const defaultModel = useMemo<AgentComposerModel | undefined>(() => {
    if (!defaultTextGenerationModel) return undefined
    const provider = defaultTextGenerationModel.provider.provider
    const entry = modelConfigEntries?.find(
      e => e.litellm_provider === provider && e.name === defaultTextGenerationModel.model,
    )
    if (entry) {
      return {
        provider: entry.litellm_provider,
        model: entry.model,
        credential_ref: { type: 'model_config', id: entry.id },
      }
    }
    return { provider, model: defaultTextGenerationModel.model }
  }, [defaultTextGenerationModel, modelConfigEntries])

  const currentModel = model ?? defaultModel

  // 契约 §7：停用条目不出现在可选列表（binding resolve 对 Node 侧已不可用）；
  // defaultModel 反查仍用全量列表做指针解析。
  const selectableEntries = useMemo(
    () => (modelConfigEntries ?? []).filter(entry => entry.is_active),
    [modelConfigEntries],
  )

  return {
    currentModel,
    setConfigureModel: setModel,
    modelConfigEntries: selectableEntries,
  }
}

export function useAgentPreviewSoulConfig(agentSoulConfig: AgentSoulConfig | undefined) {
  const draftAppFeatures = useAtomValue(agentComposerAppFeaturesAtom)

  if (!agentSoulConfig || !draftAppFeatures) return agentSoulConfig

  return {
    ...agentSoulConfig,
    app_features: draftAppFeatures,
  }
}
