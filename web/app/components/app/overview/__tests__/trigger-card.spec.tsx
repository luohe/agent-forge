import type { ReactElement } from 'react'
import type { AppDetailResponse } from '@/models/app'
import type { AppTrigger } from '@/service/use-tools'
import { fireEvent, render as renderRTL, screen, waitFor } from '@testing-library/react'
import { createAccountProfileQueryClient } from '@/test/console/account-profile'
import { createQueryClientWrapper } from '@/test/console/query-client'
import { ensureWorkspacePermissionsQuery } from '@/test/console/workspace-permissions'

const render = (ui: ReactElement) => {
  const queryClient = createAccountProfileQueryClient()
  ensureWorkspacePermissionsQuery(queryClient)
  return renderRTL(ui, { wrapper: createQueryClientWrapper(queryClient) })
}
import { AppModeEnum } from '@/types/app'
import { AppACLPermission } from '@/utils/permission'
import TriggerCard from '../trigger-card'

vi.mock('@/context/i18n', () => ({
  useDocLink: () => (path: string) => `https://docs.example.com${path}`,
  useGetLanguage: () => 'en_US',
}))

const mockSetTriggerStatus = vi.fn()
const mockSetTriggerStatuses = vi.fn()
vi.mock('@/app/components/workflow-shared/store/trigger-status', () => ({
  useTriggerStatusStore: () => ({
    setTriggerStatus: mockSetTriggerStatus,
    setTriggerStatuses: mockSetTriggerStatuses,
  }),
}))

const mockUpdateTriggerStatus = vi.fn()
const mockInvalidateAppTriggers = vi.fn()
const mockCreateSchedule = vi.fn()
const mockCreateWebhook = vi.fn()
const mockUpdateSchedule = vi.fn()
const mockDeleteSchedule = vi.fn()
const mockDeleteWebhook = vi.fn()
let mockTriggers: Array<
  Partial<AppTrigger> & Pick<AppTrigger, 'id' | 'title' | 'trigger_type' | 'status'>
> = []
let mockIsLoading = false

vi.mock('@/service/use-tools', () => ({
  useAppTriggers: () => ({
    data: { data: mockTriggers },
    isLoading: mockIsLoading,
  }),
  useUpdateTriggerStatus: () => ({
    mutateAsync: mockUpdateTriggerStatus,
  }),
  useInvalidateAppTriggers: () => mockInvalidateAppTriggers,
  useCreateSchedule: () => ({
    mutateAsync: mockCreateSchedule,
    isPending: false,
  }),
  useCreateWebhook: () => ({
    mutateAsync: mockCreateWebhook,
    isPending: false,
  }),
  useUpdateSchedule: () => ({
    mutateAsync: mockUpdateSchedule,
    isPending: false,
  }),
  useDeleteSchedule: () => ({
    mutateAsync: mockDeleteSchedule,
    isPending: false,
  }),
  useDeleteWebhook: () => ({
    mutateAsync: mockDeleteWebhook,
    isPending: false,
  }),
  useUpdateWebhook: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
  useCreatePluginTrigger: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
  useUpdatePluginTrigger: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
  useDeletePluginTrigger: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
}))

vi.mock('@/service/use-triggers', () => ({
  useAllTriggerPlugins: () => ({
    data: [{ id: 'plugin-1', name: 'Test Plugin', icon: 'test-icon' }],
  }),
  useTriggerSubscriptions: () => ({
    data: [],
  }),
}))

vi.mock('@/utils', () => ({
  canFindTool: () => false,
  asyncRunSafe: async <T,>(fn: Promise<T>): Promise<[Error] | [null, T]> => {
    try {
      return [null, await fn]
    } catch (e: any) {
      return [e || new Error('unknown error')]
    }
  },
}))

vi.mock('@/utils/timezone', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/timezone')>()
  return { ...actual, getBrowserTimezone: () => 'UTC' }
})

vi.mock('@/app/components/workflow-shared/block-icon', () => ({
  default: ({ type }: { type: string }) => (
    <div data-testid="block-icon" data-type={type}>
      BlockIcon
    </div>
  ),
}))

