# App 远程一键登录态授权(远程调用通路 v3 / 管理密钥形态)

> 状态: 已确认 | 日期: 2026-11-04(经 design-pressure-test 11 项决策收敛;ADR 已落 10-决策记录/)

## 关联文档

- 需求来源(前一版本): [app-bulk-login-binding](./app-bulk-login-binding.md)(本需求是 v3 增量:补齐 v2 决策 7 留白的"远程通路本体")
- 前置(同领域): [trigger-login-binding](./trigger-login-binding.md)、[service-api-login-binding](./service-api-login-binding.md)、[login-state-forward](./login-state-forward.md)、[login-state-exchange-lifecycle](./login-state-exchange-lifecycle.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(11 项决策完整落底,包括 Q1~Q10 + Sticky 红线;每个决策保留设计压测期间的用户原话)

---

## 一句话

为 [app-bulk-login-binding](./app-bulk-login-binding.md) v2 已就位但**未接通**的"远程调用"补出本体:远程调用方(trigger runtime / 运维脚本 / CI / Agent runtime)持有 **`ApiToken(type='offline_login_binding')` 管理密钥**(`olb-` 前缀),通过 **HTTP `Cookie:` header** 显式携带 cookies 调 `POST /v1/login-bindings/manage/bulk-authorize`,服务端调用与该 key 颁发者(`api_token.created_by`)关联的 `OfflineLoginBindingService.bulk_authorize(...)` —— **行选择与行级策略来自 console ⚙ 设置弹窗持久化到 `app_login_binding_bulk_config.selections`(JSONB)的 App 级权威配置**(远程端点不收 items)。

## 优先级

**P1(救场)**:v2 已上线,当 trigger runtime / 后台任务或下游集成方在 cookie 过期时**没有任何途径自助重捕**,只能等 console 管理员进 UI 点"一键授权" — 这是 Runbook 式救场,分钟级成本。本需求把这个链路压到秒级且可脚本化。

## 核心设计笔(11 项决策一句话)

| # | 议题 | 定稿 |
|---|---|---|
| 1 | 凭证类型 | `ApiTokenType.OFFLINE_LOGIN_BINDING`,token 前缀 `olb-` |
| 2 | cookies 携带 | **HTTP `Cookie:` header**(不在 body) |
| 3 | 端点 | `POST /v1/login-bindings/manage/bulk-authorize` |
| 4 | 空 items | `400 invalid_param`(不同于 console 200) |
| 5 | `enabled_remote` 开关 | **删除语义**,密钥的存在 = 启用;删除所有 key = 关闭(字段保留但代码不读) |
| 6 | 策略权威源 | selection 存 override + 运行时 fallback 到 binding |
| 7 | selection 持久化 | `app_login_binding_bulk_config.selections: JSONB`,**不新建表** |
| 8 | localStorage | **删除** v2.2 `settings-store.ts`,server 全权威 |
| 9 | selection 为空时 | 远程端点 404 `bulk_selection_not_found` |
| 10 | token 上限 | olb- 类型 max_keys = 2(独立,不占 app-/ds- 上限) |
| 11 | 授权人 | key 颁发者(`api_tokens.created_by` 需新增列);binding 行被记为该用户 |

## 范围

**在范围内:**

- **`ApiTokenType.OFFLINE_LOGIN_BINDING = 'offline_login_binding'` 枚举值**,`generate_api_key('olb-', 24, session)`;max_keys = 2(独立)
- **`api_tokens` 加 `created_by UUID NULL` 列**,console POST 创建时落 `current_account.id`;远程端点反查作为 bulk_authorize 的 `account`
- **Service API endpoint**:
  ```
  POST /v1/login-bindings/manage/bulk-authorize
  Authorization: Bearer olb-<token>
  Cookie: session=abc; csrf=xyz          ← caller 显式携带,用于 forward 到目标站
  
  (No body — items 由 app_login_binding_bulk_config.selections 展开)

  200 → { summary: {...}, succeeded: [...], failed: [...] }
  401 → forbidden_token_type           (type != 'offline_login_binding')
  400 → invalid_param                   (无法解析 Cookie header)
  404 → bulk_selection_not_found        (selections IS NULL)
  429 → rate_limit_exceeded             (>60 calls/App/min)
  ```
- **`app_login_binding_bulk_config` 加 `selections: JSONB NULL` 列**(v2 config 表现有字段不动,frozen 的 `default_expires_policy/custom_days/enabled` 保持)
- **Console ⚙ 弹窗改造**(这是 remote 端到可用的前提):
  - 「保存」行为改为 `PUT /console/api/apps/<id>/login-binding-bulk-config { selections: {...} }`
  - **删除 v2.2 `settings-store.ts`** + `useBulkAuthorizeSettings / useSaveBulkAuthorizeSettings` hooks
  - ⚙ 弹窗显示来自 server 的 selections;readonly state → 显示 "未设置"
- **BulkAuthorizeButton 改造**:从"读 localStorage"改为"读 server 响应(latest selections)"
- **BulkLoginBinding 卡片扩展「远程通路」段**:olb- 密钥列表 + `+ 生成密钥` 直接生成,name 可选,token 一次性展示;删除 key 即关闭远程通路
- **rate limit**:60 次/分钟/App,超出 → 429 + `Retry-After` 头
- **Audit log**(零落表):`event=remote_bulk_authorize, tenant_id, app_id, api_token_id_prefix(8位), operator_account_id(API token.created_by → Account.id)`、`items_count, succeeded_count, failed_count, duration_ms, result` — **绝不含 cookies / items 明细 / 完整 token**

**不在范围内:**

- **console v2 端点变更**(`POST /console/api/apps/<app_id>/offline-login-bindings/bulk-authorize` 现有本地通路不动,使用场景仍是"管理员在场"的人工触发)
- **`bulk_authorize` service 函数改动**(决策 7 v2 透统设计已兑现 — 函数签名不动,`account` 由远程 controller 从 `api_token.created_by` 反查)
- **`enabled_remote` 字段的清理**(代码不再读取;字段保留,二期清理,避免在本需求内顺带删 v2 migration)
- **Scope 层权限机制**(api_token_grants 等 — 本需求 1 type = 1 端点;未来第 2 个远程管理端点上线时再压)
- **`allowed_remote_callers` 白名单**(v2 model 预留,本需求不启用)
- **消费侧自动化**(trigger runtime 拿到 401 后**主动回调** — 这是 v4 需求)
- **跨 App 一键**、**cookies 持久化/重放**(红线,cookies 仅在调用栈存活)
- **key 颁发 UI 的"预览 selections"**(颁发 key 时**不**再勾 selections;selections 由独立 ⚙ 设置弹窗维护,key 只是"拿这个 App 当前的 selections 去跑"的凭证)

## 动机

**动机 1(救场 SLA)**:生产环境 cookie 过期 → 业务下游 401 → 运维收到告警 → 人工进 console 点按钮。这段小时/分钟级时延。本需求结束后,这个链路降为秒级(脚本主动检测 401 → 自动调远程一键授权 → 下游重试)。

**动机 2(凭证自治)**:发起方应该**只持有他需要的**凭证(`olb-`),而不是"console 管理员账号"或"App 的所有 Service API 调用权"(`app-`) — 最小授权原则的运维落地。

**动机 3(印证 v2 决策 7 的价值)**:v2 把 `bulk_authorize` 服务函数与传输层解耦 + "enabled_remote"预留,就是为了让本次端点能 0 修改复用;不落实通路本体,v2 的结构性投资不兑现。

## Forms 端 UX 说明

### Console 端

```
agents/<id>/access
└─ BulkLoginBinding 卡片(已存在 v2,本需求扩展)
    ├─ 「⚙ 设置」弹窗 → 编辑行级 selection(写入 server)
    ├─ 「一键授权所有登录态」按钮 → 直接调 remote 端点同形的 console v2 端点(读 server selections)
    └─ 「远程通路」段(新):
        ├─ olb- 密钥列表(name / last_used_at / [删除])
        └─ 「+ 生成密钥」→ 直接生成,name 可选,token 一次性展示
```

### 调用方

调用方拿到 `olb-` token 后,在自己的自动化脚本中按 HTTP 规范构造请求。**不需要理解 JSON body**,**不需要理解 items schema**。两件事:
1. 显式构造 `Cookie: session=...; csrf=...` 的 header(它拷自真实的目标站 session)
2. POST `/v1/login-bindings/manage/bulk-authorize` + `Authorization: Bearer olb-...`

**调用方不需要重复知道 ⚙ 的设置内容**,⚙ 的权威保存在 server,所有调用共享同一份。

## 依赖

| 依赖项 | 状态 | 说明 |
|---|---|---|
| `OfflineLoginBindingService.bulk_authorize` 传输解耦 | **已完成 v2** | 签名已是 `(app, tenant_id, account, cookies, items, session)`,零修改可复用 |
| `app_login_binding_bulk_config` 表现有字段 | **已完成 v2** | v2 加 `default_expires_policy/custom_days/enabled/enabled_remote`;本需求加 `selections: JSONB` |
| `validate_app_token` decorator | **已实现** | 需加 `required_type` 参数 |
| `ApiToken.generate_api_key` 工具 | **已实现** | 加 token prefix `'olb-'` 支持 |
| `RBACPermission.CREDENTIAL_CREATE` | **已实现** | console 颁发复用 |
| api_keys 列表 + share UI 框架 | **已实现** | 类型过滤 / type-select UI 在本需求扩展 |

## 风险(TRD 阶段逐项回表)

| 风险 | 等级 | 缓解 |
|---|---|---|
| olb- token 明文被盗 → 攻击者可重写 App 全部工具的登录态 | **高** | (1) 密钥页面只显示一次关闭后不可回读 (2) `last_used_at` 提供审计 (3) 删除 key 即关闭,App 管理员可随时抹 key (4) 上限 2 逼着运维管理 |
| 调用方把 cookies 误存到自身持久层 | 中 | 协议文档显式标注;cookies 只进 HTTP header,不进 body 明文;log 不落 cookie;响应不回显 |
| 速率失控(looping caller) | 中 | 60 次/分钟/App 常数;超出 429 + `Retry-After`;调用方应做指数退避 |
| Caller 在 Proxy / CDN 后被剥 Cookie header | 中 | 发布运维文档明示"链路必须允许 Cookie header 穿透";运维联调时检查 |
| `api_token.created_by` 的 Account 被删除,历史 key 仍被调 | 低 | 远程 controller 发现 `Account.id` 为 None → 403 `forbidden_operator` |
| v2 `enabled_remote` 字段语义冲突 | 低 | 固定标记"不再被读取,迁移到二期清理";doc 明确告知运维该字段已废弃 |
| key 颁发者离职后 binding 行的 audit anchor 变成"已不存在的用户" | 低 | 可接受 — 这是正确的历史语义;运维可查 log 找当时调用者 |
| Stale selections(v2 决策 8 frozen policy 不更新) | 低 | console ⚙ 弹窗 = 唯一权威编辑入口;读取侧永远最新 |

## 验收标准(粗)

1. 持 `olb-` token 调 `POST /v1/login-bindings/manage/bulk-authorize` + `Cookie` header,响应形状与 console v2 端点一致
2. 同 body 换用 `app-` token(type='app') → 401 `forbidden_token_type`
3. 调用时 `app_login_binding_bulk_config.selections IS NULL` → 404 `bulk_selection_not_found`
4. `Cookie` header 为空 → 400 `invalid_param`
5. items 解析后 selection.selected = false 的行 → 不被执行(从 items 越调跳过)
6. 超出 60 次/分/App → 429 + `Retry-After`
7. Console 「访问点」页 BulkLoginBinding 卡片:
   - ⚙ 弹窗保存后 selections 写入 server,另一台设备立即看到
   - 「远程通路」段可生成 olb- key,token 一次性展示
   - 删除所有 olb- key 后,远程端点调用 → 401
8. binding 行 `account_id` 记为 key 颁发者 Account.id(从 `api_token.created_by` 反查)
9. log 中 `remote_bulk_authorize` 事件有完整字段且无 cookies 泄漏

---

## 后续实施

按 [需求开发 CLAUDE.md](../CLAUDE.md) 规范,接下来:

1. **PRD**(`02-PRD/app-remote-login-binding.md`) — 产品故事 / US-1..US-N / 验收。决策 11 项已在本 ADR 收敛不需要再发酵。
2. **TRD**(`03-TRD/app-remote-login-binding-backend.md` / `-frontend.md`) — controller/service/decorator/migration 详细设计 + 前端 BulkLoginBinding 卡片改造。
3. **接口与数据契约**(`05-接口与数据契约/app-remote-login-binding.md`) — Service API + console 两个 surface 契约化 wire body / error code / rate limit。
4. **任务拆解**(`07-任务拆解与排期/app-remote-login-binding.md`) — 实现任务列表 + 排期。

所有后续文档都必须从自身链接到 [ADR](../10-决策记录/app-remote-login-binding-decisions.md)。
