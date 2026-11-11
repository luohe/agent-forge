'use client'

import { createDialogHandle } from '@langgenius/dify-ui/dialog'
import { GOTO_ANYTHING_DISABLED } from './hotkeys'

export const gotoAnythingDialogHandle = createDialogHandle()

// 下线全局搜索后，所有触发方式（按钮点击 / ⌘K 快捷键 / 命令式调用）
// 统一在 handle 层拦截，弹窗不再打开。见 hotkeys.ts 的开关说明。
if (GOTO_ANYTHING_DISABLED) {
  gotoAnythingDialogHandle.open = () => {}
  gotoAnythingDialogHandle.openWithPayload = () => {}
}
