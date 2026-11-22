import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import type { InstallPackageResponse } from '@/app/components/plugins/types'
import { API_PREFIX } from '@/config'
import { del, get, post, upload } from './base'
import { useInvalidateInstalledPluginList } from './use-plugins'

// ─── 类型（对齐接口契约 §3）────────────────────────────────────────────

export type PluginCatalogCategory = 'tool' | 'trigger'
export type PluginCatalogStatus = 'listed' | 'unlisted'

export type PluginCatalogEntry = {
  id: string
  org: string
  name: string
  version: string
  category: PluginCatalogCategory
  label: Record<string, string>
  description: Record<string, string>
  /** 相对 console API 的图标路径；无图标为 null。字节在 storage，不是工作空间资源。 */
  icon: string | null
  tags: string[]
  memory: number
  permissions: string[]
  domains: string[]
  status: PluginCatalogStatus
  uploader_id: string
  created_at: string | null
  updated_at: string | null
}

export type PluginCatalogParam = { name: string; type: string; required: boolean }

export type PluginCatalogCapability = {
  name: string
  label: Record<string, string>
  description: Record<string, string>
  parameters: PluginCatalogParam[]
}

export type PluginCatalogVersionRef = {
  id: string
  version: string
  status: PluginCatalogStatus
  created_at: string | null
}

export type PluginCatalogDetail = PluginCatalogEntry & {
  capabilities: { tools?: PluginCatalogCapability[]; events?: PluginCatalogCapability[] }
  readme: string | null
  author: string
  minimum_dify_version: string | null
  versions: PluginCatalogVersionRef[]
}

export type PluginCatalogPage<T> = {
  data: T[]
  page: number
  limit: number
  total: number
  has_more: boolean
}

export type PluginCatalogMyPage = PluginCatalogPage<PluginCatalogEntry> & {
  summary: { total: number; tool: number; trigger: number; unlisted: number }
}

export type PluginCatalogDecodeResult = {
  org: string
  name: string
  version: string
  category: string
  label: Record<string, string>
  description: Record<string, string>
  has_icon: boolean
}

// ─── query keys ─────────────────────────────────────────────────────────

const NAME_SPACE = 'pluginCatalog'

export const catalogQueryKeys = {
  my: (category: PluginCatalogCategory | undefined, page: number) => [NAME_SPACE, 'my', category, page] as const,
  list: (category: PluginCatalogCategory, page: number) => [NAME_SPACE, 'list', category, page] as const,
  detail: (id: string) => [NAME_SPACE, 'detail', id] as const,
  all: [NAME_SPACE] as const,
}

// ─── client ─────────────────────────────────────────────────────────────

const uploadPkg = <T>(url: string) => async (file: File): Promise<T> => {
  const formData = new FormData()
  formData.append('pkg', file)
  return (await upload({ xhr: new XMLHttpRequest(), data: formData }, false, url)) as unknown as T
}

export const decodeCatalogPkg = (file: File) =>
  uploadPkg<PluginCatalogDecodeResult>('/workspaces/current/plugin/catalog/decode')(file)

export const uploadCatalogPkg = (file: File) =>
  uploadPkg<PluginCatalogEntry>('/workspaces/current/plugin/catalog/upload')(file)

export const fetchMyCatalog = (category: PluginCatalogCategory | undefined, page: number, limit = 20) => {
  const params = new URLSearchParams()
  if (category) params.set('category', category)
  params.set('page', String(page))
  params.set('limit', String(limit))
  return get<PluginCatalogMyPage>(`/workspaces/current/plugin/catalog/my?${params.toString()}`)
}

export const fetchCatalogList = (category: PluginCatalogCategory, page: number, limit = 20) => {
  const params = new URLSearchParams({ category, page: String(page), limit: String(limit) })
  return get<PluginCatalogPage<PluginCatalogEntry>>(`/workspaces/current/plugin/catalog/list?${params.toString()}`)
}

export const fetchCatalogDetail = (id: string) => {
  return get<PluginCatalogDetail>(`/workspaces/current/plugin/catalog/${id}/detail`)
}

export const fetchCatalogVersions = (org: string, name: string) => {
  const params = new URLSearchParams({ org, name })
  return get<{ versions: PluginCatalogVersionRef[] }>(`/workspaces/current/plugin/catalog/versions?${params.toString()}`)
}

