import type { SearchParamsFromCollection } from '@dify/contracts/marketplace'
import type { ToolsContentInset } from '../content-inset'
import type { useMarketplace } from './hooks'
import { cn } from '@langgenius/dify-ui/cn'
import Loading from '@/app/components/base/loading'
import List from '@/app/components/plugins/marketplace/list'
import { usePluginSettingsAccess } from '@/app/components/plugins/plugin-page/use-reference-setting'
import { useRouter } from '@/next/navigation'
import { toolsContentInsetClassNames, toolsUnifiedContentFrameClassName } from '../content-inset'

type MarketplaceProps = {
  searchPluginText: string
  filterPluginTags: string[]
  isMarketplaceArrowVisible: boolean
  showMarketplacePanel: () => void
  marketplaceContext: ReturnType<typeof useMarketplace>
  contentInset?: ToolsContentInset
}
const Marketplace = ({
  marketplaceContext,
  contentInset = 'default',
}: MarketplaceProps) => {
  const router = useRouter()
  const { canInstallPlugin } = usePluginSettingsAccess()
  const { isLoading, marketplaceCollections, marketplaceCollectionPluginsMap, plugins, page } =
    marketplaceContext
  const contentPaddingClassName = toolsContentInsetClassNames[contentInset]
  const marketplaceFrameClassName = cn(contentPaddingClassName, toolsUnifiedContentFrameClassName)
  const cardContainerClassName = 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-3'
  const handleCollectionMoreClick = (searchParams?: SearchParamsFromCollection) => {
    const params = new URLSearchParams({ category: 'tool' })

    if (searchParams?.query) params.set('q', searchParams.query)
    if (searchParams?.sort_by) params.set('sort_by', searchParams.sort_by)
    if (searchParams?.sort_order) params.set('sort_order', searchParams.sort_order)

    router.push(`/marketplace?${params.toString()}`)
  }

  return (
    <>
      <div className="shrink-0 grow bg-background-default-subtle pb-2">
        {isLoading && page === 1 && (
          <div className="absolute top-1/2 left-1/2 -translate-1/2">
            <Loading />
          </div>
        )}
        {(!isLoading || page > 1) && (
          <div className={marketplaceFrameClassName}>
            <List
              marketplaceCollections={marketplaceCollections || []}
              marketplaceCollectionPluginsMap={marketplaceCollectionPluginsMap || {}}
              plugins={plugins}
              showInstallButton={canInstallPlugin}
              cardContainerClassName={cardContainerClassName}
              onCollectionMoreClick={handleCollectionMoreClick}
            />
          </div>
        )}
      </div>
    </>
  )
}

export default Marketplace
