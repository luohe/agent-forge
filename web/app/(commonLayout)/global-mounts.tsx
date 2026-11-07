'use client'

import dynamic from '@/next/dynamic'

const PartnerStack = dynamic(() => import('@/app/components/billing/partner-stack'), { ssr: false })
const ReadmePanel = dynamic(() => import('@/app/components/plugins/readme-panel'), { ssr: false })
const GotoAnything = dynamic(
  () => import('@/app/components/goto-anything').then((mod) => mod.GotoAnything),
  { ssr: false },
)

export function CommonLayoutGlobalMounts() {
  return (
    <>
      <PartnerStack />
      <ReadmePanel />
      <GotoAnything />
    </>
  )
}