export const switchCatalogVersion = (id: string, originalPluginUniqueIdentifier: string) => {
  return post<InstallPackageResponse>(`/workspaces/current/plugin/catalog/${id}/switch`, {
    body: { original_plugin_unique_identifier: originalPluginUniqueIdentifier },
  })
}

export const unlistCatalogEntry = (id: string) => {
  return post<PluginCatalogEntry>(`/workspaces/current/plugin/catalog/${id}/unlist`)
}

export const relistCatalogEntry = (id: string) => {
  return post<PluginCatalogEntry>(`/workspaces/current/plugin/catalog/${id}/relist`)
}

export const deleteCatalogEntry = (id: string) => {
  return del<{ success: boolean }>(`/workspaces/current/plugin/catalog/${id}`)
}

export const installCatalogEntry = (id: string) => {
  return post<InstallPackageResponse>(`/workspaces/current/plugin/catalog/${id}/install`)
}

/** 把列表里的 icon 路径拼成浏览器能直接请求的地址。 */
export const catalogIconUrl = (icon: string | null | undefined) => {
  if (!icon)
    return ''
  if (icon.startsWith('http://') || icon.startsWith('https://'))
    return icon
  return `${API_PREFIX}${icon.startsWith('/') ? icon : `/${icon}`}`
}

// ─── hooks ─────────────────────────────────────────────────────────────

export const useMyCatalogInfinite = (category: PluginCatalogCategory | undefined) => {
  return useInfiniteQuery({
    queryKey: [NAME_SPACE, 'my', 'infinite', category],
    queryFn: ({ pageParam }) => fetchMyCatalog(category, pageParam as number),
    initialPageParam: 1,
    placeholderData: keepPreviousData,
    getNextPageParam: (lastPage) => (lastPage.has_more ? lastPage.page + 1 : undefined),
  })
}

export const useCatalogListInfinite = (category: PluginCatalogCategory, enabled = true) => {
  return useInfiniteQuery({
    queryKey: [NAME_SPACE, 'list', 'infinite', category],
    queryFn: ({ pageParam }) => fetchCatalogList(category, pageParam as number),
    initialPageParam: 1,
    enabled,
    getNextPageParam: (lastPage) => (lastPage.has_more ? lastPage.page + 1 : undefined),
  })
}

/** 红点和自动更新选择器要拿这一类的全部已上架插件，不能停在列表第一页。 */
export const fetchAllCatalogEntries = async (category: PluginCatalogCategory) => {
  const entries: PluginCatalogEntry[] = []
  let page = 1
  for (;;) {
    const result = await fetchCatalogList(category, page, 100)
    entries.push(...result.data)
    page += 1
    if (!result.has_more || result.data.length === 0 || page > 100)
      return entries
  }
}

export const useAllListedCatalog = (category: PluginCatalogCategory, enabled = true) => {
  return useQuery({
    queryKey: [NAME_SPACE, 'list', 'all', category],
    queryFn: () => fetchAllCatalogEntries(category),
    enabled,
  })
}

export const useCatalogDetail = (id: string | null) => {
  return useQuery({
    queryKey: catalogQueryKeys.detail(id ?? ''),
    queryFn: () => fetchCatalogDetail(id!),
    enabled: !!id,
  })
}

export const useCatalogVersions = (org?: string, name?: string) => {
  return useQuery({
    queryKey: [NAME_SPACE, 'versions', org, name],
    queryFn: () => fetchCatalogVersions(org!, name!),
    enabled: !!org && !!name,
  })
}

export const useCatalogMutations = () => {
  const queryClient = useQueryClient()
  const invalidate = () => queryClient.invalidateQueries({ queryKey: catalogQueryKeys.all })
  const invalidateInstalled = useInvalidateInstalledPluginList()

  const unlist = useMutation({ mutationFn: unlistCatalogEntry, onSuccess: invalidate })
  const relist = useMutation({ mutationFn: relistCatalogEntry, onSuccess: invalidate })
  const remove = useMutation({ mutationFn: deleteCatalogEntry, onSuccess: invalidate })
  const install = useMutation({ mutationFn: installCatalogEntry, onSuccess: invalidateInstalled })

  return { unlist, relist, remove, install }
}
