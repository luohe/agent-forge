'use client'

import { IS_DEV } from '@/config'
import dynamic from '@/next/dynamic'
import { installInsecureContextClipboard } from './install-insecure-clipboard'

const Agentation = dynamic(() => import('agentation').then((module) => module.Agentation), {
  ssr: false,
})

export function AgentationLoader() {
  if (!IS_DEV) return null

  // 模块顶层在服务端执行，window 还不存在。渲染时再安装，客户端点击复制前接口已经补上。
  installInsecureContextClipboard()
  return <Agentation />
}
