import type { CSSProperties } from 'react'
import type { HunkTokens, TokenNode } from 'react-diff-view'
import type { BundledLanguage, ThemedTokenWithVariants } from 'shiki'
import type { FileDiffModel } from './file-diff'
import { diffChars } from 'diff'
import { codeToTokensWithThemes } from 'shiki'

const SHIKI_THEMES = {
  light: 'github-light',
  dark: 'github-dark',
} as const

type ShikiTokenStyle = CSSProperties & {
  '--shiki-dark'?: string
  '--shiki-light'?: string
}

function toDiffTokens(lines: ThemedTokenWithVariants[][]): TokenNode[][] {
  return lines.map((line) =>
    line.map((token) => {
      const style: ShikiTokenStyle = {
        '--shiki-light': token.variants.light?.color,
        '--shiki-dark': token.variants.dark?.color,
      }
      return {
        type: 'shiki',
        children: [{ type: 'text', value: token.content }],
        className: 'shiki-token',
        style,
      }
    }),
  )
}

function indexTokensByLineNumber(
  lines: ThemedTokenWithVariants[][],
  lineNumbers: number[],
): TokenNode[][] {
  const tokens = toDiffTokens(lines)
  const byIndex = new Map<number, TokenNode[]>()
  for (const [index, lineTokens] of tokens.entries()) {
    const lineNumber = lineNumbers[index]
    if (lineNumber !== undefined) byIndex.set(lineNumber - 1, lineTokens)
  }
  // react-diff-view indexes HunkTokens with the absolute `lineNumber - 1`.
  // A proxy preserves that contract without allocating a sparse array up to the
  // largest line number (which is attacker-controlled artifact data).
  return new Proxy([] as TokenNode[][], {
    get(target, property, receiver) {
      if (typeof property === 'string' && /^\d+$/.test(property))
        return byIndex.get(Number(property))
      return Reflect.get(target, property, receiver)
    },
    set(target, property, value, receiver) {
      if (typeof property === 'string' && /^\d+$/.test(property)) {
        byIndex.set(Number(property), value)
        return true
      }
      return Reflect.set(target, property, value, receiver)
    },
  })
}

function createHunkTokens(
  model: FileDiffModel,
  oldLines: ThemedTokenWithVariants[][],
  newLines: ThemedTokenWithVariants[][],
): HunkTokens {
  return {
    old: indexTokensByLineNumber(oldLines, model.oldLineNumbers),
    new: indexTokensByLineNumber(newLines, model.newLineNumbers),
  }
}

function toPlainTokens(source: string, lineNumbers: number[]): TokenNode[][] {
  const lines = source.split('\n').map((line) => [{ type: 'text', value: line }])
  const byIndex = new Map<number, TokenNode[]>()
  for (const [index, tokens] of lines.entries()) {
    const lineNumber = lineNumbers[index]
    if (lineNumber !== undefined) byIndex.set(lineNumber - 1, tokens)
  }
  return new Proxy([] as TokenNode[][], {
    get(target, property, receiver) {
      if (typeof property === 'string' && /^\d+$/.test(property))
        return byIndex.get(Number(property))
      return Reflect.get(target, property, receiver)
    },
    set(target, property, value, receiver) {
      if (typeof property === 'string' && /^\d+$/.test(property)) {
        byIndex.set(Number(property), value)
        return true
      }
      return Reflect.set(target, property, value, receiver)
    },
  })
}

function tokenText(token: TokenNode): string {
  if (typeof token.value === 'string') return token.value
  return token.children?.map(tokenText).join('') ?? ''
}

function splitToken(token: TokenNode, start: number, end: number): TokenNode[] {
  const text = tokenText(token)
  const wrapValue = (value: string): TokenNode =>
    token.type === 'text'
      ? { type: 'text', value }
      : { ...token, children: [{ type: 'text', value }] }
  if (start <= 0 && end >= text.length) return [{ type: 'edit', children: [wrapValue(text)] }]

  const parts: TokenNode[] = []
  const append = (value: string, edit: boolean) => {
    if (!value) return
    const child = wrapValue(value)
    parts.push(edit ? { type: 'edit', children: [child] } : child)
  }
  append(text.slice(0, Math.max(start, 0)), false)
  append(text.slice(Math.max(start, 0), Math.min(end, text.length)), true)
  append(text.slice(Math.min(end, text.length)), false)
  return parts
}

