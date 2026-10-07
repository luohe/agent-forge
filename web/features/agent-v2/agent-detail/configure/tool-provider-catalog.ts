'use client'

import type { MarketplacePlugin } from '@dify/contracts/marketplace'
import type { ToolWithProvider } from '@/app/components/workflow-shared/types'
import type { AgentProviderTool, AgentTool } from '@/features/agent-v2/agent-composer/form-state'
import { useMemo } from 'react'
import { CollectionType } from '@/app/components/tools/types'
import { useGetLanguage } from '@/context/i18n'
import { useFetchPluginsInMarketPlaceByInfo } from '@/service/use-plugins'
import { useAllBuiltInTools, useAllCustomTools, useAllMCPTools } from '@/service/use-tools'
import { getIconFromMarketPlace } from '@/utils/get-icon'
import { getProviderReference } from '@/utils/provider-reference'

type AgentToolPresentationProvider = Pick<
  AgentProviderTool,
  'kind' | 'id' | 'name' | 'displayName' | 'pluginId' | 'providerType'
>
type AgentToolPresentationSource = AgentTool | AgentToolPresentationProvider

export type AgentToolProviderCatalog = {
  providerById: Map<string, ToolWithProvider>
  resolvedProviderTypes: Set<AgentProviderTool['providerType']>
}

export function createAgentToolProviderCatalog({
  buildInTools,
  customTools,
  mcpTools,
}: {
  buildInTools?: ToolWithProvider[]
  customTools?: ToolWithProvider[]
  mcpTools?: ToolWithProvider[]
}): AgentToolProviderCatalog {
  const providers = new Map<string, ToolWithProvider>()
  const resolvedProviderTypes = new Set<AgentProviderTool['providerType']>()
  const buildInToolList = Array.isArray(buildInTools) ? buildInTools : []
  const customToolList = Array.isArray(customTools) ? customTools : []
  const mcpToolList = Array.isArray(mcpTools) ? mcpTools : []
  const allProviders = [...buildInToolList, ...customToolList, ...mcpToolList]

  if (Array.isArray(buildInTools)) {
    resolvedProviderTypes.add(CollectionType.builtIn)
    resolvedProviderTypes.add('plugin')
  }
  if (Array.isArray(customTools)) resolvedProviderTypes.add(CollectionType.custom)
  if (Array.isArray(mcpTools)) resolvedProviderTypes.add(CollectionType.mcp)

  allProviders.forEach((provider) => {
    providers.set(provider.id, provider)
    // Redundant for every type except MCP, which the saved config references by
    // server identifier.
    providers.set(getProviderReference(provider), provider)
    providers.set(provider.name, provider)
    if (provider.plugin_id) {
      providers.set(provider.plugin_id, provider)
      providers.set(`${provider.plugin_id}/${provider.name}`, provider)
    }
  })

  return {
    providerById: providers,
    resolvedProviderTypes,
  }
}

export function useAgentToolProviderCatalog(): AgentToolProviderCatalog {
  const { data: buildInTools } = useAllBuiltInTools()
  const { data: customTools } = useAllCustomTools()
  const { data: mcpTools } = useAllMCPTools()

  return useMemo(
    () => createAgentToolProviderCatalog({ buildInTools, customTools, mcpTools }),
    [buildInTools, customTools, mcpTools],
  )
}

export function getLocalizedText(
  text: Partial<Record<string, string>> | undefined,
  language: string,
) {
  return text?.[language] ?? text?.en_US ?? text?.zh_Hans
}

export function getAgentProviderPluginId(tool: AgentToolPresentationProvider) {
  if (tool.pluginId) return tool.pluginId

  if (tool.providerType !== 'plugin' && tool.providerType !== CollectionType.builtIn) return ''

  const providerIdSegments = tool.id.split('/')
  if (providerIdSegments.length !== 3) return ''

  return providerIdSegments.slice(0, 2).join('/')
}

export function getAgentProviderToolIcon(tool: AgentProviderTool, provider?: ToolWithProvider) {
  if (tool.icon) return tool.icon
  if (provider?.icon) return provider.icon

  const pluginId = getAgentProviderPluginId(tool)
  return pluginId ? getIconFromMarketPlace(pluginId) : undefined
}

