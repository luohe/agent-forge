# App 远程一键登录态授权 — 前端 TRD

> 状态: 已确认 | 日期: 2026-11-04

## 关联文档

- PRD: [app-remote-login-binding](../02-PRD/app-remote-login-binding.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(11 项决策为本 TRD 唯一权威依据)
- 后端 TRD: [app-remote-login-binding-backend](./app-remote-login-binding-backend.md)(Service API 端点 / Console 端点形状)
- v2 需求池: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)(v2 modal / settings-store 设计源头)
- 接口契约(待写): [app-remote-login-binding](../05-接口与数据契约/app-remote-login-binding.md)

## 概述

实现 v3 的两个前端增量与一处收敛:

1. **新增**:BulkLoginBinding 卡片扩展「远程通路」段 — 颁发/列出/删除 `olb-` 类型 ApiToken(决策 1,10)。
2. **改造**:「⚙ 设置」弹窗的"保存按钮"从**写 localStorage** 改为 **PUT `{selections}` 到 server**(决策 7/8);保存后跨设备同步。
3. **删除**:v2.2 localStorage 支撑件 `settings-store.ts` 与两个 hooks(决策 8)。

**不变**:主按钮语义(「一键授权所有登录态」)依旧,只是**行选择来源**从 localStorage 切到 server GET 响应。

## 模块结构

```
web/
├── service/
│   ├── bulk-login-binding.ts                             [改] SelectionSettings 类型 + upsert payload
│   ├── olb-api-keys.ts                                   [新] 颁发/列表/删除 olb- key 的 service 层
│   └── base.ts                                           [不动] ky 已含 CSRF/token 刷新/cookie 穿透
└── features/agent-v2/agent-detail/access/
    └── components/bulk-login-binding/
        ├── index.tsx                                     [改] 渲染 RemoteAccessSection
        ├── bulk-authorize-button.tsx                     [改] useBulkAuthorizeSettings 切换到 server source
        ├── bulk-authorize-modal.tsx                      [改] onSubmitted → PUT selections;不再调 saveSettings
        ├── authorizable-rows.ts                          [改] settings key 键型对齐 SelectionItem(从 bulkRowKey string 换成结构化 identity)
        ├── remote-access-section.tsx                     [新] 远程通路 UI(列表 + 按钮)
        ├── generate-key-modal.tsx                        [新] 生成 olb- key 弹窗
        ├── settings-store.ts                             [删] localStorage v2.2 全删(决策 8)
        └── __tests__/settings-store.spec.ts              [删]
```

## 核心设计

### 3.1 Settings source 切换(localStorage → server)(决策 8)

**唯一原则**:**server 是单一权威**,无任何 fallback / stale-resistant localStorage 残留。

#### 3.1.1 Server-side settings 形状(与后端契约对齐)

```ts
// web/service/bulk-login-binding.ts
export type BulkAuthorizeRowSelection = {
  scope_type: 'service_api' | 'trigger'
  scope_id: string
  tool_id: string
  registered_domain: string
  declaration_type: 'forward' | 'exchange'
  selected: boolean
  user_expires_policy: BulkLoginBindingPolicy | null
  custom_days: number | null
}

export type BulkAuthorizeSelectionsSettings = {
  version: 1
  items: BulkAuthorizeRowSelection[]
}

export type BulkLoginBindingConfig = {
  // ... v2 已存在字段
  /** v3: App 级权威 selection;null 表从未在 ⚙ 弹窗保存过 (决策 9) */
  selections: BulkAuthorizeSelectionsSettings | null
}
```

`useBulkLoginBindingConfig` 已经存在,`selections` 出现时新增字段即可。

#### 3.1.2 Settings "save" API(决策 7)

#### 3.1.3 Settings "read" 等价物(替代 settings-store)

`authorizable-rows.ts` 中曾用 `BulkAuthorizeRowSettings`(localStorage 形状)初始化每行草稿。现在打包一个 server-side 等价物:

```ts
// authorizable-rows.ts
export type RowSettings = {
  selected: boolean
  policy: BulkLoginBindingPolicy
  customDays: number | null
}

/** 把 server selections blob 重塑为 button/modal 需要的按 key 访问 map */
export function buildRowSettingsMap(
  selections: BulkAuthorizeSelectionsSettings | null | undefined,
): ReadonlyMap<string, RowSettings> | undefined {
  if (!selections?.items) return undefined
  const entries: [string, RowSettings][] = selections.items.map((item) => [
    bulkRowKey(item),
    {
      selected: item.selected,
      policy: item.user_expires_policy ?? 'follow_cookie', // fallback (决策 6); resolveRowDraft 已兜底
      customDays: item.custom_days,
    },
  ])
  return entries.length > 0 ? new Map(entries) : undefined
}
```

