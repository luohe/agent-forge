'use client'

import type { DraftAttachment, MessageAttachment } from './types'
import { useTranslation } from 'react-i18next'

type AttachmentChipProps = {
  attachment: MessageAttachment | DraftAttachment
  onOpen?: () => void
  onRemove?: () => void
  onRetry?: () => void
}

function isDraft(value: MessageAttachment | DraftAttachment): value is DraftAttachment {
  return 'status' in value
}

export function AttachmentChip({ attachment, onOpen, onRemove, onRetry }: AttachmentChipProps) {
  const { t } = useTranslation('agentV2')
  const draft = isDraft(attachment) ? attachment : null
  const icon =
    attachment.kind === 'image'
      ? 'i-ri-image-line'
      : attachment.mediaType === 'application/pdf'
        ? 'i-ri-file-pdf-2-line'
        : 'i-ri-file-line'

  return (
    <div className="flex h-6 max-w-44 items-center gap-1 rounded-md border border-divider-subtle bg-background-section px-1.5 text-text-secondary">
      <span aria-hidden className={`${icon} size-3 shrink-0 text-text-quaternary`} />
      <button
        type="button"
        title={attachment.name}
        disabled={!onOpen}
        onClick={onOpen}
        className="min-w-0 truncate text-left text-[11px] leading-4 font-normal focus-visible:ring-1 focus-visible:ring-state-accent-solid focus-visible:outline-hidden disabled:cursor-default"
      >
        {attachment.name}
      </button>
      {draft?.status === 'uploading' || draft?.status === 'queued' ? (
        <span
          role="status"
          aria-label={t(($) => $['agentDetail.configure.preview.attachments.uploading'], {
            name: attachment.name,
          })}
          className="i-ri-loader-4-line size-3 shrink-0 animate-spin"
        />
      ) : null}
      {draft?.status === 'failed' ? (
        <button
          type="button"
          onClick={onRetry}
          aria-label={t(($) => $['agentDetail.configure.preview.attachments.retry'], {
            name: attachment.name,
          })}
          className="flex size-4 shrink-0 items-center justify-center rounded text-text-destructive focus-visible:ring-1 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          <span aria-hidden className="i-ri-refresh-line size-3" />
        </button>
      ) : null}
      {onRemove ? (
        <button
          type="button"
          onClick={onRemove}
          aria-label={t(($) => $['agentDetail.configure.preview.attachments.remove'], {
            name: attachment.name,
          })}
          className="flex size-4 shrink-0 items-center justify-center rounded focus-visible:ring-1 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          <span aria-hidden className="i-ri-close-line size-3" />
        </button>
      ) : null}
    </div>
  )
}

export function AttachmentList({
  attachments,
  onOpen,
  onRemove,
  onRetry,
}: {
  attachments: (MessageAttachment | DraftAttachment)[]
  onOpen?: (attachment: MessageAttachment | DraftAttachment) => void
  onRemove?: (attachment: DraftAttachment) => void
  onRetry?: (attachment: DraftAttachment) => void
}) {
  if (attachments.length === 0) return null
  return (
    <div className="flex flex-wrap gap-1.5">
      {attachments.map((attachment) => (
        <AttachmentChip
          key={
            isDraft(attachment)
              ? attachment.clientAttachmentId
              : `${attachment.blockIndex}:${attachment.name}`
          }
          attachment={attachment}
          onOpen={onOpen ? () => onOpen(attachment) : undefined}
          onRemove={isDraft(attachment) && onRemove ? () => onRemove(attachment) : undefined}
          onRetry={isDraft(attachment) && onRetry ? () => onRetry(attachment) : undefined}
        />
      ))}
    </div>
  )
}
