import {
  buildFileDiff,
  buildFileDiffFromArtifact,
  buildFileDiffResult,
  inferDiffLanguage,
} from '../file-diff'

const { createTwoFilesPatchMock, parseDiffMock } = vi.hoisted(() => ({
  createTwoFilesPatchMock: vi.fn(),
  parseDiffMock: vi.fn(),
}))

vi.mock('diff', async (importOriginal) => {
  const actual = await importOriginal<typeof import('diff')>()
  createTwoFilesPatchMock.mockImplementation(actual.createTwoFilesPatch)
  return { ...actual, createTwoFilesPatch: createTwoFilesPatchMock }
})

vi.mock('react-diff-view', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-diff-view')>()
  parseDiffMock.mockImplementation(actual.parseDiff)
  return { ...actual, parseDiff: parseDiffMock }
})

describe('file diff conversion', () => {
  beforeEach(() => {
    createTwoFilesPatchMock.mockClear()
    parseDiffMock.mockClear()
  })

  it('validates Edit arguments and builds a parsed patch with statistics', () => {
    const result = buildFileDiff({
      file_path: '/app-data/workspace/src/example.ts',
      old_string: 'const answer = 41\n',
      new_string: 'const answer = 42\nconsole.log(answer)\n',
    })

    expect(result).not.toBeNull()
    expect(result).toMatchObject({
      path: '/app-data/workspace/src/example.ts',
      additions: 2,
      deletions: 1,
      language: 'typescript',
      highlightable: true,
    })
    expect(result?.file.hunks).toHaveLength(1)
  })

  it.each([
    null,
    {},
    { file_path: '', old_string: 'a', new_string: 'b' },
    { file_path: '/app-data/workspace/src/example.ts', old_string: 1, new_string: 'b' },
    { file_path: '/app-data/workspace/src/example.ts', old_string: 'a', new_string: null },
    {
      file_path: '/app-data/workspace/src/example.ts',
      old_string: 'same',
      new_string: 'same',
    },
    {
      file_path: '/app-data/workspace/src/example.ts',
      old_string: 'a',
      new_string: 'b',
      replace_all: 'false',
    },
    {
      file_path: '/app-data/workspace/src/example.ts',
      old_string: 'a',
      new_string: 'b',
      replace_all: true,
    },
  ])('rejects invalid, unchanged, or replace-all Edit arguments: %j', (args) => {
    expect(buildFileDiff(args)).toBeNull()
  })

  it.each([undefined, false])('builds a deletion diff when replace_all is %s', (replaceAll) => {
    const result = buildFileDiff({
      file_path: '/app-data/workspace/src/example.ts',
      old_string: 'const obsolete = true\n',
      new_string: '',
      ...(replaceAll === undefined ? {} : { replace_all: replaceAll }),
    })

    expect(result).toMatchObject({
      path: '/app-data/workspace/src/example.ts',
      additions: 0,
      deletions: 1,
    })
  })

  it('bounds expensive highlighting while retaining a renderable diff', () => {
    const source = `${'const value = 1\n'.repeat(1100)}old\n`
    const result = buildFileDiff({
      file_path: '/app-data/workspace/src/large.ts',
      old_string: source,
      new_string: source.replace('old', 'new'),
    })

    expect(result).not.toBeNull()
    expect(result?.highlightable).toBe(false)
    expect(result?.file.hunks.length).toBeGreaterThan(0)
  })

  it('rejects a complete large rewrite before invoking synchronous diff algorithms', () => {
    const result = buildFileDiffResult({
      file_path: '/app-data/workspace/src/large.ts',
      old_string: 'old value\n'.repeat(6_000),
      new_string: 'new value\n'.repeat(6_000),
    })

    expect(result).toMatchObject({
      kind: 'too-large',
      args: { file_path: '/app-data/workspace/src/large.ts' },
    })
    expect(createTwoFilesPatchMock).not.toHaveBeenCalled()
    expect(parseDiffMock).not.toHaveBeenCalled()
  })

  it('builds a multi-hunk patch with authoritative line numbers', () => {
    const result = buildFileDiffFromArtifact({
      kind: 'edit_patch',
      version: 1,
      file_path: '/workspace/example.ts',
      truncated: false,
      hunks: [
        {
          old_start: 79,
          old_lines: 2,
          new_start: 82,
          new_lines: 2,
          lines: [' context', '-old', '+new'],
        },
        { old_start: 120, old_lines: 1, new_start: 123, new_lines: 1, lines: ['-last', '+next'] },
      ],
    })

    expect(result?.file.hunks).toHaveLength(2)
    expect(result?.file.hunks[0]).toMatchObject({ oldStart: 79, newStart: 82 })
    expect(result).toMatchObject({ additions: 2, deletions: 2 })
  })

  it('rejects malformed patch artifacts without throwing', () => {
    expect(buildFileDiffFromArtifact({ kind: 'edit_patch', version: 1, hunks: [] })).toBeNull()
  })

  it.each([
    ['component.tsx', 'tsx'],
    ['script.py', 'python'],
    ['Dockerfile', 'dockerfile'],
    ['settings.unknown', null],
  ])('infers the supported language for %s', (path, language) => {
    expect(inferDiffLanguage(path)).toBe(language)
  })
})