function markRanges(
  tokens: TokenNode[],
  ranges: Array<{ start: number; end: number }>,
): TokenNode[] {
  return ranges.reduce((current, range) => {
    let offset = 0
    return current.flatMap((token) => {
      const value = tokenText(token)
      const tokenStart = offset
      const tokenEnd = offset + value.length
      offset = tokenEnd
      if (token.type === 'edit' || range.start >= tokenEnd || range.end <= tokenStart)
        return [token]
      return splitToken(token, range.start - tokenStart, range.end - tokenStart)
    })
  }, tokens)
}

type ChangedLine = { content: string; lineNumber: number }

function isChangedLine(change: object): change is ChangedLine {
  return 'content' in change && 'lineNumber' in change
}

function pairChangedLines(changes: object[]) {
  const deletes = changes.filter(
    (change): change is ChangedLine =>
      'type' in change && change.type === 'delete' && isChangedLine(change),
  )
  const inserts = changes.filter(
    (change): change is ChangedLine =>
      'type' in change && change.type === 'insert' && isChangedLine(change),
  )
  return deletes.slice(0, Math.min(deletes.length, inserts.length)).flatMap((deleted, index) => {
    const inserted = inserts[index]
    return inserted ? [{ deleted, inserted }] : []
  })
}

function addInlineEdits(tokens: HunkTokens, model: FileDiffModel): HunkTokens {
  for (const hunk of model.file.hunks) {
    const changeBlocks: object[][] = []
    let block: object[] = []
    for (const change of hunk.changes) {
      if (change.type === 'normal') {
        if (block.length) changeBlocks.push(block)
        block = []
      } else {
        block.push(change)
      }
    }
    if (block.length) changeBlocks.push(block)

    for (const changes of changeBlocks) {
      for (const { deleted, inserted } of pairChangedLines(changes)) {
        let oldOffset = 0
        let newOffset = 0
        const oldRanges: Array<{ start: number; end: number }> = []
        const newRanges: Array<{ start: number; end: number }> = []
        for (const part of diffChars(deleted.content, inserted.content)) {
          const length = part.value.length
          if (part.removed) oldRanges.push({ start: oldOffset, end: oldOffset + length })
          else if (part.added) newRanges.push({ start: newOffset, end: newOffset + length })
          if (!part.added) oldOffset += length
          if (!part.removed) newOffset += length
        }
        const oldTokens = tokens.old[deleted.lineNumber - 1] ?? []
        const newTokens = tokens.new[inserted.lineNumber - 1] ?? []
        if (oldTokens.map(tokenText).join('') === deleted.content)
          tokens.old[deleted.lineNumber - 1] = markRanges(oldTokens, oldRanges)
        if (newTokens.map(tokenText).join('') === inserted.content)
          tokens.new[inserted.lineNumber - 1] = markRanges(newTokens, newRanges)
      }
    }
  }
  return tokens
}

function createPlainHunkTokens(model: FileDiffModel): HunkTokens {
  return {
    old: toPlainTokens(model.oldSource, model.oldLineNumbers),
    new: toPlainTokens(model.newSource, model.newLineNumbers),
  }
}

export async function highlightFileDiff(model: FileDiffModel): Promise<HunkTokens> {
  let tokens = createPlainHunkTokens(model)
  if (model.highlightable && model.language) {
    try {
      const options = {
        lang: model.language as BundledLanguage,
        themes: SHIKI_THEMES,
        tokenizeMaxLineLength: 1_000,
        tokenizeTimeLimit: 100,
      } as const
      const [oldResult, newResult] = await Promise.allSettled([
        Promise.resolve().then(() => codeToTokensWithThemes(model.oldSource, options)),
        Promise.resolve().then(() => codeToTokensWithThemes(model.newSource, options)),
      ])
      if (
        oldResult.status === 'fulfilled' &&
        newResult.status === 'fulfilled' &&
        oldResult.value &&
        newResult.value
      )
        tokens = createHunkTokens(model, oldResult.value, newResult.value)
    } catch {
      // Plain text tokens still receive inline edit highlighting below.
    }
  }
  return addInlineEdits(tokens, model)
}
