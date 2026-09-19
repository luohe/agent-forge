import type { SessionTransport } from '../session-transport'
import type { DraftAttachment, UploadedAttachment } from './types'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  attachmentKind,
  CHAT_ATTACHMENT_UPLOAD_TIMEOUT_MS,
  MAX_CHAT_ATTACHMENTS,
  MAX_CONCURRENT_UPLOADS,
} from './types'

function attachmentId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `attachment-${Date.now()}-${Math.random()}`
}

function localUrl(file: File): string | undefined {
  return file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined
}

function uploadedPatch(uploaded: UploadedAttachment): Partial<DraftAttachment> {
  return {
    uploadId: uploaded.uploadId,
    name: uploaded.name,
    mediaType: uploaded.mediaType,
    size: uploaded.size,
    width: uploaded.width,
    height: uploaded.height,
    kind: attachmentKind(uploaded.mediaType),
    previewable: uploaded.mediaType.startsWith('image/'),
    downloadable: true,
    status: 'uploaded',
    error: undefined,
  }
}

export function useChatAttachments(transport: SessionTransport, resetKey: string | null) {
  const [items, setItems] = useState<DraftAttachment[]>([])
  const itemsRef = useRef(items)
  const controllersRef = useRef(new Map<string, AbortController>())
  const liveUrlsRef = useRef(new Set<string>())
  itemsRef.current = items

  const update = useCallback((id: string, patch: Partial<DraftAttachment>) => {
    setItems((current) =>
      current.map((item) => (item.clientAttachmentId === id ? { ...item, ...patch } : item)),
    )
  }, [])

  const startUpload = useCallback(
    async (item: DraftAttachment) => {
      const controller = new AbortController()
      controllersRef.current.set(item.clientAttachmentId, controller)
      update(item.clientAttachmentId, { status: 'uploading', error: undefined })
      const timeout = setTimeout(() => controller.abort(), CHAT_ATTACHMENT_UPLOAD_TIMEOUT_MS)
      try {
        if (!transport.uploadAttachment) throw new Error('upload_not_supported')
        const uploaded = await transport.uploadAttachment(item.file, controller.signal)
        if (controllersRef.current.get(item.clientAttachmentId) !== controller) return
        update(item.clientAttachmentId, uploadedPatch(uploaded))
      } catch (error) {
        if (controllersRef.current.get(item.clientAttachmentId) !== controller) return
        update(item.clientAttachmentId, {
          status: 'failed',
          error: error instanceof Error ? error.message : 'upload_failed',
        })
      } finally {
        clearTimeout(timeout)
        if (controllersRef.current.get(item.clientAttachmentId) === controller)
          controllersRef.current.delete(item.clientAttachmentId)
      }
    },
    [transport, update],
  )

  useEffect(() => {
    const uploading = items.filter((item) => item.status === 'uploading').length
    const available = MAX_CONCURRENT_UPLOADS - uploading
    if (available <= 0) return
    items
      .filter((item) => item.status === 'queued')
      .slice(0, available)
      .forEach((item) => void startUpload(item))
  }, [items, startUpload])

  const clear = useCallback(() => {
    controllersRef.current.forEach((controller) => controller.abort())
    controllersRef.current.clear()
    liveUrlsRef.current.forEach((url) => URL.revokeObjectURL(url))
    liveUrlsRef.current.clear()
    setItems([])
  }, [])

  const transferLocalUrls = useCallback((transferred: DraftAttachment[]) => {
    for (const item of transferred) {
      if (item.localUrl) liveUrlsRef.current.delete(item.localUrl)
    }
  }, [])

  useEffect(() => clear, [clear, resetKey])

  const addFiles = useCallback((files: File[]) => {
    setItems((current) => {
      const accepted = files.slice(0, Math.max(0, MAX_CHAT_ATTACHMENTS - current.length))
      const added = accepted.map((file): DraftAttachment => {
        const previewUrl = localUrl(file)
        if (previewUrl) liveUrlsRef.current.add(previewUrl)
        return {
          clientAttachmentId: attachmentId(),
          file,
          name: file.name,
          mediaType: file.type || 'application/octet-stream',
          size: file.size,
          width: null,
          height: null,
          kind: attachmentKind(file.type),
          previewable: file.type.startsWith('image/'),
          downloadable: false,
          localUrl: previewUrl,
          status: 'queued',
        }
      })
      return [...current, ...added]
    })
  }, [])

  const remove = useCallback((id: string) => {
    controllersRef.current.get(id)?.abort()
    controllersRef.current.delete(id)
    setItems((current) => {
      const removed = current.find((item) => item.clientAttachmentId === id)
      if (removed?.localUrl) {
        URL.revokeObjectURL(removed.localUrl)
        liveUrlsRef.current.delete(removed.localUrl)
      }
      return current.filter((item) => item.clientAttachmentId !== id)
    })
  }, [])

  const retry = useCallback(
    (id: string) => {
      update(id, { status: 'queued', error: undefined, uploadId: undefined })
    },
    [update],
  )

  const allUploaded = items.every((item) => item.status === 'uploaded')
  return { items, addFiles, remove, retry, clear, transferLocalUrls, allUploaded }
}
