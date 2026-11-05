'use client'

import { ScrollArea } from '@langgenius/dify-ui/scroll-area'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import TriggerCard from '@/app/components/app/overview/trigger-card'
import { consoleQuery } from '@/service/client'
import { AgentDetailSectionSurface } from '../section-surface'
import { RemoteApiKeysButton } from './components/remote-api-keys-modal'
import { ScopeBulkAuthorizeButton } from './components/scope-bulk-authorize-button'
import { ServiceApiAccessCard } from './components/service-api-access-card'
import { WebAppAccessCard } from './components/web-app-access-card'

type AgentAccessPageProps = {
  agentId: string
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
              // v3.5 (决策 12 / C5): trigger scope 的一键授权与远程通路入口经
              // TriggerCard 的可选 footerActions 插槽进卡内操作区;TriggerCard 是
              // overview 共享组件,插槽不传时行为不变。
              <TriggerCard
                appInfo={agentQuery.data}
                appId={agentQuery.data.app_id}
                variant="surface"
                footerActions={
                  <>
                    <ScopeBulkAuthorizeButton appId={agentQuery.data.app_id} kind="trigger" />
                    <RemoteApiKeysButton
                      appId={agentQuery.data.app_id}
                      kind="trigger"
                      apiBaseUrl={agentQuery.data.api_base_url ?? undefined}
                    />
                  </>
                }
              />
            )}
          </div>
        </div>
      </ScrollArea>
    </AgentDetailSectionSurface>
  )
}
