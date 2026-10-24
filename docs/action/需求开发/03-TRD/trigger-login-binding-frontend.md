# 触发器登录态绑定 — 前端 TRD

> 状态: 已确认 | 日期: 2026-10-25

## 关联文档

- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 需求来源: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)
- 后端 TRD: [trigger-login-binding-backend](./trigger-login-binding-backend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 同层前端 TRD（参照）: [trigger-frontend-entry-frontend](./trigger-frontend-entry-frontend.md)、[plugin-trigger-agent-frontend](./plugin-trigger-agent-frontend.md)

本文档是技术方案，不是当前代码事实。实现前以代码和测试为准。

## 概述

在访问点页 `TriggerCard` 已有的触发源列表（schedule / webhook / plugin）之上，**为每条 trigger 补一个「登录态」子面板**：展示该 trigger 下**所有声明了 `x-login-forward` / `x-login-exchange` 的 OpenAPI 工具 × 注册域**的「授权资格列表」（eligibility list)，每一项一个授权按钮 + 若已绑则显示状态 badge 与操作菜单。

**前端改动面收敛在 trigger-card 既有 modal 内**，不新开路由不开新页面。

## 模块结构

新增文件：

| 文件 | 类型 | 职责 |
|---|---|---|
| `web/app/components/app/overview/trigger-login-binding/` | 新目录 | 「登录态」子面板所有 UI/组件/hooks |
| `web/app/components/app/overview/trigger-login-binding/index.tsx` | 新增 | LoginBindingPanel：trigger 内的入口组件 |
| `web/app/components/app/overview/trigger-login-binding/eligibility-list.tsx` | 新增 | 授权资格列表：每项渲染工具名/域/状态/操作 |
| `web/app/components/app/overview/trigger-login-binding/eligibility-row.tsx` | 新增 | 单行渲染：badge + 授权/重新授权/调整/撤销按钮 |
| `web/app/components/app/overview/trigger-login-binding/capture-dialog.tsx` | 新增 | 授权确认框（forward / exchange 双轨共有） |
| `web/app/components/app/overview/trigger-login-binding/expiry-config-form.tsx` | 新增 | 过期策略选择（三档）+ custom_days 输入 |
| `web/app/components/app/overview/trigger-login-binding/hooks/use-login-bindings.ts` | 新增 | useQuery / useMutation hooks + invalidate 逻辑 |
| `web/app/components/app/overview/trigger-login-binding/types.ts` | 新增 | 类型 re-export（从 `@/service/client` 拉成型后的 contract type) |
| `web/app/components/app/overview/trigger-login-binding/__tests__/*.spec.tsx` | 新增 | 组件级 vitest |

修改文件：

| 文件 | 变更 | 原因 |
|---|---|---|
| `web/app/components/app/overview/trigger-card.tsx` | 编辑 modal 底部追加「登录态」tab 分支（schedule / webhook / plugin 通用） | 暴露入口；已有 modal 框架复用 |
| `web/i18n/en-US/app-overview.json` `web/i18n/zh-Hans/app-overview.json` `web/i18n/.../app-overview.json` | 新增 `trigger.loginBinding.*` 全套 key(≥16 个 key) | 用户可见文案 |

不改文件：

