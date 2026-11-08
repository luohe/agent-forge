import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AccessMode } from '@/models/access-control'
import Splash from '../splash'

const webAppAuthMocks = vi.hoisted(() => ({
  getWebAppAccessToken: vi.fn<() => string>(),
  getWebAppPassport: vi.fn<(code: string) => string>(),
  setWebAppPassport: vi.fn(),
  webAppLoginStatus: vi.fn(),
  webAppLogout: vi.fn(),
}))

const fetchAccessTokenMock = vi.hoisted(() => vi.fn())
const routerReplaceMock = vi.hoisted(() => vi.fn())

const webAppState: { shareCode: string | null } = {
  shareCode: 'share-app',
}
const navigationState: { pathname: string; search: string } = {
  pathname: '/share-app',
  search: '',
}
const accessModeState: { accessMode: string; isLoading: boolean } = {
  accessMode: AccessMode.PUBLIC,
  isLoading: false,
}

vi.mock('@/context/web-app-context', () => ({
  useWebAppStore: (selector: (state: typeof webAppState) => unknown) => selector(webAppState),
}))

vi.mock('@/next/navigation', () => ({
  usePathname: () => navigationState.pathname,
  useSearchParams: () => new URLSearchParams(navigationState.search),
  useRouter: () => ({ replace: routerReplaceMock }),
}))

vi.mock('@/service/share', () => ({
  fetchAccessToken: (...args: unknown[]) => fetchAccessTokenMock(...args),
}))

vi.mock('@/service/use-share', () => ({
  useGetWebAppAccessModeByCode: (code: string | null) => ({
    data: code ? { accessMode: accessModeState.accessMode } : undefined,
    isLoading: accessModeState.isLoading,
  }),
}))

vi.mock('@/service/webapp-auth', () => webAppAuthMocks)

