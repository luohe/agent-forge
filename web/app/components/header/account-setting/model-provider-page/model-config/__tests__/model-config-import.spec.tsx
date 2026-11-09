import type { AihubmixImportPreview } from '@/service/use-model-configs'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

const mocks = vi.hoisted(() => ({
  preview: undefined as AihubmixImportPreview | undefined,
  confirmMutateAsync: vi.fn(async () => ({ imported: 1, reused: 1, items: [] })),
}))

vi.mock('@/service/use-model-configs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/use-model-configs')>()
  return {
    ...actual,
    useAihubmixImportPreview: () => ({ data: mocks.preview }),
    useConfirmAihubmixImport: () => ({ mutateAsync: mocks.confirmMutateAsync, isPending: false }),
  }
})

// Toast 需要宿主组件；测试中直接观测 DOM/调用而非 toast 浮层。
vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}))

import { toast } from '@langgenius/dify-ui/toast'
import ImportBanner from '../import-banner'

const makePreview = (overrides: Partial<AihubmixImportPreview> = {}): AihubmixImportPreview => ({
  items: [
    {
      source: {
        credential_kind: 'provider_model',
        credential_id: 'cred-1',
        credential_name: 'default',
        provider_name: 'langgenius/aihubmix/aihubmix',
        model: 'glm-4.6',
        model_type: 'llm',
        api_url: 'https://api.inferera.com',
      },
      target: {
        name: 'aihubmix-glm-4.6',
        model_type: 'llm',
        litellm_provider: 'openai',
        model: 'glm-4.6',
        api_base: 'https://api.inferera.com/v1',
        has_api_key: true,
        extra_header_keys: ['APP-Code'],
      },
      action: 'create',
      existing_id: null,
    },
  ],
  skipped: [],
  ...overrides,
})

describe('ImportBanner + ImportDrawer (契约 §8 前端入口)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.preview = makePreview()
    mocks.confirmMutateAsync.mockResolvedValue({ imported: 1, reused: 1, items: [] })
  })

  it('hides the banner when there is nothing to import', () => {
    mocks.preview = { items: [], skipped: [] }
    render(<ImportBanner />)
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('shows the banner with the migratable item count', () => {
    render(<ImportBanner />)
    expect(screen.getByRole('status')).toHaveTextContent('common.modelConfig.import.banner')
  })

  it('opens the preview drawer listing source to target mappings', async () => {
    const user = userEvent.setup()
    render(<ImportBanner />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.import.bannerAction' }))

    const item = await screen.findByTestId('import-item')
    expect(item).toHaveTextContent('aihubmix-glm-4.6')
    expect(item).toHaveTextContent('common.modelConfig.import.actionCreate')
    expect(item).toHaveTextContent('https://api.inferera.com/v1')
    expect(item).toHaveTextContent('default · glm-4.6')
    // secret 绝不出预览面
    expect(item).not.toHaveTextContent('Dify2025')
    expect(item).toHaveTextContent('APP-Code')
  })

  it('renders skipped entries with their reason', async () => {
    const user = userEvent.setup()
    mocks.preview = makePreview({
      skipped: [
        {
          source: {
            credential_kind: 'provider',
            credential_id: 'cred-9',
            credential_name: 'shared',
            provider_name: 'langgenius/aihubmix/aihubmix',
            model: null,
            model_type: null,
          },
          reason: 'no_associated_model',
        },
      ],
    })
    render(<ImportBanner />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.import.bannerAction' }))

    const skipped = await screen.findByTestId('import-skipped')
    expect(skipped).toHaveTextContent('common.modelConfig.import.skipNoModel')
  })

  it('confirms the import, toasts the counts and closes the drawer', async () => {
    const user = userEvent.setup()
    render(<ImportBanner />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.import.bannerAction' }))
    await user.click(await screen.findByRole('button', { name: /common\.modelConfig\.import\.confirm/ }))

    await waitFor(() => expect(mocks.confirmMutateAsync).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByTestId('import-item')).not.toBeInTheDocument())
  })

  it('surfaces a backend error inline without closing the drawer', async () => {
    const user = userEvent.setup()
    mocks.confirmMutateAsync.mockRejectedValue(
      new Response(JSON.stringify({ code: 'model_config_name_conflict', message: 'dup name', status: 409 }), {
        status: 409,
      }),
    )
    render(<ImportBanner />)

    await user.click(screen.getByRole('button', { name: 'common.modelConfig.import.bannerAction' }))
    await user.click(await screen.findByRole('button', { name: /common\.modelConfig\.import\.confirm/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('dup name')
    expect(screen.getByTestId('import-item')).toBeInTheDocument()
  })
})