- `web/service/use-tools.ts`、`web/service/use-triggers.ts`、`web/service/base.ts`（包 transport)——本需求 hook **不走 hand-written REST**；使用 `@/service/client` 的 consoleQuery / consoleClient 生成式 client（契约见 [§契约对齐](#契约对齐)）
- `web/app/components/plugins/plugin-auth/**`（职责清晰分割：plugin-auth 管 plugin OAuth 订阅管理；login-binding 管「把用户登录态委给指定 trigger」，是两条独立线）
- `web/app/components/app/overview/schedule-trigger/**`（schedule 触发器既有 UI，不侵入）

## 核心设计

### 契约对齐

**HTTP 契约唯一事实源**:[05-接口与数据契约/trigger-login-binding.md §4-§5](../05-接口与数据契约/trigger-login-binding.md)，前端只依赖以下**成型后的生成类型**:

```ts
// 由 consoleQuery/Client 返回,非手写类型

// 授权资格行
type TriggerLoginBindingEligibilityRow = {
  tool_id: string
  tool_title: string
  tool_index: number
  registered_domain: string
  declaration_type: 'forward' | 'exchange'
  cookie_name: string | null
  current_binding: TriggerLoginBindingEntity | null
}

type TriggerLoginBindingEligibilityListResponse = {
  data: TriggerLoginBindingEligibilityRow[]
  total: number
}

// 绑定实体
type TriggerLoginBindingEntity = {
  id: string
  tenant_id: string
  app_id: string
  trigger_id: string
  account_id: string
  account_name: string | null
  account_email: string | null
  registered_domain: string
  capture_source: 'forward' | 'exchange'
  credential_hint: string              // "tho***xyz" 打码,明文绝不返回
  item_expires_at: number              // epoch 秒
  user_expires_policy: 'follow_cookie' | 'custom_days' | 'max_cap'
  custom_days: number | null
  effective_expires_at: number         // epoch 秒
  status: 'active' | 'revoked' | 'expired'
  revoked_at: string | null
  revoked_reason: 'manual' | 'logout' | 'account_inactive' | 'policy_shrink' | 'cap_floor' | null
  last_used_at: string | null
  created_at: string
  updated_at: string
}

type TriggerLoginBindingCreatePayload = {
  registered_domain: string
  tool_id: string                       // 服务端据此找 declaration
  declaration_type: 'forward' | 'exchange'
  user_expires_policy: 'follow_cookie' | 'custom_days' | 'max_cap'
  custom_days?: number | null
}

type TriggerLoginBindingUpdatePayload = {
  user_expires_policy: 'follow_cookie' | 'custom_days' | 'max_cap'
  custom_days?: number | null
}
```

**密钥类型契约**:
- `custom_days` **必须** 当 `user_expires_policy == "custom_days"` 时非空、其他模式时为 null（契约 §4.2/§4.4 后端也会校验，但前端在表单层提前 disable invalid 组合，减少不必要的 round-trip)
- **不再传 `user_credentials`**（决策 5.5):`forward` 类型的明文 cookie 由浏览器 `Cookie:` 头自然带出，后端从请求头读取；`exchange` 类型由后端在服务端完成流程，前端无需带入任何凭证
- **`declaration_type` 是必填字段**，后端据此路由到 `capture_forward` / `capture_exchange` 分支

### 数据流

**读取**(eligibility + bindings 一并):

```
TriggerCard edit modal (面板打开)
  └── LoginBindingPanel (新,接 trigger_id / app_id props)
      └── useQuery [trigger-login-binding-eligibility, appId, triggerId]
            └── GET /apps/{appId}/triggers/{triggerId}/login-binding-eligibility
                  → TriggerLoginBindingEligibilityListResponse
            └── 未加载时渲染 Skeleton
            └── 错误时渲染 EmptyState + "重试"按钮
```

**写入**(invalidate eligibility query;bindings 是 eligibility 派生):

```
CaptureDialog (新建或重新授权)
  └── useMutation (POST /apps/{app_id}/triggers/{trigger_id}/login-bindings
                    或 POST /apps/{app_id}/trigger-login-bindings/{binding_id}/recapture)
      invalidate [trigger-login-binding-eligibility, appId, triggerId]
      (成功 + 失败都 invalidate,让服务端为准)

RevokeConfirmDialog
  └── useMutation (POST /revoke 或 DELETE)
      invalidate 同上
      + Toast 提示 "已撤销,正在运行的触发器会自然过期"

UpdateExpiryForm
  └── useMutation (PATCH)
      invalidate 同上
      + Toast: "过期时间已更新"
```

**关键 invalidation**:
- 所有写入路径都 invalidate `['trigger-login-binding-eligibility', appId, triggerId]` 这一个 query key —— eligibility 是 derived view,server 端的 LEFT JOIN 算一次很廉价
- **不**invalidate `useAppTriggers`(trigger 列表)—— binding 不影响 trigger 主体

**跨面板缓存共享**：同一个 trigger 可能多处打开（如编辑面板 + 只读预览）,React Query 的 queryKey 去重天然处理；不需要手写 event bus。

### UI 交互

#### 1. 入口位置（trigger-card edit modal)