**关键**:`user_expires_policy=NULL` 时不让 UI 显示 `null`,而是回源 binding 现存 policy(决策 6 的"运行时 fallback"在前端也对应:`resolveRowDraft(row, settings)` 已经做了这件事,只需保证 draft display 仍走同一函数)。

#### 3.1.4 `useBulkAuthorizeSettings` 新签名(供 button 用)

```ts
// bulk-authorize-button.tsx
import { useBulkLoginBindingConfig, buildRowSettingsMap } from '@/service/bulk-login-binding'

function useRowSettings(appId: string) {
  const configQuery = useBulkLoginBindingConfig(appId)
  // 兼容 404 「从未设置」 → undefined;与现有 default 一致
  const settings = useMemo(
    () => buildRowSettingsMap(configQuery.data?.selections),
    [configQuery.data?.selections],
  )
  return { settings, isLoading: configQuery.isPending }
}
```

**对外口径保持不变**:`BulkAuthorizeButton` 拿到 `settings: ReadonlyMap | undefined` 即可工作,无需关心来源是 localStorage 还是 server。

### 3.2 设置弹窗保存改造(决策 7/8)

`bulk-authorize-modal.tsx` 的 `handleSubmit`:

**v2.2 行为**:
```ts
saveSettings(appId, new Map(...)) // localStorage
onSubmitted(...)
onOpenChange(false)
```

**v3 行为**:
```ts
// 1. bulk_authorize POST 提交 (同 v2)
const outcome = await runner.run(items)
if (!outcome) return
// 2. 持久化 selections 到 server (决策 7) — 与授权异步并发,失败时 toast 不阻断授权结果
const selections: BulkAuthorizeSelectionsSettings = {
  version: 1,
  items: rows.map((row) => {
    const draft = draftOf(row)
    return {
      scope_type: row.scope_type, scope_id: row.scope_id,
      tool_id: row.tool_id, registered_domain: row.registered_domain,
      declaration_type: row.declaration_type,
      selected: draft.selected,
      user_expires_policy: draft.policy,
      custom_days: draft.customDays,
    }
  }),
}
try {
  await upsertConfig.mutateAsync({ appId, payload: { selections } })
} catch {
  // 决策 7: selections 保存失败不阻断授权本身;持久化失败的 toast 由 service 层弹出
}
onSubmitted(outcome.result, outcome.policyChoices)
onOpenChange(false)
```

**重要**:授权(`runner.run`)与保存(`upsertConfig`)并行/独立 — 授权失败应阻断后续保存吗?**否**。决策上"保存选择"和"实际授权运行"是两个语义事件:
- 授权失败 → 用户改选择重试 → 上新 selections
- 授权成功但保存失败 → 下一次进入弹窗时拿到旧 selections;toast 提示用户重新保存

实际实现里顺序上仍**先授权后保存**,保证 ⚙ 弹窗的"绑定状态"是权威的。

`onSubmitted` 里 `policyChoices` 也仍要传 — BulkResultSummary 失败列表显示用。

### 3.3 「一键授权」主按钮改造(决策 8)

`bulk-authorize-button.tsx`:

- 删除:`useBulkAuthorizeSettings(appId)`(localStorage)
- 新增:`useRowSettings(appId)`(见 §3.1.4)

剩余逻辑(挂起态 / eligibility fetch / draftedRowsFor)完全不动。

**首次体验注意**:当 server `config=404` 或 `selections=null` 时,主按钮等价"无设置",点击**打开 ⚙ 弹窗**(与 localStorage 不存在时同行为)。

### 3.4 BulkLoginBinding 卡片新增「远程通路」段(决策 1/10)

#### 3.4.1 组件层次

```
BulkLoginBindingArea (index.tsx) [改]
├── BulkAuthorizeButton (既有)
├── BulkAuthorizeModal (既有, §3.2 改造)
├── BulkResultSummary (既有)
└── RemoteAccessSection [新]
    ├── 标题 + 描述
    ├── ApiKeyList
    │   └── ApiKeyRow (name / masked token / last_used_at / 删除按钮)
    └── GenerateKeyButton
        └── GenerateKeyModal [新]
```

