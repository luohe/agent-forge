'use client'

import * as React from 'react'
import AppUnavailable from '@/app/components/base/app-unavailable'
import Loading from '@/app/components/base/loading'
import { useGetWebAppInfo, useGetWebAppMeta, useGetWebAppParams } from '@/service/use-share'

const AuthenticatedLayout = ({ children }: { children: React.ReactNode }) => {
  const {
    isLoading: isLoadingAppParams,
    data: appParams,
    error: appParamsError,
  } = useGetWebAppParams()
  const { isLoading: isLoadingAppInfo, data: appInfo, error: appInfoError } = useGetWebAppInfo()
  const { isLoading: isLoadingAppMeta, data: appMeta, error: appMetaError } = useGetWebAppMeta()

  const firstError = appInfoError || appParamsError || appMetaError
  if (firstError) {
    return (
      <div className="flex h-full items-center justify-center">
        <AppUnavailable unknownReason={firstError.message} />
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