在 `trigger-card.tsx` 既有「编辑 trigger」modal 里追加 **「登录态」 tab**——与现有「配置 / 提示词」并列的第三个 tab:

```
[ Trigger 编辑 modal ]
  ┌──────────┬──────────┬──────────┐
  │   配置    │  提示词   │  登录态   │  ← Tab (新)
  ├──────────┴──────────┴──────────┤
  │  ... 各 tab 内容 ...             │
  └─────────────────────────────────┘
```

仅当 trigger 关联的工具中**至少一个**含 `x-login-exchange` 或 `x-login-forward` 声明时才渲染该 tab —— 前端通过 `useAppTriggers` + 本面板首次拉 eligibility 后判读；否则显灰 + tooltip 「当前 trigger 关联的工具不含对外登录态声明」。

#### 2. 授权资格列表（默认态）

```
┌─────────────────────────────────────────────────────────────────┐
│ 可授权工具 (3)                                                   │
├─────────────────────────────────────────────────────────────────┤
│ ▸ 达达业务开放平台            example.com    forward            │
│   ● 已绑定   [正常]  过期: 2026-11-20 (25 天后)                  │
│     配置者: 张三 (zhang@jd.com)   打码: tho***xyz               │
│     [⋯操作]   重新授权 / 调整过期 / 撤销                          │
├─────────────────────────────────────────────────────────────────┤
│ ▸ 达达其他工具                api.example.com    exchange       │
│   ○ 未绑定                                                       │
│   [+ 授权]                                                       │
├─────────────────────────────────────────────────────────────────┤
│ ▸ 中间件抓取工具              schedule.example.com    forward   │
│   ● 已绑定   [紧急]  过期: 2026-10-25 (2 小时后) ⚠              │
│     配置者: 李四 (li@jd.com)                                     │
│     [⋯操作]   重新授权 / 调整过期 / 撤销                          │
└─────────────────────────────────────────────────────────────────┘
```

**关键呈现规则**:
- 每一行 = 一个 `(tool, registered_domain)` 授权资格
- `declaration_type` 渲染为小色块：forward 蓝色 / exchange 紫色，hover 显示含义 tooltip
- `current_binding == null` 时只显示「+ 授权」按钮，不渲染 badge
- `current_binding != null` 时按 §badge 渲染规则（见下）

**Status badge 渲染规则**（决策 5):

| `status` | `effective_expires_at - now` | Badge 文案 | 颜色 |
|---|---|---|---|
| active | > 24h | 正常 | green |
| active | ≤ 24h | 即将过期 | yellow |
| active | ≤ 3h | 紧急 | orange |
| active | ≤ 0 | 已过期 | red + 「重新授权」主操作 |
| expired | any | 已过期 | red + 「重新授权」主操作 |
| revoked | any | 已撤销 | gray + 「撤销原因」tooltip |

#### 3. 授权确认框（CaptureDialog,forward / exchange 双轨共用）

```
┌───────────────────────────────────────┐
│ 授权登录态 → example.com              │
│ 通过 达达业务开放平台 工具 (forward)   │
├───────────────────────────────────────┤
│ ℹ 该配置使用触发器专用密钥加密          │
│    保存到平台,与登录态分开,不依赖      │
│    本次登录 cookie 寿命                │
├───────────────────────────────────────┤
│ (forward 类型专属提示)                 │
│ ⚠ 此授权将抓取当前浏览器会话中          │
│    该域的 cookie。如果你在本域登出,      │
│    此授权会立即失效。                  │
├───────────────────────────────────────┤
│ 过期时间:                              │
│  ⦿ 跟随自然寿命 (25 天后)              │
│  ◯ 自定义天数 [__] 天 (1-90)          │
│  ◯ 永不超过平台上限 (90 天)            │
│                                       │
│ [取消]                    [确定]       │
└───────────────────────────────────────┘
```

**双轨差异**:
- `declaration_type == "forward"`：显示「⚠ 抓取当前浏览器 cookie」提示；点确定时**立即**调 POST，响应 < 100ms（服务端不调目标站）
- `declaration_type == "exchange"`：不显示该提示；点确定后按钮进入 loading 状态，**最长 30s**（服务端调目标站 + 捕获计算 + 加密落库）

**错误处理**（后端分类错误码精确匹配）:

