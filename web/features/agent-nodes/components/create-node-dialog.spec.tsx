import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { CreateNodeDialog } from './create-node-dialog'

const { createMutate } = vi.hoisted(() => ({ createMutate: vi.fn() }))

vi.mock('../hooks/use-node-mutations', () => ({
  useCreateAgentNode: () => ({ mutate: createMutate, isPending: false }),
}))

const renderDialog = (existingNodeIds: string[] = []) => {
  const onClose = vi.fn()
  render(<CreateNodeDialog open existingNodeIds={existingNodeIds} onClose={onClose} />)
  return { onClose }
}

describe('CreateNodeDialog 校验', () => {
  beforeEach(() => {
    createMutate.mockClear()
  })

  it('node_id 为空提交时展示必填错误，不触发创建', async () => {
    const user = userEvent.setup()
    renderDialog()

    await user.click(screen.getByRole('button', { name: 'agentNodes.create.submit' }))

    expect(await screen.findByText('agentNodes.create.errorNodeIdRequired')).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('node_id 超过 255 字符展示长度错误', async () => {
    const user = userEvent.setup()
    renderDialog()

    const input = screen.getByLabelText('agentNodes.create.nodeIdLabel')
    await user.click(input)
    await user.paste('a'.repeat(256))
    await user.click(screen.getByRole('button', { name: 'agentNodes.create.submit' }))

    expect(await screen.findByText('agentNodes.create.errorNodeIdTooLong')).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('node_id 与现有节点重复时即时展示重名错误', async () => {
    const user = userEvent.setup()
    renderDialog(['node-prod-01'])

    const input = screen.getByLabelText('agentNodes.create.nodeIdLabel')
    await user.click(input)
    await user.paste('node-prod-01')
    await user.click(screen.getByRole('button', { name: 'agentNodes.create.submit' }))

    expect(await screen.findByText('agentNodes.create.errorNodeIdConflict')).toBeInTheDocument()
    expect(createMutate).not.toHaveBeenCalled()
  })

  it('合法输入提交 CreateNodePayload（max_apps 留空为 null）', async () => {
    const user = userEvent.setup()
    renderDialog()

    await user.click(screen.getByLabelText('agentNodes.create.nodeIdLabel'))
    await user.paste('node-new-01')
    await user.click(screen.getByLabelText('agentNodes.create.displayNameLabel'))
    await user.paste('新节点')
    await user.click(screen.getByLabelText('agentNodes.create.allowedTenantsLabel'))
    await user.paste('tenant-1,tenant-2')
    await user.click(screen.getByRole('button', { name: 'agentNodes.create.submit' }))

    await waitFor(() => {
      expect(createMutate).toHaveBeenCalledWith(
        {
          node_id: 'node-new-01',
          display_name: '新节点',
          allowed_tenants: 'tenant-1,tenant-2',
          max_apps: null,
        },
        expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
      )
    })
  })

  it('服务端 node_id_conflict 内联提示且保留输入', async () => {
    const user = userEvent.setup()
    renderDialog()

    createMutate.mockImplementation((_payload, options) => {
      options?.onError?.({ json: async () => ({ code: 'node_id_conflict', message: 'dup' }) })
    })

    await user.click(screen.getByLabelText('agentNodes.create.nodeIdLabel'))
    await user.paste('node-taken')
    await user.click(screen.getByRole('button', { name: 'agentNodes.create.submit' }))

    expect(await screen.findByText('agentNodes.create.errorNodeIdConflict')).toBeInTheDocument()
    expect(screen.getByLabelText('agentNodes.create.nodeIdLabel')).toHaveValue('node-taken')
  })
})