function getMarketplacePluginInfo(pluginId: string) {
  const [organization, plugin, ...remainingSegments] = pluginId.split('/')
  if (!organization || !plugin || remainingSegments.length > 0) return undefined

  return {
    organization,
    plugin,
  }
}

function getProviderFallbackDisplayName(tool: AgentToolPresentationProvider) {
  const providerIdSegments = tool.name.split('/').filter(Boolean)
  return providerIdSegments.at(-1) ?? tool.name
}

export function getAgentProviderToolDisplayName({
  language,
  marketplacePlugin,
  provider,
  tool,
}: {
  language: string
  marketplacePlugin?: MarketplacePlugin
  provider?: ToolWithProvider
  tool: AgentToolPresentationProvider
}) {
  if (provider) return tool.displayName ?? getLocalizedText(provider.label, language) ?? tool.name

  return (
    tool.displayName ??
    getLocalizedText(marketplacePlugin?.label ?? marketplacePlugin?.labels, language) ??
    marketplacePlugin?.name ??
    getProviderFallbackDisplayName(tool)
  )
}

export function useAgentToolPresentation(
  tools: AgentToolPresentationSource[],
  { providerById, resolvedProviderTypes }: AgentToolProviderCatalog,
) {
  const language = useGetLanguage()
  const missingMarketplacePluginInfos = useMemo(() => {
    const pluginIds = new Set<string>()

    tools.forEach((tool) => {
      if (
        tool.kind !== 'provider' ||
        !resolvedProviderTypes.has(tool.providerType) ||
        providerById.has(tool.id) ||
        providerById.has(tool.name)
      )
        return

      const pluginId = getAgentProviderPluginId(tool)
      if (pluginId) pluginIds.add(pluginId)
    })

    return Array.from(pluginIds).flatMap((pluginId) => {
      const info = getMarketplacePluginInfo(pluginId)
      return info ? [info] : []
    })
  }, [providerById, resolvedProviderTypes, tools])
  const { data: missingMarketplacePluginsData } = useFetchPluginsInMarketPlaceByInfo(
    missingMarketplacePluginInfos,
  )
  const marketplacePluginById = useMemo(
    () =>
      new Map(
        (missingMarketplacePluginsData?.data.list ?? []).map(({ plugin }) => [
          plugin.plugin_id,
          plugin,
        ]),
      ),
    [missingMarketplacePluginsData],
  )
  const toolDisplayNameById = useMemo(() => {
    const displayNames = new Map<string, string>()

    tools.forEach((tool) => {
      if (tool.kind !== 'provider') return

      const provider = providerById.get(tool.id) ?? providerById.get(tool.name)
      const marketplacePlugin = marketplacePluginById.get(getAgentProviderPluginId(tool))
      displayNames.set(
        tool.id,
        getAgentProviderToolDisplayName({ language, marketplacePlugin, provider, tool }),
      )
    })

    return displayNames
  }, [language, marketplacePluginById, providerById, tools])

  return {
    language,
    marketplacePluginById,
    toolDisplayNameById,
  }
}

export function getProviderCredentialType(
  provider?: ToolWithProvider,
): AgentProviderTool['credentialType'] {
  if (!provider) return undefined

  if (Object.keys(provider.team_credentials ?? {}).length > 0) return 'api-key'

  if (provider.type === CollectionType.builtIn && provider.allow_delete) return 'oauth2'

  return undefined
}

export function getProviderCredentialVariant(
  tool: AgentProviderTool,
  provider: ToolWithProvider,
  providerCredentialType: AgentProviderTool['credentialType'],
) {
  if (!providerCredentialType) return 'none' as const

  // Team-scoped credentials have no credential reference in the saved agent config,
  // so the current provider authorization must override a reflected unauthorized state.
  if (tool.credentialId || provider.is_team_authorization) return 'authorized' as const

  if (tool.credentialVariant !== 'none') return tool.credentialVariant

  return 'unauthorized' as const
}