| Code | 文案 |
|---|---|
| `400 missing_cookie` | 「当前会话缺少 cookie `${cookie_name}`，请先在目标站登录后再回来授权」 |
| `400 target_login_failed` | 「目标站拒绝了配置：${message}」 |
| `400 target_login_transport_failed` | 「目标站连接失败，请稍后重试」 |
| `401 unauthorized` | 「登录失败：凭证无效」 |
| `409 already_exists` | 「该域已存在绑定，请先撤销现有的再授权」 |

#### 4. 过期策略调整表单（ExpiryConfigForm)

仅渲染 `user_expires_policy` 三档 radio + custom_days 输入，**不渲染其他字段**。提交后展示新 `effective_expires_at` 的人类可读时间。"确定"按钮的 disabled 条件：policy 与 `custom_days` 不一致。

#### 5. 撤销确认（RevokeConfirmDialog)

AlertDialog 二步确认：
- 标题：「撤销触发器登录态绑定？」
- 描述：「撤销后该触发器将无法继续调用 `example.com` 相关接口。**正在运行的 run 不受影响**（最长 15 分钟自然结束）。该操作不可逆，需重新授权才能恢复。」
- 主按钮：「确认撤销」红色
- 副按钮：「取消」

**关键**: description 明确告诉用户「正在运行的 run 不受影响」（决策 6 设计前提，管理用户预期）。

#### 6. 通知/站内消息接收

**第一期不做任何主动通知**（决策 5）——过期感知完全靠 badge 颜色变化。前端**不**接 `web/app/components/header/notification/**`，也**不**接 websocket。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `web/app/components/app/overview/trigger-card.tsx` | 「登录态」tab 分支 + 条件渲染逻辑 | 暴露入口 |
| `web/app/components/app/overview/trigger-login-binding/index.tsx` | 新组件 LoginBindingPanel | 面板入口 |
| `web/app/components/app/overview/trigger-login-binding/eligibility-list.tsx` | 新组件 资格列表 | 列表渲染 |
| `web/app/components/app/overview/trigger-login-binding/eligibility-row.tsx` | 新组件 单行展示 | 行渲染 |
| `web/app/components/app/overview/trigger-login-binding/capture-dialog.tsx` | 新组件 授权确认框 | 表单 |
| `web/app/components/app/overview/trigger-login-binding/expiry-config-form.tsx` | 新组件 过期策略表单 | 表单 |
| `web/app/components/app/overview/trigger-login-binding/hooks/use-login-bindings.ts` | useQuery / useMutations + invalidate | 数据流 |
| `web/app/components/app/overview/trigger-login-binding/types.ts` | re-export 生成 client 类型 | 类型约束 |
| `web/app/components/app/overview/trigger-login-binding/__tests__/*.spec.tsx` | vitest 组件测试 | 验收 |
| `web/i18n/{en-US,zh-Hans,ja-JP,...}/app-overview.json` | `trigger.loginBinding.*` 全套 key | 文案 |

## i18n 关键 key(16 个）

```json
{
  "trigger.loginBinding.tab.title":              "Login state",
  "trigger.loginBinding.tab.noScope":             "Current trigger has no tool with login-state declaration",
  "trigger.loginBinding.eligibility.title":       "Available tools",
  "trigger.loginBinding.eligibility.empty":       "No tools require login states.",
  "trigger.loginBinding.decl.forward":            "Forward (browser cookie)",
  "trigger.loginBinding.decl.exchange":           "Exchange (server exchange)",
  "trigger.loginBinding.action.authorize":        "Authorize",
  "trigger.loginBinding.action.rebind":           "Re-authorize",
  "trigger.loginBinding.action.adjustExpiry":     "Adjust expiry",
  "trigger.loginBinding.action.revoke":           "Revoke",
  "trigger.loginBinding.badge.normal":            "Normal",
  "trigger.loginBinding.badge.aboutToExpire":     "About to expire",
  "trigger.loginBinding.badge.urgent":            "Urgent",
  "trigger.loginBinding.badge.expired":           "Expired",
  "trigger.loginBinding.badge.revoked":           "Revoked",
  "trigger.loginBinding.dialog.forwardWarn":      "This authorization captures the cookie in your current browser session. If you log out of this domain, this authorization will immediately fail.",
  "trigger.loginBinding.revoke.confirm.title":    "Revoke trigger login binding?",
  "trigger.loginBinding.revoke.confirm.desc":     "After revocation, the trigger will no longer be able to call related APIs. Running runs are not affected (max 15 min). This action is irreversible.",
  "trigger.loginBinding.capture.success":         "Authorization created",
  "trigger.loginBinding.recapture.success":       "Re-authorization updated",
  "trigger.loginBinding.revoke.success":          "Revoked",
  "trigger.loginBinding.error.missingCookie":     "The cookie `{cookieName}` is missing in the current session. Please log in to the target site first.",
  "trigger.loginBinding.error.targetLoginFailed": "Target site rejected the configuration",
  "trigger.loginBinding.error.transportFailed":   "Failed to connect to target site",
  "trigger.loginBinding.error.conflict":          "A binding already exists for this domain. Revoke the existing one first."
}
```

