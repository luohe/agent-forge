import { render, screen, waitFor } from '@testing-library/react'
import Splash from '../splash'

const webAppAuthMocks = vi.hoisted(() => ({
  getWebAppPassport: vi.fn<(code: string) => string>(),
  setWebAppPassport: vi.fn(),
}))

const fetchAccessTokenMock = vi.hoisted(() => vi.fn())

const webAppState: { shareCode: string | null } = {
  shareCode: 'share-app',
}

vi.mock('@/context/web-app-context', () => ({
  useWebAppStore: (selector: (state: typeof webAppState) => unknown) => selector(webAppState),
}))

vi.mock('@/service/share', () => ({
  fetchAccessToken: (...args: unknown[]) => fetchAccessTokenMock(...args),
}))

vi.mock('@/service/webapp-auth', () => webAppAuthMocks)

describe('Splash', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    webAppState.shareCode = 'share-app'
    webAppAuthMocks.getWebAppPassport.mockReturnValue('')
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
})
