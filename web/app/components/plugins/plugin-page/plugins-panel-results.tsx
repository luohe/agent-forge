import type { RefObject } from 'react'
import { useState } from 'react'
import type { PluginDetail } from '../types'
import { PluginCategoryEnum } from '../types'
import type { PluginPageContentInset } from './content-inset'
import type { Collection } from '@/app/components/tools/types'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { Tabs, TabsList, TabsTab } from '@langgenius/dify-ui/tabs'
import {
  ScrollAreaContent,
  ScrollAreaRoot,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from '@langgenius/dify-ui/scroll-area'
import { useTranslation } from 'react-i18next'
import Loading from '@/app/components/base/loading'
import { InternalCatalogList } from '@/app/components/plugins/catalog/internal-catalog-list'
import { useToolMarketplacePanel } from '@/app/components/integrations/hooks/use-tool-marketplace-panel'
import IntegrationsToolProviderCard from '@/app/components/integrations/tool-provider-card'
import Marketplace from '@/app/components/tools/marketplace'
import List from './list'

type BuiltinMarketplacePanelProps = {
  containerRef: RefObject<HTMLDivElement | null>
  contentInset: PluginPageContentInset
  keywords: string
  tagFilterValue: string[]
  category?: PluginCategoryEnum
}

const BuiltinMarketplacePanel = ({
  containerRef,
  contentInset,
  keywords,
  tagFilterValue,
  category,
}: BuiltinMarketplacePanelProps) => {
  const { isMarketplaceArrowVisible, marketplaceContext, showMarketplacePanel, toolListTailRef } =
    useToolMarketplacePanel({
      containerRef,
      keywords,
      tagFilterValue,
      category,
    })

  return (
    <>
      <div ref={toolListTailRef} />
      <Marketplace
        searchPluginText={keywords}
        filterPluginTags={tagFilterValue}
        isMarketplaceArrowVisible={isMarketplaceArrowVisible}
        showMarketplacePanel={showMarketplacePanel}
        marketplaceContext={marketplaceContext}
        contentInset={contentInset}
      />
    </>
  )
}

type PluginsPanelResultsProps = {
  canDeletePlugin: boolean
  canUpdatePlugin: boolean
  containerRef: RefObject<HTMLDivElement | null>
  contentFrameClassName: string
  contentInset: PluginPageContentInset
  currentBuiltinToolID?: string
  firstBuiltinToolTarget?: string
  firstPluginTarget?: string
  filteredBuiltinTools: Collection[]
  filteredList: Array<PluginDetail & { latest_version: string }>
  catalogCategory?: PluginCategoryEnum
  hasToolMarketplacePanel: boolean
  hasVisibleBuiltinTools: boolean
  hasVisiblePlugins: boolean
  isFetching: boolean
  isLastPage: boolean
  keywords: string
  loadNextPage: () => void
  scrollAreaLabel?: string
  setCurrentBuiltinToolID: (id: string) => void
  tagFilterValue: string[]
}

const PluginsPanelResults = ({
  canDeletePlugin,
  canUpdatePlugin,
  containerRef,
  contentFrameClassName,
  contentInset,
  currentBuiltinToolID,
  firstBuiltinToolTarget,
  firstPluginTarget,
  filteredBuiltinTools,
  filteredList,
  catalogCategory,
  hasToolMarketplacePanel,
  hasVisibleBuiltinTools,
  hasVisiblePlugins,
  isFetching,
  isLastPage,
  keywords,
  loadNextPage,
  scrollAreaLabel,
  setCurrentBuiltinToolID,
  tagFilterValue,
}: PluginsPanelResultsProps) => {
  const { t } = useTranslation()
  const [activeMarket, setActiveMarket] = useState<'external' | 'internal'>('external')

  return (
    <ScrollAreaRoot
      className={cn(
        'min-h-0 grow self-stretch overflow-hidden bg-components-panel-bg',
        contentFrameClassName,
      )}
    >
      <ScrollAreaViewport
        ref={containerRef}
        aria-label={scrollAreaLabel}
        className="overscroll-contain"
        role={scrollAreaLabel ? 'region' : undefined}
      >
        <ScrollAreaContent className={'flex min-h-full flex-col'}>
          {(hasVisiblePlugins || hasVisibleBuiltinTools) && (
            <List
              pluginList={filteredList}
              canDeletePlugin={canDeletePlugin}
              canUpdatePlugin={canUpdatePlugin}
              firstPluginTarget={firstPluginTarget}
            >
              {filteredBuiltinTools.map((collection, index) => (
                <button
                  key={collection.id}
                  type="button"
                  aria-pressed={currentBuiltinToolID === collection.id}
                  className="min-w-0 cursor-pointer appearance-none border-0 bg-transparent p-0 text-left"
                  data-step-by-step-tour-target={
                    filteredList.length === 0 && index === 0 ? firstBuiltinToolTarget : undefined
                  }
                  onClick={() => setCurrentBuiltinToolID(collection.id)}
                >
                  <IntegrationsToolProviderCard
                    collection={collection}
                    current={currentBuiltinToolID === collection.id}
                    showBuiltInBadge
                  />
                </button>
              ))}
            </List>
          )}
          {!isLastPage && (
            <div className="flex w-full justify-center py-4">
              {isFetching ? (
                <Loading className="size-8" />
              ) : (
                <Button onClick={loadNextPage}>
                  {t(($) => $['common.loadMore'], { ns: 'workflow' })}
                </Button>
              )}
            </div>
          )}
          {catalogCategory && hasToolMarketplacePanel && (
            <div className="mt-2 border-t border-divider-subtle pt-1">
              <Tabs
                value={activeMarket}
                onValueChange={(value) => {
                  if (value === null || value === undefined) return
                  setActiveMarket(value as 'external' | 'internal')
                }}
              >
                <TabsList>
                  <TabsTab value="external">外部市场</TabsTab>
                  <TabsTab value="internal">内部市场</TabsTab>
                </TabsList>
              </Tabs>
              {activeMarket === 'external'
                ? (
                    <BuiltinMarketplacePanel
                      containerRef={containerRef}
                      contentInset={contentInset}
                      keywords={keywords}
                      tagFilterValue={tagFilterValue}
                      category={catalogCategory}
                    />
                  )
                : (
                    <InternalCatalogList
                      category={catalogCategory === PluginCategoryEnum.trigger ? 'trigger' : 'tool'}
                      keywords={keywords}
                      tags={tagFilterValue}
                    />
                  )}
            </div>
          )}
          {catalogCategory && !hasToolMarketplacePanel && (
            <div className={cn((hasVisiblePlugins || hasVisibleBuiltinTools) && 'mt-2 border-t border-divider-subtle')}>
              <InternalCatalogList
                category={catalogCategory === PluginCategoryEnum.trigger ? 'trigger' : 'tool'}
                keywords={keywords}
                tags={tagFilterValue}
                showHeading
              />
            </div>
          )}
        </ScrollAreaContent>
      </ScrollAreaViewport>
      <ScrollAreaScrollbar>
        <ScrollAreaThumb />
      </ScrollAreaScrollbar>
    </ScrollAreaRoot>
  )
}

export default PluginsPanelResults