#### 3.4.2 `remote-access-section.tsx`(新)

主要状态:
- `data: ApiKeyItem[]`(`useOlbApiKeys(appId)`,service 层 §3.5)
- `createOpen: boolean`
- `deleteConfirmId: string | null`

主要交互:
- 「+ 生成密钥」按钮(在 toolbar 右上):disabled when `data.length >= 2`,tooltip "最多 2 把,支持轮换。"
- 每行:`{name || 'key-N'}` + masked token `olb-****XXXX` + `last_used_at: '刚刚 / 3 天前'` + 删除按钮(`RiDeleteBinLine`)
- 删除:轻量 `ConfirmationModal`("删除后这把 key 立即失效,远程调用将返回 401")→ `useDeleteOlbApiKey.mutate(keyId)`

#### 3.4.3 `generate-key-modal.tsx`(新)

打开流程:
1. Modal 显示:input `name`(可选,placeholder "用于区分,例:CI 救场脚本")+ 「生成」按钮
2. 提交 → `useCreateOlbApiKey.mutateAsync({ name })`
3. 响应成功 → Modal 切换到"token 展示"视图:
   - 展示完整 token(`olb-<24 chars>`,等宽字体)
   - 「复制」按钮 → `navigator.clipboard.writeText`,成功后显示已复制
   - 底部黄色警告:**"完整 token 只显示一次,关闭后无法回读。请立即把它保存到 secrets manager。"**
   - 「我已保存」按钮 → 关闭 modal

**关键约束**:
- 不展示「取消」按钮在 token 展示视图(此时 key 已生成)
- 关闭(modal X)→ `createOpen=false`;**不删除已生成的 key**(已发出,只能删除)
- 用户未点「我已保存」就关闭 → 后端 key 仍存在,但用户只能删了重发
- 失败处理:POST 409 / 400(max_keys_exceeded 等) → 前端 toast 显示,modal 保持 input 视图

### 3.5 service 层:`web/service/olb-api-keys.ts`(新)

```ts
/**
 * olb- API keys 数据层 (app-remote-login-binding v3, 决策 1/10)。
 *
 * 与 generated client 未对齐(走 /apps/<app_id>/api-keys 现有 REST 路径,console surface);
 * 仅过滤 type='offline_login_binding' 的行作为本卡片的语义视图。
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { del, get, post } from '@/service/base'

const NS = 'olb-api-keys'

export type OlbApiKeyItem = {
  id: string
  type: 'offline_login_binding'
  token: string              // 列表响应: masked; POST 创建响应: 完整
  name: string | null
  last_used_at: number | null
  created_at: number | null
}

const keyOf = (appId: string) => [NS, appId] as const

export const useOlbApiKeys = (appId: string | undefined) =>
  useQuery<OlbApiKeyItem[]>({
    queryKey: keyOf(appId ?? ''),
    queryFn: async () => {
      const resp = await get<{ data: OlbApiKeyItem[] }>(`/apps/${appId}/api-keys`)
      return resp.data.filter((k) => k.type === 'offline_login_binding')
    },
    enabled: !!appId,
    staleTime: 5_000,
  })

export const useCreateOlbApiKey = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationKey: [NS, 'create'],
    mutationFn: ({ appId, name }: { appId: string; name?: string }) =>
      post<OlbApiKeyItem>(`/apps/${appId}/api-keys`, {
        body: { type: 'offline_login_binding', ...(name ? { name } : {}) },
      }),
    onSettled: (_data, _err, vars) => {
      qc.invalidateQueries({ queryKey: keyOf(vars.appId) })
    },
  })
}

export const useDeleteOlbApiKey = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationKey: [NS, 'delete'],
    mutationFn: ({ appId, keyId }: { appId: string; keyId: string }) =>
      del<null>(`/apps/${appId}/api-keys/${keyId}`),
    onSettled: (_d, _e, vars) => {
      qc.invalidateQueries({ queryKey: keyOf(vars.appId) })
    },
  })
}
```

**注意**:`useOlbApiKeys` 客户端过滤 `type === 'offline_login_binding'`,因为 `/apps/<id>/api-keys` 一次返回所有 type**。决策 1 已确保 type 是显式 scope,无副作用。

### 3.6 `bulk-login-binding.ts` 服务钩子改造(决策 7)

