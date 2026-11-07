'use client'
import type { PropsWithChildren } from 'react'
import { useEffect, useState } from 'react'
import AppUnavailable from '@/app/components/base/app-unavailable'
import Loading from '@/app/components/base/loading'
import { useWebAppStore } from '@/context/web-app-context'
import { fetchAccessToken } from '@/service/share'
import { getWebAppPassport, setWebAppPassport } from '@/service/webapp-auth'

function Splash({ children }: PropsWithChildren) {
  const shareCode = useWebAppStore((s) => s.shareCode)
  const [isLoading, setIsLoading] = useState(true)
  const [unavailableShareCode, setUnavailableShareCode] = useState<string>()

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
        if (error instanceof Response && error.status === 404) {
          setUnavailableShareCode(shareCode)
          return
        }
        setUnavailableShareCode(shareCode)
      }
    })()
  }, [shareCode])

  if (unavailableShareCode && unavailableShareCode === shareCode) {
    return (
      <div className="flex h-full items-center justify-center">
        <AppUnavailable />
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
