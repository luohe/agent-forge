# App 远程一键登录态授权 — 前端 TRD (v3.5)

> 状态: 进行中 (v3.5 Stage C 已落地;C5 交互调整后本文档已同步) | 日期: 2026-11-05

**v3.5 修订 (2026-11-05,决策 12):** 一键授权改为**按 scope 粒度**——Service API 卡片与
Trigger 卡片各带一个「一键授权登录态」按钮;v3 的「⚙ 设置弹窗保存 selections +
一个全局按钮」方案**整体废弃**。本文档已按 v3.5 定稿改写。

**C5 交互修订 (2026-11-05,用户页面反馈):**
1.「远程通路」由常驻卡片段改为**卡片操作区入口按钮 + 管理弹窗**(交互范式对齐
   既有 `AgentApiKeyModal`),`RemoteApiKeysSection` 被 `RemoteApiKeysButton` 取代;
   弹窗懒挂载,olb- key 列表请求不再在页面首屏触发。
2. trigger scope 的「一键授权登录态」按钮由卡片下方独立行**移入 TriggerCard 卡内
   操作区**,通过 TriggerCard 新增的可选 `footerActions` 插槽注入(仅 surface
   variant;overview 调用方不传,行为不变)。
3. Service API 卡片操作区删除「重试」按钮(apiKeys 查询失败不再禁用 API Key
   按钮,错误态交给 `AgentApiKeyModal` 内部处理)。

## 关联文档

- PRD: [app-remote-login-binding](../02-PRD/app-remote-login-binding.md)
- 后端 TRD: [app-remote-login-binding-backend](./app-remote-login-binding-backend.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(决策 12 为本文方案依据)
- v2 需求池: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)(v2 modal / settings-store 设计源头 — 本需求将其删除)

## 概述

1. **新增**:Service API 卡片、Trigger 卡片各一个「一键授权登录态」按钮(后端无 body 端点,scope 由调用方锁定)。
2. **新增**:两张卡片操作区各一个「远程通路」入口按钮,点击打开 olb- key 管理弹窗(`RemoteApiKeysButton` + 弹窗,交互对齐 `AgentApiKeyModal`),承载 olb- key 的颁发 / 删除(决策 1/10)。
3. **删除**:v2 的「一键授权所有登录态」聚合卡(`BulkLoginBindingArea`)、⚙ 设置弹窗 `bulk-authorize-modal.tsx`、localStorage 支撑 `settings-store.ts` 及其 hooks/测试。

## 模块结构

```
web/service/
├── bulk-login-binding.ts                  [改] +useScopeBulkAuthorize;config 类型/hooks 标 @deprecated(C3 全删)
├── olb-api-keys.ts                        [新] olb- type key 的 list/create/delete 查询封装
web/features/agent-v2/agent-detail/access/
├── page.tsx                               [改] 移除 <BulkLoginBindingArea/>;TriggerCard 经 footerActions 插槽注入 trigger scope 一键授权与远程通路按钮
├── components/
│   ├── service-api-access-card.tsx        [改] + ScopeBulkAuthorizeButton(kind=service_api) + <RemoteApiKeysButton kind="service_api"/>(卡内操作区);删 apiKeys 查询失败时的「重试」按钮
│   ├── remote-api-keys-modal.tsx          [新] 共享「远程通路」入口按钮 + olb- key 管理弹窗(交互对齐 AgentApiKeyModal)
│   ├── generate-olb-key-modal.tsx         [新] 生成 olb- key 弹窗(一次性 token + curl 样例)
│   ├── scope-bulk-authorize-button.tsx    [新] scope 级一键授权按钮(两卡片共用,内联失败行列表)
│   └── bulk-login-binding/                [删] 聚合卡 + modal + settings-store 整个目录
│       ├── index.tsx                      [删] BulkLoginBindingArea
│       ├── bulk-authorize-modal.tsx       [删] ⚙ 设置弹窗主体
│       ├── settings-store.ts              [删] localStorage v2.2 全删(决策 8/12)
│       ├── authorizable-rows.ts           [删] modal 专用行选择映射
│       ├── bulk-authorize-button.tsx      [删] 被 scope-bulk-authorize-button 替代
│       ├── use-bulk-authorize-runner.ts   [删] modal 驱动 runner(新按钮内联管理状态)
│       ├── bulk-result-summary.tsx        [删] 失败行展示改由按钮内联轻量列表承担
│       └── __tests__/                     [删] 该目录全部 spec
web/app/components/app/overview/trigger-card.tsx
                                             [改] + 可选 footerActions 插槽(仅 surface variant,渲染在底部 create 按钮之后);
                                                  overview 调用方不传,行为零变化
```