对照补齐 zh-Hans / ja-JP / 其他已支持 locale（按 `web/CLAUDE.md` 硬要求）。

## 配置变更

无前端 env / config 变更；使用生成式 consoleClient 复用其 token / CSRF / cookie 策略。

## 验证方式

1. **typecheck**(`tsc --noEmit`):
   - contract 类型通过 `consoleClient` 生成式调用，**无手写 type**
2. **vitest / RTL**(`web/docs/test.md`):
   - `eligibility-list.spec.tsx`:
     - 单行 status badge 五种状态渲染正确；阈值（24h / 3h / 0）正确
     - `current_binding == null` 时只显示授权按钮
     - `declaration_type` 色块渲染 type 字符串
   - `capture-dialog.spec.tsx`:
     - forward 类型时显示 forward 警示文案；exchange 类型时不显示
     - policy=`custom_days` 但 custom_days 为空时 submit 按钮 disabled
     - policy=`follow_cookie` 且 custom_days 有值时 submit 按钮 disabled
     - 提交失败按 code 匹配文案
   - `expiry-config-form.spec.tsx`: 三档切换 + custom_days 输入联动正确
3. **真实浏览器**:
   - 打开 trigger 编辑 modal → 「登录态」tab 可见
   - 创建 forward 类型 binding：立即成功，badge 显示
   - 创建 exchange 类型 binding:loading 5-10s，成功后 badge 显示
   - 流程结束后调整过期 → 撤销 → 状态流转符合预期

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| eligibility 接口在 schema 解析失败时降级 | 列表为空 | 前端 EmptyState + 「重试」按钮兜底；后端在 eligibility endpoint 内对单 schema failure 做行级 tolerate（跳过该 schema，不让整个接口 500) |
| 用户对 forward 类型的"托管寿命"误解 | 配置者预期外失效 | UI 在授权按钮与文案上明确显示 cookie 寿命来源；i18n `dialog.forwardWarn` 必渲染 |
| exchange 类型提交耗时长，用户重复点击 | 重复 binding | 提交期间 disabled；后端 `409 conflict` 兜底 UX |
| React Query 缓存里能拿到带 credential_hint 的 row | XSS / 泄漏面 | 契约 §3 已明确**绝不返回明文**;hint 是服务端脱敏后的形态；React Query devTools 在生产环境关闭 |
| i18n key 漏翻译 | 用户看到英文 key | 提交 PR 前跑 `web/scripts/check-i18n` 脚本（若存在），确保所有 locale 对齐 |

### 与上游/下游的边界（明确）

| 角色 | 谁负责 |
|---|---|
| trigger 创建 / 编辑 / 删除 | 既有 `trigger-card.tsx` 不动 |
| plugin OAuth 订阅（另一类触发授权） | `web/app/components/plugins/plugin-auth/**` 不动 |
| 站内通知的下发与展示 | 第一期不做任何主动通知（决策 5) |
| 登录态面板自己（授权/重捕/调整/撤销/列表） | **本需求新写** |
| contract 类型 | `@/service/client` 生成式，**不手写** |
| Redis 命名空间与加密边界 | 前端 crypto 无关；由后端 / 回放链路保证（决策 7 login_state user 段 `trigger:` 前缀隔离、决策 8 落库加密边界），前端**绝不**触碰 items / cookie / token 明文 |
