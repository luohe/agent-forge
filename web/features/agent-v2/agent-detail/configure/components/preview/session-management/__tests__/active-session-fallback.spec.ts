import { describe, expect, it } from 'vitest'
import { pickFallbackSessionId } from '../active-session-fallback'

describe('pickFallbackSessionId', () => {
  it('returns the next id in display order', () => {
    expect(pickFallbackSessionId('a', ['a', 'b', 'c'])).toBe('b')
  })

  it('returns the previous id when there is no next', () => {
    expect(pickFallbackSessionId('c', ['a', 'b', 'c'])).toBe('b')
  })

  it('returns the first loaded id when the current id is not present', () => {
    expect(pickFallbackSessionId('x', ['a', 'b'])).toBe('a')
  })

  it('returns null when the list is empty and the id is missing', () => {
    expect(pickFallbackSessionId('x', [])).toBeNull()
  })

  it('returns null when there is no next or previous (single active session)', () => {
    expect(pickFallbackSessionId('a', ['a'])).toBeNull()
  })

  it('returns null for a null current id (caller decides to create a draft)', () => {
    expect(pickFallbackSessionId(null, ['a', 'b'])).toBeNull()
  })
})
