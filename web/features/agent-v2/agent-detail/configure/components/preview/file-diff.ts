import type { FileData } from 'react-diff-view'
import { createTwoFilesPatch } from 'diff'
import { parseDiff } from 'react-diff-view'

const MAX_DIFF_CHARACTERS = 50_000
const MAX_DIFF_LINES = 4_000
const MAX_HIGHLIGHT_CHARACTERS = 50_000
const MAX_HIGHLIGHT_LINES = 2_000

export type EditToolArgs = {
  file_path: string
  old_string: string
  new_string: string
  replace_all?: boolean
}

export type FileDiffModel = {
  path: string
  oldSource: string
  newSource: string
  additions: number
  deletions: number
  language: string | null
  highlightable: boolean
  oldLineNumbers: number[]
  newLineNumbers: number[]
  file: FileData
}

export type EditPatchArtifact = {
  kind: 'edit_patch'
  version: 1
  file_path: string
  hunks: Array<{
    old_start: number
    old_lines: number
    new_start: number
    new_lines: number
    lines: string[]
  }>
  truncated: false
}

export type FileDiffBuildResult =
  | { kind: 'diff'; model: FileDiffModel }
  | { kind: 'too-large'; args: EditToolArgs }
  | { kind: 'invalid' }

const LANGUAGE_BY_EXTENSION: Record<string, string> = {
  bash: 'bash',
  c: 'c',
  cc: 'cpp',
  cpp: 'cpp',
  css: 'css',
  go: 'go',
  h: 'c',
  hpp: 'cpp',
  html: 'html',
  java: 'java',
  js: 'javascript',
  json: 'json',
  jsx: 'jsx',
  md: 'markdown',
  mjs: 'javascript',
  py: 'python',
  rb: 'ruby',
  rs: 'rust',
  sh: 'bash',
  sql: 'sql',
  ts: 'typescript',
  tsx: 'tsx',
  xml: 'xml',
  yaml: 'yaml',
  yml: 'yaml',
}

const LANGUAGE_BY_FILENAME: Record<string, string> = {
  dockerfile: 'dockerfile',
  makefile: 'makefile',
}

export function inferDiffLanguage(path: string): string | null {
  const filename = path.split('/').at(-1)?.toLowerCase() ?? ''
  const exact = LANGUAGE_BY_FILENAME[filename]
  if (exact) return exact
  const extension = filename.includes('.') ? filename.split('.').at(-1) : undefined
  return extension ? (LANGUAGE_BY_EXTENSION[extension] ?? null) : null
}

function parseEditArgs(value: unknown): EditToolArgs | null {
  if (typeof value !== 'object' || value === null) return null
  const args = value as Partial<Record<keyof EditToolArgs, unknown>>
  if (
    typeof args.file_path !== 'string' ||
    args.file_path.trim() === '' ||
    typeof args.old_string !== 'string' ||
    typeof args.new_string !== 'string' ||
    (args.replace_all !== undefined && typeof args.replace_all !== 'boolean') ||
    args.replace_all === true ||
    args.old_string === args.new_string
  )
    return null
  return {
    file_path: args.file_path,
    old_string: args.old_string,
    new_string: args.new_string,
    ...(args.replace_all === false ? { replace_all: false } : {}),
  }
}

function countLines(value: string) {
  return value === '' ? 0 : value.split('\n').length
}

function isNonNegativeInteger(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0
}

function collectArtifactLineNumbers(artifact: EditPatchArtifact) {
  const oldLineNumbers: number[] = []
  const newLineNumbers: number[] = []
  for (const hunk of artifact.hunks) {
    let oldLine = hunk.old_start
    let newLine = hunk.new_start
    for (const line of hunk.lines) {
      if (line[0] !== '+') oldLineNumbers.push(oldLine++)
      if (line[0] !== '-') newLineNumbers.push(newLine++)
    }
  }
  return { oldLineNumbers, newLineNumbers }
}

