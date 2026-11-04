# App 远程一键登录态授权 PRD(远程调用通路 v3)

> 状态: 已确认 | 日期: 2026-11-04

## 关联文档

- 需求来源: [app-remote-login-binding](../01-需求池/app-remote-login-binding.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(11 项决策落底,本 PRD 的方案依据)
- 前置需求: [app-bulk-login-binding](./app-bulk-login-binding.md) v2(2026-11-03 已验收,M1-M7 完成;提供了本地一键通路 + `bulk_authorize` 传输解耦)
- 同源领域: [trigger-login-binding](./trigger-login-binding.md)、[service-api-login-binding](./service-api-login-binding.md)
- 信任边界前置: [agent-service-api](./agent-service-api.md)(决策 2: API Key = App 级完全信任边界)
- TRD(待写): [app-remote-login-binding-backend](../03-TRD/app-remote-login-binding-backend.md) / [app-remote-login-binding-frontend](../03-TRD/app-remote-login-binding-frontend.md)
- 接口契约(待写): [app-remote-login-binding](../05-接口与数据契约/app-remote-login-binding.md)

本文档是需求说明,不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

### 1.1 v2 上线后留下的缺口

[app-bulk-login-binding](./app-bulk-login-binding.md) v2(2026-11-03)已经实现了 console 内的"一键授权",并预留了两条远程通路伏笔:

- **`bulk_authorize` 服务函数已传输解耦**(决策 7) — 签名 `(app, tenant_id, account, cookies, items, session)`,不依赖 console session,任何 caller 凭证均可复用。
- **`app_login_binding_bulk_config.enabled_remote` 字段**(决策 9) — 已加到 schema,并放开为 console 可写。

但 v2 **没有**把这两条伏笔连通:

- 没有 Service API 端点吃这次 `bulk_authorize` 调用
- 没有调用方凭证的形态(`olb-` key / `app-` key + scope / 其他)
- 没有运维/调用方约定的 cookies 协议
- 没有 strategy(速率 / 熔断 / 审计)

**v2.2 的补救**(同需求历史)在 console 用 localStorage 把"用户上次选择的行级策略"存起来,主按钮直接按设置执行(ADR 决策 11) — 这解决"console 人每点一次都要重新选"的救场。但 **localStorage 是终端专属** — 远程调用方永远读不到,办不了远程通路。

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
| **Caller**(自动化脚本 / CI / trigger runtime 自动化 hook) | "我要救场,但我不要在浏览器里点" | 凭证颁发一个完事(它是 App 当事人信任别人代码),调用参数最小 |
| **Console 管理员**(App owner / 运维) | "我同意脚本救场,但不动用的权力我要能回收" | 凭证形态像 App 级 email 密钥可以换钥删除;能发布 olb- key 时清楚知道我能授多少 |
| **审计运维**(system ops) | "出事时我要能查" | 授权调用要有结构 log / `last_used_at` 跟踪;cookies 不落任何地方 |

## 2. 目标

### 2.1 V3 交付价值

1. **Caller 救场链路压到秒级**:自动脚本调 `POST /v1/login-bindings/manage/bulk-authorize` + `Authorization: Bearer olb-...` + `Cookie: ...` → 200/404/429 类型的 error code → 看 reason_code 0 重试,业务下游自恢复。
2. **凭证按 App 最小授权**:`olb-` token 只 bind 一个 App + 只能调本端点;其他 `/v1/*` 调用 → 401 `forbidden_token_type`。
3. **凭证生命周期是显式运维动作**:上限 2 把,操作者可在 console 颁发/删除,**没有任何"按一下 toggle"**;想完全关闭远程通路 = 删完所有 key。
4. **行选择与策略的权威收敛到 server**:v2 的 ⚙ 弹窗真正"打开就有上一次的选择,跨设备同步";远程端点都读同一份。
5. **`bulk_authorize` 服务函数零改动** — v2 决策 7 的传输解耦的设计收益兑现,远程端点只在 controller 层组装调用参数。

### 2.2 目标不交付

- 消费侧自动化(trigger runtime 主动感知 401 后自动回调本端点;那是 v4 / 下一立项)。
- Console 本地一键通路的改动(v2 已投产,不在本需求动)。
- Scope 层 grants / 注册表机制(决策 1)。
- `allowed_remote_callers` 白名单(v2 model 已预留字段,本需求不启用)。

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
- **完美 token 只显示一次**,关闭后不可回读;后续只显示 name + mask + `[删除]`

---

**US-2 第一次用远程脚本救场(Caller)**

我的 CI 发现 trigger runtime 一直 401。我调用:

```bash
curl -X POST https://api.dify.jd.com/v1/login-bindings/manage/bulk-authorize \
  -H "Authorization: Bearer olb-${TOKEN}" \
  -H "Cookie: session=${SESSION_FROM_TARGET}; csrf=${CSRF_FROM_TARGET}"
```

不需要 body。200 响应里带 `summary: { total_rows, succeeded, failed, duration_ms }`;对失败的行有 `failed[]` 截图 `(scope, tool, domain, reason_code, message)`。

**验收**:
- 请求不需求 Content-Type / 不需求 body;Authorization + Cookie header 就能调
- `total_rows` = 当前 App 的 `selections` 中 `selected=true` 的行数
- `succeeded[].account_id` 记为 key 颁发者的 `Account.id`
- binding 表的 `effective_expires_at` 重算,跟 console v2 单次之一键有多义

---

**US-3 调用时 selection 为空(Caller)**operator 记不到前面调用脚本时点 ⚙ 弹窗没保存过。我调用时收到:

```json
HTTP 404
{ "code": "bulk_selection_not_found",
  "message": "Bulk selection not configured for this app. Please ask an admin to configure via console." }
```

**验收**:调用前必须有 console 管理员在 ⚙ 弹窗保存过 selections,否则远程端点 instance reject。

---

**US-4 type 不对的 key 调用被拦(Caller)**

我误把 Service API key(`app-`)用于调用远程端点。

```json
HTTP 401
{ "code": "forbidden_token_type", "message": "This token type is not allowed for this endpoint" }
```

**验收**:non-`olb-` token 调用一律 401,B5.6 凭证红线零容忍。

---

**US-5 ⚙ 设置弹窗修改,远程立即同步(Console 管理员 + Caller)**

我刚在 console 把 ⚙ 里的「openweather」改成 30 天,保存。调用方立刻调远程端点,服务端按我新保存的 selections 展开 items,而不是用我之前用过的标签组 cookies 重捕。

**验收**:console PUT selections → 远程端点调用 → 读取/`items` 为 **刚保存** 的状态;两写方不会因为 user 先后不同设备操作有先后顺序差异

---

**US-6 速率限制(Caller)**

我的脚本 write-batch-loop 太 strict,24 秒内调了 61 次。第 61 次:

```json
HTTP 429
{ "code": "rate_limit_exceeded", "message": "Too many requests for this app. Try again later." }
```

Response头 `Retry-After: 60`。

**验收》:每 App 60 次/分常数;超出 → 429 + `Retry-After`;72 分钟后所有 quota 恢复。

---

**US-7 凭证被错错的 token**(Caller)**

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
  api_token_id_prefix=olb-Ab3dF9k2 operator_account_id=u7
  items_count=5 succeeded_count=4 failed_count=1 duration_ms=230
  result=ok
```

**不含** items 细节 / cookies / token 完整值。

**验收》:log 字段一气呵成,无缺失,B5.6 红线合规。

## 5. 范围

**在范围内:**

- **HTTP 请求**:POST `/v1/login-bindings/manage/bulk-authorize`(Service API 命名空间下)
- **Schema 变更**:`api_tokens` 加 `created_by UUID NULL`;`app_login_binding_bulk_config` 加 `selections: JSONB NULL`
- **Console UI**:BulkLoginBinding 卡片扩展「远程通路」段;⚙ 弹窗保存改走 `PUT /console/api/apps/<app_id>/login-binding-bulk-config { selections }`(放弃 v2 的 `enabled_remote` 读写)
- **删除**:v2.2 的 localStorage `settings-store.ts` + BulkAuthorizeButton localStorage 读取流(决策 8)
- **Audit + Ratelimit**:Audit log 事件 + 60 次/分/App 速率限制
- **RBAC**:console 颁发 / Management 入口仍需 `Credential.CREATE`(v2 摆动)

**不在范围内:**

- console v2 的本地一键通路变更(`POST /console/api/apps/<id>/offline-login-bindings/bulk-authorize` body 行为不变)
- v2 `enabled_remote` 字段的迁移 / 清除 / migration(保留,代码不再读)
- Service API 端点的 OpenAPI / SDK / doc site 接线
- 消费侧自动回调(v4)

## 6. 约束与依赖

- 依赖管理怂议见 [ADR 11](../10-决策记录/app-remote-login-binding-decisions.md)(决策 1~11)
- 上游依赖:`api_tokens` / `ApiTokenCache` / `OfflineLoginBindingService` / `app_login_binding_bulk_config` 表,均现有
- 无关接口:不变更 `chat-messages` / `workflows` / `parameters` 等 Service API 公开行为;新增 `/v1/login-bindings/manage/bulk-authorize` **唯一新增**
- 加密 / KEE / unwrap / 过期策略 策略机制:既有

## 7. 非故事

**远程一键 ≠ Console 按钮的超集**:Console 按钮 = 「人糖+server side collection」;远程一键 = 「server side collection only」;它不能解决"调用方的 selection 与 console 的 selection 不一致"的问题,这就是设计 — 它是同一个 selection。

**远程一键不影响 binding 行 owner**:✅ v2 已经绑定 binding 的 account_id 是单行授权用户;v3 远程调用走 key 颁发者(v1)Account.id 作为 account_id,**同样的 audit 标识**。

**远程一键不是"替换 console 一键"**:console 一键仍然在用;远程通路是它的**慢生快拆双轨通路**,同一 selection / 同一后端 service 函数。

## 8. 验收标准(粗)

基于 [ADR 11](../10-决策记录/app-remote-login-binding-decisions.md) 的验收必选项:

- ✅ AC-1: `POST /v1/login-bindings/manage/bulk-authorize` 持 `olb-` key + `Cookie` header 调通;响应形状同 v2 console 端点
- ✅ AC-2: 持 `app-` key 调 → 401 `forbidden_token_type`
- ✅ AC-3: 调用时 `app_login_binding_bulk_config.selections IS NULL` → 404 `bulk_selection_not_found`
- ✅ AC-4: `Cookie` header 为空 → 400 `invalid_param`
- ✅ AC-5: Console ⚙ 弹窗保存 → server `selections` blob 落 JSONB;远程端点 instant 用新状态
- ✅ AC-6: Rate limit 60/分/App → 429 + `Retry-After` 头;v2 console 通路不受影响
- ✅ AC-7: 颁发 key 后,Binding 表上的 account_id 等于 key 颁发者;log 里 `operator_account_id` 一致
- ✅ AC-8: 删除所有 olb- key 后,远程端点调用 → 401
- ✅ AC-9: 整流程无 cookies 落 log / 落 redis / 落 PG / 落任何持久层
- ✅ AC-10: v2.2 `settings-store.ts` 文件已完全删除(localStorage 再无 bulk-login-binding 命名空间)

## 约束与迁移说明

### 9.1 v2 用户的过渡

- ⚙ 弹窗 在 v2.2 已经走的 localStorage → **v3 初始化**时**自动弃用**;用户第一次打开弹窗时警告"现有选择已重置请重保存一次"(T design in TRD/UX)

### 9.2 v2 `enabled_remote` 字段

- **保留字段**,**代码不读**(决策 5);v3 期间完全 walked from(decisions count song)。Release 后 #2 期清理。

### 9.3 上线顺序

1. `api_tokens.created_by` 加列(migration)
2. `app_login_binding_bulk_config.selections: JSONB` 加列(migration)
3. Service API 远程端点 + decorator 加 type 校验
4. Console BulkLoginBinding 卡片扩展("远程通路"段)
5. Console ⚙ 弹窗改造(PUT selections 改走 json)
6. v2.2 settings-store.ts 删除

后续依赖项顺次(server 兼容一读 OR 字符),不会中 in-prod 冲突。
