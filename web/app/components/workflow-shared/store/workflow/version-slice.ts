import type { StateCreator } from 'zustand'

export type VersionSliceShape = {
  publishedAt: number
  setPublishedAt: (publishedAt: number) => void
}

export const createVersionSlice: StateCreator<VersionSliceShape> = (set) => ({
  publishedAt: 0,
  setPublishedAt: (publishedAt) =>
    set(() => ({ publishedAt: publishedAt ? publishedAt * 1000 : 0 })),
})
