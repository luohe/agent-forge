import type { ClipboardEvent } from 'react'
import { cn } from '@langgenius/dify-ui/cn'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useLayoutEffect, useRef, useState } from 'react'
import { CopyFeedbackNew } from '@/app/components/base/copy-feedback'
// oxlint-disable-next-line no-restricted-imports -- Keep the existing single-line secret control and styling.
import Input from '@/app/components/base/input'

const hasLineBreak = (value: string) => /[\r\n]/.test(value)
const normalizeLineBreaks = (value: string) => value.replace(/\r\n?/g, '\n')
const maskValue = (value: string) => value.replace(/[^\n]/g, '•')

type SecretInputProps = {
  id: string
  name: string
  className?: string
  value: string
  onChange: (value: string) => void
  onBlur: () => void
  disabled?: boolean
  placeholder?: string
  showCopy?: boolean
  multiline?: boolean
}

const SecretInput = ({
  id,
  name,
  className,
  value,
  onChange,
  onBlur,
  disabled,
  placeholder,
  showCopy,
  multiline = false,
}: SecretInputProps) => {
  const inputRef = useRef<HTMLInputElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const pendingCaretRef = useRef<number | null>(null)
  const [isFocused, setIsFocused] = useState(false)
  const isMultiline = multiline || hasLineBreak(value)
  const normalizedValue = normalizeLineBreaks(value)

  useLayoutEffect(() => {
    if (!isFocused || disabled) return

    const control = isMultiline ? textareaRef.current : inputRef.current
    if (!control) return

    if (document.activeElement !== control) control.focus()
    if (document.activeElement !== control) return

    if (isMultiline && pendingCaretRef.current !== null) {
      textareaRef.current?.setSelectionRange(pendingCaretRef.current, pendingCaretRef.current)
      pendingCaretRef.current = null
    }
  }, [disabled, isFocused, isMultiline])

  const handleBlur = () => {
    setIsFocused(false)
    onBlur()
  }

  const handlePaste = (event: ClipboardEvent<HTMLInputElement>) => {
    const pastedValue = event.clipboardData.getData('text/plain')
    if (!hasLineBreak(pastedValue)) return

    event.preventDefault()
    const input = event.currentTarget
    const selectionStart = input.selectionStart ?? normalizedValue.length
    const selectionEnd = input.selectionEnd ?? selectionStart
    const normalizedPastedValue = normalizeLineBreaks(pastedValue)
    const nextValue =
      normalizedValue.slice(0, selectionStart) +
      normalizedPastedValue +
      normalizedValue.slice(selectionEnd)

    pendingCaretRef.current = selectionStart + normalizedPastedValue.length
    setIsFocused(true)
    onChange(nextValue)
  }

  if (!isMultiline) {
    return (
      <Input
        ref={inputRef}
        id={id}
        name={name}
        className={className}
        value={normalizedValue}
        onChange={(event) => onChange(normalizeLineBreaks(event.target.value))}
        onFocus={() => setIsFocused(true)}
        onBlur={handleBlur}
        onPaste={handlePaste}
        disabled={disabled}
        placeholder={placeholder}
        type="password"
        autoComplete="new-password"
        showCopyIcon={showCopy}
      />
    )
  }

  return (
    <div className="relative w-full">
      <Textarea
        ref={textareaRef}
        id={id}
        name={name}
        className={cn(className, showCopy && 'pr-9')}
        value={isFocused && !disabled ? normalizedValue : maskValue(normalizedValue)}
        onValueChange={(nextValue) => onChange(normalizeLineBreaks(nextValue))}
        onFocus={() => setIsFocused(true)}
        onBlur={handleBlur}
        disabled={disabled}
        placeholder={placeholder}
        autoComplete="new-password"
        spellCheck={false}
        autoCorrect="off"
        autoCapitalize="off"
        rows={6}
      />
      {showCopy && (
        <div className="absolute top-1 right-0">
          <CopyFeedbackNew content={value} className="size-7!" />
        </div>
      )}
    </div>
  )
}

export default SecretInput
