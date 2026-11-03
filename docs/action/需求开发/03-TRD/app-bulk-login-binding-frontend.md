# App 级一键登录态授权 — 前端 TRD

> 状态: 已完成 | 日期: 2026-11-03(v2 修订:选择式授权弹窗替代配置 Modal,见 §8;v2.1 决策 10 + 远程开关隐藏见 §9;M1-M7 已验收,commit f48d0668)

## 关联文档

- 需求来源: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)
- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)(含 §4 FR-5 前端 UI 契约)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)(决策 4 配置-动作分离、决策 5 入口位置)
- 后端 TRD: [app-bulk-login-binding-backend](./app-bulk-login-binding-backend.md)(API surface 以其 §4 / §7 为准)
- 接口与数据契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)(响应形状 / 错误 code 以它为准)
- 交互与流程: [app-bulk-login-binding](../06-交互与流程/app-bulk-login-binding.md)
- 任务拆解: [app-bulk-login-binding](../07-任务拆解与排期/app-bulk-login-binding.md)

本文档覆盖 `web/` 侧 M5 改造。M1-M4 无前端改动。

**修订记录(2026-11-03 TRD 评审):**

| 编号 | 初版问题 | 修订后 |
|---|---|---|
| B1 | 配置 Modal 三选一(含 `max_cap`) | 二选一(`follow_cookie` / `custom_days`),与代码 `UserExpiresPolicy` 对齐 |
| M6 | 虚构 `useCredentialPermissions().canCreate` 权限 hook | web 侧**不存在**权限 hook;`service-api-access-card.tsx` 零权限处理——按钮**始终渲染**,后端 403 为唯一边界,失败 toast 提示 |
| M7 | 虚构 query key `['offlineLoginBindings']` / `['triggerLoginBindings']` 字符串 | 用真实 factory:`offlineLoginBindingEligibilityKey(appId)` / `triggerLoginBindingEligibilityKey(appId, triggerId)`,按前缀失效 |
| 修 | 点击前预检 GET(每次点击两次请求) | 去掉预检:直接 POST,后端 404 `bulk_config_missing` 时开配置 Modal(与 PRD US-2/US-3 一致) |
| m2 | i18n 嵌套 JSON + 虚构文件名 `agentV2.json` | 真实文件 `web/i18n/{locale}/agent-v-2.json`,**扁平 dot key**,23 个 locale 全量同步 |

## 概述

在 Agent 详情 access 页顶部新增「**一键授权所有登录态**」按钮 + 独立「**⚙ 配置**」icon,两者共同构成完整的**配置-动作分离**界面(ADR 决策 4):

- 配置 Modal:`GET/PUT /apps/<id>/login-binding-bulk-config`,管理 `default_expires_policy / custom_days`(一期不开放 `enabled_remote` 修改)
- 主按钮:`POST /apps/<id>/offline-login-bindings/bulk-authorize`,空 body;执行中使用已保存配置
- 失败展示:toast 摘要 + 失败明细列表(带逐行重试入口)

**trigger 面板和 service-api 面板(`offline-login-binding-modal/`)零改动**——本需求的"批量"只发生在按钮触发的瞬间,不影响任何 panel 内的逐行管理路径。

## 模块结构

