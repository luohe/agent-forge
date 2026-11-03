'use client'

import type { BulkLoginBindingPolicy } from '@/service/bulk-login-binding'
import { createLocalStorageState } from 'foxact/create-local-storage-state'
import { useCallback, useMemo } from 'react'

/**
 * 行级授权设置的浏览器持久化 (v2.2, ADR 决策 11)。
 *
 * 主按钮直接执行依赖"上次通过设置弹窗保存的行级选择(勾选 × 过期策略)"。这是纯客户端
 * 便利态:**不是**权威配置 —— 权威行级策略仍在每行 binding 上(决策 8),localStorage 丢失 /
 * 换浏览器仅退化为打开设置弹窗重新选择,无正确性风险。App 级配置表保持冻结,不回表。
 *
 * 存储是 foxact 响应式边界(`useLocalStorageState` 体系,单一 key 内按 appId 分层);
 * 模块导出读/写两个表面化 hook,读侧对 entry 做形状校验,损坏条目被丢弃、全部损坏视
 * 同"从未设置"(调用方据此开设置弹窗)。
 */

export type BulkAuthorizeRowSettings = {
  selected: boolean
  policy: BulkLoginBindingPolicy
  customDays: number | null
}

export type BulkAuthorizeSettings = ReadonlyMap<string, BulkAuthorizeRowSettings>

type StoredSettings = {
  version: 1
  byApp: Record<string, Record<string, unknown>>
}

const STORAGE_KEY = 'bulk-login-binding:authorize-settings'

const EMPTY: StoredSettings = { version: 1, byApp: {} }

/** JSON 损坏时静默回退 EMPTY —— 设置仅影响"直达"体验,绝不能让存储脏数据阻断按钮交互。 */
const safeParse = (raw: string): StoredSettings => {
  try {
    const parsed = JSON.parse(raw) as unknown
    return parsed && typeof parsed === 'object' ? (parsed as StoredSettings) : EMPTY
  } catch {
    return EMPTY
  }
}

const [, useStoredSettingsValue, useSetStoredSettings] = createLocalStorageState<StoredSettings>(
  STORAGE_KEY,
  EMPTY,
  { serializer: JSON.stringify, deserializer: safeParse },
)

const isValidPolicy = (value: unknown): value is BulkLoginBindingPolicy =>
  value === 'follow_cookie' || value === 'custom_days'

const isValidCustomDays = (value: unknown): value is number | null =>
  value == null ||
  (typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 90)

function parseStoredEntry(value: unknown): BulkAuthorizeRowSettings | null {
  if (!value || typeof value !== 'object') return null
  const entry = value as Record<string, unknown>
  if (typeof entry.selected !== 'boolean') return null
  if (!isValidPolicy(entry.policy)) return null
  if (!isValidCustomDays(entry.customDays)) return null
  return {
    selected: entry.selected,
    policy: entry.policy,
    customDays: entry.customDays ?? null,
  }
}

/**
 * 当前 App 的行级设置;无设置 / 全部损坏 → undefined。
 * 反应式:弹窗保存后同订阅的入口按钮立即拿到新值。
 */
export function useBulkAuthorizeSettings(appId: string): BulkAuthorizeSettings | undefined {
  const stored = useStoredSettingsValue()
  return useMemo(() => {
    const appRows = stored.version === 1 ? stored.byApp?.[appId] : undefined
    if (!appRows || typeof appRows !== 'object') return undefined
    const entries = Object.entries(appRows).flatMap(([key, value]) => {
      const settings = parseStoredEntry(value)
      return settings ? ([[key, settings]] as const) : []
    })
    return entries.length > 0 ? new Map(entries) : undefined
  }, [stored, appId])
}

/**
 * 落盘行级设置。整组行(含去勾项)一次性写入,覆盖该 App 的旧设置;
 * 存储不可用/序列化异常时静默失败 —— 设置仅影响"直达"体验,丢了重开弹窗。
 */
export function useSaveBulkAuthorizeSettings() {
  const setStored = useSetStoredSettings()
  return useCallback(
    (appId: string, settings: BulkAuthorizeSettings) => {
      setStored((prev) => ({
        version: 1,
        byApp: { ...(prev?.byApp ?? {}), [appId]: Object.fromEntries(settings) },
      }))
    },
    [setStored],
  )
}
