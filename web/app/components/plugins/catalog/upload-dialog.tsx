'use client'

import { useCallback, useRef, useState } from 'react'

import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import { decodeCatalogPkg, uploadCatalogPkg, type PluginCatalogDecodeResult } from '@/service/plugin-catalog'

type UploadDialogProps = {
  open: boolean
  onClose: () => void
  onSuccess: () => void
}

/** 上传弹窗：拖放 / 选择 .difypkg → 只读展示 manifest → 确认上传。 */
export function UploadDialog({ open, onClose, onSuccess }: UploadDialogProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const getI18n = useRenderI18nObject()
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<PluginCatalogDecodeResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)

  const reset = useCallback(() => {
    setFile(null)
    setPreview(null)
    setError(null)
    setUploading(false)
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
      setPreview(await decodeCatalogPkg(next))
    }
    catch (e: any) {
      setError(e?.response?.data?.message ?? '解析失败')
      setPreview(null)
    }
  }, [])

  const submit = useCallback(async () => {
    if (!file) return
    setUploading(true)
    try {
      await uploadCatalogPkg(file)
      onSuccess()
      reset()
      onClose()
    }
    catch (e: any) {
      setError(e?.response?.data?.message ?? '上传失败')
    }
    finally {
      setUploading(false)
    }
  }, [file, onClose, onSuccess, reset])

  return (
    <Dialog open={open} onOpenChange={(value) => { if (!value) { reset(); onClose() } }}>
      <DialogContent className="w-[560px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-2xl p-0">
        <div className="border-b border-divider-subtle px-5 py-4">
          <h2 className="system-md-semibold text-text-primary">上传 .difypkg</h2>
        </div>
        <div className="px-5 py-4">
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="flex w-full flex-col items-center gap-2 rounded-lg border border-dashed border-divider-deep px-4 py-8 text-text-tertiary hover:border-text-accent hover:text-text-secondary"
          >
            <span className="i-ri-upload-2-line size-6" aria-hidden="true" />
            <span className="system-xs-regular">点击或拖入 .difypkg 文件</span>
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".difypkg"
            className="hidden"
            onChange={(e) => handleFile(e.target.files?.[0] ?? null)}
          />
          {file && (
            <div className="mt-2 flex items-center justify-between system-xs-regular text-text-tertiary">
              <span className="font-mono truncate">{file.name}</span>
              <span>{file.size}</span>
            </div>
          )}
          {preview && (
            <div className="mt-3 rounded-lg border border-divider-subtle bg-background-section-burn px-3 py-2">
              <div className="system-xs-medium text-text-tertiary">manifest 解析结果（只读）</div>
              <PreviewRow label="显示名称" value={getI18n(preview.label) || preview.name} />
              <PreviewRow label="org" value={preview.org} mono />
              <PreviewRow label="name" value={preview.name} mono />
              <PreviewRow label="版本" value={`v${preview.version}`} />
              <PreviewRow label="类型" value={preview.category === 'tool' ? '工具' : preview.category === 'trigger' ? '触发器' : `${preview.category}（不支持，拒绝上传）`} />
            </div>
          )}
          {error && <p className="mt-2 system-xs-regular text-text-destructive">{error}</p>}
        </div>
        <div className="flex justify-end gap-2 border-t border-divider-subtle px-5 py-3">
          <Button variant="secondary" onClick={() => { reset(); onClose() }}>取消</Button>
          <Button variant="primary" loading={uploading} disabled={!preview || !file} onClick={submit}>上传并上架</Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function PreviewRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-2 py-0.5 system-xs-regular">
      <span className="text-text-tertiary">{label}</span>
      <span className={mono ? 'font-mono text-text-primary' : 'text-text-primary'}>{value}</span>
    </div>
  )
}