vi.mock('@langgenius/dify-ui/switch', () => ({
  Switch: ({
    checked,
    onCheckedChange,
    disabled,
  }: {
    checked: boolean
    onCheckedChange: (v: boolean) => void
    disabled: boolean
  }) => (
    <button
      data-testid="switch"
      data-checked={checked ? 'true' : 'false'}
      data-disabled={disabled ? 'true' : 'false'}
      disabled={disabled}
      onClick={() => !disabled && onCheckedChange(!checked)}
    >
      Switch
    </button>
  ),
}))

vi.mock('@langgenius/dify-ui/dialog', () => ({
  Dialog: ({ children, open }: { children: React.ReactNode; open?: boolean }) =>
    open === false ? null : <>{children}</>,
  DialogContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogDescription: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogPortal: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}))

vi.mock('@langgenius/dify-ui/input', () => ({
  Input: ({
    value,
    onChange,
    placeholder,
  }: {
    value?: string
    onChange?: (e: { target: { value: string } }) => void
    placeholder?: string
  }) => (
    <input
      value={value ?? ''}
      placeholder={placeholder}
      onChange={(e) => onChange?.({ target: { value: e.target.value } })}
    />
  ),
}))

vi.mock('@/app/components/base/copy-feedback', () => ({
  default: ({ content }: { content: string }) => (
    <button type="button" data-testid="copy-feedback" data-content={content}>
      CopyFeedback
    </button>
  ),
}))

