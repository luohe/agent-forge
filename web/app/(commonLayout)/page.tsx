'use client'

import * as React from 'react'
import { useTranslation } from 'react-i18next'
import useDocumentTitle from '@/hooks/use-document-title'

/**
 * 主页(2026-11 精简版)。
 *
 * 原 Dify「探索」主页(远端/内置推荐模板网格 + 分类/搜索 + Learn Dify + Banner + 继续工作)
 * 已整体下线:模板 DSL 均为旧 App 形态,AgentForge 下不再适配。当前只保留一句欢迎语,
 * 真实工作入口在左侧导航(AGENTS 等)。后续若重做主页面貌,从这里起步,不要回引 explore/app-list。
 */
const Home = () => {
  const { t } = useTranslation()
  useDocumentTitle(t(($) => $['mainNav.home'], { ns: 'common' }))

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col items-center justify-center border-l-[0.5px] border-divider-regular px-8">
      <h1 className="text-center title-2xl-semi-bold text-text-primary">
        {t(($) => $['home.welcome.title'], { ns: 'common' })}
      </h1>
      <p className="mt-3 max-w-md text-center system-md-regular text-text-secondary">
        {t(($) => $['home.welcome.subtitle'], { ns: 'common' })}
      </p>
    </div>
  )
}

export default React.memo(Home)