function parseEditPatch(value: unknown): EditPatchArtifact | null {
  if (typeof value !== 'object' || value === null) return null
  const patch = value as Partial<EditPatchArtifact>
  if (
    patch.kind !== 'edit_patch' ||
    patch.version !== 1 ||
    patch.truncated !== false ||
    typeof patch.file_path !== 'string' ||
    patch.file_path.length === 0 ||
    !Array.isArray(patch.hunks) ||
    patch.hunks.length === 0
  )
    return null
  const valid = patch.hunks.every((hunk) => {
    if (typeof hunk !== 'object' || hunk === null || !Array.isArray(hunk.lines)) return false
    if (
      !Number.isSafeInteger(hunk.old_start) ||
      hunk.old_start < 1 ||
      !Number.isSafeInteger(hunk.new_start) ||
      hunk.new_start < 1 ||
      !isNonNegativeInteger(hunk.old_lines) ||
      !isNonNegativeInteger(hunk.new_lines) ||
      !hunk.lines.every(
        (line) => typeof line === 'string' && [' ', '+', '-'].includes(line.slice(0, 1)),
      )
    )
      return false
    const oldLines = hunk.lines.filter((line) => line[0] !== '+').length
    const newLines = hunk.lines.filter((line) => line[0] !== '-').length
    return oldLines === hunk.old_lines && newLines === hunk.new_lines
  })
  return valid ? (patch as EditPatchArtifact) : null
}

export function buildFileDiffFromArtifact(value: unknown): FileDiffModel | null {
  const artifact = parseEditPatch(value)
  if (!artifact) return null
  try {
    const patch = [
      `diff --git a/${artifact.file_path} b/${artifact.file_path}`,
      `--- a/${artifact.file_path}`,
      `+++ b/${artifact.file_path}`,
      ...artifact.hunks.flatMap((hunk) => [
        `@@ -${hunk.old_start},${hunk.old_lines} +${hunk.new_start},${hunk.new_lines} @@`,
        ...hunk.lines,
      ]),
    ].join('\n')
    const [file] = parseDiff(patch, { nearbySequences: 'zip' })
    if (!file || file.hunks.length === 0) return null
    const changes = file.hunks.flatMap((hunk) => hunk.changes)
    const language = inferDiffLanguage(artifact.file_path)
    const sources = artifact.hunks.flatMap((hunk) => hunk.lines)
    const characterCount = sources.reduce((total, line) => total + line.length, 0)
    const lineNumbers = collectArtifactLineNumbers(artifact)
    return {
      path: artifact.file_path,
      oldSource: sources
        .filter((line) => line[0] !== '+')
        .map((line) => line.slice(1))
        .join('\n'),
      newSource: sources
        .filter((line) => line[0] !== '-')
        .map((line) => line.slice(1))
        .join('\n'),
      additions: changes.filter((change) => change.type === 'insert').length,
      deletions: changes.filter((change) => change.type === 'delete').length,
      language,
      highlightable:
        language !== null &&
        characterCount <= MAX_HIGHLIGHT_CHARACTERS &&
        sources.length <= MAX_HIGHLIGHT_LINES,
      ...lineNumbers,
      file,
    }
  } catch {
    return null
  }
}

export function buildFileDiffResult(value: unknown): FileDiffBuildResult {
  const args = parseEditArgs(value)
  if (!args) return { kind: 'invalid' }

  const characterCount = args.old_string.length + args.new_string.length
  if (characterCount > MAX_DIFF_CHARACTERS) return { kind: 'too-large', args }

  const lineCount = countLines(args.old_string) + countLines(args.new_string)
  if (lineCount > MAX_DIFF_LINES) return { kind: 'too-large', args }

  try {
    const oldPath = `a/${args.file_path}`
    const newPath = `b/${args.file_path}`
    const patch = [
      `diff --git ${oldPath} ${newPath}`,
      createTwoFilesPatch(oldPath, newPath, args.old_string, args.new_string, '', '', {
        context: 3,
      }),
    ].join('\n')
    const [file] = parseDiff(patch, { nearbySequences: 'zip' })
    if (!file || file.hunks.length === 0) return { kind: 'invalid' }

    const changes = file.hunks.flatMap((hunk) => hunk.changes)
    const language = inferDiffLanguage(args.file_path)
    return {
      kind: 'diff',
      model: {
        path: args.file_path,
        oldSource: args.old_string,
        newSource: args.new_string,
        additions: changes.filter((change) => change.type === 'insert').length,
        deletions: changes.filter((change) => change.type === 'delete').length,
        language,
        highlightable:
          language !== null &&
          characterCount <= MAX_HIGHLIGHT_CHARACTERS &&
          lineCount <= MAX_HIGHLIGHT_LINES,
        oldLineNumbers: Array.from(
          { length: countLines(args.old_string) },
          (_, index) => index + 1,
        ),
        newLineNumbers: Array.from(
          { length: countLines(args.new_string) },
          (_, index) => index + 1,
        ),
        file,
      },
    }
  } catch {
    return { kind: 'invalid' }
  }
}

export function buildFileDiff(value: unknown): FileDiffModel | null {
  const result = buildFileDiffResult(value)
  return result.kind === 'diff' ? result.model : null
}
