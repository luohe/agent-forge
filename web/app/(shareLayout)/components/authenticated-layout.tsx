'use client'

import * as React from 'react'
import { useTranslation } from 'react-i18next'
import AppUnavailable from '@/app/components/base/app-unavailable'
import Loading from '@/app/components/base/loading'
import { useGetWebAppInfo, useGetWebAppMeta, useGetWebAppParams } from '@/service/use-share'

const SITE_UNAVAILABLE_CODE = 'site_unavailable'

const isSiteUnavailableError = (error: Error | null): boolean =>
  Boolean(error) && (error as Error & { code?: string }).code === SITE_UNAVAILABLE_CODE

const AuthenticatedLayout = ({ children }: { children: React.ReactNode }) => {
  const { t } = useTranslation()
  const {
    isLoading: isLoadingAppParams,
    data: appParams,
    error: appParamsError,
  } = useGetWebAppParams()
  const { isLoading: isLoadingAppInfo, data: appInfo, error: appInfoError } = useGetWebAppInfo()
  const { isLoading: isLoadingAppMeta, data: appMeta, error: appMetaError } = useGetWebAppMeta()

  const firstError = appInfoError || appParamsError || appMetaError
  if (firstError) {
    const isOffline = isSiteUnavailableError(firstError)
    return (
      <div className="flex h-full items-center justify-center">
        <AppUnavailable
          code={isOffline ? null : undefined}
          unknownReason={
            isOffline ? t(($) => $['common.appOffline'], { ns: 'share' }) : firstError.message
          }
        />
      </div>
    )
  }

  if (
    isLoadingAppInfo ||
    isLoadingAppParams ||
    isLoadingAppMeta ||
    !appInfo ||
    !appParams ||
    !appMeta
  ) {
    return (
      <div className="flex h-full items-center justify-center">
        <Loading />
      </div>
    )
  }
  return <>{children}</>
}

export default React.memo(AuthenticatedLayout)
