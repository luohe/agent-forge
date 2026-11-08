'use client'

import * as React from 'react'
import { useTranslation } from 'react-i18next'
import AppUnavailable from '@/app/components/base/app-unavailable'
import { useSearchParams } from '@/next/navigation'
import JdSsoAuth from './components/jd-sso-auth'

function WebAppSignInContent() {
  const { t } = useTranslation()
  const searchParams = useSearchParams()
  const appCode = searchParams.get('app_code')
  const redirectUrl = searchParams.get('redirect_url')
  // 服务端 SSO 管线(/api/sso/login|callback)失败时 302 携带 message 落回本页;
  // 整页跳转到裸 JSON 响应会白屏,所以不能回 JSON,一律走这个 message 通道。
  const message = searchParams.get('message')

  return (
    <div className="flex h-full items-center justify-center px-6">
      <div className="flex w-full max-w-[400px] flex-col items-center gap-y-6">
        {message ? (
          <AppUnavailable className="size-auto" unknownReason={message} />
        ) : (
          <>
            <div className="flex flex-col items-center gap-y-2 text-center">
              <h1 className="system-2xl-semibold text-text-primary">
                {t(($) => $['webapp-auth.loginRequiredTitle'], { ns: 'share' })}
              </h1>
              <p className="system-sm-regular text-text-tertiary">
                {t(($) => $['webapp-auth.loginRequiredDesc'], { ns: 'share' })}
              </p>
            </div>
            <JdSsoAuth appCode={appCode} redirectUrl={redirectUrl} />
          </>
        )}
      </div>
    </div>
  )
}

export default React.memo(WebAppSignInContent)
