'use client'

import type { BulkAuthorizeResult } from '@/service/bulk-login-binding'
import { Button } from '@langgenius/dify-ui/button'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { BulkAuthorizeButton } from './bulk-authorize-button'
import { BulkConfigModal } from './bulk-config-modal'
import { BulkResultSummary } from './bulk-result-summary'

type BulkLoginBindingAreaProps = {
  appId: string
}

/**
 * App 级一键登录态授权入口 (access 页顶部;入口位置 = ADR 决策 5)。
 *
 * 配置-动作分离 (ADR 决策 4/6):
 * - 主按钮 = 纯触发 (bulk-authorize-button),不做 GET 预检;
 * - ⚙ icon = 独立配置 Modal (bulk-config-modal);
 * - 200 且有失败行 → 失败明细列表 (bulk-result-summary)。
 */
export function BulkLoginBindingArea({ appId }: BulkLoginBindingAreaProps) {
  const { t } = useTranslation('agentV2')
  const [configOpen, setConfigOpen] = useState(false)
  const [result, setResult] = useState<BulkAuthorizeResult | null>(null)
  const [summaryOpen, setSummaryOpen] = useState(false)
  // 每次 POST 运行单调递增 → 作为 key remount 失败列表,行快照按新结果重置。
  const [runId, setRunId] = useState(0)

  function handleResult(next: BulkAuthorizeResult) {
    setResult(next)
    setRunId((id) => id + 1)
    if (next.summary.failed > 0) setSummaryOpen(true)
  }

  return (
    <div className="flex items-center gap-2">
      <BulkAuthorizeButton
        appId={appId}
        onNeedsConfig={() => setConfigOpen(true)}
        onResult={handleResult}
      />
      <Button
        variant="secondary"
        size="small"
        className="size-6 shrink-0 px-0 text-text-tertiary hover:text-text-secondary"
        aria-label={t(($) => $['agentDetail.access.bulkLoginBinding.configModal.title'])}
        onClick={() => setConfigOpen(true)}
      >
        <span aria-hidden className="i-ri-settings-3-line size-4" />
      </Button>

      <BulkConfigModal appId={appId} open={configOpen} onOpenChange={setConfigOpen} />
      <BulkResultSummary
        key={runId}
        appId={appId}
        result={result}
        open={summaryOpen}
        onOpenChange={setSummaryOpen}
      />
    </div>
  )
}
