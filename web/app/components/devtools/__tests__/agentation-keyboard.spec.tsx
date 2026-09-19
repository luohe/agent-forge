import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { render } from '@testing-library/react'
import { Agentation } from 'agentation'
import { describe, expect, it } from 'vitest'

const protectedKeys = ['c', 'l', 'p', 'x', 'Backspace', 'Delete', 'ArrowUp', 'ArrowDown']

function dispatchKey(target: Element, key: string) {
  const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, key })
  target.dispatchEvent(event)
  return event
}

describe('Agentation keyboard shortcuts', () => {
  it.each([
    ['a Monaco editor descendant', '<div class="monaco-editor"><textarea /></div>'],
    ['a textbox role', '<div role="textbox"><span /></div>'],
    ['a native input', '<input />'],
    ['a native textarea', '<textarea />'],
  ])('does not intercept editor keys from %s', (_name, markup) => {
    render(<Agentation />)
    const host = document.createElement('div')
    host.innerHTML = markup
    document.body.append(host)
    const target = host.querySelector('span, textarea, input')!

    for (const key of protectedKeys)
      expect(dispatchKey(target, key).defaultPrevented, key).toBe(false)
  })

  it.each(['p', 'l'])('keeps the %s shortcut active outside input regions', (key) => {
    render(<Agentation />)
    const target = document.createElement('div')
    document.body.append(target)

    expect(dispatchKey(target, key).defaultPrevented).toBe(true)
  })

  it('patches every Agentation typing guard in both distributed bundles', () => {
    const patch = readFileSync(resolve(process.cwd(), '../patches/agentation@3.0.2.patch'), 'utf8')
    const typingGuard =
      'target.isContentEditable || target.closest(\'input, textarea, [role="textbox"], .monaco-editor\')'

    expect(
      patch.match(new RegExp(typingGuard.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g')),
    ).toHaveLength(4)
  })
})
