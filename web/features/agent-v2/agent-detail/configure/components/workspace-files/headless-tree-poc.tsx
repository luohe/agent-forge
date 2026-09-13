'use client'

import type { ItemInstance } from '@headless-tree/core'
import {
  asyncDataLoaderFeature,
  dragAndDropFeature,
  hotkeysCoreFeature,
  keyboardDragAndDropFeature,
  renamingFeature,
  selectionFeature,
} from '@headless-tree/core'
import { AssistiveTreeDescription, useTree } from '@headless-tree/react'

type PocItem = {
  name: string
  type: 'file' | 'directory'
}

type HeadlessTreePocProps = {
  rootItemId: string
  getItem: (id: string) => Promise<PocItem>
  getChildren: (id: string) => Promise<string[]>
  onRename: (id: string, name: string) => void
}

export function HeadlessTreePoc({
  rootItemId,
  getItem,
  getChildren,
  onRename,
}: HeadlessTreePocProps) {
  const tree = useTree<PocItem>({
    rootItemId,
    getItemName: (item) => item.getItemData()?.name ?? '',
    isItemFolder: (item) => item.getItemData()?.type === 'directory',
    createLoadingItemData: () => ({ name: 'Loading…', type: 'file' }),
    dataLoader: { getItem, getChildren },
    canReorder: false,
    canDrag: () => true,
    canDrop: (_items, target) => target.item.isFolder(),
    onDrop: () => {},
    canRename: (item) => item.getId() !== rootItemId,
    onRename: (item: ItemInstance<PocItem>, name: string) => onRename(item.getId(), name),
    indent: 20,
    features: [
      asyncDataLoaderFeature,
      selectionFeature,
      hotkeysCoreFeature,
      dragAndDropFeature,
      keyboardDragAndDropFeature,
      renamingFeature,
    ],
  })

  return (
    <div {...tree.getContainerProps('Workspace')}>
      <AssistiveTreeDescription tree={tree} />
      {tree.getItems().map((item) =>
        item.isRenaming() ? (
          <input
            key={item.getId()}
            {...item.getRenameInputProps()}
            aria-label={`Rename ${item.getItemName()}`}
          />
        ) : (
          <button
            key={item.getId()}
            {...item.getProps()}
            style={{ paddingInlineStart: item.getItemMeta().level * 20 }}
          >
            {item.getItemName()}
          </button>
        ),
      )}
      <div style={tree.getDragLineStyle()} />
    </div>
  )
}
