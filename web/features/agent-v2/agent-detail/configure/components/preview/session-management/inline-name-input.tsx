'use client'

// Shared inline editor for creating/renaming groups and sessions. Typography
// mirrors the workspace file tree's inline inputs (h-6 / system-xs-regular /
// same border+bg tokens) so the sidebar reads as one system. Commits exactly
// once (Enter or blur) with the trimmed value; Escape — or an empty value —
// cancels instead. The once-guard prevents a blur that follows an Enter (the
// input unmounts) from firing a second commit.

import { useRef, useState } from 'react'

export type InlineNameInputProps = {
  initialValue?: string
  placeholder?: string
  ariaLabel: string
  // Called with the trimmed, non-empty value on Enter/blur.
  onCommit: (value: string) => void
  onCancel: () => void
  // Select the whole value on focus (rename) instead of placing the caret.
  selectAll?: boolean
}

export function InlineNameInput({
  initialValue = '',
  placeholder,
  ariaLabel,
  onCommit,
  onCancel,
  selectAll = false,
}: InlineNameInputProps) {
  const [value, setValue] = useState(initialValue)
  const settledRef = useRef(false)

  const settle = (commit: boolean) => {
    if (settledRef.current) return
    settledRef.current = true
    if (!commit) {
      onCancel()
      return
    }
    const trimmed = value.trim()
    if (!trimmed) onCancel()
    else onCommit(trimmed)
  }

  return (
    <input
      // oxlint-disable-next-line jsx-a11y/no-autofocus
      autoFocus
      value={value}
      onChange={(event) => setValue(event.target.value)}
      onFocus={(event) => {
        if (selectAll) event.target.select()
      }}
      onBlur={() => settle(true)}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          settle(true)
        } else if (event.key === 'Escape') {
          event.preventDefault()
          settle(false)
        }
      }}
      placeholder={placeholder}
      aria-label={ariaLabel}
      className="h-6 w-full min-w-0 rounded border border-components-input-border-active bg-components-input-bg-normal px-1 system-xs-regular text-text-primary placeholder:text-text-quaternary outline-hidden"
    />
  )
}