describe('Splash', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    webAppState.shareCode = 'share-app'
    navigationState.pathname = '/share-app'
    navigationState.search = ''
    accessModeState.accessMode = AccessMode.PUBLIC
    accessModeState.isLoading = false
    webAppAuthMocks.getWebAppAccessToken.mockReturnValue('')
    webAppAuthMocks.getWebAppPassport.mockReturnValue('')
    webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: false })
    webAppAuthMocks.webAppLogout.mockResolvedValue(undefined)
    fetchAccessTokenMock.mockResolvedValue({ access_token: 'fresh-passport' })
  })

  it('renders children without fetching when no share code is present', () => {
    webAppState.shareCode = null

    render(
      <Splash>
        <div>share application</div>
      </Splash>,
    )

    expect(screen.getByText('share application')).toBeInTheDocument()
    expect(fetchAccessTokenMock).not.toHaveBeenCalled()
  })

  it('bypasses the login gate on the webapp-signin page', () => {
    // shareCode 取自路径最后一段,登录页自身也会被解析为 code;
    // 门禁不得在登录页上自引用,否则无限重定向。
    navigationState.pathname = '/webapp-signin'
    navigationState.search = 'app_code=share-app'

    render(
      <Splash>
        <div>sign-in page</div>
      </Splash>,
    )

    expect(screen.getByText('sign-in page')).toBeInTheDocument()
    expect(fetchAccessTokenMock).not.toHaveBeenCalled()
    expect(routerReplaceMock).not.toHaveBeenCalled()
  })

  it('reuses the stored passport without fetching a new one', async () => {
    webAppAuthMocks.getWebAppPassport.mockReturnValue('stored-passport')

    render(
      <Splash>
        <div>share application</div>
      </Splash>,
    )

    await waitFor(() => {
      expect(screen.getByText('share application')).toBeInTheDocument()
    })
    expect(fetchAccessTokenMock).not.toHaveBeenCalled()
  })

  it('fetches and stores a passport when none is stored', async () => {
    render(
      <Splash>
        <div>share application</div>
      </Splash>,
    )

    await waitFor(() => {
      expect(screen.getByText('share application')).toBeInTheDocument()
    })
    expect(fetchAccessTokenMock).toHaveBeenCalledWith({ appCode: 'share-app' })
    expect(webAppAuthMocks.setWebAppPassport).toHaveBeenCalledWith('share-app', 'fresh-passport')
  })

  it('shows the app offline state when the passport request returns 404', async () => {
    fetchAccessTokenMock.mockRejectedValue(new Response(null, { status: 404 }))

    render(
      <Splash>
        <div>share application</div>
      </Splash>,
    )

    expect(await screen.findByText('share.common.appOffline')).toBeInTheDocument()
    expect(screen.queryByText('404')).not.toBeInTheDocument()
  })

  it('shows the app unavailable state for non-404 passport failures', async () => {
    fetchAccessTokenMock.mockRejectedValue(new Response(null, { status: 500 }))

    render(
      <Splash>
        <div>share application</div>
      </Splash>,
    )

    expect(await screen.findByText('share.common.appUnavailable')).toBeInTheDocument()
  })

  it('reruns the bootstrap when the user retries a generic passport failure', async () => {
    const user = userEvent.setup()
    fetchAccessTokenMock
      .mockRejectedValueOnce(new Response(null, { status: 500 }))
      .mockResolvedValue({ access_token: 'fresh-passport' })

    render(
      <Splash>
        <div>share application</div>
      </Splash>,
    )
    expect(await screen.findByText('share.common.appUnavailable')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'common.operation.retry' }))

    await waitFor(() => {
      expect(screen.getByText('share application')).toBeInTheDocument()
    })
    expect(webAppAuthMocks.setWebAppPassport).toHaveBeenCalledWith('share-app', 'fresh-passport')
  })

  describe('non-public access mode', () => {
    beforeEach(() => {
      accessModeState.accessMode = AccessMode.SPECIFIC_GROUPS_MEMBERS
    })

    it('redirects to sign-in when the visitor is not logged in', async () => {
      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )

      await waitFor(() => {
        expect(routerReplaceMock).toHaveBeenCalled()
      })
      const target = routerReplaceMock.mock.calls[0]?.[0] as string
      expect(target).toContain('/webapp-signin?app_code=share-app')
      expect(decodeURIComponent(target)).toContain(encodeURI(`${window.location.origin}/share-app`))
      expect(screen.queryByText('share application')).not.toBeInTheDocument()
      expect(fetchAccessTokenMock).not.toHaveBeenCalled()
    })

    it('continues the sign-in redirect when the visitor holds a login token', async () => {
      // SSO 登录后 access token 落在 cookie,login/status 未登录不阻塞,
      // /passport 凭 Authorization 头换出 webapp passport。
      webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: false })
      webAppAuthMocks.getWebAppAccessToken.mockReturnValue('login-token')

      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )

      await waitFor(() => {
        expect(screen.getByText('share application')).toBeInTheDocument()
      })
      expect(fetchAccessTokenMock).toHaveBeenCalledWith({ appCode: 'share-app' })
      expect(webAppAuthMocks.setWebAppPassport).toHaveBeenCalledWith('share-app', 'fresh-passport')
      expect(routerReplaceMock).not.toHaveBeenCalled()
    })

    it('exchanges a passport when the visitor is logged in', async () => {
      webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: true })

      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )

      await waitFor(() => {
        expect(screen.getByText('share application')).toBeInTheDocument()
      })
      expect(fetchAccessTokenMock).toHaveBeenCalledWith({ appCode: 'share-app' })
      expect(webAppAuthMocks.setWebAppPassport).toHaveBeenCalledWith('share-app', 'fresh-passport')
    })

    it('signs out and redirects to sign-in when the login token is rejected', async () => {
      webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: true })
      fetchAccessTokenMock.mockRejectedValue(
        new Response(JSON.stringify({ code: 'web_sso_auth_required', message: '' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      )

      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )

      await waitFor(() => {
        expect(routerReplaceMock).toHaveBeenCalled()
      })
      expect(webAppAuthMocks.webAppLogout).toHaveBeenCalledWith('share-app')
      const target = routerReplaceMock.mock.calls[0]?.[0] as string
      expect(target).toContain('/webapp-signin?app_code=share-app')
    })

    it('shows the app offline state for a 404 passport in non-public mode', async () => {
      webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: true })
      fetchAccessTokenMock.mockRejectedValue(new Response(null, { status: 404 }))

      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )

      expect(await screen.findByText('share.common.appOffline')).toBeInTheDocument()
      expect(routerReplaceMock).not.toHaveBeenCalled()
    })

    it('renders an access-denied dead end instead of signing out on web_app_access_denied', async () => {
      // 已登录但不在白名单:登出后重登仍会被拒,任何自动登出/跳转都会构成循环。
      webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: true })
      fetchAccessTokenMock.mockRejectedValue(
        new Response(JSON.stringify({ code: 'web_app_access_denied' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        }),
      )

      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )

      expect(await screen.findByText('share.webapp-auth.accessDenied')).toBeInTheDocument()
      expect(routerReplaceMock).not.toHaveBeenCalled()
      expect(webAppAuthMocks.webAppLogout).not.toHaveBeenCalled()
      expect(screen.queryByText('share application')).not.toBeInTheDocument()
    })

    it('re-runs the exchange after the user acknowledges the access-denied state', async () => {
      // 管理员加白后用户点确认:作废旧 passport 从头交换,无需手动刷页面。
      const user = userEvent.setup()
      webAppAuthMocks.webAppLoginStatus.mockResolvedValue({ userLoggedIn: true })
      fetchAccessTokenMock
        .mockRejectedValueOnce(
          new Response(JSON.stringify({ code: 'web_app_access_denied' }), {
            status: 403,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
        .mockResolvedValue({ access_token: 'fresh-passport' })

      render(
        <Splash>
          <div>share application</div>
        </Splash>,
      )
      expect(await screen.findByText('share.webapp-auth.accessDenied')).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: 'share.webapp-auth.accessDeniedAcknowledge' }))

      await waitFor(() => {
        expect(screen.getByText('share application')).toBeInTheDocument()
      })
      expect(webAppAuthMocks.setWebAppPassport).toHaveBeenLastCalledWith('share-app', 'fresh-passport')
    })
  })
})
