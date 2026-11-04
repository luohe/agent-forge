'use client'

import type { AgentAppDetailResponse } from '@dify/contracts/api/console/agent/types.gen'
import { Button } from '@langgenius/dify-ui/button'
import { toast } from '@langgenius/dify-ui/toast'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useDocLink } from '@/context/i18n'
import { consoleQuery } from '@/service/client'
import { accessSurfaceActionClassName, AccessSurfaceCard } from './access-surface-card'
import { AgentApiKeyModal } from './agent-api-key-modal'
import { OfflineLoginBindingModal } from './offline-login-binding-modal'
import { RemoteApiKeysSection } from './remote-api-keys-section'
import { ScopeBulkAuthorizeButton } from './scope-bulk-authorize-button'

type ServiceApiAccessCardProps = {
  agent: AgentAppDetailResponse | undefined
  agentId: string
  isLoading: boolean
}

export function ServiceApiAccessCard({ agent, agentId, isLoading }: ServiceApiAccessCardProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const docLink = useDocLink()
  const queryClient = useQueryClient()
  const [apiKeyModalOpen, setApiKeyModalOpen] = useState(false)
  const [loginBindingModalOpen, setLoginBindingModalOpen] = useState(false)
  const appId = agent?.app_id ?? null
  const apiKeysQueryOptions = consoleQuery.apps.byResourceId.apiKeys.get.queryOptions({
    input: {
      params: {
        resource_id: appId ?? '',
      },
    },
  })
  const apiKeysQuery = useQuery({
    ...apiKeysQueryOptions,
    enabled: Boolean(appId),
  })
  const toggleServiceApiMutation = useMutation(
    consoleQuery.apps.byAppId.apiEnable.post.mutationOptions({
      onSuccess: (updatedApp) => {
        queryClient.setQueryData<AgentAppDetailResponse | undefined>(
          consoleQuery.agent.byAgentId.get.queryKey({ input: { params: { agent_id: agentId } } }),
          (currentAgent) =>
            currentAgent
              ? {
                  ...currentAgent,
                  enable_api: updatedApp.enable_api,
                }
              : currentAgent,
        )
        toast.success(tCommon(($) => $['actionMsg.modifiedSuccessfully']))
      },
      onError: () => {
        toast.error(tCommon(($) => $['actionMsg.modifiedUnsuccessfully']))
      },
    }),
  )
  const isBusy = isLoading || apiKeysQuery.isPending || toggleServiceApiMutation.isPending
  const endpoint = agent?.api_base_url
    ? `${agent.api_base_url.replace(/\/$/, '')}/chat-messages`
    : ''

  function handleEnabledChange(enabled: boolean) {
    if (!appId) return

    toggleServiceApiMutation.mutate({
      params: {
        app_id: appId,
      },
      body: {
        enable_api: enabled,
      },
    })
  }

  return (
    <>
      <AccessSurfaceCard
        title={t(($) => $['agentDetail.access.serviceApi.title'])}
        icon="i-ri-node-tree"
        iconClassName="bg-state-accent-solid text-text-primary-on-surface"
        endpointLabel={t(($) => $['agentDetail.access.serviceApi.endpoint'])}
        endpoint={endpoint}
        enabled={Boolean(agent?.enable_api)}
        onEnabledChange={handleEnabledChange}
        copyLabel={t(($) => $['agentDetail.access.copyServiceEndpoint'])}
        disabled={isLoading || !appId}
        busy={toggleServiceApiMutation.isPending}
        endpointActions={
          <Button
            variant="ghost"
            size="small"
            className="size-6 shrink-0 px-0 text-text-tertiary hover:text-text-secondary"
            aria-label={t(($) => $['agentDetail.access.serviceApi.actions.loginBinding'])}
            disabled={!appId}
            onClick={() => setLoginBindingModalOpen(true)}
          >
            <span aria-hidden className="i-ri-edit-line size-4" />
          </Button>
        }
      >
        <Button
          variant="secondary"
          size="medium"
          className="gap-1.5 px-3"
          disabled={isBusy || !appId || apiKeysQuery.isError}
          onClick={() => setApiKeyModalOpen(true)}
        >
          <span aria-hidden className="i-ri-key-2-line size-4" />
          {t(($) => $['agentDetail.access.serviceApi.actions.apiKey'])}
          <span className="rounded-md bg-components-badge-bg-gray-soft px-1.5 code-xs-regular text-text-tertiary">
            {apiKeysQuery.data?.data.length ?? 0}
          </span>
        </Button>
        <a
          href={docLink('/api-reference/guides/agent')}
          target="_blank"
          rel="noreferrer"
          aria-label={t(($) => $['agentDetail.access.serviceApi.actions.apiReference'])}
          className={accessSurfaceActionClassName}
        >
          <span aria-hidden className="i-ri-book-open-line size-4" />
          {t(($) => $['agentDetail.access.serviceApi.actions.apiReference'])}
        </a>
        {appId && <ScopeBulkAuthorizeButton appId={appId} kind="service_api" />}
        {apiKeysQuery.isError && (
          <Button
            variant="secondary"
            size="medium"
            className="gap-1.5 px-3"
            onClick={() => {
              void apiKeysQuery.refetch()
            }}
          >
            <span aria-hidden className="i-ri-refresh-line size-4" />
            {tCommon(($) => $['operation.retry'])}
          </Button>
        )}
      </AccessSurfaceCard>

      {appId && (
        <RemoteApiKeysSection
          appId={appId}
          kind="service_api"
          apiBaseUrl={agent?.api_base_url ?? undefined}
        />
      )}

      {appId && (
        <AgentApiKeyModal appId={appId} open={apiKeyModalOpen} onOpenChange={setApiKeyModalOpen} />
      )}

      {appId && (
        <OfflineLoginBindingModal
          appId={appId}
          open={loginBindingModalOpen}
          onOpenChange={setLoginBindingModalOpen}
        />
      )}
    </>
  )
}
