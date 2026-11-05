'use client'

import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CommunityEditionTip } from '../community-edition-tip'

type AgentOrchestrateHeaderProps = {
  headingId: string
  trailingAction?: ReactNode
}

export function AgentOrchestrateHeader({ headingId, trailingAction }: AgentOrchestrateHeaderProps) {
  const { t } = useTranslation('agentV2')
  const communityEditionIsolationTip = t(
    ($) => $['agentDetail.configure.communityEditionIsolationTip'],
  )

  return (
    <div className="shrink-0 px-4 py-3">
      <div className="flex h-6 min-w-0 items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <h2 id={headingId} className="truncate title-xl-semi-bold text-text-primary">
            {t(($) => $['agentDetail.configure.title'])}
          </h2>
          <CommunityEditionTip tip={communityEditionIsolationTip} popupClassName="max-w-[320px]" />
        </div>
        {trailingAction != null && <div className="shrink-0">{trailingAction}</div>}
      </div>
    </div>
  )
}