**不动**:`offline-login-binding-modal/`(v2 单行授权 / 撤销弹窗)、eligibility 查询 hooks(`offline-login-bindings.ts` / `trigger-login-bindings.ts`)。

## 核心设计

### 3.1 Access 页版面(决策 12)

```tsx
<AgentDetailSectionSurface>
  {/* v2 聚合卡 <BulkLoginBindingArea/> 整体移除 */}
  <ServiceApiAccessCard agent={agent} agentId={agentId} isLoading={isLoad} />
  <WebAppAccessCard    agent={agent} agentId={agentId} isLoading={isLoad} />
  <TriggerCard         appId={appId} ... />
</AgentDetailSectionSurface>
```

Service API 卡片顶部操作区(与既有「API Key / API Reference」按钮同级)加
`<ScopeBulkAuthorizeButton>` 与 `<RemoteApiKeysButton kind="service_api">`;
「远程通路」列表不再常驻页面,点击入口按钮才打开管理弹窗:

```
┌─ Service API ─────────────────────────────────────────┐
│ [API Key] [API Reference] [一键授权登录态] [远程通路]  │
└────────────────────────────────────────────────────────┘
        │ 点击「远程通路」→
┌─ 远程通路 x/2 ────────────────────────────┐
│ name  olb-Ab3d… ****  最近使用  [复制][删]│
│                [+ 生成管理用密钥]          │
└────────────────────────────────────────────┘
```

Trigger 侧:`TriggerCard` 是 overview 多页共用组件,新增可选 `footerActions` 插槽
(仅 surface variant 渲染,置于卡内底部 create 按钮之后);access 页通过它把
`ScopeBulkAuthorizeButton(kind="trigger")` + `RemoteApiKeysButton kind="trigger"`
(curl 样例指向 `.../triggers/bulk-authorize`)注入卡内操作区 —— overview 各调用方
不传该 prop,行为零变化。

### 3.2 数据层 — `web/service/bulk-login-binding.ts`

```ts
export type BulkAuthorizeScopeKind = 'service_api' | 'trigger'
// URL 段映射: API 段吃 'service-api' / 'triggers',wire 响应里 scope_type 分别是 'service_api' / 'trigger'
const SCOPE_SLUG: Record<BulkAuthorizeScopeKind, string> = {
  service_api: 'service-api',
  trigger: 'triggers',
}

type ScopeBulkAuthorizeArgs = { appId: string; kind: BulkAuthorizeScopeKind }

export const useScopeBulkAuthorize = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ appId, kind }: ScopeBulkAuthorizeArgs) =>
      post<BulkAuthorizeResult>(`/apps/${appId}/offline-login-bindings/bulk-authorize/${SCOPE_SLUG[kind]}`),
    onSuccess: (_result, { appId, kind }) => {
      // 只失效本 kind 对应的 eligibility 前缀
      queryClient.invalidateQueries({
        queryKey: kind === 'service_api'
          ? [offlineLoginBindingEligibilityKey(appId)[0]]
          : [triggerLoginBindingEligibilityKey(appId, '')[0]],
      })
    },
  })
}
```

**同时删除**:

- `useBulkLoginBindingConfig` / `useUpsertBulkLoginBindingConfig` / `bulkLoginBindingConfigKey`(console `GET/PUT login-binding-bulk-config` 已下线,决策 12)
- `BulkAuthorizeItem` / `BulkAuthorizePolicyChoice` / `BulkLoginBindingConfig` / `BulkLoginBindingConfigPayload` / `BulkLoginBindingPolicy` 等只服务旧形态的类型
- `useBulkAuthorizeLoginBindings`(items body 形态)

