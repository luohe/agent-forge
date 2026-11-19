import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { ConfirmDialog } from './confirm-dialog'

describe('ConfirmDialog 通用二次确认', () => {
  it('渲染标题、描述与确认文案，按钮触发回调', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn()
    const onClose = vi.fn()

    render(
      <ConfirmDialog
        open
        title="删除逻辑节点"
        description="删除后不可恢复"
        confirmText="确认删除"
        onConfirm={onConfirm}
        onClose={onClose}
      />,
    )

    const dialog = screen.getByRole('alertdialog')
    expect(within(dialog).getByText('删除逻辑节点')).toBeInTheDocument()
    expect(within(dialog).getByText('删除后不可恢复')).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: '确认删除' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('loading 时确认按钮置灰', () => {
    render(
      <ConfirmDialog
        open
        title="标题"
        description="描述"
        confirmText="确认"
        loading
        onConfirm={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    // Base UI Button 用 aria-disabled 表达置灰（保留可聚焦）
    expect(screen.getByRole('button', { name: '确认' })).toHaveAttribute('aria-disabled', 'true')
  })

  it('关闭时不渲染内容', () => {
    render(
      <ConfirmDialog
        open={false}
        title="标题"
        description="描述"
        confirmText="确认"
        onConfirm={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })
})
