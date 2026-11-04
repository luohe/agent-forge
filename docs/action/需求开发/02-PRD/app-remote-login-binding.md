# App 远程一键登录态授权 PRD(远程调用通路 v3.5)

> 状态: 已确认 | 日期: 2026-11-05

**v3.5 修订 (2026-11-05,决策 12):** 一键授权改为**按 scope 粒度**——Service API 卡片一个按钮、Trigger 卡片一个按钮;⚙ 设置弹窗与 `app_login_binding_bulk_config.selections` 持久化链路**整体下线**(v3 方案仅存于 git 历史)。本文档已按 v3.5 定稿改写。

## 关联文档

- 需求来源: [app-remote-login-binding](../01-需求池/app-remote-login-binding.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(12 项决策落底,本 PRD 的方案依据;决策 12 为 v3.5 方向调整)
- 前置需求: [app-bulk-login-binding](./app-bulk-login-binding.md) v2(2026-11-03 已验收,M1-M7 完成;提供了本地一键通路 + `bulk_authorize` 传输解耦)
- 同源领域: [trigger-login-binding](./trigger-login-binding.md)、[service-api-login-binding](./service-api-login-binding.md)
- 信任边界前置: [agent-service-api](./agent-service-api.md)(决策 2: API Key = App 级完全信任边界)
- TRD: [app-remote-login-binding-backend](../03-TRD/app-remote-login-binding-backend.md) / [app-remote-login-binding-frontend](../03-TRD/app-remote-login-binding-frontend.md)
- 接口契约(待写): [app-remote-login-binding](../05-接口与数据契约/app-remote-login-binding.md)

本文档是需求说明,不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

### 1.1 v2 上线后留下的缺口

[app-bulk-login-binding](./app-bulk-login-binding.md) v2(2026-11-03)已经实现了 console 内的"一键授权",并预留了**`bulk_authorize` 服务函数传输解耦**(v2 决策 7)— 签名 `(app, tenant_id, account, cookies, items, session)`,不依赖 console session,任何 caller 凭证均可复用。

但 v2 **没有**把这条伏笔连通:

- 没有 Service API 端点吃这次 `bulk_authorize` 调用
- 没有调用方凭证的形态(`olb-` key / `app-` key + scope / 其他)
- 没有运维/调用方约定的 cookies 协议
- 没有 strategy(速率 / 熔断 / 审计)

**v2.2 的补救**(同需求历史)在 console 用 localStorage 把"用户上次选择的行级策略"存起来,主按钮直接按设置执行(v2 ADR 决策 11) — 这解决"console 人每点一次都要重新选"的救场。但 **localStorage 是终端专属** — 远程调用方永远读不到,办不了远程通路。

**v3 曾试图**用"⚙ 设置弹窗 + server 端 selections 持久化"替换 localStorage,实现后发现用户在操作现场(两个卡片的授权入口不同职责)无法直观判断按钮的授权范围,且需要维护一张只为一个按钮服务的表。v3.5(决策 12)把选择收敛为**scope 本身**:按钮挂在操作对象上,无设置、无持久化配置。

### 1.2 实际的运维痛点

在 v2 当前形态下,典型日常 Runbook:

```
trigger runtime 调用 → 401(登录态过期)
   ↓
运维收到告警
   ↓
运维登录 console
   ↓
在 agents/<id>/access 页找到「一键授权所有登录态」
   ↓
点按钮(如果有 v2.2 已存的行选择策略,直接跑;否则要开 ⚙ 弹窗重选)
   ↓
cookies 来自运维自己浏览器,跟真实业务来源同
```

**问题**:这条链路是**分钟级**且依赖运维在岗。任何一次"high-traffic trigger 一直失败,但操作员没及时接线"都会变成**业务下游下游外调全挂**。"自动 renew 不该依赖人工"是远程调用方的刚需。

### 1.3 用户故事的主演演者

| 角色 | 心智 | 关键诉求 |
|---|---|---|
| **Caller**(自动化脚本 / CI / trigger runtime 自动化 hook) | "我要救场,但我不要在浏览器里点" | 凭证颁发一个完事(它是 App 当事人信任别人代码),调用参数最小;按功能段(service_api / trigger)分别触发 |
| **Console 管理员**(App owner / 运维) | "我同意脚本救场,但不动用的权力我要能回收" | 凭证形态像 App 级 email 密钥可以换钥删除;能发布 olb- key 时清楚知道我能授多少 |
| **审计运维**(system ops) | "出事时我要能查" | 授权调用要有结构 log / `last_used_at` 跟踪;cookies 不落任何地方 |

## 2. 目标

### 2.1 V3.5 交付价值

1. **Caller 救场链路压到秒级**:自动脚本调 `POST /v1/login-bindings/manage/{service-api|triggers}/bulk-authorize` + `Authorization: Bearer olb-...` + `Cookie: ...` → 200/400/401/403/429 → 看 reason_code 0 重试,业务下游自恢复。
2. **凭证按 App 最小授权**:`olb-` token 只 bind 一个 App + 只能调本组端点;其他 `/v1/*` 调用 → 401 `forbidden_token_type`。
3. **凭证生命周期是显式运维动作**:上限 2 把,操作者可在 console 颁发/删除,**没有任何"按一下 toggle"**;想完全关闭远程通路 = 删完所有 key。
4. **授权语义零配置(决策 12)**:scope 即选择;行策略 = 有 binding 沿用其 `user_expires_policy/custom_days`,无 binding 走 `follow_cookie`;console 与远程两点读同一条展开路径,**先验语义一致**。
5. **`bulk_authorize` 服务函数零改动** — v2 决策 7 的传输解耦的设计收益兑现,远程端点只在 controller 层组装调用参数。

### 2.2 目标不交付

- 消费侧自动化(trigger runtime 主动感知 401 后自动回调本端点;那是 v4 / 下一立项)。
- 单行授权的修改 / 撤销 UI(v2 已投产,不在本需求动)。
- Scope 层 grants / 注册表机制(决策 1)。
- 行级策略的人工定制(v3.5 取消了 ⚙ 弹窗;如需恢复为独立需求立项)。

## 3. 三个不变价值(继承自 v2)

- **不改 `offline_login_bindings` 特权 / KEE / capture / recapture 链路**:决策路径与日志不发生变化,行为与单行授权同语义。
- **每行独立撤销、独立 account_id、独立过期策略**:决策 1 v2 不变,binding 表字段不动。
- **B5.6 凭证红线**:cookies 只在调用栈存活,不落 log / 不落 body / 不落持久层 / 不落 redis;response 不含 cookie 明文。

## 4. 用户故事

**US-1 首次为 App 颁发远程密钥(Console 管理员)**

我是 App 持有人,在 `agents/<id>/access` 页的「远程通路」段看到我还没有任何 olb- key。我点 `+ 生成密钥`(可选输入 name 作人工标识,留空由后端自动命名) → 后端立即返回完整 token(一次性显示) → 我复制保存到 secrets manager。

**验收**:
- POST `/console/api/apps/<app_id>/api-keys { type: 'offline_login_binding', name?: string }` → 201,响应含完整 token `olb-<24 random chars>`
- 同 App 最多发 2 把;超出 400 `max_keys_exceeded`
- LocalStorage 不参与这里流程(key 的生命周期全在 server)
- **完整 token 只显示一次**,关闭后不可回读;后续只显示 name + mask + `[删除]`

---

**US-2 第一次用远程脚本救场(Caller)**

我的 CI 发现 trigger runtime 一直 401。我调用:

```bash
curl -X POST https://api.dify.jd.com/v1/login-bindings/manage/triggers/bulk-authorize \
  -H "Authorization: Bearer olb-${TOKEN}" \
  -H "Cookie: session=${SESSION_FROM_TARGET}; csrf=${CSRF_FROM_TARGET}"
```

Service API 段同名:`POST /v1/login-bindings/manage/service-api/bulk-authorize`。请求不需要 body。200 响应里带 `summary: { total_rows, succeeded, failed, duration_ms }`;对失败的行有 `failed[]` 截图 `(scope, tool, domain, reason_code, message)`。

**验收**:
- 请求不需要 Content-Type / 不需要 body;Authorization + Cookie header 就能调
- `total_rows` = 指定 scope 下当前全部 eligibility 行数(决策 12:scope 即选择)
- `succeeded[].account_id` 记为 key 颁发者的 `Account.id`
- binding 表中已有行的策略沿用;新行策略走 `follow_cookie`
- binding 表的 `effective_expires_at` 重算,与单行授权的语义一致

---

**US-3 scope 下无可授权行(Caller)**

我调了 `.../service-api/bulk-authorize`,但这个 App 的 Service API 段没有任何 `x-login-*` 声明的工具。我收到:

```json
HTTP 400
{ "code": "invalid_param",
  "message": "no eligible rows for scope=service_api" }
```

**验收**:scope 空展开 → 400 `invalid_param`(console 两个端点与远程两个端点一致;v3 的 404 `bulk_selection_not_found` 已下线)。

---

**US-4 type 不对的 key 调用被拦(Caller)**

我误把 Service API key(`app-`)用于调用远程端点。

```json
HTTP 401
{ "code": "forbidden_token_type", "message": "This token type is not allowed for this endpoint" }
```

**验收**:non-`olb-` token 调用一律 401,B5.6 凭证红线零容忍。

---

**US-5 Console 两个操作入口各点一键授权(Console 管理员)**

我在 `agents/<id>/access` 页:Service API 卡片有「一键授权登录态」按钮,Trigger 卡片有独立的「一键授权登录态」按钮。点哪个就授哪个 scope 当前全部 eligibility 行;行策略 = 已授权行沿用旧策略,新行 `follow_cookie`。没有设置弹窗,不需要先保存什么。

**验收**:console 与远程两条入口按 scope 授权的效果完全一致(共享同一展开模块);console `GET/PUT login-binding-bulk-config` 端点不存在。

---

**US-6 速率限制(Caller)**

我的脚本 write-batch-loop 太 strict,24 秒内调了 61 次。第 61 次:

```json
HTTP 429
{ "code": "rate_limit_exceeded", "message": "Too many requests for this app. Try again later." }
```

Response 头 `Retry-After: 60`。

**验收**:每 App 60 次/分常数;超出 → 429 + `Retry-After`;60 秒后滑窗恢复。

---

**US-7 凭证被删除的 token(Caller)**

operator 删除了一把 olb- key 后再调用。

```json
HTTP 401
{ "code": "forbidden_token_type",
  "message": "This token is no longer valid" }
```

**验收**:删完 key = 远程通路 close 完成;**立即生效**(ApiToken cache 已 invalid)。

---

**US-8 审计追踪(运维)**

我在 backend log 能看到:

```
INFO [bulk-authorize] event=remote_bulk_authorize tenant_id=t1 app_id=a1
  scope_type=trigger api_token_id_prefix=olb-Ab3dF9k2 operator_account_id=u7
  items_count=5 succeeded_count=4 failed_count=1 duration_ms=230
  result=ok
```

**不含** items 细节 / cookies / token 完整值。

**验收**:log 字段一气呵成,无缺失,B5.6 红线合规。

## 5. 范围

**在范围内:**

- **HTTP 请求**(4 个,均无 body):
  - `POST /v1/login-bindings/manage/service-api/bulk-authorize`
  - `POST /v1/login-bindings/manage/triggers/bulk-authorize`
  - `POST /console/api/apps/<app_id>/offline-login-bindings/bulk-authorize/service-api`
  - `POST /console/api/apps/<app_id>/offline-login-bindings/bulk-authorize/triggers`
- **Schema 变更**:`api_tokens` 加 `created_by UUID NULL` + `name VARCHAR(255) NULL`;`type` 列宽 16→32。**不存在** `app_login_binding_bulk_config` 表(v3 中间态已撤销,决策 12)
- **Console UI**:Service API 卡片与 Trigger 卡片各加一键授权按钮 + 「远程通路」段(olb- key 颁发/删除);删除 v2「一键授权所有登录态」聚合卡的 ⚙ 设置弹窗
- **删除**:v2.2 的 localStorage `settings-store.ts` + `bulk-authorize-modal.tsx`(决策 8/12);console `GET/PUT .../login-binding-bulk-config` 端点整组下线
- **Audit + Ratelimit**:Audit log 事件(含 `scope_type`)+ 60 次/分/App 速率限制
- **RBAC**:console 颁发 / Management 入口仍走既有 `Credential` 权限(v2 沉淀)

**不在范围内:**

- v2 单行授权 / 撤销 UI 的行为变更
- Service API 端点的 OpenAPI / SDK / doc site 接线
- 消费侧自动回调(v4)
- ⚙ 设置弹窗 / 行级策略定制的回归(决策 12 明确不做)

## 6. 约束与依赖

- 决策依据见 [ADR](../10-决策记录/app-remote-login-binding-decisions.md)(决策 1~12)
- 上游依赖:`api_tokens` / `ApiTokenCache` / `OfflineLoginBindingService`,均现有
- 无关接口:不变更 `chat-messages` / `workflows` / `parameters` 等 Service API 公开行为;`/v1/login-bindings/manage/*` 为唯一新增
- 加密 / KEE / unwrap / 过期策略 策略机制:既有

## 7. 非故事

**远程一键 ≠ Console 按钮的超集**:console 两个按钮与远程两个端点在**同一个 scope 展开路径**上是一对一对应,不存在两份配置相互漂移的可能 — 因为根本没有配置。

**远程一键不影响 binding 行 owner**:✅ v2 已经绑定 binding 的 account_id 是单行授权用户;v3.5 远程调用走 key 颁发者 Account.id 作为 account_id,**同样的 audit 标识**。

**一键授权 ≠ 策略定制**:每次点按钮 = 对某 scope 当前 eligibility 的**重捕获**;已有 binding 的策略被沿用,新行走 `follow_cookie`。行级需要 30 天之类定制的诉求,走单行授权通道。

## 8. 验收标准(粗)

基于 [ADR](../10-决策记录/app-remote-login-binding-decisions.md) 的验收必选项:

- ✅ AC-1: `POST /v1/login-bindings/manage/{service-api|triggers}/bulk-authorize` 持 `olb-` key + `Cookie` header 调通;200 聚合响应
- ✅ AC-2: 持 `app-` key 调 → 401 `forbidden_token_type`
- ✅ AC-3: scope 空展开 → 400 `invalid_param`(console 与远程一致)
- ✅ AC-4: `Cookie` header 为空 → 400 `invalid_param`
- ✅ AC-5: Console 两个按钮 → 后端按 scope 展开;已有 binding 行沿用原策略、新行 `follow_cookie`;调用结果与远程端点同 scope 一致
- ✅ AC-6: Rate limit 60/分/App → 429 + `Retry-After` 头;v2 单行通路不受影响
- ✅ AC-7: 颁发 key 后,Binding 表上的 account_id 等于 key 颁发者;log 里 `operator_account_id` 一致
- ✅ AC-8: 删除所有 olb- key 后,远程端点调用 → 401
- ✅ AC-9: 整流程无 cookies 落 log / 落 redis / 落 PG / 落任何持久层
- ✅ AC-10: v2.2 `settings-store.ts` + `bulk-authorize-modal.tsx` 已完全删除;console `/login-binding-bulk-config` GET/PUT 端点不存在

## 9. 约束与迁移说明

### 9.1 v2 用户的过渡

- ⚙ 弹窗 + localStorage `settings-store.ts` 在 v3.5 中**整体删除**,无 UI 残留;localStorage 旧值由浏览器老化机制自然消亡,不需要清理代码
- v2「一键授权所有登录态」聚合卡由两张卡片内的独立按钮替代;行级管理仍走既有单行弹窗

### 9.2 v3 中间态的清理

- v3 曾建 `app_login_binding_bulk_config` 表与 `login_binding_bulk_config.py` 端点 + selections 持久化链路 — 因未推送到任何远端,**直接全量删除文件**(migration 文件、model、service、测试),不在线上产生 create-then-drop 噪声
- 本地 MySQL 已应用过中间 migration 的库,需手工 `UPDATE alembic_version` + `DROP TABLE`(见 backend TRD §3.2.2)

### 9.3 上线顺序

1. `api_tokens.created_by + name` 加列 + `type` 列宽扩充(migration `20261105olbkey`)
2. 远程按 scope 端点 + rate limit + audit
3. Console 按 scope 端点(与远程共 service)
4. 前端两卡片按钮 + 远程 key 段 + 删除 ⚙ 弹窗 / settings-store

后续依赖项顺次(server 逐步兼容),不会中 in-prod 冲突。