**保留**:`BulkAuthorizeResult` / `BulkAuthorizeRowSuccess` / `BulkAuthorizeRowFailure` / `BulkAuthorizeScopeType` / `bulkRowKey` / `parseBulkLoginBindingError`(响应结构与 v2 契约同形,row summary 展示复用)。

### 3.3 `web/service/olb-api-keys.ts`(新)

按 web/CLAUDE.md 的精神应优先 generated `consoleQuery`,但当前 contract **滞落后于本需求后端**(缺 scope bulk-authorize 路径与 `type/name` create payload);`packages/contracts` 重新生成在本地验证时会连带丢失其它域导出(`DeclaredOutputConfig`/`EnvironmentVariableItemResponse` 等,说明本地 spec 生成不完整),不能在本需求内顺手升级。因此本模块**沿用本族模块的 `@/service/base` adapter 先例**(同 `offline-login-bindings.ts`,带 oxlint-disable 声明),contracts 全量再生成作为独立后续任务。

- **list**:GET `/apps/<id>/api-keys`,客户端按 `type === 'offline_login_binding'` 过滤(后端响应含 `type`)。
- **create**:POST body `{ type: 'offline_login_binding', name?: string }`,完整 token 仅此一次返回。
- **delete**:DELETE `/apps/<id>/api-keys/<key_id>`。
- Query key 自命名空间 `olb-api-keys`;create/delete settle 时使对应 `apiKeys` query 失效。
- 响应`olb-<完整 token>`只在 create 返回体出现一次:页面**只渲染**一次,不写 localStorage / query cache 长期态(展示态放在 modal 的局部 state)。

### 3.4 `<ScopeBulkAuthorizeButton appId kind />`(新)

- **调用**:点击 → `useScopeBulkAuthorize().mutate({ appId, kind })`,无二次确认(操作语义 = 重捕获,已 binding 策略沿用 / 新行 follow_cookie,后端决策 12)。
- **状态机**:`idle → running → (success | partial | error)`。
  - `success`(failed=0):toast `已授权 N 行`。
  - `partial`(200 且 failed>0):按钮区下方展开**按钮自带的内联轻量失败行列表**(不复用 v2 重型 `BulkResultSummary`,C3 一并删除)列出失败行 `tool_title / registered_domain / reason_code / message`,并附「重试」按钮重发同 scope 请求。
  - `error`(400 `invalid_param`,空 scope):toast 服务端 message(如"scope 下无可授权行");不进 partial 态。
- **按钮文案 / 状态**:idle=「一键授权登录态」,running=spinner 禁点;全成功由 toast 承担反馈(不落常驻 ✓)。RBAC 不做前端门控(v2 聚合卡同样未门控,后端 403 兜底走 error toast)。
- **无 body**:不再组装 items,前端不需要 `user_expires_policy`/`custom_days` 表单与 schema 校验逻辑(决策 12 把策略交给行内 binding 状态)。

### 3.5 `<RemoteApiKeysButton kind appId />`(新,共享)

Props:`kind: 'service_api' | 'trigger'` + `appId: string` + 可选 `apiBaseUrl`(仅用于拼装 curl 样例,缺省渲染占位符;决策 12 强调"远端在各自操作入口上")。

