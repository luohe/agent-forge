'use client'

import { Trans, useTranslation } from 'react-i18next'
import { useDocLink } from '@/context/i18n'
import { DocsLink } from './docs-link'

type AgentConfigureTipContentProps = {
  type: 'prompt' | 'tools' | 'knowledge' | 'env' | 'skills'
}

export function AgentConfigureTipContent({ type }: AgentConfigureTipContentProps) {
  const { t } = useTranslation('agentV2')
  const docLink = useDocLink()

  if (type === 'env') {
    return (
      <span className="whitespace-pre-line">
        <Trans
          i18nKey={($) => $['agentDetail.configure.advancedSettings.envEditor.richTip']}
          ns="agentV2"
          components={{
            docLink: <DocsLink href={docLink('/use-dify/build/agent')} />,
          }}
        />
      </span>
    )
  }

  if (type === 'tools') {
    return (
      <span className="whitespace-pre-line">
        <Trans
          i18nKey={($) => $['agentDetail.configure.tools.richTip']}
          ns="agentV2"
          components={{
            docLink: <DocsLink href={docLink('/use-dify/build/new-agent/build#tools')} />,
          }}
        />
      </span>
    )
  }

  if (type === 'knowledge') {
    return (
      <Trans
        i18nKey={($) => $['agentDetail.configure.knowledgeRetrieval.richTip']}
        ns="agentV2"
        components={{
          docLink: (
            <DocsLink href={docLink('/use-dify/build/new-agent/build#knowledge-retrieval')} />
          ),
        }}
      />
    )
  }

  return <>{t(($) => $[`agentDetail.configure.${type}.tip`])}</>
}
