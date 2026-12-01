import type { ApiKeyModalProps } from '../api-key-modal'
import type { BaseFormProps } from '@/app/components/base/form/components/base/base-form'
import type { FormSchema } from '@/app/components/base/form/types'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import * as React from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render } from '@/test/console/render'
import { AuthCategory } from '../../types'

const { mockToast } = vi.hoisted(() => {
  const mockNotify = vi.fn()
  return {
    mockToast: {
      success: (message: string, options?: Record<string, unknown>) =>
        mockNotify({ type: 'success', message, ...options }),
      error: (message: string, options?: Record<string, unknown>) =>
        mockNotify({ type: 'error', message, ...options }),
      warning: (message: string, options?: Record<string, unknown>) =>
        mockNotify({ type: 'warning', message, ...options }),
      info: (message: string, options?: Record<string, unknown>) =>
        mockNotify({ type: 'info', message, ...options }),
      dismiss: vi.fn(),
      update: vi.fn(),
      promise: vi.fn(),
    },
  }
})

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: mockToast,
}))

vi.mock('@/context/account-state', async () => {
  const { createAccountStateModuleMock } = await import('@/test/console/state-fixture')
  return createAccountStateModuleMock(() => ({ userProfile: {} }))
})

vi.mock('@/service/use-triggers', () => ({
  useTriggerPluginDynamicOptions: () => ({ data: undefined, isLoading: false, error: null }),
}))

const mockAddPluginCredential = vi.fn().mockResolvedValue({})
const mockUpdatePluginCredential = vi.fn().mockResolvedValue({})
const mockCopy = vi.fn()

vi.mock('foxact/use-clipboard', () => ({
  useClipboard: () => ({ copied: false, copy: mockCopy }),
}))
const defaultCredentialSchemas = [
  { name: 'api_key', label: 'API Key', type: 'secret-input', required: true },
]
type MockFormValues = {
  isCheckValidated: boolean
  values: Record<string, unknown>
}

const defaultFormValues: MockFormValues = {
  isCheckValidated: true,
  values: { __name__: 'My Key', api_key: 'sk-123' },
}
let mockCredentialSchemas = defaultCredentialSchemas
let mockIsSchemaLoading = false
let mockFormValues = defaultFormValues
let mockUseRealAuthForm = false
const mockAuthFormProps = vi.fn()

vi.mock('../../hooks/use-credential', () => ({
  useAddPluginCredentialHook: () => ({
    mutateAsync: mockAddPluginCredential,
  }),
  useGetPluginCredentialSchemaHook: () => ({
    data: mockCredentialSchemas,
    isLoading: mockIsSchemaLoading,
  }),
  useUpdatePluginCredentialHook: () => ({
    mutateAsync: mockUpdatePluginCredential,
  }),
}))

vi.mock('../../../readme-panel/entrance', () => ({
  ReadmeEntrance: () => <div data-testid="readme-entrance" />,
}))

vi.mock('@/app/components/base/encrypted-bottom', () => ({
  EncryptedBottom: () => <div data-testid="encrypted-bottom" />,
}))

vi.mock('@/app/components/base/form/form-scenarios/auth', async (importOriginal) => {
  const { default: RealAuthForm } =
    await importOriginal<typeof import('@/app/components/base/form/form-scenarios/auth')>()
  const MockAuthFormValues = ({ ref, ...props }: BaseFormProps) => {
    mockAuthFormProps(props)
    React.useImperativeHandle(ref as React.Ref<unknown>, () => ({
      getFormValues: () => mockFormValues,
    }))
    return <div data-testid="auth-form" />
  }
  const MockAuthForm = (props: BaseFormProps) =>
    mockUseRealAuthForm ? <RealAuthForm {...props} /> : <MockAuthFormValues {...props} />

  return {
    default: MockAuthForm,
  }
})

const basePayload = {
  category: AuthCategory.tool,
  provider: 'test-provider',
}

const PopoverModalHarness = ({
  ApiKeyModal,
  onClose,
  onPopoverClose,
}: {
  ApiKeyModal: React.FC<ApiKeyModalProps>
  onClose: () => void
  onPopoverClose: () => void
}) => {
  const [open, setOpen] = React.useState(true)

  return (
    <Popover
      open={open}
      onOpenChange={(nextOpen) => {
        setOpen(nextOpen)
        if (!nextOpen) onPopoverClose()
      }}
    >
      <PopoverTrigger render={<button type="button">Credentials</button>} />
      <PopoverContent>
        <div data-testid="credential-popover">
          <ApiKeyModal
            open={open}
            onOpenChange={setOpen}
            pluginPayload={basePayload}
            onClose={onClose}
          />
        </div>
      </PopoverContent>
    </Popover>
  )
}

