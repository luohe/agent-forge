'use client'
/**
 * Aihubmix 旧配置迁移横幅（agent-model-config 契约 §8 前端入口）。
 *
 * 检测到旧插件凭据可迁移条目时展示；点击打开预览 Drawer 核对映射后确认导入。
 * 关闭按钮仅本会话隐藏（迁移未完成前下次进入仍提示）。
 */
import { Button } from '@langgenius/dify-ui/button'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useAihubmixImportPreview } from '@/service/use-model-configs'
import ImportDrawer from './import-drawer'

const ImportBanner = () => {
  const { t } = useTranslation()
  const { data: preview } = useAihubmixImportPreview()
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [dismissed, setDismissed] = useState(false)

  const items = preview?.items ?? []
  if (dismissed || items.length === 0) return null

  return (
    <>
      <div
        role="status"
        className="flex items-center gap-2 rounded-xl border border-components-panel-border bg-components-panel-bg p-3"
      >
        <span aria-hidden className="i-ri-information-line size-4 shrink-0 text-text-accent" />
        <div className="min-w-0 flex-1 system-sm-regular text-text-secondary">
          {t(($) => $['modelConfig.import.banner'], { ns: 'common', count: items.length })}
        </div>
        <Button variant="primary" size="small" onClick={() => setDrawerOpen(true)}>
          {t(($) => $['modelConfig.import.bannerAction'], { ns: 'common' })}
        </Button>
        <button
          type="button"
          aria-label={t(($) => $['modelConfig.import.dismiss'], { ns: 'common' })}
          onClick={() => setDismissed(true)}
          className="flex size-6 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover"
        >
          <span aria-hidden className="i-ri-close-line size-4" />
        </button>
      </div>
      {drawerOpen && preview && <ImportDrawer preview={preview} onClose={() => setDrawerOpen(false)} />}
    </>
  )
}

export default ImportBanner
