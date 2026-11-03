'use client'

import type { BulkAuthorizePolicyChoice, BulkAuthorizeResult } from '@/service/bulk-login-binding'
import { useState } from 'react'
import { BulkAuthorizeButton } from './bulk-authorize-button'
import { BulkAuthorizeModal } from './bulk-authorize-modal'
import { BulkResultSummary } from './bulk-result-summary'

type BulkLoginBindingAreaProps = { appId: string }

/**
 * App 级一键登录态授权入口 (access 页顶部;入口位置 = ADR 决策 5)。
 * v2.2 (ADR 决策 11):「⚙ 设置」按钮负责打开选择式授权弹窗(行级策略在弹窗内改并
 * 随提交落 localStorage);「一键授权」主按钮有可用设置时直接按设置执行、无设置时
 * 回退打开弹窗。200 且有失败行 → 失败明细列表,重试策略沿用本次提交的行内所选值。
 */
export function BulkLoginBindingArea({ appId }: BulkLoginBindingAreaProps) {
  const [authorizeOpen, setAuthorizeOpen] = useState(false)
  const [result, setResult] = useState<BulkAuthorizeResult | null>(null)
  const [policyChoices, setPolicyChoices] = useState<ReadonlyMap<
    string,
    BulkAuthorizePolicyChoice
  > | null>(null)
  const [summaryOpen, setSummaryOpen] = useState(false)
  const [runId, setRunId] = useState(0)

  function handleSubmitted(
    next: BulkAuthorizeResult,
    nextPolicyChoices: ReadonlyMap<string, BulkAuthorizePolicyChoice>,
  ) {
    setResult(next)
    setPolicyChoices(nextPolicyChoices)
    setRunId((id) => id + 1)
    if (next.summary.failed > 0) setSummaryOpen(true)
  }

  return (
    <>
      <BulkAuthorizeButton
        appId={appId}
        onOpenSettings={() => setAuthorizeOpen(true)}
        onSubmitted={handleSubmitted}
      />
      {authorizeOpen && (
        <BulkAuthorizeModal
          appId={appId}
          open
          onOpenChange={setAuthorizeOpen}
          onSubmitted={handleSubmitted}
        />
      )}
      <BulkResultSummary
        key={runId}
        appId={appId}
        result={result}
        policyChoices={policyChoices}
        open={summaryOpen}
        onOpenChange={setSummaryOpen}
      />
    </>
  )
}
