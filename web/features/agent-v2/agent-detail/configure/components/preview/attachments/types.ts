export const MAX_CHAT_ATTACHMENTS = 5
export const MAX_CONCURRENT_UPLOADS = 3
export const CHAT_ATTACHMENT_UPLOAD_TIMEOUT_MS = 5 * 60 * 1000

export type AttachmentKind = 'image' | 'document'
export type DraftAttachmentStatus = 'queued' | 'uploading' | 'uploaded' | 'failed'

export type UploadedAttachment = {
  uploadId: string
  name: string
  mediaType: string
  size: number
  width: number | null
  height: number | null
  expiresAt: number
}

export type MessageAttachment = {
  blockIndex?: number
  kind: AttachmentKind
  name: string
  originalName?: string | null
  mediaType: string
  size: number
  width: number | null
  height: number | null
  previewable: boolean
  downloadable: boolean
  localUrl?: string
}

export type DraftAttachment = MessageAttachment & {
  clientAttachmentId: string
  file: File
  status: DraftAttachmentStatus
  uploadId?: string
  error?: string
}

export function attachmentKind(mediaType: string): AttachmentKind {
  return mediaType.startsWith('image/') ? 'image' : 'document'
}

export function formatAttachmentSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${Math.ceil(size / 1024)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}
