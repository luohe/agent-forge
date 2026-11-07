'use client'

import type { FC, PropsWithChildren } from 'react'
import { useSuspenseQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { create } from 'zustand'
import { systemFeaturesQueryOptions } from '@/features/system-features/client'
import { usePathname } from '@/next/navigation'

type WebAppStore = {
  shareCode: string | null
  updateShareCode: (shareCode: string | null) => void
}

export const useWebAppStore = create<WebAppStore>((set) => ({
  shareCode: null,
  updateShareCode: (shareCode: string | null) => set(() => ({ shareCode })),
}))

const getShareCodeFromPathname = (pathname: string): string | null => pathname.split('/').pop() || null

const WebAppStoreProvider: FC<PropsWithChildren> = ({ children }) => {
  useSuspenseQuery(systemFeaturesQueryOptions())
  const updateShareCode = useWebAppStore((state) => state.updateShareCode)
  const pathname = usePathname()

  const shareCode = getShareCodeFromPathname(pathname)
  useEffect(() => {
    updateShareCode(shareCode)
  }, [shareCode, updateShareCode])

  return <>{children}</>
}
export default WebAppStoreProvider
