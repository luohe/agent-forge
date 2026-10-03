// Thinking text for one assistant row.
//
// A live reply accumulates `thinking` deltas. History keeps the finished text in
// `info` and has no live tail.

export function thinkingFromInfo(info: unknown): string {
  if (!Array.isArray(info)) return ''
  const parts: string[] = []
  for (const item of info) {
    if (typeof item !== 'object' || item === null) continue
    const message = (item as { message?: unknown }).message
    if (typeof message !== 'object' || message === null) continue
    const content = (message as { content?: unknown }).content
    if (!Array.isArray(content)) continue
    for (const block of content) {
      if (typeof block !== 'object' || block === null) continue
      const typed = block as { type?: unknown; thinking?: unknown }
      if (typed.type === 'thinking' && typeof typed.thinking === 'string' && typed.thinking)
        parts.push(typed.thinking)
    }
  }
  return parts.join('')
}

export function displayedThinking(message: { info?: unknown; thinking?: string }): string {
  return thinkingFromInfo(message.info) + (message.thinking ?? '')
}
