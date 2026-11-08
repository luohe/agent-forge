'use client'
import type { PropsWithChildren } from 'react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@langgenius/dify-ui/button'
import AppUnavailable from '@/app/components/base/app-unavailable'
import Loading from '@/app/components/base/loading'
import { useWebAppStore } from '@/context/web-app-context'
import { AccessMode } from '@/models/access-control'
import { usePathname, useRouter, useSearchParams } from '@/next/navigation'
import { isAccessDeniedError, isWebAppAuthRequiredError } from '@/service/attach-web-access-mode'
import { fetchAccessToken } from '@/service/share'
import { useGetWebAppAccessModeByCode } from '@/service/use-share'
import {
  getWebAppAccessToken,
  getWebAppPassport,
  setWebAppPassport,
  webAppLoginStatus,
  webAppLogout,
} from '@/service/webapp-auth'

const WEBAPP_SIGNIN_PATH = '/webapp-signin'

function Splash({ children }: PropsWithChildren) {
  const shareCode = useWebAppStore((s) => s.shareCode)
  const { t } = useTranslation()
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const router = useRouter()
  const isSigninPath = pathname.startsWith(WEBAPP_SIGNIN_PATH)
  const { data: accessModeResp, isLoading: isLoadingAccessMode } = useGetWebAppAccessModeByCode(
    shareCode && !isSigninPath ? shareCode : null,
  )
  const accessMode = accessModeResp?.accessMode
  const [isLoading, setIsLoading] = useState(true)
  const [unavailableShareCode, setUnavailableShareCode] = useState<string>()
  const [isOffline, setIsOffline] = useState(false)
  // 已登录但被门禁拒绝(private/private_all 白名单未命中)。死态渲染,
  // 绝不自动登出或重定向,否则与登录页构成无限循环。
  const [accessDenied, setAccessDenied] = useState(false)
  // 通用 unavailable 的重试计数:递增即重新跑一遍引导 effect。
  const [retryNonce, setRetryNonce] = useState(0)

  useEffect(() => {
    if (!shareCode || isSigninPath) return
    if (isLoadingAccessMode || !accessMode) return

    const buildSigninUrl = () => {
      const params = new URLSearchParams({ app_code: shareCode })
      const query = searchParams.toString()
      const currentUrl = `${window.location.origin}${pathname}${query ? `?${query}` : ''}`
      params.set('redirect_url', currentUrl)
      return `${WEBAPP_SIGNIN_PATH}?${params.toString()}`
    }

    const fetchAndStorePassport = async (): Promise<boolean> => {
      try {
        const { access_token } = await fetchAccessToken({ appCode: shareCode })
        setWebAppPassport(shareCode, access_token)
        return true
      } catch (error) {
        if (error instanceof Response && error.status === 404) {
          setIsOffline(true)
          setUnavailableShareCode(shareCode)
          return false
        }
        if (isWebAppAuthRequiredError(error)) {
          await webAppLogout(shareCode)
          router.replace(buildSigninUrl())
          return false
        }
        if (await isAccessDeniedError(error)) {
          setAccessDenied(true)
          return false
        }
        setUnavailableShareCode(shareCode)
        return false
      }
    }

    ;(async () => {
      // Non-public access mode: the login token must exist before the anonymous
      // passport is fetched — the /passport exchanger requires it.
      if (accessMode !== AccessMode.PUBLIC) {
        const { userLoggedIn } = await webAppLoginStatus(shareCode)
        if (!userLoggedIn && !getWebAppAccessToken()) {
          router.replace(buildSigninUrl())
          return
        }
        const ok = await fetchAndStorePassport()
        if (ok) setIsLoading(false)
        return
      }

      // Anonymous published session: only fetch a fresh passport when none is stored.
      if (getWebAppPassport(shareCode)) {
        setIsLoading(false)
        return
      }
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
  }, [shareCode, accessMode, isLoadingAccessMode, isSigninPath, pathname, searchParams, router, retryNonce])

  // 重跑整个引导:清掉失败态与 passport,等待 access_mode 重查后从头交换。
  // 「无访问权限」确认后同样走这里(管理员加白名单后用户点确认即可恢复)。
  const retryBootstrap = () => {
    setWebAppPassport(shareCode ?? '', '')
    setUnavailableShareCode(undefined)
    setAccessDenied(false)
    setIsOffline(false)
    setIsLoading(true)
    setRetryNonce(n => n + 1)
  }

  // 门禁拒绝的死态出口:登录身份仍在,但无权访问该应用。
  // 不做任何自动跳转——登录页拿到同一身份亦然,自动跳转只会循环。
  if (accessDenied) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-6">
        <AppUnavailable
          code={null}
          unknownReason={t(($) => $['webapp-auth.accessDenied'], { ns: 'share' })}
        />
        <Button variant="primary" onClick={retryBootstrap}>
          {t(($) => $['webapp-auth.accessDeniedAcknowledge'], { ns: 'share' })}
        </Button>
      </div>
    )
  }

  if (unavailableShareCode && unavailableShareCode === shareCode) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-6">
        <AppUnavailable
          code={isOffline ? null : undefined}
          unknownReason={isOffline ? t(($) => $['common.appOffline'], { ns: 'share' }) : undefined}
        />
        {!isOffline && (
          <Button onClick={retryBootstrap}>
            {t(($) => $['operation.retry'], { ns: 'common' })}
          </Button>
        )}
      </div>
    )
  }

  if (!shareCode) return <>{children}</>

  // 登录页自身会解析出 shareCode='webapp-signin';登录页不做任何鉴权门,
  // 也不进入 passport 引导(否则向自身无限重定向)。
  if (isSigninPath) return <>{children}</>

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
