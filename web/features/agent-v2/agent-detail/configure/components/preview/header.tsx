'use client'

import type { ReactNode } from 'react'
import { cn } from '@langgenius/dify-ui/cn'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { SegmentedControlDivider } from '@langgenius/dify-ui/segmented-control'
import { useTranslation } from 'react-i18next'

export function AgentPreviewHeader({
  isChatFeaturesOpen,
  onToggleChatFeatures,
  onRefresh,
  refreshDisabled,
  showChatFeaturesAction = true,
  chatFeaturesDisabled = false,
  trailingAction,
}: {
  isChatFeaturesOpen: boolean
  onToggleChatFeatures: () => void
  onRefresh: () => void
  refreshDisabled?: boolean
  showChatFeaturesAction?: boolean
  chatFeaturesDisabled?: boolean
  trailingAction?: ReactNode
}) {
  const { t } = useTranslation('agentV2')
  const previewLabel = t(($) => $['agentDetail.configure.rightPanel.preview'])
  const previewTipBody = t(($) => $['agentDetail.configure.rightPanel.previewTipBody'])

  return (
    <div className="relative z-1 flex h-12 shrink-0 items-center justify-between gap-3 px-4 py-2">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <span className="flex items-center gap-1.5 text-text-primary">
          <span aria-hidden className="i-custom-vender-agent-v2-configure-preview size-4" />
          <span className="system-sm-medium-uppercase">{previewLabel}</span>
        </span>
        <Popover>
          <PopoverTrigger
            openOnHover
            delay={300}
            closeDelay={200}
            aria-label={previewTipBody}
            className="inline-flex size-5 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid"
          >
            <span
              aria-hidden
              className="i-ri-question-line size-4 text-text-tertiary hover:text-text-secondary"
            />
          </PopoverTrigger>
          <PopoverContent
            placement="bottom"
            sideOffset={2}
            popupClassName="w-60 max-w-60 rounded-xl bg-components-tooltip-bg px-4 py-3.5 text-start text-text-secondary backdrop-blur-[5px]"
          >
            {previewTipBody}
          </PopoverContent>
        </Popover>
      </div>
      <div className="flex shrink-0 items-center">
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={refreshDisabled}
            onClick={onRefresh}
            className="flex size-6 items-center justify-center rounded-md p-0.5 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden disabled:cursor-not-allowed disabled:opacity-50"
            aria-label={t(($) => $['agentDetail.configure.preview.restart'])}
          >
            <span aria-hidden className="i-custom-vender-other-replay-line size-4" />
          </button>
        </div>
        {showChatFeaturesAction && (
          <>
            <SegmentedControlDivider className="mx-3" />
            <button
              type="button"
              aria-pressed={isChatFeaturesOpen}
              disabled={chatFeaturesDisabled}
              onClick={onToggleChatFeatures}
              className={cn(
                'flex h-8 items-center justify-center gap-1 rounded-lg px-2 py-2 text-text-tertiary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden',
                chatFeaturesDisabled
                  ? 'cursor-not-allowed opacity-50'
                  : 'hover:bg-state-base-hover hover:text-text-secondary',
                isChatFeaturesOpen && !chatFeaturesDisabled && 'bg-state-base-hover text-text-secondary',
              )}
              aria-label={t(($) => $['agentDetail.configure.preview.chatFeatures'])}
            >
              <span aria-hidden className="i-ri-chat-settings-line size-4" />
              <span className="px-0.5 system-sm-medium">
                {t(($) => $['agentDetail.configure.preview.chatFeatures'])}
              </span>
            </button>
          </>
        )}
        {trailingAction != null && (
          <>
            <SegmentedControlDivider className="mx-3" />
            {trailingAction}
          </>
        )}
      </div>
    </div>
  )
}
