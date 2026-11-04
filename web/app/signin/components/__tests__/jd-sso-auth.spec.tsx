import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useLocale } from '@/context/i18n'
import { useSearchParams } from '@/next/navigation'
import { getBrowserTimezone } from '@/utils/timezone'
import JdSsoAuth from '../jd-sso-auth'

vi.mock('@/next/navigation', () => ({
  useSearchParams: vi.fn(),
}))

vi.mock('@/context/i18n', () => ({
  useLocale: vi.fn(),
}))

vi.mock('@/utils/timezone', () => ({
  getBrowserTimezone: vi.fn(),
}))

const mockUseSearchParams = vi.mocked(useSearchParams)
const mockUseLocale = vi.mocked(useLocale)
const mockGetBrowserTimezone = vi.mocked(getBrowserTimezone)

describe('JdSsoAuth', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockUseSearchParams.mockReturnValue(
      new URLSearchParams() as unknown as ReturnType<typeof useSearchParams>,
    )
    mockUseLocale.mockReturnValue('zh-Hans')
    mockGetBrowserTimezone.mockReturnValue('Asia/Shanghai')
  })

  describe('Rendering', () => {
    it('should render JD SSO login link pointing to /sso/login', () => {
      render(<JdSsoAuth />)

      const link = screen.getByRole('link', { name: 'login.withJdSso' })
      expect(link).toBeInTheDocument()
      expect(link.getAttribute('href')).toMatch(/\/sso\/login(\?|$)/)
    })

    it('should disable the inner button when disabled prop is set', () => {
      render(<JdSsoAuth disabled />)

      expect(screen.getByRole('button', { name: 'login.withJdSso' })).toBeDisabled()
    })
  })

  describe('Query params', () => {
    it('should carry timezone and locale into the sso login URL', () => {
      render(<JdSsoAuth />)

      const href = screen.getByRole('link', { name: 'login.withJdSso' }).getAttribute('href') ?? ''
      expect(href).toContain('timezone=Asia%2FShanghai')
      expect(href).toContain('language=zh-Hans')
    })

    it('should preserve invite token through the sso login URL', () => {
      mockUseSearchParams.mockReturnValue(
        new URLSearchParams('invite_token=invite-123') as unknown as ReturnType<
          typeof useSearchParams
        >,
      )

      render(<JdSsoAuth />)

      const href = screen.getByRole('link', { name: 'login.withJdSso' }).getAttribute('href') ?? ''
      expect(href).toContain('invite_token=invite-123')
      expect(href).toContain('timezone=Asia%2FShanghai')
      expect(href).toContain('language=zh-Hans')
    })

    it('should omit timezone when browser timezone is unavailable', () => {
      mockGetBrowserTimezone.mockReturnValue(undefined)

      render(<JdSsoAuth />)

      const href = screen.getByRole('link', { name: 'login.withJdSso' }).getAttribute('href') ?? ''
      expect(href).not.toContain('timezone=')
      expect(href).toContain('language=zh-Hans')
    })
  })
})
