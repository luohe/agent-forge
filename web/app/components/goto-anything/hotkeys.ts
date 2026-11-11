import type { Hotkey } from '@tanstack/react-hotkeys'

export const GOTO_ANYTHING_HOTKEY = 'Mod+K' satisfies Hotkey

/**
 * 全局搜索（goto-anything）已下线：搜索按钮保留但置灰不可点击，
 * 快捷键（⌘K）与命令式 open 调用一律不再唤起弹窗。
 */
export const GOTO_ANYTHING_DISABLED = true
