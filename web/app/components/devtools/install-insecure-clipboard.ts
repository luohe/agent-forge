/**
 * Agentation 直接调用 navigator.clipboard.writeText。http://dify.jd.com 不是安全上下文，
 * 这个接口不存在，复制会失败。在调用发生前补上 writeText，点击当下用 execCommand 写入剪贴板。
 */
export function installInsecureContextClipboard(): void {
  if (typeof window === 'undefined') return
  if (window.isSecureContext && navigator.clipboard?.writeText) return

  const clipboard = {
    writeText(text: string) {
      const copied = copyWithExecCommand(text)
      return copied
        ? Promise.resolve()
        : Promise.reject(new Error('document.execCommand failed'))
    },
  }
  try {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      enumerable: true,
      value: clipboard,
    })
  } catch {
    // 浏览器不允许替换时，保持原状。
  }
}

function copyWithExecCommand(text: string) {
  const textArea = document.createElement('textarea')
  textArea.value = text
  textArea.setAttribute('readonly', '')
  textArea.style.position = 'fixed'
  textArea.style.top = '0'
  textArea.style.left = '0'
  textArea.style.opacity = '0'
  document.body.appendChild(textArea)
  textArea.focus()
  textArea.select()
  try {
    return document.execCommand('copy')
  } finally {
    textArea.remove()
  }
}
