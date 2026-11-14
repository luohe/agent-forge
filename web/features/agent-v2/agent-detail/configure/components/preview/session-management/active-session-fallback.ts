// Pick the next session to open after the current one is archived or deleted
// (TRD §5.3): next in display order, then previous, then any other loaded active
// session. `null` signals the caller to create a fresh top-level Ungrouped draft.

export function pickFallbackSessionId(
  currentId: string | null,
  orderedActiveIds: readonly string[],
): string | null {
  if (!currentId) return null
  const index = orderedActiveIds.indexOf(currentId)
  if (index === -1) return orderedActiveIds[0] ?? null
  const next = orderedActiveIds[index + 1]
  if (next !== undefined) return next
  const previous = orderedActiveIds[index - 1]
  if (previous !== undefined) return previous
  return null
}