const ControlledModalHarness = ({
  ApiKeyModal,
  onClose,
}: {
  ApiKeyModal: React.FC<ApiKeyModalProps>
  onClose: () => void
}) => {
  const [open, setOpen] = React.useState(true)

  return (
    <>
      <div data-testid="modal-open-state">{String(open)}</div>
      <ApiKeyModal
        open={open}
        onOpenChange={setOpen}
        pluginPayload={basePayload}
        onClose={onClose}
      />
    </>
  )
}

describe('ApiKeyModal', () => {
  let ApiKeyModal: React.FC<ApiKeyModalProps>

  beforeEach(async () => {
    vi.clearAllMocks()
    mockCredentialSchemas = defaultCredentialSchemas
    mockIsSchemaLoading = false
    mockFormValues = defaultFormValues
    mockUseRealAuthForm = false
    mockAddPluginCredential.mockResolvedValue({})
    mockUpdatePluginCredential.mockResolvedValue({})
    const mod = await import('../api-key-modal')
    ApiKeyModal = mod.default
  })

  it('should render modal with correct title', () => {
    render(<ApiKeyModal pluginPayload={basePayload} />)

    expect(screen.getByRole('heading', { name: 'plugin.auth.useApiAuth' })).toBeInTheDocument()
  })

  it('should render auth form when data is loaded', () => {
    render(<ApiKeyModal pluginPayload={basePayload} />)

    expect(screen.getByTestId('auth-form')).toBeInTheDocument()
  })

  it('should configure on-demand capability groups for SSH-only Coding credentials', () => {
    mockCredentialSchemas = [
      { name: 'ssh_private_key', label: 'SSH Private Key', type: 'secret-input', required: false },
      { name: 'private_token', label: 'API Token', type: 'secret-input', required: false },
      { name: 'enable_push', label: 'Git Push', type: 'select', required: false },
    ]

    render(<ApiKeyModal pluginPayload={{ ...basePayload, provider: 'coding_tools' }} />)

    expect(screen.getByRole('note')).toHaveTextContent('plugin.auth.credentialGroups.notice')
    expect(mockAuthFormProps).toHaveBeenCalledWith(
      expect.objectContaining({
        formGroups: [
          expect.objectContaining({
            id: 'git-credentials',
            badge: 'plugin.auth.credentialGroups.onDemand',
            description: 'plugin.auth.credentialGroups.gitSshDescription',
            fields: ['ssh_private_key', 'enable_push'],
          }),
          expect.objectContaining({
            id: 'api-token',
            badge: 'plugin.auth.credentialGroups.onDemand',
            description: 'plugin.auth.credentialGroups.apiDescription',
            fields: ['private_token'],
          }),
        ],
      }),
    )
  })

  it('should enable SSH private-key copying through the real form when Coding schema omits showCopy', async () => {
    const privateKey =
      '-----BEGIN OPENSSH PRIVATE KEY-----\nsecret\n-----END OPENSSH PRIVATE KEY-----'
    const sshSchema = {
      name: 'ssh_private_key',
      label: 'SSH Private Key',
      type: 'secret-input',
      required: false,
    }
    mockUseRealAuthForm = true
    mockCredentialSchemas = [
      sshSchema,
      { name: 'private_token', label: 'API Token', type: 'secret-input', required: false },
    ]

    render(
      <ApiKeyModal
        pluginPayload={{ ...basePayload, provider: 'langgenius/coding-tools:0.2.3' }}
        editValues={{ ssh_private_key: privateKey }}
      />,
    )

    const gitGroup = screen.getByRole('group', {
      name: 'plugin.auth.credentialGroups.git',
    })
    const apiGroup = screen.getByRole('group', { name: 'plugin.auth.credentialGroups.api' })
    const copyButton = within(gitGroup).getByRole('button', {
      name: 'appOverview.overview.appInfo.embedded.copy',
    })
    expect(document.getElementById('ssh_private_key')?.tagName).toBe('TEXTAREA')
    expect(
      within(apiGroup).queryByRole('button', {
        name: 'appOverview.overview.appInfo.embedded.copy',
      }),
    ).not.toBeInTheDocument()
    expect(sshSchema).not.toHaveProperty('showCopy')

    await userEvent.click(copyButton)
    expect(mockCopy).toHaveBeenCalledWith(privateKey)
  })

  it('should keep grouping legacy Coding credentials without requiring transport fields', () => {
    mockCredentialSchemas = [
      { name: 'git_username', label: 'ERP', type: 'text-input', required: false },
      { name: 'git_secret', label: 'Password', type: 'secret-input', required: false },
      { name: 'private_token', label: 'API Token', type: 'secret-input', required: false },
      { name: 'enable_push', label: 'Git Push', type: 'select', required: false },
    ]

    render(<ApiKeyModal pluginPayload={{ ...basePayload, provider: 'coding_tools' }} />)

    expect(mockAuthFormProps).toHaveBeenCalledWith(
      expect.objectContaining({
        formGroups: [
          expect.objectContaining({
            id: 'git-credentials',
            description: 'plugin.auth.credentialGroups.gitLegacyDescription',
            fields: ['git_username', 'git_secret', 'enable_push'],
          }),
          expect.objectContaining({
            id: 'api-token',
            fields: ['private_token'],
          }),
        ],
      }),
    )
  })

  it('should use neutral transport copy when SSH and legacy Coding credentials coexist', () => {
    mockCredentialSchemas = [
      { name: 'git_username', label: 'ERP', type: 'text-input', required: false },
      { name: 'git_secret', label: 'Password', type: 'secret-input', required: false },
      { name: 'ssh_private_key', label: 'SSH Private Key', type: 'secret-input', required: false },
      { name: 'enable_push', label: 'Git Push', type: 'select', required: false },
    ]

    render(<ApiKeyModal pluginPayload={{ ...basePayload, provider: 'coding_tools' }} />)

    expect(mockAuthFormProps).toHaveBeenCalledWith(
      expect.objectContaining({
        formGroups: [
          expect.objectContaining({
            id: 'git-credentials',
            description: 'plugin.auth.credentialGroups.gitTransportDescription',
            fields: ['git_username', 'git_secret', 'ssh_private_key', 'enable_push'],
          }),
        ],
      }),
    )
  })

  it.each(['test-provider', '__proto__', 'constructor', 'toString'])(
    'should not apply Coding presentation or inherited registry keys to provider %s',
    (provider) => {
      mockCredentialSchemas = [
        {
          name: 'ssh_private_key',
          label: 'SSH Private Key',
          type: 'secret-input',
          required: false,
        },
        { name: 'private_token', label: 'API Token', type: 'secret-input', required: false },
      ]

      render(<ApiKeyModal pluginPayload={{ ...basePayload, provider }} />)

      expect(screen.queryByRole('note')).not.toBeInTheDocument()
      expect(mockAuthFormProps).toHaveBeenCalledWith(expect.objectContaining({ formGroups: [] }))
      const props = mockAuthFormProps.mock.calls.at(-1)?.[0] as BaseFormProps
      expect(
        props.formSchemas?.find((schema) => schema.name === 'ssh_private_key'),
      ).not.toHaveProperty('showCopy')
    },
  )

  it('should prefer formSchemas prop and apply schema defaults', () => {
    const customSchemas: FormSchema[] = [
      {
        name: 'custom_api_key',
        label: 'Custom API Key',
        type: 'secret-input' as FormSchema['type'],
        required: true,
        default: 'default-key',
      },
    ]

    render(<ApiKeyModal pluginPayload={basePayload} formSchemas={customSchemas} />)

    expect(mockAuthFormProps).toHaveBeenCalledWith(
      expect.objectContaining({
        formSchemas: expect.arrayContaining([expect.objectContaining({ name: 'custom_api_key' })]),
        defaultValues: expect.objectContaining({
          custom_api_key: 'default-key',
        }),
      }),
    )
  })

  it('should not render auth form when credential schema is empty', () => {
    mockCredentialSchemas = []

    render(<ApiKeyModal pluginPayload={basePayload} />)

    expect(screen.queryByTestId('auth-form')).not.toBeInTheDocument()
  })

  it('should not submit when form ref is unavailable', () => {
    mockCredentialSchemas = []

    render(<ApiKeyModal pluginPayload={basePayload} />)

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    expect(mockAddPluginCredential).not.toHaveBeenCalled()
  })

  it('should disable actions while loading credential schema', () => {
    mockIsSchemaLoading = true

    render(<ApiKeyModal pluginPayload={basePayload} />)

    expect(screen.queryByTestId('auth-form')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'common.operation.save' })).toBeDisabled()
  })

  it('should show remove button when editValues is provided', () => {
    render(<ApiKeyModal pluginPayload={basePayload} editValues={{ api_key: 'existing' }} />)

    expect(screen.getByRole('button', { name: 'common.operation.remove' })).toBeInTheDocument()
  })

  it('should not show remove button in add mode', () => {
    render(<ApiKeyModal pluginPayload={basePayload} />)

    expect(
      screen.queryByRole('button', { name: 'common.operation.remove' }),
    ).not.toBeInTheDocument()
  })

  it('should call onClose when close button clicked', () => {
    const mockOnClose = vi.fn()
    render(<ApiKeyModal pluginPayload={basePayload} onClose={mockOnClose} />)

    fireEvent.click(screen.getByRole('button', { name: /Close|operation.close/ }))
    expect(mockOnClose).toHaveBeenCalled()
  })

  it('should call onClose after controlled cancel closes the modal', async () => {
    const mockOnClose = vi.fn()
    render(<ControlledModalHarness ApiKeyModal={ApiKeyModal} onClose={mockOnClose} />)

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.cancel' }))

    await waitFor(() => {
      expect(screen.getByTestId('modal-open-state')).toHaveTextContent('false')
    })
    expect(mockOnClose).toHaveBeenCalled()
  })

  it('should close through controlled open state when cancel is clicked', async () => {
    const mockOnClose = vi.fn()
    render(<ControlledModalHarness ApiKeyModal={ApiKeyModal} onClose={mockOnClose} />)

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.cancel' }))

    await waitFor(() => {
      expect(screen.getByTestId('modal-open-state')).toHaveTextContent('false')
    })
    expect(mockOnClose).toHaveBeenCalled()
  })

  it('should call addPluginCredential on confirm in add mode', async () => {
    const mockOnClose = vi.fn()
    const mockOnUpdate = vi.fn()
    render(
      <ApiKeyModal pluginPayload={basePayload} onClose={mockOnClose} onUpdate={mockOnUpdate} />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    await waitFor(() => {
      expect(mockAddPluginCredential).toHaveBeenCalledWith(
        expect.objectContaining({
          type: 'api-key',
          name: 'My Key',
          visibility: 'all_team_members',
        }),
      )
    })
  })

  it('selects credential visibility through the native trigger', async () => {
    const user = userEvent.setup()
    render(<ApiKeyModal pluginPayload={basePayload} />)

    const trigger = screen.getByRole('button', { name: /permissionsAllMember/ })
    expect(trigger).toHaveAttribute('type', 'button')
    await user.click(trigger)
    const permissionDialog = screen.getByRole('dialog', { name: /auth.whoCanUse/ })
    const permissionGroup = within(permissionDialog).getByRole('radiogroup', {
      name: /auth.whoCanUse/,
    })
    const allMembers = within(permissionGroup).getByRole('radio', {
      name: /permissionsAllMember/,
    })
    const onlyMe = within(permissionGroup).getByRole('radio', { name: /permissionsOnlyMe/ })
    expect(allMembers).toBeChecked()

    allMembers.focus()
    await user.keyboard('{ArrowUp}')
    expect(onlyMe).toBeChecked()
    expect(permissionDialog).toBeInTheDocument()

    await user.click(onlyMe)
    await user.click(screen.getByRole('button', { name: 'common.operation.save' }))

    await waitFor(() => {
      expect(mockAddPluginCredential).toHaveBeenCalledWith(
        expect.objectContaining({ visibility: 'only_me' }),
      )
    })
  })

  it('disables the credential visibility trigger with the modal', () => {
    render(<ApiKeyModal pluginPayload={basePayload} disabled />)

    expect(screen.getByRole('button', { name: /permissionsAllMember/ })).toBeDisabled()
  })

  it('should use empty credential name when authorization name is blank in add mode', async () => {
    mockFormValues = { isCheckValidated: true, values: { api_key: 'sk-123' } }

    render(<ApiKeyModal pluginPayload={basePayload} />)

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    await waitFor(() => {
      expect(mockAddPluginCredential).toHaveBeenCalledWith(
        expect.objectContaining({
          name: '',
        }),
      )
    })
  })

  it('should not submit when form validation fails', () => {
    mockFormValues = { isCheckValidated: false, values: {} }

    render(<ApiKeyModal pluginPayload={basePayload} />)

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    expect(mockAddPluginCredential).not.toHaveBeenCalled()
    expect(mockUpdatePluginCredential).not.toHaveBeenCalled()
  })

  it('should ignore repeated confirm while an action is in progress', async () => {
    let repeatedClickTriggered = false
    mockAddPluginCredential.mockImplementationOnce(async () => {
      if (!repeatedClickTriggered) {
        repeatedClickTriggered = true
        fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))
      }
      return {}
    })

    render(<ApiKeyModal pluginPayload={basePayload} />)

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    await waitFor(() => {
      expect(mockAddPluginCredential).toHaveBeenCalledTimes(1)
    })
  })

  it('should call updatePluginCredential on confirm in edit mode', async () => {
    render(
      <ApiKeyModal
        pluginPayload={basePayload}
        editValues={{ api_key: 'existing', __credential_id__: 'cred-1' }}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    await waitFor(() => {
      expect(mockUpdatePluginCredential).toHaveBeenCalled()
    })
  })

  it('should use empty credential name when authorization name is blank in edit mode', async () => {
    mockFormValues = {
      isCheckValidated: true,
      values: { api_key: 'updated', __credential_id__: 'cred-1' },
    }

    render(
      <ApiKeyModal
        pluginPayload={basePayload}
        editValues={{ api_key: 'existing', __credential_id__: 'cred-1' }}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.save' }))

    await waitFor(() => {
      expect(mockUpdatePluginCredential).toHaveBeenCalledWith(
        expect.objectContaining({
          name: '',
        }),
      )
    })
  })

  it('should call onRemove when remove button clicked', () => {
    const mockOnRemove = vi.fn()
    render(
      <ApiKeyModal
        pluginPayload={basePayload}
        editValues={{ api_key: 'existing' }}
        onRemove={mockOnRemove}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'common.operation.remove' }))
    expect(mockOnRemove).toHaveBeenCalled()
  })

  it('should stay open when clicking inside the modal from a popover', async () => {
    // Use userEvent instead of fireEvent to avoid CI flakiness: userEvent
    // awaits React act() between pointer/mouse/click so base-ui's dialog
    // popup ref is guaranteed committed before outside-click detection runs.
    const user = userEvent.setup()
    const mockOnClose = vi.fn()
    const mockOnPopoverClose = vi.fn()

    render(
      <PopoverModalHarness
        ApiKeyModal={ApiKeyModal}
        onClose={mockOnClose}
        onPopoverClose={mockOnPopoverClose}
      />,
    )

    const form = await screen.findByTestId('auth-form')

    await user.click(form)

    expect(mockOnClose).not.toHaveBeenCalled()
    expect(mockOnPopoverClose).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('should close on backdrop click through controlled open state', async () => {
    const mockOnClose = vi.fn()
    render(<ControlledModalHarness ApiKeyModal={ApiKeyModal} onClose={mockOnClose} />)

    const backdrop = document.querySelector('.bg-background-overlay')
    if (!backdrop) throw new Error('Expected dialog backdrop to render')

    fireEvent.pointerDown(backdrop)
    fireEvent.mouseDown(backdrop)
    fireEvent.click(backdrop)

    await waitFor(() => {
      expect(screen.getByTestId('modal-open-state')).toHaveTextContent('false')
    })
    expect(mockOnClose).toHaveBeenCalled()
  })

  it('should close on backdrop click when nested inside another dialog', async () => {
    const mockOnClose = vi.fn()
    render(
      <Dialog open>
        <DialogContent backdropClassName="bg-transparent">
          <ControlledModalHarness ApiKeyModal={ApiKeyModal} onClose={mockOnClose} />
        </DialogContent>
      </Dialog>,
    )

    const backdrop = document.querySelector('.bg-background-overlay')
    expect(backdrop).toBeInTheDocument()

    fireEvent.pointerDown(backdrop!)
    fireEvent.mouseDown(backdrop!)
    fireEvent.click(backdrop!)

    await waitFor(() => {
      expect(screen.getByTestId('modal-open-state')).toHaveTextContent('false')
    })
    expect(mockOnClose).toHaveBeenCalled()
  })

  it('should render readme entrance when detail is provided', () => {
    const payload = { ...basePayload, detail: { name: 'Test' } as never }
    render(<ApiKeyModal pluginPayload={payload} />)

    expect(screen.getByTestId('readme-entrance')).toBeInTheDocument()
  })
})