describe('TriggerCard', () => {
  const mockAppInfo = {
    id: 'test-app-id',
    name: 'Test App',
    description: 'Test description',
    mode: AppModeEnum.WORKFLOW,
    icon_type: 'emoji',
    icon: 'test-icon',
    icon_background: '#ffffff',
    created_at: Date.now(),
    updated_at: Date.now(),
    enable_site: true,
    enable_api: true,
    permission_keys: [AppACLPermission.Edit],
  } as AppDetailResponse

  const mockOnToggleResult = vi.fn()

  beforeEach(() => {
    vi.clearAllMocks()
    mockTriggers = []
    mockIsLoading = false
    mockUpdateTriggerStatus.mockResolvedValue({})
  })

  describe('Loading State', () => {
    it('should render loading skeleton when isLoading is true', () => {
      mockIsLoading = true

      const { container } = render(
        <TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />,
      )

      expect(container.querySelector('.animate-pulse')).toBeInTheDocument()
    })
  })

  describe('Empty State', () => {
    it('should show no triggers added message when triggers is empty', () => {
      mockTriggers = []

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(
        screen.getByText(/(?:^|\.)overview\.triggerInfo\.noTriggerAdded(?=$|:)/),
      ).toBeInTheDocument()
    })

    it('should show trigger status description when no triggers', () => {
      mockTriggers = []

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(
        screen.getByText(/(?:^|\.)overview\.triggerInfo\.triggerStatusDescription(?=$|:)/),
      ).toBeInTheDocument()
    })

    it('should show learn more link when no triggers', () => {
      mockTriggers = []

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const learnMoreLink = screen.getByText(
        /(?:^|\.)overview\.triggerInfo\.learnAboutTriggers(?=$|:)/,
      )
      expect(learnMoreLink).toBeInTheDocument()
      expect(learnMoreLink).toHaveAttribute(
        'href',
        'https://docs.example.com/use-dify/nodes/trigger/overview',
      )
    })
  })

  describe('With Triggers', () => {
    beforeEach(() => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Webhook Trigger',
          trigger_type: 'trigger-webhook',
          status: 'enabled',
        },
        {
          id: 'trigger-2',
          title: 'Schedule Trigger',
          trigger_type: 'trigger-schedule',
          status: 'disabled',
        },
      ]
    })

    it('should show triggers count message', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(screen.getByText(/overview\.triggerInfo\.triggersAdded.*2/)).toBeInTheDocument()
    })

    it('should render trigger titles', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(screen.getByText('Webhook Trigger')).toBeInTheDocument()
      expect(screen.getByText('Schedule Trigger')).toBeInTheDocument()
    })

    it('should show running status for enabled triggers', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(screen.getByText(/(?:^|\.)overview\.status\.running(?=$|:)/)).toBeInTheDocument()
    })

    it('should show disable status for disabled triggers', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(screen.getByText(/(?:^|\.)overview\.status\.disable(?=$|:)/)).toBeInTheDocument()
    })

    it('should render block icons for each trigger', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const blockIcons = screen.getAllByTestId('block-icon')
      expect(blockIcons.length).toBe(2)
    })

    it('should render switches for each trigger', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switches = screen.getAllByTestId('switch')
      expect(switches.length).toBe(2)
    })
  })

  describe('Toggle Trigger', () => {
    beforeEach(() => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Test Trigger',
          trigger_type: 'trigger-webhook',
          status: 'disabled',
        },
      ]
    })

    it('should call updateTriggerStatus when toggle is clicked', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switchBtn = screen.getByTestId('switch')
      fireEvent.click(switchBtn)

      await waitFor(() => {
        expect(mockUpdateTriggerStatus).toHaveBeenCalledWith({
          appId: 'test-app-id',
          triggerId: 'trigger-1',
          enableTrigger: true,
        })
      })
    })

    it('should update trigger status in store optimistically', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switchBtn = screen.getByTestId('switch')
      fireEvent.click(switchBtn)

      await waitFor(() => {
        expect(mockSetTriggerStatus).toHaveBeenCalledWith('trigger-1', 'enabled')
      })
    })

    it('should invalidate app triggers after successful update', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switchBtn = screen.getByTestId('switch')
      fireEvent.click(switchBtn)

      await waitFor(() => {
        expect(mockInvalidateAppTriggers).toHaveBeenCalledWith('test-app-id')
      })
    })

    it('should call onToggleResult with null on success', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switchBtn = screen.getByTestId('switch')
      fireEvent.click(switchBtn)

      await waitFor(() => {
        expect(mockOnToggleResult).toHaveBeenCalledWith(null)
      })
    })

    it('should rollback status and call onToggleResult with error on failure', async () => {
      const error = new Error('Update failed')
      mockUpdateTriggerStatus.mockRejectedValueOnce(error)

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switchBtn = screen.getByTestId('switch')
      fireEvent.click(switchBtn)

      await waitFor(() => {
        expect(mockSetTriggerStatus).toHaveBeenCalledWith('trigger-1', 'disabled')
        expect(mockOnToggleResult).toHaveBeenCalledWith(error)
      })
    })
  })

  describe('Trigger Types', () => {
    it('should render webhook trigger type correctly', () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Webhook',
          trigger_type: 'trigger-webhook',
          status: 'enabled',
        },
      ]

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const blockIcon = screen.getByTestId('block-icon')
      expect(blockIcon).toHaveAttribute('data-type', 'trigger-webhook')
    })

    it('should render schedule trigger type correctly', () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Schedule',
          trigger_type: 'trigger-schedule',
          status: 'enabled',
        },
      ]

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const blockIcon = screen.getByTestId('block-icon')
      expect(blockIcon).toHaveAttribute('data-type', 'trigger-schedule')
    })

    it('should render plugin trigger type correctly', () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Plugin',
          trigger_type: 'trigger-plugin',
          status: 'enabled',
          provider_name: 'plugin-1',
        },
      ]

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const blockIcon = screen.getByTestId('block-icon')
      expect(blockIcon).toHaveAttribute('data-type', 'trigger-plugin')
    })
  })

  describe('App ACL Permissions', () => {
    it('should render switches for triggers', () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Test Trigger',
          trigger_type: 'trigger-webhook',
          status: 'enabled',
        },
      ]

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      const switchBtn = screen.getByTestId('switch')
      expect(switchBtn).toBeInTheDocument()
    })

    it('should disable switches and skip updates without app edit permission', () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Test Trigger',
          trigger_type: 'trigger-webhook',
          status: 'enabled',
        },
      ]
      const appInfoWithoutEditPermission = {
        ...mockAppInfo,
        permission_keys: [],
      } as AppDetailResponse

      render(
        <TriggerCard appInfo={appInfoWithoutEditPermission} onToggleResult={mockOnToggleResult} />,
      )

      const switchBtn = screen.getByTestId('switch')
      expect(switchBtn).toHaveAttribute('data-disabled', 'true')

      fireEvent.click(switchBtn)

      expect(mockUpdateTriggerStatus).not.toHaveBeenCalled()
      expect(mockSetTriggerStatus).not.toHaveBeenCalled()
    })
  })

  describe('Status Sync', () => {
    it('should sync trigger statuses to store when data loads', () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Test',
          trigger_type: 'trigger-webhook',
          status: 'enabled',
        },
        {
          id: 'trigger-2',
          title: 'Test 2',
          trigger_type: 'trigger-schedule',
          status: 'disabled',
        },
      ]

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(mockSetTriggerStatuses).toHaveBeenCalledWith({
        'trigger-1': 'enabled',
        'trigger-2': 'disabled',
      })
    })
  })

  describe('Create Schedule', () => {
    beforeEach(() => {
      mockCreateSchedule.mockResolvedValue({})
    })

    it('should open the schedule form and create on submit', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      fireEvent.click(screen.getByRole('button', { name: /overview\.triggerInfo\.createSchedule/ }))

      // Switch from the default visual mode to cron mode.
      fireEvent.click(screen.getByRole('button', { name: /useCronExpression/ }))

      const cronInput = screen.getByPlaceholderText('0 0 * * *')
      fireEvent.change(cronInput, { target: { value: '0 12 * * *' } })

      fireEvent.change(screen.getByPlaceholderText(/promptPlaceholder/), {
        target: { value: 'run daily check' },
      })

      fireEvent.click(screen.getByRole('button', { name: /operation\.save/ }))

      await waitFor(() => {
        expect(mockCreateSchedule).toHaveBeenCalledWith(
          expect.objectContaining({
            appId: 'test-app-id',
            mode: 'cron',
            cronExpression: '0 12 * * *',
            timezone: 'UTC',
          }),
        )
        expect(mockInvalidateAppTriggers).toHaveBeenCalledWith('test-app-id')
      })
    })

    it('should create a visual-mode schedule with default daily config', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      fireEvent.click(screen.getByRole('button', { name: /overview\.triggerInfo\.createSchedule/ }))

      // Defaults to visual mode + daily frequency; fill the required prompt and submit.
      fireEvent.change(screen.getByPlaceholderText(/promptPlaceholder/), {
        target: { value: 'run daily check' },
      })
      fireEvent.click(screen.getByRole('button', { name: /operation\.save/ }))

      await waitFor(() => {
        expect(mockCreateSchedule).toHaveBeenCalledWith(
          expect.objectContaining({
            appId: 'test-app-id',
            mode: 'visual',
            frequency: 'daily',
            timezone: 'UTC',
            visualConfig: { time: '12:00 AM' },
          }),
        )
      })
    })
  })

  describe('Edit Schedule', () => {
    beforeEach(() => {
      mockTriggers = [
        {
          id: 'schedule-1',
          title: 'Schedule Trigger',
          trigger_type: 'trigger-schedule',
          status: 'enabled',
          cron_expression: '0 12 * * *',
          timezone: 'UTC',
        },
      ]
      mockUpdateSchedule.mockResolvedValue({})
    })

    it('should update the schedule with the edited cron expression', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      fireEvent.click(screen.getByRole('button', { name: /overview\.triggerInfo\.editSchedule/ }))

      // Switch from the default visual mode to cron mode.
      fireEvent.click(screen.getByRole('button', { name: /useCronExpression/ }))

      const cronInput = screen.getByPlaceholderText('0 0 * * *')
      fireEvent.change(cronInput, { target: { value: '0 0 * * *' } })

      fireEvent.change(screen.getByPlaceholderText(/promptPlaceholder/), {
        target: { value: 'run daily check' },
      })

      fireEvent.click(screen.getByRole('button', { name: /operation\.save/ }))

      await waitFor(() => {
        expect(mockUpdateSchedule).toHaveBeenCalledWith(
          expect.objectContaining({
            appId: 'test-app-id',
            scheduleId: 'schedule-1',
            mode: 'cron',
            cronExpression: '0 0 * * *',
            timezone: 'UTC',
          }),
        )
      })
    })

    it.each([
      {
        frequency: 'daily' as const,
        initialVisualConfig: { time: null },
        expectedVisualConfig: { time: '12:00 AM' },
      },
      {
        frequency: 'weekly' as const,
        initialVisualConfig: { time: null, weekdays: ['mon'] },
        expectedVisualConfig: { time: '12:00 AM', weekdays: ['mon'] },
      },
      {
        frequency: 'monthly' as const,
        initialVisualConfig: { time: null, monthly_days: [1] as (number | 'last')[] },
        expectedVisualConfig: { time: '12:00 AM', monthly_days: [1] },
      },
    ])(
      'should replace null time with the displayed default when editing $frequency',
      async ({ frequency, initialVisualConfig, expectedVisualConfig }) => {
        mockTriggers = [
          {
            id: 'trigger-1',
            source_id: 'schedule-1',
            title: 'Schedule Trigger',
            trigger_type: 'trigger-schedule',
            status: 'enabled',
            mode: 'visual',
            frequency,
            visual_config: initialVisualConfig,
            timezone: 'UTC',
            prompt: 'run scheduled check',
          },
        ]

        render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)
        fireEvent.click(screen.getByRole('button', { name: /overview\.triggerInfo\.editSchedule/ }))
        fireEvent.click(screen.getByRole('button', { name: /operation\.save/ }))

        await waitFor(() => {
          expect(mockUpdateSchedule).toHaveBeenCalledWith(
            expect.objectContaining({
              appId: 'test-app-id',
              scheduleId: 'schedule-1',
              mode: 'visual',
              frequency,
              visualConfig: expectedVisualConfig,
            }),
          )
        })
      },
    )

    it('should show and submit the same default weekday for legacy null weekdays', async () => {
      mockTriggers = [
        {
          id: 'trigger-1',
          source_id: 'schedule-1',
          title: 'Schedule Trigger',
          trigger_type: 'trigger-schedule',
          status: 'enabled',
          mode: 'visual',
          frequency: 'weekly',
          visual_config: { time: '12:00 AM', weekdays: null },
          timezone: 'UTC',
          prompt: 'run scheduled check',
        },
      ]

      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)
      fireEvent.click(screen.getByRole('button', { name: /overview\.triggerInfo\.editSchedule/ }))

      expect(screen.getByRole('button', { name: 'Sun' })).toHaveClass('text-text-secondary')

      fireEvent.click(screen.getByRole('button', { name: /operation\.save/ }))
      await waitFor(() => {
        expect(mockUpdateSchedule).toHaveBeenCalledWith(
          expect.objectContaining({
            visualConfig: { time: '12:00 AM', weekdays: ['sun'] },
          }),
        )
      })
    })
  })

  describe('Delete Schedule', () => {
    beforeEach(() => {
      mockTriggers = [
        {
          id: 'schedule-1',
          title: 'Schedule Trigger',
          trigger_type: 'trigger-schedule',
          status: 'enabled',
        },
      ]
      mockDeleteSchedule.mockResolvedValue({})
    })

    it('should delete the schedule on delete click', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      fireEvent.click(screen.getByRole('button', { name: /overview\.triggerInfo\.deleteSchedule/ }))

      await waitFor(() => {
        expect(mockDeleteSchedule).toHaveBeenCalledWith({
          appId: 'test-app-id',
          scheduleId: 'schedule-1',
        })
        expect(mockInvalidateAppTriggers).toHaveBeenCalledWith('test-app-id')
      })
    })
  })

  describe('Create Webhook', () => {
    beforeEach(() => {
      mockCreateWebhook.mockResolvedValue({})
    })

    it('should create a webhook trigger on click', async () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      fireEvent.click(
        screen.getByRole('button', { name: /overview\.triggerInfo\.generateWebhook/ }),
      )

      // The generate flow opens a webhook form dialog; fill the required prompt and save.
      fireEvent.change(screen.getByPlaceholderText(/promptPlaceholder/), {
        target: { value: 'handle incoming events' },
      })
      fireEvent.click(screen.getByRole('button', { name: /operation\.save/ }))

      await waitFor(() => {
        expect(mockCreateWebhook).toHaveBeenCalledWith(
          expect.objectContaining({ appId: 'test-app-id' }),
        )
        expect(mockInvalidateAppTriggers).toHaveBeenCalledWith('test-app-id')
      })
    })
  })

  describe('Webhook URL Display', () => {
    beforeEach(() => {
      mockTriggers = [
        {
          id: 'trigger-1',
          title: 'Webhook Trigger',
          trigger_type: 'trigger-webhook',
          status: 'enabled',
          webhook_url: 'https://example.com/wh/1',
        },
      ]
    })

    it('should display the webhook url and wire it into the copy control', () => {
      render(<TriggerCard appInfo={mockAppInfo} onToggleResult={mockOnToggleResult} />)

      expect(screen.getByText('https://example.com/wh/1')).toBeInTheDocument()
      expect(screen.getByTestId('copy-feedback')).toHaveAttribute(
        'data-content',
        'https://example.com/wh/1',
      )
    })
  })
})
