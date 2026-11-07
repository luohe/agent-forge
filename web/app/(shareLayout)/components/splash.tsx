'use client'
import type { PropsWithChildren } from 'react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import AppUnavailable from '@/app/components/base/app-unavailable'
import Loading from '@/app/components/base/loading'
import { useWebAppStore } from '@/context/web-app-context'
import { fetchAccessToken } from '@/service/share'
import { getWebAppPassport, setWebAppPassport } from '@/service/webapp-auth'

function Splash({ children }: PropsWithChildren) {
  const shareCode = useWebAppStore((s) => s.shareCode)
  const { t } = useTranslation()
  const [isLoading, setIsLoading] = useState(true)
  const [unavailableShareCode, setUnavailableShareCode] = useState<string>()
  const [isOffline, setIsOffline] = useState(false)

  useEffect(() => {
    if (!shareCode) return

    // Anonymous published session: only fetch a fresh passport when none is stored.
    if (getWebAppPassport(shareCode)) {
      setIsLoading(false)
      return
    }

    ;(async () => {
      try {
        const { access_token } = await fetchAccessToken({ appCode: shareCode })
        setWebAppPassport(shareCode, access_token)
        setIsLoading(false)
      } catch (error) {
        // The passport endpoint 404s when the site has been deleted or disabled.
        setIsOffline(error instanceof Response && error.status === 404)
        setUnavailableShareCode(shareCode)
      }
    })()
  }, [shareCode])

  if (unavailableShareCode && unavailableShareCode === shareCode) {
    return (
      <div className="flex h-full items-center justify-center">
        <AppUnavailable
          code={isOffline ? null : undefined}
          unknownReason={isOffline ? t(($) => $['common.appOffline'], { ns: 'share' }) : undefined}
        />
      </div>
    )
  }

  if (!shareCode) return <>{children}</>

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center">
        <Loading />
      </div>
    )
  }
  return <>{children}</>
}

export default Splash
