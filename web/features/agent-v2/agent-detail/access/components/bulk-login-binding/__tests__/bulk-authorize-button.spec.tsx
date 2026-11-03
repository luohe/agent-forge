import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkAuthorizeButton } from '../bulk-authorize-button'

describe('BulkAuthorizeButton (v2 纯入口:点击开选择式授权弹窗)', () => {
  it('渲染主按钮文案 (i18n key)', () => {
    render(<BulkAuthorizeButton onOpenAuthorize={vi.fn()} />)

    expect(
      screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }),
    ).toBeInTheDocument()
  })

  it('点击 → onOpenAuthorize (按钮自身不发请求、不读配置)', async () => {
    const user = userEvent.setup()
    const onOpenAuthorize = vi.fn()
    render(<BulkAuthorizeButton onOpenAuthorize={onOpenAuthorize} />)

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }))

    expect(onOpenAuthorize).toHaveBeenCalledTimes(1)
  })
})
