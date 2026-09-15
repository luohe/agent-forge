'use client'

import { Dialog, DialogCloseButton, DialogContent } from '@langgenius/dify-ui/dialog'
import { useEffect, useState } from 'react'

export function AttachmentImageDialog({
  open,
  name,
  load,
  onOpenChange,
}: {
  open: boolean
  name: string
  load: () => Promise<Blob>
  onOpenChange: (open: boolean) => void
}) {
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!open) return
    let active = true
    let objectUrl: string | null = null
    void load().then((blob) => {
      if (!active) return
      objectUrl = URL.createObjectURL(blob)
      setUrl(objectUrl)
    })
    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
      setUrl(null)
    }
  }, [load, open])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] w-[90vw] max-w-5xl items-center justify-center rounded-xl p-6">
        <DialogCloseButton className="top-4 right-4" />
        {url ? (
          <img src={url} alt={name} className="max-h-[80vh] max-w-full object-contain" />
        ) : (
          <span className="i-ri-loader-4-line size-6 animate-spin text-text-tertiary" />
        )}
      </DialogContent>
    </Dialog>
  )
}