| 路径 | 动作 | 说明 |
|---|---|---|
| `web/features/agent-v2/agent-detail/access/page.tsx` | 修改 | 顶部加入 `BulkLoginBindingArea` 区块 |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/` | **新增** | 主按钮 + 配置 Modal + 失败列表 |
| `web/service/bulk-login-binding.ts` | **新增** | ky REST 层(范式平移 `offline-login-bindings.ts`) |
| `web/i18n/*/agent-v-2.json`(23 个 locale) | 修改 | 新增 `agentDetail.access.bulkLoginBinding.*` **扁平 dot key** |

新增子目录文件:

```
web/features/agent-v2/agent-detail/access/components/bulk-login-binding/
├── index.tsx                        # 导出 BulkLoginBindingArea
├── bulk-authorize-button.tsx        # 主按钮(含 hover 提示 + loading)
├── bulk-config-modal.tsx            # ⚙ 配置 Modal(过期策略)
├── bulk-result-summary.tsx          # 完成后失败明细列表
└── __tests__/
    ├── bulk-authorize-button.spec.tsx
    ├── bulk-config-modal.spec.tsx
    └── bulk-result-summary.spec.tsx
```

## 核心设计

### 1. 数据

**REST 层(`web/service/bulk-login-binding.ts`,范式平移 `offline-login-bindings.ts`)**:

```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for bulk-login-binding REST calls until the generated console client exposes these paths.
import { get, post, put } from '@/service/base'

const NAME_SPACE = 'bulk-login-binding'

export const bulkLoginBindingConfigKey = (appId: string) =>
  [`${NAME_SPACE}-config`, appId] as const

// 配置
export const useBulkLoginBindingConfig = (appId: string | undefined) => {
  // GET /apps/<id>/login-binding-bulk-config → 200 BulkConfig | 404 bulk_config_not_found
}
export const useUpsertBulkLoginBindingConfig = () => {
  // PUT /apps/<id>/login-binding-bulk-config (upsert)
}

// 一键授权
export const useBulkAuthorizeLoginBindings = () => {
  // POST /apps/<id>/offline-login-bindings/bulk-authorize, body: {}
  // → 200 { summary: { total_rows, succeeded, failed, duration_ms }, succeeded[], failed[] }
  // → 404 { code: 'bulk_config_missing' } | 400 { code: 'bulk_disabled' } | 403
}

// 单行重试(现成复用,不重复实现):
//   service_api 行: usePreviewOfflineLoginBinding / useConfirmOfflineLoginBinding
//   trigger 行:     usePreviewTriggerLoginBinding / useConfirmTriggerLoginBinding
// (见 web/service/offline-login-bindings.ts:95,115 与 trigger-login-bindings.ts:99,121)
```

**状态流**:

```
┌─ 状态机 ───────────────────────────────────────────┐
│                                                    │
│  idle(初始)                                        │
│    │ 点 [⚙ 设置]                                  │
│    ▼                                              │
│  fetching-config ─── GET 200 ───→ modal-open      │
│                    404        ─→ modal-empty      │
│                                                    │
│  modal-open / modal-empty                         │
│    │ 点 [保存]                                    │
│    ▼                                              │
│  upserting ─────── 200 ─→ saved(关闭 modal)     │
│                                                    │
│  idle                                              │
│    │ 点 [一键授权]                                │
│    ▼                                              │
│  authorizing(直接 POST,无预检)                  │
│    │ 404 bulk_config_missing ─→ 提示先配置 → modal│
│    │ 400 bulk_disabled ───────→ toast 错误        │
│    │ 403 ─────────────────────→ toast 无权限       │
│    │ 200 ─────────────────────→ result-shown      │
│                                                    │
│  result-shown(toast 摘要 + 失败列表,若有)        │
│    │ 点单行 [重试]                               │
│    ▼                                              │
│  retrying-row(复用单行授权 hooks)                │
│    │ 完成                                         │
│    ▼                                              │
│  result-shown(该行从失败列表移除)                 │
└────────────────────────────────────────────────────┘
```

### 2. 主按钮(`bulk-authorize-button.tsx`)

```tsx
<Button
  variant="primary"
  loading={bulkMutation.isPending}
  disabled={bulkMutation.isPending}
  onClick={handleClick}
>
  {t('agentDetail.access.bulkLoginBinding.button.label')}
</Button>
```

**点击行为**(每次点击**只发一次**请求,无 GET 预检):

1. `bulkMutation.mutate({})`;
2. onError 沁出 `{ code: 'bulk_config_missing' }` → `setConfigModalOpen(true)` + toast 提示先配置;
3. onError `bulk_disabled` / 403 → toast 错误;
4. onSuccess → 设置 `resultState`,失败行 `> 0` 时弹 `bulk-result-summary`,否则仅 toast 成功摘要。

**hover 提示**(`Tooltip`):根据 `useBulkLoginBindingConfig` 的缓存数据(配置 Modal 保存后 invalidate 自动刷新)展示:

- 已有配置缓存:`将按 ${policyLabel} 重捕获该 App 所有入口的登录态`
- 无配置缓存或查询失败:`尚未配置,点击配置`

(eligibility 行数 N 不在 tooltip 展示——access 页 mount 时各面板 eligibility 是否已加载不可控,缓存不齐时数字反而误导;bulk 完成后 response 里才有真实 `total_rows`,在结果 toast 展示。)

**避免重复点击**:`bulkMutation.isPending` 时 loading + disabled(前端 UX);并发两次到达后端由唯一约束兜底(PRD US-6)。

**RBAC(M6 修订)**:前端**不做**可见性/禁用控制——web 侧没有权限 hook,既有 `service-api-access-card.tsx` 对同类 `credential.create` 操作也是零前端控制。后端 `@rbac_permission_required(CREDENTIAL_CREATE)` 是唯一权威边界;403 时 toast 提示无权限。这与 PRD §6「前端仅做 UX」条目一致,并修正了 PRD FR-5.1 样例代码与 US-7 里虚构的 `canCreateCredential` 前端权限判断(PRD 已同步修订)。

### 3. 配置 Modal(`bulk-config-modal.tsx`)

**结构**:平移 `AgentApiKeyModal` 的范式(modal + form + submit + toast)。

**表单字段**(B1 修订,二选一):

- `policy` RadioGroup:**`follow_cookie | custom_days`** 两项(代码 `UserExpiresPolicy` 枚举只含这两个值;平台 90 天硬上限由后端 env 兜底,不是可选项);
- `custom_days` NumberField:`policy='custom_days'` 时必填(1-90);否则禁用并清空;
- `enabled_remote` 展示为只读 badge(「当前关闭,如需远程调用请联系平台管理员」),一期不开放编辑。

**初始装载**:打开 Modal 时 `useBulkLoginBindingConfig(appId)`:

- 200 → 填充表单当前值;
- 404(`bulk_config_not_found`)→ 空白表单(默认 `follow_cookie`)。

**保存**:`useUpsertBulkLoginBindingConfig` → 200 → toast 保存成功 + `queryClient.invalidateQueries({ queryKey: bulkLoginBindingConfigKey(appId) })` → 关闭 Modal。

**校验**(前端 inline,不发请求):

- `policy='custom_days'` 但 `custom_days` 为空 / 越界(1-90)→ inline 报错;
- `policy != 'custom_days'` 但 `custom_days` 有值 → 提交前自动清空(与后端 Pydantic `model_validator` 同规则)。

### 4. 失败明细(`bulk-result-summary.tsx`)

**触发**:`bulkMutation` 成功且 `result.summary.failed > 0` 时弹。

**Modal 结构**:

```
┌─ 授权完成:成功 X / 失败 Y ────────────────────┐
│                                                │
│ 失败明细:                                       │
│                                                │
│ ▸ [service_api] 达达业务开放平台 · example.com    │
│   原因:当前会话缺少 thor                [重试]  │
│                                                │
│ ▸ [trigger: 每天抓数] 其他工具 · api.example.com │
│   原因:目标站拒绝 (401)                 [重试]  │
│                                                │
│                                [ 关闭 ]         │
└────────────────────────────────────────────────┘
```

**行标题**:`[${scope_type === 'trigger' ? `trigger: ${scopeTitle}` : 'service_api'}] ${tool_title} · ${registered_domain}`(trigger scopeId → 标题映射借助 access 页已有的 trigger 列表数据;取不到时退化为 `trigger`)。

**reason_code → 文案映射**(i18n key 见 §7):

| reason_code | 文案来源 |
|---|---|
| `missing_cookie` | 当前会话缺少 `{cookie}`,请先在目标站登录后重试 |
| `target_rejected` | 目标站拒绝(`{message}`) |
| `target_unreachable` | 目标站不可达 |
| `ssrf_blocked` | 目标地址被安全策略拦截 |
| `internal_error` | 内部错误(`{message}`) |

**单行 [重试] 点击**(复用既有单行授权 hooks,**不**新建重试 API——PRD §8):

- `scope_type === 'service_api'` → `usePreviewOfflineLoginBinding` → `useConfirmOfflineLoginBinding`;
- `scope_type === 'trigger'` → `usePreviewTriggerLoginBinding` → `useConfirmTriggerLoginBinding`;
- 成功后把该行从失败列表移除(本地 state);列表清空时自动关闭 Modal。

### 5. 自动刷新(M7 修订:真实 query key)

`bulkMutation` 成功(含部分失败)后,按**前缀**失效两个面板的所有相关查询:

```typescript
const queryClient = useQueryClient()
// 真实 key 结构(web/service/offline-login-bindings.ts:34-35):
//   offlineLoginBindingEligibilityKey(appId) = ['offline-login-binding-eligibility', appId]
// 真实 key 结构(web/service/trigger-login-bindings.ts:35):
//   triggerLoginBindingEligibilityKey(appId, triggerId) = ['trigger-login-binding-eligibility', appId, triggerId]
queryClient.invalidateQueries({ queryKey: ['offline-login-binding-eligibility'] })
queryClient.invalidateQueries({ queryKey: ['trigger-login-binding-eligibility'] })
```

触发器/Service API 面板内所有 badge、行状态随之 refetch。**不**失效 `bulkLoginBindingConfigKey`(配置未变)。

### 6. RBAC 处理

- 按钮 + ⚙ icon **始终渲染**(与既有 `service-api-access-card.tsx` 行为一致;web 侧无权限 hook,M6);
- 后端 `@rbac_permission_required(RBACResourceScope.APP, CREDENTIAL_CREATE)` 是唯一权威边界;
- 403 响应 → toast 错误文案(`agentDetail.access.bulkLoginBinding.result.forbidden`)。

### 7. i18n(m2 修订:扁平 dot key)

文件:`web/i18n/{locale}/agent-v-2.json`,**23 个 locale 全量同步**(en-US / zh-Hans / zh-Hant / ja-JP / 其余 locale 以 en-US 打底)。该文件为**扁平 dot key** 结构(如 `agentDetail.access.serviceApi.actions.loginBinding`),新增 key 保持同风格:

```
agentDetail.access.bulkLoginBinding.button.label
agentDetail.access.bulkLoginBinding.button.tooltipConfigured
agentDetail.access.bulkLoginBinding.button.tooltipUnconfigured
agentDetail.access.bulkLoginBinding.configModal.title
agentDetail.access.bulkLoginBinding.configModal.policyLabel
agentDetail.access.bulkLoginBinding.configModal.policyFollowCookie
agentDetail.access.bulkLoginBinding.configModal.policyCustomDays
agentDetail.access.bulkLoginBinding.configModal.customDaysLabel
agentDetail.access.bulkLoginBinding.configModal.customDaysPlaceholder
agentDetail.access.bulkLoginBinding.configModal.noteScope
agentDetail.access.bulkLoginBinding.configModal.noteActiveReplace
agentDetail.access.bulkLoginBinding.configModal.noteRemoteDisabled
agentDetail.access.bulkLoginBinding.configModal.save
agentDetail.access.bulkLoginBinding.configModal.cancel
agentDetail.access.bulkLoginBinding.configModal.saved
agentDetail.access.bulkLoginBinding.configModal.invalidCustomDays
agentDetail.access.bulkLoginBinding.result.success
agentDetail.access.bulkLoginBinding.result.partial
agentDetail.access.bulkLoginBinding.result.allFailed
agentDetail.access.bulkLoginBinding.result.forbidden
agentDetail.access.bulkLoginBinding.result.needConfig
agentDetail.access.bulkLoginBinding.result.disabled
agentDetail.access.bulkLoginBinding.failureList.title
agentDetail.access.bulkLoginBinding.failureList.reasonMissingCookie
agentDetail.access.bulkLoginBinding.failureList.reasonTargetRejected
agentDetail.access.bulkLoginBinding.failureList.reasonTargetUnreachable
agentDetail.access.bulkLoginBinding.failureList.reasonSsrfBlocked
agentDetail.access.bulkLoginBinding.failureList.reasonInternalError
agentDetail.access.bulkLoginBinding.failureList.retry
agentDetail.access.bulkLoginBinding.failureList.close
```

(带插值的 key —— `success` 的 `{count}`、`partial` 的 `{success}/{fail}`、`reasonMissingCookie` 的 `{cookie}` —— 按 i18n 框架惯例以 `{{var}}` 书写,以既有文件插值风格为准。)

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `web/features/agent-v2/agent-detail/access/page.tsx` | +`<BulkLoginBindingArea>` section | 入口位置(决策 5) |
| `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/*` | 新增 4 个组件 + 3 个测试文件 | 主按钮 + 配置 Modal + 失败列表 |
| `web/service/bulk-login-binding.ts` | 新增 | ky API client(范式平移 `offline-login-bindings.ts`) |
| `web/i18n/*/agent-v-2.json`(23 份) | 新增扁平 dot key | M2 修订:真实文件名 + 真实 key 风格 |
| 现有 `offline-login-binding-modal/*` 与 `trigger-login-binding/*` | **不动** | 单行面板不受影响 |

## 验证方式

- **typecheck + lint**:`pnpm --dir web typecheck` + `pnpm --dir web lint`;
- **单测**(`__tests__/`):
  - `bulk-authorize-button.spec.tsx`:点击 → loading → mock POST 200 → toast 摘要;404 `bulk_config_missing` → 打开配置 Modal;`isPending` 时 disabled;403 → 错误 toast
  - `bulk-config-modal.spec.tsx`:打开 → GET 200 填值 / GET 404 空白默认 `follow_cookie`;`custom_days ↔ policy` 联动校验(两选项,无 max_cap);保存 → toast + invalidate `bulkLoginBindingConfigKey`
  - `bulk-result-summary.spec.tsx`:部分失败列表渲染;service_api 行重试走 `usePreviewOfflineLoginBinding` + `useConfirmOfflineLoginBinding`,trigger 行走 trigger 版;成功后该行移除
- **手测清单**(M5 完成时):
  1. 首次未配置:点主按钮 → POST 404 → 弹配置 Modal → 保存 → 再点 → toast 成功
  2. 已配置:点主按钮 → 一次 POST → toast 摘要
  3. forward 缺 cookie 行 → 失败列表 `missing_cookie`,单行 [重试] 可用
  4. 改配置 → 再点 → badge 时间按新策略刷新
  5. 无权限账号:按钮可见,点击 → 403 toast(与既有面板同行为)

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 误触按钮(配置-动作分离后弹窗消失) | 中 | hover tooltip 显式声明策略与范围;失败列表允许逐行重试;⚙ 独立入口降低误触成本(决策 4 修订记录) |
| bulk 长耗时(>30s)按钮 UX 卡 | 中 | loading 状态;后端串行 + 行级 SSRF 超时控制,典型 N ≤ 20;超出预算另立异步端点需求(后端 TRD §10) |
| 单行重试与并发的第二次 bulk 撞行 | 低 | 后端唯一约束 + 行级重试安全网(后端 TRD §5.4);前端重试成功后 invalidate eligibility 前缀 |
| 配置 Modal 与 eligibility 状态不同步 | 低 | 配置保存与 eligibility 独立,不 invalidate;下次点主按钮时实时按配置调用 |
| 23 locale 翻译滞后 | 低 | 非主要 locale 以 en-US 文案打底,随翻译流水线补 |

## 与既有组件的关系

- `offline-login-binding-modal/*`:不动,badge 颜色、行内 recapture 等全部保留;
- `trigger-login-binding/*`:不动;
- 单行重试完全复用 `web/service/offline-login-bindings.ts` 与 `web/service/trigger-login-bindings.ts` 的现成 hooks,不新建重试 API;
- 失败 reason_code 文案:bulk 专属 key 放 `agentDetail.access.bulkLoginBinding.failureList.*`;单行路径既有 toast 文案不动。

---

## 8. v2 修订(2026-11-03,随 ADR 决策 8/9)

M5 已验收。本节覆盖 v2 前端变化,与上文冲突处以本节为准:

1. **`BulkConfigModal` 删除**,替换为 `BulkAuthorizeModal`:点「一键授权所有登录态」→ 弹窗聚合 service_api + 全部 trigger 的 eligibility(复用既有 eligibility hooks,并行取数);行 = scope × tool × registered_domain。
2. **每行独立配置**:checkbox(默认全选)+ policy Radio + custom_days NumberField(1..90);初始值回源行 `current_binding.user_expires_policy/custom_days`,无 binding 默认 `follow_cookie`(不可选时 `custom_days` 30)。
3. **置灰规则**:`follow_cookie` 可选 ⇔ `declaration_type='forward' ∧ cookie_natural_ttl_seconds != null`;否则 radio 置灰 + auto-reset `custom_days`(与 capture-dialog 语义一致,不做逐行 preview)。
4. **弹窗内置「启用远程渠道」开关**:GET/PUT `login-binding-bulk-config`,payload v2 仅 `{enabled_remote}`;404 `bulk_config_not_found` 视为 False。
5. **提交**:`POST bulk-authorize {items:[选中行 × 行内策略]}`;`bulk_config_missing` catch 分支删除;成功/部分失败/全败 toast 与失败明细列表(含单行重试)全部保留;重试策略沿用行内所选值。
6. service 层:`useUpsertBulkLoginBindingConfig` payload 缩容;`useBulkAuthorizeLoginBindings` body 改 items;`useBulkLoginBindingConfig` 仅消费 `enabled_remote`。

## 9. v2.1 修订(2026-11-03,随 ADR 决策 10;同日追加 §9.4 开关隐藏)

1. **置灰规则收窄**:§8.3 改为 `follow_cookie` 置灰 ⇔ `declaration_type='forward' ∧ cookie_natural_ttl_seconds = null`;exchange 行乐观放开 follow_cookie —— 无 binding 时默认选中(与 forward 行同默认),有 binding 原样回显行策略。
2. **行内降级提示**:选中 follow_cookie 的 exchange 行下方显示 caption `authorizeModal.followCookieDegradedHint`(选中 custom_days 或 radio 置灰行不显示):「该应用的 Cookie 有效期需在授权时确定;若目标站未提供有效期,将自动按 1 天设置」(兜底天数 2026-11-03 用户确认为 1 天)。
3. 后端降级接线(捕获层 `default_ttl_seconds`:follow_cookie 1 天兜底 / custom_days 以用户天数兜底)见后端 TRD §5.5 v2.1 补充与 ADR 决策 10。
4. **「启用远程渠道」开关暂时隐藏(2026-11-03 需求方要求)**:§8.4 的弹窗内置开关从 UI 移除——远程通路尚未落地,占位开关先不暴露;`GET/PUT login-binding-bulk-config` 端点、`useBulkLoginBindingConfig`/`useUpsertBulkLoginBindingConfig` hook 与 i18n key 全部保留,弹窗也不再发 GET。恢复时从 git 历史找回开关块即可,无需新需求。

## 10. v2.2 修订(2026-11-03,随 ADR 决策 11)

1. **入口拆分为 ⚙ + 主按钮**(`BulkAuthorizeButton` 重构):⚙(secondary,`i-ri-settings-3-line`)始终打开选择式弹窗;主按钮有已保存行级设置即按设置直接 `POST {items}`,不再弹窗。§8.1 的「点主按钮 → 弹窗」改为「⚙ → 弹窗;主按钮 → 直达」。
2. **行级设置持久化**(`settings-store.ts` 新增):foxact `createLocalStorageState`(oxlint 禁裸 `window.localStorage`),key `bulk-login-binding:authorize-settings`,blob `{version:1, byApp:{appId:{rowKey:{selected,policy,customDays}}}}`;读侧 `parseStoredEntry` 条目级校验(policy 枚举、customDays 整数 1..90),损坏条目丢弃、全部损坏 → `undefined`(按钮据此回退弹窗)。`useBulkAuthorizeSettings(appId)` 返回 `ReadonlyMap` 或 `undefined`;`useSaveBulkAuthorizeSettings()` 整组覆盖写该 App 命名空间,存储异常静默失败。
3. **共享取数与草稿规则**(`authorizable-rows.ts` 新增):`useAuthorizableRows(appId,{enabled})` 聚合 service_api + trigger eligibility(service_api 行在前,trigger 行按 `useAppTriggers` 顺序),弹窗 `enabled=open` 懒加载、主按钮 `enabled=true` 常驻共用 query 缓存;`ready = 全部查询 data !== undefined`,`loadFailed = 任一 isError`。`initialDraft`(回源 binding)、`resolveRowDraft`(saved 优先;follow_cookie 失去可选性 → custom_days;天数缺失回退 30)、`rowItemsOf`、`draftedRowsFor` 为弹窗与按钮共同的收敛点 —— 两处行为一致性靠单一模块保证。
4. **执行收敛**(`use-bulk-authorize-runner.ts` 新增):`runner.run(items)` = POST + toast(success/partial/allFailed/forbidden/wire message 透传),返回 `{result, policyChoices}` 或 `null`(整体失败);弹窗提交与按钮直达共用。
5. **弹窗变化**:表单初始值以对齐规则合并(`resolveRowDraft(row, savedSettings.get(rowKey))`)——已保存设置覆盖 binding 回源;提交成功后全量行草稿(含去勾项)落盘,整体失败不落盘;提交按钮计数与空态/校验行为不变。
6. **直达门禁与首击竞态**:主按钮点击时 `!settings` → 弹窗;`!ready && !loadFailed` → `pendingRun` 挂起(按钮 loading),`useEffect` 监听查询终局——就绪自动 `runWithSettings()`、失败 `failPendingRun()` 回退弹窗;`ready` 时立即执行。`runWithSettings`/`failPendingRun` 统一以异步回调清算挂起态(setState 不进 effect 同步路径,`eslint-react/set-state-in-effect` 合规;入口清 pending 即重入保护,`rows` 每渲染新 identity 不会引发重复 POST)。⚙ 点击同步清挂起,避免弹窗提交与挂起执行双发。
7. **i18n ×23 增量**:`agentDetail.access.bulkLoginBinding.settingsButton.label` / `.tooltip`(zh-Hans「一键授权设置」/直达语义说明;zh-Hant/ja-JP 本地化,其余 en-US 打底)。
8. **测试**:`bulk-authorize-button.spec.tsx`(9 例:⚙ 开弹窗/无设置回退/取数中挂起后自动执行含去勾/取数失败即回退/等待期间失败回退/直达 items 映射/follow→custom 收敛/全去勾回退/runner null 不回传)、`settings-store.spec.ts`(6 例:无存档/合法 Map 化/JSON 损坏/版本不识别/条目清洗/save→读回链路 + App 隔离)、弹窗 spec +3(设置回灌覆盖 binding/提交成功全量落盘/整体失败不落盘)。共 31 例全绿,`vp check` 0 errors。
