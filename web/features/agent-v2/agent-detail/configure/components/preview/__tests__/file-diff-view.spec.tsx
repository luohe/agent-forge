import { act, render, screen, waitFor } from '@testing-library/react'
import { buildFileDiff, buildFileDiffFromArtifact } from '../file-diff'
import { FileDiffCard } from '../file-diff-view'

const { codeToTokensWithThemesMock } = vi.hoisted(() => ({
  codeToTokensWithThemesMock: vi.fn(),
}))

function installMatchMedia(initialMatches: boolean) {
  let matches = initialMatches
  const listeners = new Set<() => void>()
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      get matches() {
        return matches
      },
      media: query,
      addEventListener: (_event: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_event: string, listener: () => void) => listeners.delete(listener),
    })),
  })
  return (nextMatches: boolean) => {
    matches = nextMatches
    listeners.forEach((listener) => listener())
  }
}

vi.mock('shiki', () => ({ codeToTokensWithThemes: codeToTokensWithThemesMock }))

describe('FileDiffCard highlighting', () => {
  beforeEach(() => {
    codeToTokensWithThemesMock.mockReset()
    codeToTokensWithThemesMock.mockResolvedValue([
      [
        {
          content: '<unsafe>',
          variants: { light: { color: '#123456' }, dark: { color: '#abcdef' } },
        },
      ],
    ])
  })

  it('uses one responsive diff tree and exposes the expand hint', async () => {
    const setWide = installMatchMedia(true)
    const model = buildFileDiff({
      file_path: '/workspace/example.ts',
      old_string: 'const before = 1\n',
      new_string: 'const after = 2\n',
    })!
    const { container } = render(<FileDiffCard model={model} />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.editDiff.expandHint'),
    ).toBeInTheDocument()
    expect(screen.getAllByTestId('edit-diff-content')).toHaveLength(1)
    expect(screen.getByTestId('edit-diff-content')).toHaveAttribute('data-view-type', 'split')
    expect(container.querySelectorAll('table.diff')).toHaveLength(1)

    act(() => setWide(false))

    expect(screen.getAllByTestId('edit-diff-content')).toHaveLength(1)
    expect(screen.getByTestId('edit-diff-content')).toHaveAttribute('data-view-type', 'unified')
    expect(container.querySelectorAll('table.diff')).toHaveLength(1)
  })

  it('highlights the corresponding complete lines for absolute multi-hunk patches', async () => {
    codeToTokensWithThemesMock
      .mockResolvedValueOnce([
        [{ content: 'OLD_79_TOKEN', variants: {} }],
        [{ content: 'OLD_120_TOKEN', variants: {} }],
      ])
      .mockResolvedValueOnce([
        [{ content: 'NEW_82_TOKEN', variants: {} }],
        [{ content: 'NEW_123_TOKEN', variants: {} }],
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
    render(<FileDiffCard model={model} />)

    await waitFor(() => expect(screen.getByText('OLD_79_TOKEN')).toBeInTheDocument())
    expect(screen.getByText('NEW_82_TOKEN')).toBeInTheDocument()
    expect(screen.getByText('OLD_120_TOKEN')).toBeInTheDocument()
    expect(screen.getByText('NEW_123_TOKEN')).toBeInTheDocument()
  })

  it('renders Shiki token metadata on safe DOM spans', async () => {
    const model = buildFileDiff({
      file_path: '/workspace/example.ts',
      old_string: 'const before = 1\n',
      new_string: 'const after = 2\n',
    })!
    const { container } = render(<FileDiffCard model={model} />)

    await waitFor(() => expect(container.querySelectorAll('span.shiki-token')).toHaveLength(2))

    const tokens = container.querySelectorAll<HTMLElement>('span.shiki-token')
    for (const token of tokens) {
      expect(token).toHaveTextContent('<unsafe>')
      expect(token.style.getPropertyValue('--shiki-light')).toBe('#123456')
      expect(token.style.getPropertyValue('--shiki-dark')).toBe('#abcdef')
      expect(token.querySelector('unsafe')).toBeNull()
    }
  })

  it('highlights only the changed characters inside modified lines', async () => {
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
      file_path: '/workspace/hello.js',
      old_string: "console.log('青苹果');\nconsole.log('魔都上海');\nconsole.log('花城广州');",
      new_string: "console.log('黄苹果');\nconsole.log('魔都上海');\nconsole.log('广州塔');",
    })!
    const { container } = render(<FileDiffCard model={model} />)

    await waitFor(() => expect(container.querySelectorAll('.diff-code-edit')).toHaveLength(4))

    const edits = [...container.querySelectorAll('.diff-code-edit')]
    expect(edits.map((edit) => edit.textContent)).toEqual(['青', '黄', '花城', '塔'])
    expect(screen.getAllByText("console.log('魔都上海');")).toHaveLength(1)
  })
})
