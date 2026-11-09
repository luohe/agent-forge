'use client'
/**
 * 模型配置页（agent-model-config 重构，ADR-9）：
 * 配置库条目管理（6 类 Tab + 搜索 + 新建/编辑 Drawer + 启停/验证/删除）+ 默认模型区块。
 *
 * 旧插件形态 provider 卡片（ModelProviderPageBody/SystemModelSelector/marketplace 入口）
 * 已下线，第二阶段随旧模块删除其余死代码。
 */
import type { ReactNode } from 'react'
import type { ModelConfigEntry, ModelConfigModelType } from '@/service/use-model-configs'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { Tabs, TabsList, TabsTab } from '@langgenius/dify-ui/tabs'
import { useDebounce } from 'ahooks'
import { noop } from 'es-toolkit/function'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SearchInput } from '@/app/components/base/search-input'
import { useModelConfigs } from '@/service/use-model-configs'
import DefaultModelBlock from './model-config/default-model-block'
import ImportBanner from './model-config/import-banner'
import ModelConfigForm, { MODEL_CONFIG_TYPES } from './model-config/model-config-form'
import ModelConfigList from './model-config/model-config-list'

type Props = Readonly<{
  layout?: (parts: { body: ReactNode; toolbar: ReactNode }) => ReactNode
  onSearchTextChange?: (value: string) => void
  searchText: string
  stickyToolbar?: boolean
}>

const TAB_ALL = 'all'

type FormTarget = {
  entry: ModelConfigEntry | null
  defaultModelType: ModelConfigModelType
}

const ModelProviderPage = ({ layout, onSearchTextChange, searchText, stickyToolbar }: Props) => {
  const { t } = useTranslation()
  const debouncedSearchText = useDebounce(searchText, { wait: 500 })
  const [activeTab, setActiveTab] = useState<ModelConfigModelType | typeof TAB_ALL>(TAB_ALL)
  const [formTarget, setFormTarget] = useState<FormTarget | null>(null)
  // 列表一次拉全量：Tab 过滤与默认模型区块共用同一数据源，避免每 Tab 一发请求。
  const { data: entries } = useModelConfigs()
  const allEntries = entries ?? []

  const visibleEntries = useMemo(() => {
    const keyword = debouncedSearchText.trim().toLowerCase()
    return allEntries.filter((entry) => {
      if (activeTab !== TAB_ALL && entry.model_type !== activeTab) return false
      if (!keyword) return true
      return [entry.name, entry.model, entry.litellm_provider, entry.api_base ?? ''].some(field =>
        field.toLowerCase().includes(keyword),
      )
    })
  }, [allEntries, activeTab, debouncedSearchText])

  const toolbar = (
    <div
      className={cn(
        'flex w-full items-center justify-between gap-2',
        stickyToolbar && 'sticky top-0 z-10 bg-background-body',
      )}
    >
      <Tabs
        value={activeTab}
        onValueChange={(value) => {
          if (value === null || value === undefined) return
          setActiveTab(value as ModelConfigModelType | typeof TAB_ALL)
        }}
      >
        <TabsList>
          <TabsTab value={TAB_ALL} className="system-sm-medium!">
            {t(($) => $['modelConfig.tabs.all'], { ns: 'common' })}
          </TabsTab>
          {MODEL_CONFIG_TYPES.map(type => (
            <TabsTab key={type} value={type} className="system-sm-medium!">
              {t(($) => $[`modelConfig.types.${type}`], { ns: 'common' })}
            </TabsTab>
          ))}
        </TabsList>
      </Tabs>
      <div className="flex items-center gap-2">
        <SearchInput
          value={searchText}
          onValueChange={onSearchTextChange ?? noop}
          placeholder={t(($) => $['modelConfig.search'], { ns: 'common' })}
          className="w-56"
        />
        <Button
          variant="primary"
          onClick={() =>
            setFormTarget({
              entry: null,
              defaultModelType: activeTab === TAB_ALL ? 'llm' : activeTab,
            })
          }
        >
          <span aria-hidden className="i-ri-add-line size-4" />
          {t(($) => $['modelConfig.create'], { ns: 'common' })}
        </Button>
      </div>
    </div>
  )

  const body = (
    <div className="flex flex-col gap-4">
      <ImportBanner />
      <DefaultModelBlock entries={allEntries} />
      <ModelConfigList
        entries={visibleEntries}
        onEdit={entry => setFormTarget({ entry, defaultModelType: entry.model_type as ModelConfigModelType })}
      />
    </div>
  )

  return (
    <>
      {layout ? layout({ body, toolbar }) : <div className="flex flex-col gap-4">{toolbar}{body}</div>}
      {formTarget && (
        <ModelConfigForm
          key={formTarget.entry?.id ?? 'new'}
          entry={formTarget.entry}
          defaultModelType={formTarget.defaultModelType}
          onClose={() => setFormTarget(null)}
        />
      )}
    </>
  )
}

export default ModelProviderPage
