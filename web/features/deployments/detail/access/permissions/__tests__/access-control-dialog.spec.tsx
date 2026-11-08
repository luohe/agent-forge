import type { ReactElement } from 'react'
import { AccessSubjectType } from '@dify/contracts/enterprise/types.gen'
import { fireEvent, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { DeploymentAccessControlDialog } from '../access-control-dialog'

const mockUseSearchAccessSubjects = vi.hoisted(() => vi.fn())

vi.mock('@/service/access-control/use-access-subjects', () => ({
  useSearchAccessSubjects: (...args: unknown[]) => mockUseSearchAccessSubjects(...args),
}))

const render = (ui: ReactElement) => renderWithConsoleQuery(ui)

describe('DeploymentAccessControlDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockUseSearchAccessSubjects.mockReturnValue({
      data: { pages: [] },
      fetchNextPage: vi.fn(),
      isFetchingNextPage: false,
      isLoading: false,
    })
  })

  it('should submit the selected deployment access subjects', () => {
    const handleSubmit = vi.fn()

    render(
      <DeploymentAccessControlDialog
        open
        initialKind="specific"
        initialSubjects={[
          {
            id: 'group-1',
            subjectType: AccessSubjectType.ACCESS_SUBJECT_TYPE_GROUP,
            name: 'Group One',
            memberCount: 2,
          },
          {
            id: 'member-1',
            subjectType: AccessSubjectType.ACCESS_SUBJECT_TYPE_ACCOUNT,
            name: 'Member One',
          },
        ]}
        onClose={vi.fn()}
        onSubmit={handleSubmit}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.confirm' }))

    expect(handleSubmit).toHaveBeenCalledWith('specific', [
      {
        id: 'group-1',
        subjectType: AccessSubjectType.ACCESS_SUBJECT_TYPE_GROUP,
        name: 'Group One',
        memberCount: 2,
      },
      {
        id: 'member-1',
        subjectType: AccessSubjectType.ACCESS_SUBJECT_TYPE_ACCOUNT,
        name: 'Member One',
      },
    ])
  })

  describe('public access control', () => {
    it('should allow selecting the public option', () => {
      const handleSubmit = vi.fn()

      render(
        <DeploymentAccessControlDialog
          open
          initialKind="organization"
          initialSubjects={[]}
          onClose={vi.fn()}
          onSubmit={handleSubmit}
        />,
      )

      const publicOption = screen.getByRole('radio', {
        name: 'app.accessControlDialog.accessItems.anyone',
      })
      expect(publicOption).not.toHaveAttribute('data-disabled')

      fireEvent.click(publicOption)
      fireEvent.click(screen.getByRole('button', { name: 'common.operation.confirm' }))

      expect(handleSubmit).toHaveBeenCalledWith('anyone', [])
    })
  })
})
