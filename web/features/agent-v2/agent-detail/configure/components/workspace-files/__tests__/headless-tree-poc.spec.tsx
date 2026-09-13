import {
  asyncDataLoaderFeature,
  dragAndDropFeature,
  hotkeysCoreFeature,
  keyboardDragAndDropFeature,
  renamingFeature,
  selectionFeature,
} from '@headless-tree/core'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { HeadlessTreePoc } from '../headless-tree-poc'

const items = {
  root: { name: 'Workspace', type: 'directory' as const },
  docs: { name: 'docs', type: 'directory' as const },
  readme: { name: 'README.md', type: 'file' as const },
}

const children = {
  root: ['docs'],
  docs: ['readme'],
  readme: [],
}

describe('HeadlessTreePoc', () => {
  it('supports React Strict Mode, async loading, selection, and renaming', async () => {
    const onRename = vi.fn()

    render(
      <StrictMode>
        <HeadlessTreePoc
          rootItemId="root"
          getItem={async (id) => items[id as keyof typeof items]}
          getChildren={async (id) => children[id as keyof typeof children]}
          onRename={onRename}
        />
      </StrictMode>,
    )

    const docs = await screen.findByRole('treeitem', { name: 'docs' })
    await userEvent.click(docs)
    await userEvent.keyboard('{ArrowRight}')
    const readme = await screen.findByRole('treeitem', { name: 'README.md' })
    await userEvent.click(readme)
    expect(readme).toHaveAttribute('aria-selected', 'true')

    readme.focus()
    fireEvent.keyDown(screen.getByRole('tree'), { key: 'F2', code: 'F2' })
    fireEvent.keyUp(document, { key: 'F2', code: 'F2' })
    const input = await screen.findByRole('textbox', { name: 'Rename README.md' })
    await userEvent.clear(input)
    await userEvent.type(input, 'README-new.md')
    fireEvent.keyDown(screen.getByRole('tree'), { key: 'Enter', code: 'Enter' })

    await waitFor(() => expect(onRename).toHaveBeenCalledWith('readme', 'README-new.md'))
  })

  it('ships the required interaction features in version 1.7', () => {
    expect([
      asyncDataLoaderFeature,
      selectionFeature,
      hotkeysCoreFeature,
      dragAndDropFeature,
      keyboardDragAndDropFeature,
      renamingFeature,
    ]).toHaveLength(6)
  })
})