- **入口形态(C5)**:卡片操作区一个 secondary 按钮(icon + 「远程通路」文案);不渲染任何常驻列表 —— `RemoteApiKeysModal` 在首次点击时才挂载,`useOlbApiKeys` 列表请求因此不会在页面首屏触发,也无需给该 hook 加 `enabled` 参数。
- **弹窗交互**:整体对齐既有 `AgentApiKeyModal` 范式 —— DialogTitle + `x/2` 计数 badge + description;列表区三态(loading / error+重试 / empty);行结构 `name / mask(olb-Ab3d…****)/ last_used_at / [复制] [删除]`(后端 created_by 不展示)。删除走 AlertDialog 确认(**提示文案警示**:删除后立即 401,远程通路停止)。
- **上限**:列表 ≥2 时 `[+ 生成管理用密钥]` disabled + tooltip「最多 2 把,支持轮换」(决策 10)。
- **生成**:打开 `<GenerateOlbKeyModal appId kind />`,包含可选 `name` Input → create mutation → 成功后切换到"key 展示视图"(完整 token + [复制] + 按 kind 定制化的 curl 样例 + Callout "这串 key 不会再次显示");关闭视图不删除已生成 key(v2 decision 7 modal 同理)。
- **kind 唯一的差异点**:curl 样例 path(`/manage/service-api/bulk-authorize` vs `/manage/triggers/bulk-authorize`),i18n key 唯一一份、组件不拆两套。

### 3.6 删除项与原因(决策 8/12)

| 文件 | 删除理由 |
|---|---|
| `bulk-login-binding/index.tsx` | 聚合卡概念废弃,授权入口挪到两张卡片 |
| `bulk-authorize-modal.tsx` + spec | ⚙ 弹窗与 selections 提交形态整体下线 |
| `settings-store.ts` + spec | localStorage 配置态不存在 |
| `authorizable-rows.ts` | modal commits 行的 identity map,不再有调用方 |
| `bulk-authorize-button.tsx` + spec | 旧按钮固化了 modal 打开逻辑 |
| `use-bulk-authorize-runner.ts` | 新按钮不需要"跨弹窗 runner" |
| `remote-api-keys-section.tsx` + spec | C5 交互调整:常驻卡片段改为卡片操作区入口按钮 + 懒挂载管理弹窗(见 §3.5),i18n key 全部由新组件复用 |

`bulk-result-summary.tsx` 一并删除:v3.5 的失败行展示足够轻量(单列 `tool/domain/reason/message`),由 `ScopeBulkAuthorizeButton` 内联列表直接承担,无需保留独立汇总组件。

### 3.7 i18n(决策:C4 收敛到必要 key)

`web/i18n/en-US/` 新增 namespace 块(示例):

```json5
// 实际实现(en-US agent-v-2.json 平铺 key):
'agentDetail.access.scopeBulkAuthorize.label'          // 一键授权登录态 (授权按钮)
'agentDetail.access.scopeBulkAuthorize.success'        // 已授权 {{count}} 条登录态
'agentDetail.access.scopeBulkAuthorize.partial'        // 成功 {{success}} 条,失败 {{fail}} 条
'agentDetail.access.scopeBulkAuthorize.error'          // 一键授权失败(服务端无 message 时兜底)
'agentDetail.access.scopeBulkAuthorize.failureList.title' // 失败行({{count}})
'agentDetail.access.remoteApiKeys.title'               // 远程通路
'agentDetail.access.remoteApiKeys.description'
'agentDetail.access.remoteApiKeys.create'              // 生成管理用密钥
'agentDetail.access.remoteApiKeys.createLimitTip'      // 最多 {{count}} 把,支持轮换
'agentDetail.access.remoteApiKeys.empty' / '.unnamed' / '.lastUsed' / '.neverUsed'
'agentDetail.access.remoteApiKeys.deleteConfirmTitle' / '.deleteConfirmTips'
'agentDetail.access.remoteApiKeys.generateTitle' / '.generateDescription' / '.generatedSuccess'
'agentDetail.access.remoteApiKeys.namePlaceholder' / '.onceOnlyTip' / '.curlHint'
```

- 全部 user-facing 文案走 `tCommon`-style hooks;新增 key 必须同步所有 24 个 locale(项目行规,禁止默认 en 回填)。
- 删除 settings/modal 相关老 key(`agentV2.bulkLoginBinding.*` 下无 v3.5 消费者,Phase 内一并清理)。

## 修改清单

