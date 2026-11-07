'use client'

import { Button } from '@langgenius/dify-ui/button'
import { ScrollArea } from '@langgenius/dify-ui/scroll-area'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import TriggerCard from '@/app/components/app/overview/trigger-card'
import Link from '@/next/link'
import { consoleQuery } from '@/service/client'
import { getAgentDetailPath } from '../routes'
import { AgentDetailSectionSurface } from '../section-surface'
import { OpenApiAuthorizationButton } from './components/openapi-authorization-modal'
import { ServiceApiAccessCard } from './components/service-api-access-card'
import { WebAppAccessCard } from './components/web-app-access-card'

type AgentAccessPageProps = {
  agentId: string
}

function UnpublishedAccessEmpty({ agentId }: { agentId: string }) {
  const { t } = useTranslation('agentV2')
  return (
    <div
      role="status"
      className="flex flex-col items-center gap-1 rounded-xl border border-components-panel-border bg-components-panel-bg px-6 py-10 text-center shadow-xs"
    >
      <span
        aria-hidden
        className="mb-2 flex size-10 items-center justify-center rounded-xl bg-state-accent-solid"
      >
        <span aria-hidden className="i-ri-global-line size-5 text-text-primary-on-surface" />
      </span>
      <h3 className="system-md-semibold text-text-secondary">
        {t(($) => $['agentDetail.access.unpublished.title'])}
      </h3>
      <p className="max-w-md system-sm-regular text-text-tertiary">
        {t(($) => $['agentDetail.access.unpublished.description'])}
      </p>
      <Button
        className="mt-4"
        variant="secondary"
        size="medium"
        render={<Link href={getAgentDetailPath(agentId, 'configure')} />}
      >
        {t(($) => $['agentDetail.access.unpublished.cta'])}
      </Button>
    </div>
  )
}

export function AgentAccessPage({ agentId }: AgentAccessPageProps) {
  const { t } = useTranslation('agentV2')
  const agentQuery = useQuery(
    consoleQuery.agent.byAgentId.get.queryOptions({
      input: {
        params: {
          agent_id: agentId,
        },
      },
    }),
  )
  // The three surfaces below all serve the published runtime. An agent that was
  // never published (has_published_config=false — distinct from the draft-dirty
  // active_config_is_published flag) has nothing reachable yet: show guidance
  // instead of cards that would hand out dead entry points.
  const showUnpublishedEmpty =
    agentQuery.data !== undefined && !agentQuery.data.has_published_config

  return (
    <AgentDetailSectionSurface label={t(($) => $['agentDetail.sections.access'])}>
      <header className="h-15.5 shrink-0 px-6 pt-3 pb-2">
        <div className="min-w-0">
          <h2 className="system-xl-semibold text-text-primary">
            {t(($) => $['agentDetail.access.title'])}
          </h2>
          <p className="mt-1 system-xs-regular text-text-tertiary">
            {t(($) => $['agentDetail.access.description'])}
          </p>
        </div>
      </header>

      <ScrollArea
        className="min-h-0 flex-1 overflow-hidden"
        slotClassNames={{
          content: 'px-6 pt-2 pb-8',
        }}
      >
        <div className="w-full min-w-0 space-y-6">
          {showUnpublishedEmpty ? (
            <UnpublishedAccessEmpty agentId={agentId} />
          ) : (
            <div className="grid w-full grid-cols-1 gap-3">
              <ServiceApiAccessCard
                agent={agentQuery.data}
                agentId={agentId}
                isLoading={agentQuery.isPending}
              />
              <WebAppAccessCard
                agent={agentQuery.data}
                agentId={agentId}
                isLoading={agentQuery.isPending}
              />
              {agentQuery.data?.app_id && (
                // v3.5 (决策 12 / C5) + 授权中心收敛: trigger scope 的授权入口经
                // TriggerCard 的可选 footerActions 插槽进卡内操作区;TriggerCard 是
                // overview 共享组件,插槽不传时行为不变。
                <TriggerCard
                  appInfo={agentQuery.data}
                  appId={agentQuery.data.app_id}
                  variant="surface"
                  footerActions={
                    <OpenApiAuthorizationButton
                      appId={agentQuery.data.app_id}
                      kind="trigger"
                      apiBaseUrl={agentQuery.data.api_base_url ?? undefined}
                    />
                  }
                />
              )}
            </div>
          )}
        </div>
      </ScrollArea>
    </AgentDetailSectionSurface>
  )
}