```ts
// 已有
useBulkLoginBindingConfig(appId) // GET;data 加 selections 字段
useUpsertBulkLoginBindingConfig() // PUT;payload 变更为 { selections }

// Payload 变更
export type BulkLoginBindingConfigPayload = {
  selections: BulkAuthorizeSelectionsSettings
}
```

- 老调用方(modal 的 remote toggle 已隐藏) → **breaking change**,但当前 modal 不调用此 hook,无影响
- 响应形状由后端改造响应契约驱动;`selections` 出现在 GET 响应时新消费逻辑生效

### 3.7 删除交接(决策 8)

**整体删除**(`rm` 操作):

```
web/features/agent-v2/agent-detail/access/components/bulk-login-binding/settings-store.ts
web/features/agent-v2/agent-detail/access/components/bulk-login-binding/__tests__/settings-store.spec.ts
```

**引用清理**:

| 现存引用 | 处理 |
|---|---|
| `bulk-authorize-button.tsx` `import { useBulkAuthorizeSettings }` | 替换为 `useRowSettings`(§3.1.4) |
| `bulk-authorize-modal.tsx` `import { useBulkAuthorizeSettings, useSaveBulkAuthorizeSettings }` | `useBulkAuthorizeSettings` 替换为 `useRowSettings`;`useSaveBulkAuthorizeSettings` 删除(保存路径已搬到 server,§3.2) |
| `authorizable-rows.ts` `import type { BulkAuthorizeRowSettings }` | 类型来自 `service/bulk-login-binding.ts` 的 `RowSettings`(§3.1.3) |

**localStorage 残值**:`bulk-login-binding:authorize-settings` key 不再被读;浏览器中原值由 localStorage 老化机制自然消亡,**不需要清理代码**。

### 3.8 首次使用 UX(决策 9 mirror)

`agents/<id>/access` 页 BulkLoginBinding 卡片,**当 server `config === 404 / selections === null`** 时:

- 主按钮:显示「一键授权所有登录态」,点击仍**打开 ⚙ 弹窗**(与现行一致)
- 远程通路段:olb- key 列表为空,显示「+ 生成密钥」按钮可用

**不需要**"现有选择已重置请重保存一次"的提示(PRD §9.1 老 localStorage 弃用)。理由:
- localStorage 丢失/换浏览器在 v2.2 就被定义为"丢失仅退化为重开弹窗"(settings-store.ts:14)
- 因此 v3 cut-over 时用户的 mental model 已经是"我可能要重选",无需额外警示

## 修改清单

| 文件 | 变更 | 决策依据 |
|---|---|---|
| `web/service/bulk-login-binding.ts` | `BulkLoginBindingConfig` 加 `selections`;Payload 类型换 `{selections}` | 决策 7 |
| `web/service/olb-api-keys.ts` | 新 service | 决策 1/10 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/index.tsx` | 渲染 RemoteAccessSection | 决策 1 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/bulk-authorize-button.tsx` | settings source 切换 | 决策 8 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/bulk-authorize-modal.tsx` | onSubmitted → PUT selections | 决策 7/8 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/authorizable-rows.ts` | + `buildRowSettingsMap`;导出 `RowSettings` | 决策 8 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/settings-store.ts` | **删除** | 决策 8 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/__tests__/settings-store.spec.ts` | **删除** | 决策 8 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/remote-access-section.tsx` | **新增** | 决策 1/10 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/generate-key-modal.tsx` | **新增** | 决策 1 |
| `web/i18n/{en-US,zh-Hans,zh-Hant,ja-JP,...}/agent-v-2.json` | +N 个新 key(§6) | web/CLAUDE.md |

## 状态管理

- **React Query**:`useOlbApiKeys` 走 `[NS, appId]` 为 key;`useBulkLoginBindingConfig` 复用现有 `bulkLoginBindingConfigKey(appId)`,新字段自动随 query 更新
- **本地 state**:生成 modal 的 input / token 视图两阶段用 `useState` 即可;无跨组件状态污染
- **删除确认**:`useState<string | null>` 记录待删除 keyId

## i18n 新 key(en-US,后端 wire code 已stable)

