'use client'

/**
 * `OfflineLoginBindingModal` — Agent 详情页 access「Service API」卡片的登录态管理入口。
 *
 * 交互范式平移自 trigger 登录态面板:列表(authorize / re-authorize / revoke)+ 两步
 * 授权 dialog,差异只是 scope 固定为 service_api(app 级一条 (tool, domain) 绑定)。
 * Modal 关闭时不挂载 eligibility 查询(`enabled: open`),避免卡片常驻空跑后端。
 *
 * 弹窗壳与 trigger 编辑弹窗(trigger-card.tsx 的 FormDialog)逐点一致:
 * `sm:max-w-md` + `flex flex-col gap-4` + `system-md-semibold` 紧凑标题,保持体验统一。
 */
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { useTranslation } from 'react-i18next'
import { EligibilityList } from './eligibility-list'

export type OfflineLoginBindingModalProps = {
  appId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function OfflineLoginBindingModal({
  appId,
  open,
  onOpenChange,
}: OfflineLoginBindingModalProps) {
  const { t } = useTranslation()

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <div className="flex items-center justify-between">
            <div className="system-md-semibold text-text-primary">
              {t(($) => $['overview.triggerInfo.loginBinding.tab.title'], { ns: 'appOverview' })}
            </div>
          </div>
          <EligibilityList appId={appId} enabled={open} />
        </div>
      </DialogContent>
    </Dialog>
  )
}

export default OfflineLoginBindingModal
