'use client'

import { useTranslation } from 'react-i18next'

export function NodeMaintenanceNotice() {
  const { t } = useTranslation('agentV2')

  return (
    <div
      role="status"
      className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center"
    >
      <span aria-hidden className="i-ri-tools-line size-8 text-text-tertiary" />
      <p className="system-md-semibold text-text-primary">
        {t(($) => $['agentDetail.configure.preview.nodeMaintenanceTitle'])}
      </p>
      <p className="system-sm-regular text-text-tertiary">
        {t(($) => $['agentDetail.configure.preview.nodeMaintenanceDescription'])}
      </p>
    </div>
  )
}
