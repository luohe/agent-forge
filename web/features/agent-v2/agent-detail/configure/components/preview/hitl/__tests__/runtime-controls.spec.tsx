import type { Model } from '@/app/components/header/account-setting/model-provider-page/declarations'
import { render, screen } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { RuntimeControls } from '../runtime-controls'

vi.mock('@/app/components/header/account-setting/model-provider-page/model-selector', () => ({
  default: ({
    modelList,
    onSelect,
  }: {
    modelList: Model[]
    onSelect?: (model: { provider: string; model: string }) => void
  }) => (
    <button
      type="button"
      data-testid="model-selector"
      onClick={() => onSelect?.({ provider: 'anthropic', model: 'allowed' })}
    >
      {modelList
        .flatMap((item) => item.models)
        .map((model) => model.model)
        .join(',')}
    </button>
  ),
}))

const modelList = [
  {
    provider: 'anthropic',
    models: [{ model: 'allowed' }, { model: 'forbidden' }],
  },
] as Model[]

const noop = async () => {}

describe('RuntimeControls', () => {
  it('keeps controls read-only when trusted candidates are unknown', () => {
    render(
      <RuntimeControls
        runtimeState={{
          model: 'allowed',
          permissionMode: 'default',
          availablePermissionModes: [],
          availableModels: [],
        }}
        modelList={modelList}
        setPermissionMode={noop}
        setModel={noop}
      />,
    )

    expect(
      screen.getByLabelText('agentV2.agentDetail.configure.preview.hitl.runtime.permission'),
    ).toHaveTextContent('agentV2.agentDetail.configure.preview.hitl.runtime.default')
    expect(screen.queryByTestId('model-selector')).not.toBeInTheDocument()
  })

  it('shows a persistent permission menu with supported candidates and descriptions', async () => {
    const user = userEvent.setup()
    render(
      <RuntimeControls
        runtimeState={{
          model: null,
          permissionMode: 'default',
          availablePermissionModes: [
            'default',
            'acceptEdits',
            'plan',
            'auto',
            'bypassPermissions',
            'dontAsk',
          ],
          availableModels: [],
        }}
        setPermissionMode={noop}
        setModel={noop}
      />,
    )

    const trigger = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.hitl.runtime.permission',
    })
    expect(trigger).toHaveTextContent('agentV2.agentDetail.configure.preview.hitl.runtime.default')
    await user.click(trigger)
    expect(screen.getByRole('menuitemradio', { name: /runtime.auto/ })).toBeInTheDocument()
    expect(screen.queryByText('dontAsk')).not.toBeInTheDocument()
    expect(screen.getAllByRole('menuitemradio')).toHaveLength(5)
  })

  it('shows a retryable state after permission mode rejection', async () => {
    const user = userEvent.setup()
    const setPermissionMode = vi
      .fn()
      .mockRejectedValueOnce(new Error('rejected'))
      .mockResolvedValueOnce(undefined)
    render(
      <RuntimeControls
        runtimeState={{
          model: null,
          permissionMode: 'default',
          availablePermissionModes: ['default', 'plan'],
          availableModels: [],
        }}
        setPermissionMode={setPermissionMode}
        setModel={noop}
      />,
    )

    const triggerName = 'agentV2.agentDetail.configure.preview.hitl.runtime.permission'
    const optionName = /agentV2\.agentDetail\.configure\.preview\.hitl\.runtime\.plan/
    await user.click(screen.getByRole('button', { name: triggerName }))
    await user.click(await screen.findByRole('menuitemradio', { name: optionName }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.hitl.runtime.updateFailed',
    )
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.retry',
      }),
    )
    await user.click(screen.getByRole('button', { name: triggerName }))
    await user.click(await screen.findByRole('menuitemradio', { name: optionName }))
    expect(setPermissionMode).toHaveBeenCalledTimes(2)
  })

  it('filters the workspace model list by runtime-provided candidates', () => {
    render(
      <RuntimeControls
        runtimeState={{
          model: 'allowed',
          permissionMode: 'default',
          availablePermissionModes: ['default'],
          availableModels: ['allowed'],
        }}
        modelList={modelList}
        setPermissionMode={noop}
        setModel={noop}
      />,
    )

    expect(screen.getByTestId('model-selector')).toHaveTextContent('allowed')
    expect(screen.getByTestId('model-selector')).not.toHaveTextContent('forbidden')
  })

  it('shows an error after model rejection and allows another selection', async () => {
    const user = userEvent.setup()
    const setModel = vi
      .fn()
      .mockRejectedValueOnce(new Error('rejected'))
      .mockResolvedValueOnce(undefined)
    render(
      <RuntimeControls
        runtimeState={{
          model: 'allowed',
          permissionMode: null,
          availablePermissionModes: [],
          availableModels: ['allowed'],
        }}
        modelList={modelList}
        setPermissionMode={noop}
        setModel={setModel}
      />,
    )

    await user.click(screen.getByTestId('model-selector'))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.hitl.runtime.updateFailed',
    )
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.retry',
      }),
    )
    await user.click(screen.getByTestId('model-selector'))
    expect(setModel).toHaveBeenCalledTimes(2)
  })
})