| 文件 | 变更 | 决策依据 |
|---|---|---|
| `web/service/bulk-login-binding.ts` | `useScopeBulkAuthorize`;config/items 类型与 hooks 标 `@deprecated`(Stage C3 随旧目录删除) | 决策 12 |
| `web/service/olb-api-keys.ts` | 新:olb- key CRUD 查询层(沿用 `@/service/base` adapter 先例,见 §3.3) | 决策 1/10 |
| `access/page.tsx` | 移除 `<BulkLoginBindingArea/>`;经 TriggerCard `footerActions` 插槽注入 trigger scope 一键授权 + 远程通路按钮 | 决策 12 / C5 |
| `access/components/service-api-access-card.tsx` | +ScopeBulkAuthorizeButton +RemoteApiKeysButton(kind=service_api)(卡内操作区);删 apiKeys 查询失败「重试」按钮与 `isError` 禁用(API Key 弹窗内部已有错误+重试) | 决策 12 / C5 |
| `access/components/scope-bulk-authorize-button.tsx` | 新 | 决策 12 |
| `access/components/remote-api-keys-modal.tsx` | 新(取代 C4 的 remote-api-keys-section.tsx:常驻段 → 入口按钮 + 懒挂载管理弹窗,i18n key 全复用) | 决策 12 / C5 |
| `access/components/generate-olb-key-modal.tsx` | 新 | 决策 1/10 |
| `web/app/components/app/overview/trigger-card.tsx` | +可选 `footerActions` 插槽(仅 surface variant;overview 不传行为不变) | C5 |
| `access/components/bulk-login-binding/`(整目录,含 bulk-result-summary.tsx) | 删 | 决策 8/12;失败行展示由新按钮内联列表承担 |
| `web/i18n/*/agentV2.(json|ts)` | +~15 新 key,删旧 modal 相关 key | C4 |

## 配置变更

无前端环境变量新增;`olb-` key 生命周期全在 server。

## 验证方式

| 层 | 覆盖目标 | 方式 |
|---|---|---|
| service | `useScopeBulkAuthorize` 路径/失效前缀/错误传递 | vitest(msw mock `POST .../bulk-authorize/:slug`) |
| service | `olb-api-keys` 的 `type` 过滤 / create 一次性 token 不落缓存 | vitest |
| 组件 | `ScopeBulkAuthorizeButton` 状态机(idle/running/partial/error)+ `BulkResultSummary` 展示 | React Testing Library |
| 组件 | `RemoteApiKeysButton` 入口 + 弹窗:懒挂载(点击前无列表请求)/ 上限 disable / 删除确认 / 按 kind 生成 curl 样例 | RTL |
| 组件 | `GenerateOlbKeyModal` 创建成功视图(token 复制、不二次显示) | RTL |
| 回归 | 删掉的 modal/store 组件不被 import(`grep -r "bulk-login-binding/settings-store"`) | 手测+tsc |
| i18n | 24 locale 全 key 渲染,key 无缺失 | `pnpm i18n-check`(若存在);否则脚本 diff |
| 全局 | typecheck + lint + 单元测试 | Stage C5 一次过 |

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `packages/contracts` 本地再生成连带丢失其它域导出(`DeclaredOutputConfig` 等),说明本地 spec 生成不完整 | 无法在本需求内升级 contract | v3.5 前端全程走 `@/service/base` adapter(已验证);contracts 重生成排查 + 迁移到 generated consoleQuery 作为**独立后续任务**立项 |
| TriggerCard 在 overview 侧被多页消费 | 视觉/行为拖累别的入口 | C5 改为新增可选 `footerActions` 插槽(仅 surface variant 消费;插槽不传行为零变化,overview 现场零改动),access 页经插槽把按钮放进卡内操作区 |
| 两张卡片各自区域显示 Fail row 摘要 | 空间拥挤 | `BulkResultSummary` 折叠卡片默认收起,标 failed 计数 |
| 删除聚合卡后老用户找不到入口 | 指引断层 | i18n 文案中"一键授权登录态"preserve 老词,页面 release note 说明位置迁移 |
| v2 旧 `POST items` 调用路径残留 | 旧路径 404 | 后端端点已整组替换;发布前 `grep -rn "offline-login-bindings/bulk-authorize" web/` 验证前端只剩两个 scope slug 调用点 |
