import type { ModelConfigEntry } from '@/service/use-model-configs'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

const mocks = vi.hoisted(() => ({
  entries: [] as ModelConfigEntry[],
  createMutateAsync: vi.fn(),
  updateMutateAsync: vi.fn(),
  deleteMutateAsync: vi.fn(),
  toggleMutate: vi.fn(),
  validateMutateAsync: vi.fn(async () => ({ result: 'success' })),
  updateDefaultModel: vi.fn(async () => ({ result: 'success' })),
  defaultModelData: undefined as unknown,
}))

vi.mock('@/service/use-model-configs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/use-model-configs')>()
  return {
    ...actual,
    useModelConfigs: () => ({ data: mocks.entries }),
    useCreateModelConfig: () => ({ mutateAsync: mocks.createMutateAsync }),
    useUpdateModelConfig: () => ({ mutateAsync: mocks.updateMutateAsync }),
    useDeleteModelConfig: () => ({ mutateAsync: mocks.deleteMutateAsync, isPending: false }),
    useToggleModelConfig: () => ({ mutate: mocks.toggleMutate, isPending: false }),
    useValidateModelConfig: () => ({ mutateAsync: mocks.validateMutateAsync }),
  }
})

vi.mock('@/service/common', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/common')>()
  return { ...actual, updateDefaultModel: mocks.updateDefaultModel }
})

vi.mock('../../hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../hooks')>()
  return { ...actual, useDefaultModel: () => ({ data: mocks.defaultModelData }) }
})

// Toast 需要宿主组件；测试中直接观测 DOM/调用而非 toast 浮层。
vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}))

import DefaultModelBlock from '../default-model-block'
import ModelConfigForm from '../model-config-form'
import ModelConfigList from '../model-config-list'

const renderWithQueryClient = (ui: React.ReactElement) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {ui}
    </QueryClientProvider>,
  )

const makeEntry = (overrides: Partial<ModelConfigEntry> = {}): ModelConfigEntry => ({
  id: overrides.id ?? 'mc-1',
  name: overrides.name ?? 'Prod GLM',
  model_type: overrides.model_type ?? 'llm',
  litellm_provider: overrides.litellm_provider ?? 'openai',
  model: overrides.model ?? 'GLM-5.2',
  api_base: overrides.api_base ?? null,
  has_api_key: overrides.has_api_key ?? true,
  extra_header_keys: overrides.extra_header_keys ?? [],
  default_model_parameters: overrides.default_model_parameters ?? null,
  model_info: overrides.model_info ?? null,
  is_active: overrides.is_active ?? true,
  created_at: 0,
  updated_at: 0,
  ...overrides,
})

