import { screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { renderWithConsoleQuery as render } from '@/test/console/query-data'
import { ToolType } from '../../../workflow-shared/block-selector/types'
import Empty from '../empty'

vi.mock('@/hooks/use-theme', () => ({ default: () => ({ theme: 'light' }) }))

describe('Empty', () => {
  it.each([
    [ToolType.Custom, '/integrations/tools/api'],
    [ToolType.MCP, '/integrations/tools/mcp'],
  ])('links the %s empty state to its integration page', (type, href) => {
    render(<Empty type={type} />)

    expect(screen.getByRole('link')).toHaveAttribute('href', href)
  })

  it('does not offer installation navigation in an agent empty state', () => {
    render(<Empty type={ToolType.Custom} isAgent />)

    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
})
