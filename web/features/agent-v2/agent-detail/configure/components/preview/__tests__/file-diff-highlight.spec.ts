import { buildFileDiff, buildFileDiffFromArtifact } from '../file-diff'
import { highlightFileDiff } from '../file-diff-highlight'

const { codeToTokensWithThemesMock } = vi.hoisted(() => ({
  codeToTokensWithThemesMock: vi.fn(),
}))

vi.mock('shiki', () => ({ codeToTokensWithThemes: codeToTokensWithThemesMock }))

type TestToken = { value?: string; children?: TestToken[] }

function textContent(token: TestToken): string {
  if (typeof token.value === 'string') return token.value
  return token.children?.map((child) => textContent(child)).join('') ?? ''
}

describe('file diff highlighting', () => {
  beforeEach(() => codeToTokensWithThemesMock.mockReset())

  it('adapts Shiki tokens to the react-diff-view token contract', async () => {
    codeToTokensWithThemesMock.mockResolvedValue([
      [{ content: 'const', variants: { light: { color: '#123456' }, dark: { color: '#abcdef' } } }],
    ])
    const model = buildFileDiff({
      file_path: 'example.ts',
      old_string: 'const before = 1\n',
      new_string: 'const after = 2\n',
    })!

    const tokens = await highlightFileDiff(model)
    expect(tokens?.old[0]).toEqual([
      {
        type: 'shiki',
        children: [{ type: 'text', value: 'const' }],
        className: 'shiki-token',
        style: { '--shiki-light': '#123456', '--shiki-dark': '#abcdef' },
      },
    ])
    expect(tokens?.new[0]).toEqual(tokens?.old[0])
    expect(codeToTokensWithThemesMock).toHaveBeenCalledTimes(2)
  })

  it('maps absolute multi-hunk lines without allocating line-number-sized arrays', async () => {
    codeToTokensWithThemesMock
      .mockResolvedValueOnce([
        [{ content: 'old79', variants: {} }],
        [{ content: 'old120', variants: {} }],
      ])
      .mockResolvedValueOnce([
        [{ content: 'new82', variants: {} }],
        [{ content: 'new123', variants: {} }],
      ])
    const model = buildFileDiffFromArtifact({
      kind: 'edit_patch',
      version: 1,
      file_path: '/workspace/example.ts',
      truncated: false,
      hunks: [
        { old_start: 79, old_lines: 1, new_start: 82, new_lines: 1, lines: ['-old79', '+new82'] },
        {
          old_start: 120,
          old_lines: 1,
          new_start: 123,
          new_lines: 1,
          lines: ['-old120', '+new123'],
        },
      ],
    })!

    const tokens = await highlightFileDiff(model)

    expect(tokens?.old).toHaveLength(0)
    expect(tokens?.old[78]?.map(textContent).join('')).toBe('old79')
    expect(tokens?.old[119]?.map(textContent).join('')).toBe('old120')
    expect(tokens?.new[81]?.map(textContent).join('')).toBe('new82')
    expect(tokens?.new[122]?.map(textContent).join('')).toBe('new123')
  })

  it('marks only changed characters while preserving syntax tokens', async () => {
    codeToTokensWithThemesMock
      .mockResolvedValueOnce([
        [{ content: "console.log('青苹果');", variants: {} }],
        [{ content: "console.log('魔都上海');", variants: {} }],
        [{ content: "console.log('花城广州');", variants: {} }],
      ])
      .mockResolvedValueOnce([
        [{ content: "console.log('黄苹果');", variants: {} }],
        [{ content: "console.log('魔都上海');", variants: {} }],
        [{ content: "console.log('广州塔');", variants: {} }],
      ])
    const model = buildFileDiff({
      file_path: 'example.js',
      old_string: "console.log('青苹果');\nconsole.log('魔都上海');\nconsole.log('花城广州');",
      new_string: "console.log('黄苹果');\nconsole.log('魔都上海');\nconsole.log('广州塔');",
    })!

    const tokens = await highlightFileDiff(model)

    expect(tokens?.old[0]).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          type: 'edit',
          children: [
            expect.objectContaining({
              type: 'shiki',
              children: [{ type: 'text', value: '青' }],
            }),
          ],
        }),
      ]),
    )
    expect(tokens?.new[0]).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          type: 'edit',
          children: [
            expect.objectContaining({
              type: 'shiki',
              children: [{ type: 'text', value: '黄' }],
            }),
          ],
        }),
      ]),
    )
    expect(tokens?.old[1]).toEqual(tokens?.new[1])
    expect(tokens?.old[1]?.some((token) => token.type === 'edit')).toBe(false)
  })

  it('keeps inline edits when Shiki fails', async () => {
    codeToTokensWithThemesMock.mockResolvedValue(undefined)
    const model = buildFileDiff({
      file_path: 'example.ts',
      old_string: 'before\n',
      new_string: 'after\n',
    })!

    const tokens = await highlightFileDiff(model)

    expect(tokens?.old[0]).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'edit' })]),
    )
    expect(tokens?.new[0]).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'edit' })]),
    )
  })

  it('does not invoke Shiki when the diff exceeds the highlight budget', async () => {
    const model = buildFileDiff({
      file_path: 'example.ts',
      old_string: 'before\n'.repeat(1_100),
      new_string: 'after\n'.repeat(1_100),
    })!

    const tokens = await highlightFileDiff(model)

    expect(tokens).not.toBeNull()
    expect(codeToTokensWithThemesMock).not.toHaveBeenCalled()
  })
})
