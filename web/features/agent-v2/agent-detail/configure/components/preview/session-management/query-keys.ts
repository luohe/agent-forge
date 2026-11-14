// Stable cache identifiers for session-management data. The preview currently
// fetches with plain React state (no react-query), so these keys document the
// cache graph and let mutation sites coordinate invalidation without hardcoding
// string arrays at each call site.

import type { CatalogQuery } from './types'

export const sessionManagementQueryKeys = {
  all: ['session-management'] as const,
  catalog: (params: CatalogQuery) => ['session-management', 'catalog', params] as const,
  groups: () => ['session-management', 'groups'] as const,
}