```
agentDetail.access.bulkLoginBinding.remote.section.title         "Remote access"
agentDetail.access.bulkLoginBinding.remote.section.description   "Issue standalone keys for automated callers (CI, ops Runbook)"
agentDetail.access.bulkLoginBinding.remote.list.empty            "No remote keys yet"
agentDetail.access.bulkLoginBinding.remote.list.header.name      "Name"
agentDetail.access.bulkLoginBinding.remote.list.header.key       "Key"
agentDetail.access.bulkLoginBinding.remote.list.header.lastUsed  "Last used"
agentDetail.access.bulkLoginBinding.remote.list.header.actions   "Actions"
agentDetail.access.bulkLoginBinding.remote.generate.button       "+ Generate key"
agentDetail.access.bulkLoginBinding.remote.generate.limit        "At most 2 keys per app"
agentDetail.access.bulkLoginBinding.remote.generate.modal.title  "Generate a remote key"
agentDetail.access.bulkLoginBinding.remote.generate.modal.nameLabel "Name (optional)"
agentDetail.access.bulkLoginBinding.remote.generate.modal.namePlaceholder "e.g. CI rescue script"
agentDetail.access.bulkLoginBinding.remote.generate.modal.submit  "Generate"
agentDetail.access.bulkLoginBinding.remote.token.title            "Key generated"
agentDetail.access.bulkLoginBinding.remote.token.warning          "⚠️ Shown once. Save it to your secrets manager now — you will not see it again."
agentDetail.access.bulkLoginBinding.remote.token.copy             "Copy"
agentDetail.access.bulkLoginBinding.remote.token.copied           "Copied"
agentDetail.access.bulkLoginBinding.remote.token.close            "I have saved it"
agentDetail.access.bulkLoginBinding.remote.delete.confirm.title   "Delete this key?"
agentDetail.access.bulkLoginBinding.remote.delete.confirm.body    "Deleting revokes remote calls using this key immediately. This cannot be undone."
agentDetail.access.bulkLoginBinding.remote.delete.confirm.cancel  "Cancel"
agentDetail.access.bulkLoginBinding.remote.delete.confirm.confirm "Delete"
```

zh-Hans 翻译一并在 TRD 落定(为复核):对应"远程通路 / 颁发 / 删除"等本地化文案。

## 验证方式

1. **`web: vitest`**:删除 `settings-store.spec.ts` 后 `__tests__/` 仅剩 `authorizable-rows.spec.ts`(若有,既有);新组件不补单测(决策未要求 UI-driven test),沿用现有 hook 模式
2. **`pnpm --filter web typecheck`** + **`pnpm lint`**:全绿
3. **`pnpm --filter web i18n:check`**(若有脚本):所有 locale key parity
4. **手测**(E2E,对照 PRD AC):
   - 颁发:输入 name → 复制 token → 关闭 modal → 列表显示 mask
   - 上限:发 2 把后第 3 次点击按钮被 disabled,或 POST 返回 400
   - 删除:删除 1 把后 curl 远程端点 → 401
   - ⚙ 弹窗:勾选行 / 改 policy / 保存 → 另一台设备打开同一 App 的 ⚙ 弹窗 → 看到刚保存的选择(决策 7 跨设备同步)
   - 主按钮:设置保存后,主按钮无需弹窗直接发 POST(请求 body `items` 来自刚保存的 server selections,不经 localStorage)
   - 删除 localStorage `bulk-login-binding:authorize-settings`,初次打开弹窗看不到旧值(自动 reset)

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `useOlbApiKeys` 类型过滤依赖 `type` wire 字面值变化 | 后端 type 改变前端静默失效 | 后端契约 + i18n/类型单一 source;TRD 关联接口契约文档 |
| `settings-store.ts` 删除后旧浏览器 tab 还引用旧 module | 旧页 404 | 刷新即得新 bundle;页面强刷策略沿用现有 |
| modal 关闭后 selections 未保存(v3 不再依赖提交触发保存) | 用户改一半丢失 | 现在和 v2.2 一致(提交即保存);后续可加 dirty tracking 独立需求 |
| 删除 modal 被关闭时未删除 | 残 key 占用配额 | 在 list 行支持删除,会让用户重新走一次,可恢复 |
| Generate key 失败(`max_keys_exceeded`) | toast 提示 | service layer 用 `parseBulkLoginBindingError` 复用 wire `code/message` |

## 不做(本端/本需求)

- 远程调用示例代码段(CURL/Python SDK 示例) — 走接口契约文档
- Pub/sub 实时同步 watch — GET 已随 query 失效策略更新
- 为遗留 App 提供"远程通路迁移"小工具(无 v0 v2 既存 olb- key,不需要)
