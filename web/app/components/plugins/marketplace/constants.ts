import { PluginCategoryEnum } from '../types'

export const DEFAULT_SORT = {
  sortBy: 'install_count',
  sortOrder: 'DESC',
}

export const SCROLL_BOTTOM_THRESHOLD = 100

export const PLUGIN_TYPE_SEARCH_MAP = {
  all: 'all',
  model: PluginCategoryEnum.model,
  tool: PluginCategoryEnum.tool,
  extension: PluginCategoryEnum.extension,
  datasource: PluginCategoryEnum.datasource,
  trigger: PluginCategoryEnum.trigger,
  bundle: 'bundle',
} as const

type ValueOf<T> = T[keyof T]

export type ActivePluginType = ValueOf<typeof PLUGIN_TYPE_SEARCH_MAP>

export const PLUGIN_CATEGORY_WITH_COLLECTIONS = new Set<ActivePluginType>([
  PLUGIN_TYPE_SEARCH_MAP.all,
  PLUGIN_TYPE_SEARCH_MAP.tool,
])

/**
 * /marketplace hero 页签裁剪：隐藏不用的分类入口，数据源保留但置灰。
 * 通过 URL 参数直达被隐藏/置灰分类时，回退到工具。
 */
export const MARKETPLACE_HERO_EXCLUDE_CATEGORIES: ActivePluginType[] = [
  PLUGIN_TYPE_SEARCH_MAP.all,
  PLUGIN_TYPE_SEARCH_MAP.model,
  PLUGIN_TYPE_SEARCH_MAP.extension,
  PLUGIN_TYPE_SEARCH_MAP.bundle,
]

export const MARKETPLACE_HERO_DISABLED_CATEGORIES: ActivePluginType[] = [
  PLUGIN_TYPE_SEARCH_MAP.datasource,
]

export const MARKETPLACE_HERO_FALLBACK_CATEGORY: ActivePluginType = PLUGIN_TYPE_SEARCH_MAP.tool