describe('ModelConfigForm', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('requires name, model and api_key when creating', async () => {
    const user = userEvent.setup()
    render(<ModelConfigForm entry={null} defaultModelType="llm" onClose={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.form.save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('common.modelConfig.form.nameRequired')

    await user.type(screen.getByLabelText('common.modelConfig.form.name'), 'Prod GLM')
    await user.click(screen.getByRole('button', { name: 'common.modelConfig.form.save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('common.modelConfig.form.modelRequired')

    await user.type(screen.getByLabelText('common.modelConfig.form.model'), 'GLM-5.2')
    await user.click(screen.getByRole('button', { name: 'common.modelConfig.form.save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('common.modelConfig.form.apiKeyRequired')
    expect(mocks.createMutateAsync).not.toHaveBeenCalled()
  })

  it('does not require api_key when editing (blank keeps the stored key)', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    mocks.updateMutateAsync.mockResolvedValue(makeEntry())
    render(<ModelConfigForm entry={makeEntry()} onClose={onClose} />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.form.save' }))

    await waitFor(() => expect(mocks.updateMutateAsync).toHaveBeenCalledTimes(1))
    const payload = mocks.updateMutateAsync.mock.calls[0]?.[0] as Record<string, unknown>
    expect(payload).not.toHaveProperty('api_key')
    expect(onClose).toHaveBeenCalled()
    // 保存成功 → 触发契约 §6 探测
    expect(mocks.validateMutateAsync).toHaveBeenCalledWith('mc-1')
  })

  it('shows option labels (not raw values) in the provider and model type triggers', () => {
    render(<ModelConfigForm entry={null} defaultModelType="llm" onClose={vi.fn()} />)

    // Page Feedback 回归：base-ui Select.Value 默认渲染原始 value，需显式映射 label，
    // 否则触发器直接露出 "openai"/"llm"
    expect(document.getElementById('model-config-provider')).toHaveTextContent('OpenAI')
    expect(document.getElementById('model-config-provider')?.textContent).not.toContain('openai')
    expect(document.getElementById('model-config-type')).toHaveTextContent('common.modelConfig.types.llm')
    expect(document.getElementById('model-config-type')?.textContent).not.toBe('llm')
  })

  it('rejects an invalid api_base URL', async () => {
    const user = userEvent.setup()
    render(<ModelConfigForm entry={null} defaultModelType="llm" onClose={vi.fn()} />)

    await user.type(screen.getByLabelText('common.modelConfig.form.name'), 'x')
    await user.type(screen.getByLabelText('common.modelConfig.form.model'), 'm')
    await user.type(screen.getByLabelText('API Key', { exact: false }), 'sk-1')
    fireEvent.change(screen.getByLabelText('API Base', { exact: false }), { target: { value: 'ftp://nope' } })
    await user.click(screen.getByRole('button', { name: 'common.modelConfig.form.save' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('common.modelConfig.form.apiBaseInvalid')
  })

  it('surfaces a backend error body on save failure', async () => {
    const user = userEvent.setup()
    mocks.createMutateAsync.mockRejectedValue(
      new Response(JSON.stringify({ code: 'model_config_name_conflict', message: 'dup name', status: 409 }), {
        status: 409,
      }),
    )
    render(<ModelConfigForm entry={null} defaultModelType="llm" onClose={vi.fn()} />)

    await user.type(screen.getByLabelText('common.modelConfig.form.name'), 'dup')
    await user.type(screen.getByLabelText('common.modelConfig.form.model'), 'm')
    await user.type(screen.getByLabelText('API Key', { exact: false }), 'sk-1')
    await user.click(screen.getByRole('button', { name: 'common.modelConfig.form.save' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('dup name')
  })
})

describe('ModelConfigList', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows the in-use reference list when deletion is rejected with 409', async () => {
    const user = userEvent.setup()
    mocks.deleteMutateAsync.mockRejectedValue(
      new Response(
        JSON.stringify({
          code: 'model_config_in_use',
          message: 'referenced',
          status: 409,
          references: [{ kind: 'agent', name: 'Research Agent' }],
        }),
        { status: 409 },
      ),
    )
    render(<ModelConfigList entries={[makeEntry()]} onEdit={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.delete' }))
    const dialog = await screen.findByRole('alertdialog')
    await user.click(within(dialog).getByRole('button', { name: 'common.modelConfig.delete' }))

    await waitFor(() =>
      expect(dialog).toHaveTextContent('common.modelConfig.deleteInUse'),
    )
    expect(dialog).toHaveTextContent('agent: Research Agent')
  })
})

describe('DefaultModelBlock', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('posts model_settings with the config-library shape (provider=litellm, model=entry name)', async () => {
    const user = userEvent.setup()
    renderWithQueryClient(<DefaultModelBlock entries={[makeEntry()]} />)

    // 默认模型区块默认收起：先点标题展开，下拉才会进入无障碍树。
    await user.click(screen.getByRole('button', { name: 'common.modelConfig.defaultBlock.title' }))

    // 打开 llm 行（首行）的下拉并选中条目；未选中时 trigger aria-label 为占位 key
    const triggers = screen.getAllByRole('combobox', { name: 'common.modelConfig.defaultBlock.unset' })
    expect(triggers).toHaveLength(5)
    await user.click(triggers[0]!)
    await user.click(await screen.findByText('Prod GLM'))

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.defaultBlock.save' }))
    await waitFor(() => expect(mocks.updateDefaultModel).toHaveBeenCalledTimes(1))
    const { body } = (mocks.updateDefaultModel.mock.calls[0] as unknown as [
      { body: { model_settings: Array<Record<string, unknown>> } },
    ])[0]
    expect(body.model_settings).toEqual([
      { model_type: 'llm', provider: 'openai', model: 'Prod GLM' },
    ])
  })
})
