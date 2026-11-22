'use client'

import { useCallback, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'

import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { cn } from '@langgenius/dify-ui/cn'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import { catalogQueryKeys, decodeCatalogPkg, uploadCatalogPkg, type PluginCatalogDecodeResult } from '@/service/plugin-catalog'
import { formatFileSize } from '@/utils/format'

type UploadDialogProps = {
  open: boolean
  onClose: () => void
  onSuccess: (category: string) => void
}

const isSupportedCategory = (category: string) => category === 'tool' || category === 'trigger'

/** 上传弹窗：拖放 / 选择 .difypkg → 只读展示 manifest → 确认上传。 */
export function UploadDialog({ open, onClose, onSuccess }: UploadDialogProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient()
  const getI18n = useRenderI18nObject()
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<PluginCatalogDecodeResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [dragging, setDragging] = useState(false)

  const reset = useCallback(() => {
    setFile(null)
    setPreview(null)
    setError(null)
    setUploading(false)
    setDragging(false)
  }, [])

  const handleFile = useCallback(async (next: File | null) => {
    setError(null)
    if (!next) return
    if (!next.name.endsWith('.difypkg')) {
      setError('请选择 .difypkg 文件')
      return
    }
    setFile(next)
    try {
      const decoded = await decodeCatalogPkg(next)
      setPreview(decoded)
      if (!isSupportedCategory(decoded.category))
        setError('包类型不是工具或触发器，已拒绝')
    }
    catch (e: any) {
      setError(catalogErrorMessage(e, '解析失败'))
      setPreview(null)
    }
  }, [])

  const submit = useCallback(async () => {
    if (!file || !preview) {
      setError('请先选择 .difypkg 文件')
      return
    }
    if (!isSupportedCategory(preview.category)) {
      setError('包类型不是工具或触发器，已拒绝')
      return
    }
    setUploading(true)
    try {
      const entry = await uploadCatalogPkg(file)
      await queryClient.invalidateQueries({ queryKey: catalogQueryKeys.all })
      onSuccess(entry.category)
      reset()
      onClose()
    }
    catch (e: any) {
      setError(catalogErrorMessage(e, '上传失败'))
    }
    finally {
      setUploading(false)
    }
  }, [file, onClose, onSuccess, preview, queryClient, reset])

  const close = () => {
    reset()
    onClose()
  }

  return (
    <Dialog open={open} onOpenChange={(value) => { if (!value) close() }}>
      <DialogContent className="w-[460px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl p-0">
        <div className="px-6 pt-5 pb-2">
          <h2 className="system-xl-semibold text-text-primary">上传 .difypkg</h2>
        </div>
        <div className="px-6 pt-2 pb-1">
          <div className="mb-3.5">
            <button
              type="button"
              onClick={() => inputRef.current?.click()}
              onDragOver={(event) => {
                event.preventDefault()
                setDragging(true)
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault()
                setDragging(false)
                void handleFile(event.dataTransfer.files?.[0] ?? null)
              }}
              className={cn(
                'flex w-full flex-col items-center gap-1.5 rounded-lg border border-dashed border-divider-deep bg-background-section px-3 py-[18px] system-xs-regular text-text-tertiary transition-colors hover:border-text-primary hover:bg-background-default-hover',
                dragging && 'border-text-primary bg-background-default-hover',
              )}
            >
              <span className="i-ri-upload-2-line size-[22px] text-text-quaternary" aria-hidden="true" />
              <span>点击或拖入 .difypkg 文件</span>
            </button>
            <input
              ref={inputRef}
              type="file"
              accept=".difypkg"
              className="hidden"
              onChange={(e) => {
                void handleFile(e.target.files?.[0] ?? null)
                e.target.value = ''
              }}
            />
            {file && (
              <div className="mt-2 flex items-center justify-between gap-2 system-xs-regular text-text-quaternary">
                <span className="truncate font-mono text-text-secondary">{file.name}</span>
                <span className="shrink-0">{formatFileSize(file.size)}</span>
              </div>
            )}
          </div>
          <div className="mb-3.5">
            <div className="mb-1 system-xs-regular text-text-secondary">manifest 解析结果（只读）</div>
            <div className="flex flex-col gap-1.5 rounded-lg border-[0.5px] border-components-panel-border bg-background-section px-3 py-2.5">
              {preview
                ? (
                    <>
                      <PreviewRow label="显示名称" value={getI18n(preview.label) || preview.name} />
                      <PreviewRow label="org" value={preview.org} mono />
                      <PreviewRow label="name" value={preview.name} mono />
                      <PreviewRow label="版本" value={`v${preview.version}`} />
                      <PreviewRow
                        label="类型"
                        value={preview.category === 'tool' ? '工具' : preview.category === 'trigger' ? '触发器' : `${preview.category}（不支持，拒绝上传）`}
                      />
                    </>
                  )
                : <span className="system-xs-regular text-text-quaternary">选择文件后展示解析结果</span>}
            </div>
          </div>
          <p className="min-h-4 system-xs-regular text-text-destructive">{error}</p>
        </div>
        <div className="flex justify-end gap-2 border-t border-divider-solid px-6 py-3">
          <Button variant="secondary" onClick={close}>取消</Button>
          <button
            type="button"
            className="inline-flex h-8 items-center justify-center gap-1 rounded-md bg-text-primary px-3.5 text-sm font-normal text-white transition-colors hover:bg-black disabled:cursor-not-allowed disabled:opacity-40"
            disabled={uploading || !preview || !file || !isSupportedCategory(preview.category)}
            onClick={submit}
          >
            {uploading && <span aria-hidden className="i-ri-loader-2-line size-3.5 animate-spin" />}
            上传并上架
          </button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function catalogErrorMessage(error: { response?: { message?: string, data?: { message?: string } } } | null, fallback: string) {
  const body = error?.response
  if (body && typeof body === 'object') {
    if (typeof body.message === 'string' && body.message)
      return body.message
    if (typeof body.data?.message === 'string' && body.data.message)
      return body.data.message
  }
  return fallback
}

function PreviewRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-2 system-xs-regular">
      <span className="text-text-tertiary">{label}</span>
      <span className={mono ? 'font-mono font-medium text-text-primary' : 'font-medium text-text-primary'}>{value}</span>
    </div>
  )
}
