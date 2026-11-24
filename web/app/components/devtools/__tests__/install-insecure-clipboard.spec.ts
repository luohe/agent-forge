import { afterEach, describe, expect, it, vi } from 'vitest'
import { installInsecureContextClipboard } from '../install-insecure-clipboard'

function setSecureContext(value: boolean) {
  Object.defineProperty(window, 'isSecureContext', {
    configurable: true,
    value,
  })
}

describe('installInsecureContextClipboard', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    Reflect.deleteProperty(navigator, 'clipboard')
    setSecureContext(true)
  })

  it('copies through execCommand when the page has no clipboard API', async () => {
    setSecureContext(false)
    Reflect.deleteProperty(navigator, 'clipboard')
    const execCommand = vi.fn((command: string) => {
      expect(command).toBe('copy')
      expect((document.activeElement as HTMLTextAreaElement).value).toBe('copied dom')
      return true
    })
    document.execCommand = execCommand

    installInsecureContextClipboard()
    await navigator.clipboard.writeText('copied dom')

    expect(execCommand).toHaveBeenCalledWith('copy')
    expect(document.body.querySelector('textarea')).toBeNull()
  })

  it('rejects when execCommand cannot copy', async () => {
    setSecureContext(false)
    Reflect.deleteProperty(navigator, 'clipboard')
    document.execCommand = vi.fn().mockReturnValue(false)

    installInsecureContextClipboard()

    await expect(navigator.clipboard.writeText('copied dom')).rejects.toThrow(
      'document.execCommand failed',
    )
  })

  it('keeps the browser clipboard on a secure page', () => {
    const writeText = vi.fn()
    setSecureContext(true)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    installInsecureContextClipboard()

    expect(navigator.clipboard.writeText).toBe(writeText)
  })
})
