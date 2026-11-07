import type { AppData, AppMeta } from '@/models/share'
import { render, screen } from '@testing-library/react'
import AuthenticatedLayout from '../authenticated-layout'

type QueryState<TData> = {
  data?: TData
  error?: Error | null
  isLoading: boolean
  isFetching: boolean
}

const appInfoQueryState: QueryState<AppData> = {
  data: {
    app_id: 'app-id',
    custom_config: null,
    site: {
      title: 'Agent App',
    },
  },
  error: null,
  isLoading: false,
  isFetching: false,
}

const appParamsQueryState: QueryState<Record<string, unknown>> = {
  data: {
    user_input_form: [],
  },
  error: null,
  isLoading: false,
  isFetching: false,
}

const appMetaQueryState: QueryState<AppMeta> = {
  data: {
    tool_icons: {},
  },
  error: null,
  isLoading: false,
  isFetching: false,
}

vi.mock('@/service/use-share', () => ({
  useGetWebAppInfo: () => appInfoQueryState,
  useGetWebAppParams: () => appParamsQueryState,
  useGetWebAppMeta: () => appMetaQueryState,
}))

const resetQueryStates = () => {
  appInfoQueryState.data = {
    app_id: 'app-id',
    custom_config: null,
    site: {
      title: 'Agent App',
    },
  }
  appInfoQueryState.error = null
  appInfoQueryState.isLoading = false
  appInfoQueryState.isFetching = false

  appParamsQueryState.data = {
    user_input_form: [],
  }
  appParamsQueryState.error = null
  appParamsQueryState.isLoading = false
  appParamsQueryState.isFetching = false

  appMetaQueryState.data = {
    tool_icons: {},
  }
  appMetaQueryState.error = null
  appMetaQueryState.isLoading = false
  appMetaQueryState.isFetching = false
}

const renderLayout = () =>
  render(
    <AuthenticatedLayout>
      <div>Session chat content</div>
    </AuthenticatedLayout>,
  )

describe('AuthenticatedLayout', () => {
  beforeEach(() => {
    resetQueryStates()
  })

  it('should keep children mounted when existing app config is background refetching', () => {
    appInfoQueryState.isFetching = true
    appParamsQueryState.isFetching = true
    appMetaQueryState.isFetching = true

    renderLayout()

    expect(screen.getByText('Session chat content')).toBeInTheDocument()
  })

  it('should hide children while initial app config is loading', () => {
    appInfoQueryState.data = undefined
    appInfoQueryState.isLoading = true
    appInfoQueryState.isFetching = true

    renderLayout()

    expect(screen.queryByText('Session chat content')).not.toBeInTheDocument()
  })

  it('should show the app unavailable state when app info fails to load', () => {
    appInfoQueryState.data = undefined
    appInfoQueryState.error = new Error('site fetch failed')

    renderLayout()

    expect(screen.queryByText('Session chat content')).not.toBeInTheDocument()
  })

  it('should show the app offline state when the site is unavailable', () => {
    appInfoQueryState.data = undefined
    const offlineError = new Error('site unavailable') as Error & { code?: string }
    offlineError.code = 'site_unavailable'
    appInfoQueryState.error = offlineError

    renderLayout()

    expect(screen.queryByText('Session chat content')).not.toBeInTheDocument()
    expect(screen.queryByText('404')).not.toBeInTheDocument()
    expect(screen.getByText('share.common.appOffline')).toBeInTheDocument()
  })
})
