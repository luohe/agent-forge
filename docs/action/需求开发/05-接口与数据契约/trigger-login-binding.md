# 触发器登录态绑定 — 接口与数据契约

> 状态: 已确认 | 日期: 2026-10-25
>
> **P5 决策修订**:
> 1. `user_expires_policy` 取值已下线 `max_cap`,只剩 `follow_cookie` / `custom_days`
>    （数学上 `max_cap ≡ follow_cookie`,三层 min 里 `user_computed = now + TTL_CAP`
>    与 `cap_floor = now + TTL_CAP` 相同,min 后无差别）。所有 endpoint 的 enum / Pydantic Literal 已收敛。
> 2. forward 授权拿不到 JWT exp 也无 `default_ttl_seconds` 时,`_resolve_item_expires_at_from_value`
>    兜底从 `now + 3600` 改为 `now + TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`(与 max_cap 下线后的
>    follow_cookie 唯一兜底语义对齐)。
> 3. `preview_cookie_natural_lifetime` 与写库路径解耦:拿不到 JWT 也无 default 时返回 `None`,
>    让前端走 forwardLifetimeUnknown 分支,而不是把平台上限伪造成自然寿命。
> 4. `preview` exchange 分支新增响应字段 `cookie_is_session: bool`:当所有捕获 cookie
>    都缺 `expires_at`(session cookie)时为 `true`,同时 `cookie_natural_ttl_seconds` /
>    `cookie_natural_expires_at` 置 `None`,前端据此禁用 follow_cookie 选项。
> 5. `_was_capped` 的 `max_cap` 分支已删,函数末尾默认 `return False`。
>
> **2026-11-06 修订(breaking-but-scoped)**:上表第 4 条的 `cookie_is_session` 字段**已删除**。
> 捕获层对无 Expires 的 session cookie 恒兜底 `now+3600`(单行链路 `default_ttl_seconds` 恒 0),
> 该判定在 service 层恒为 `False`,前端禁用分支从不触发——死字段。响应示例/字段表已同步删。
> 消费者范围已收敛(新旧两套授权弹窗 + 单测同步删除)。
>
> **2026-11-06 二次修订(缺陷修复 [login-binding-single-path-exchange-ttl-floor](../11-系统缺陷/login-binding-single-path-exchange-ttl-floor.md))**:
> 单行链路 1h 兜底定格已消除——exchange preview **不再兜底**,session cookie 以原始项
> (`expires_at=0`)暂存,`cookie_natural_*` 全 session 时返回 `null`;confirm 按选定
> `user_expires_policy` 兜底写库(`follow_cookie` → 1 天;`custom_days=N` → N 天,对齐 bulk
> `_exchange_session_fallback_ttl`,真实 Expires 仍优先)。`natural=null` 统一禁用
> follow_cookie(forward/exchange 同信号);API 层绕过 UI 直发 follow_cookie 时宽松兜底 1 天。

## 关联文档

- 需求来源: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 参照（Console RESTful 范式）: [api/controllers/API_SCHEMA_GUIDE.md](../../../api/controllers/API_SCHEMA_GUIDE.md)（长期协议规范以它为准）

本文档记录本需求**新增 Console surface** 的 wire 契约与内部 Redis / PG 数据契约。实现前以代码和测试为准。

---

## 1. 协议面与路径前缀

| 项 | 值 |
|---|---|
| **协议面** | `console`（管理后台） |
| **路径前缀** | `/console/api` |
| **owner** | `api/controllers/console/app/trigger_login_bindings.py` |
| **跨 surface** | **无**——`web` / `service` / `openapi-v1` **不暴露** |
| **内部契约** | Redis 键（`run_binding` / `login_state` 临时键，决策 3）+ PG 表（`trigger_login_bindings`, TRD §1） |

**理由**：
- 触发器登录态绑定属于"租户内管理后台配置类操作"，不暴露给外部 Service API 或 web 端，避免攻击面
- Redis 键模型与 login-state-forward 在 user 段上做出隔离（决策 7):`run_binding` 共用，`login_state` 顶级前缀复用，触发器态通过 user 段写成 `trigger:{trigger_id}` 与 web 真实用户 UUID 天然隔离；reader 通过 `run_binding.value.source == "trigger_login_binding"` 字段路由（最小加法）

---

## 2. 当前契约基线

### 已实现事实（可复用，不改）

- `console_ns` 蓝图：现有注册位置 `api/controllers/console/__init__.py` 和 `api/controllers/console/app/__init__.py`，通过 `@console_ns.route` 挂载
- Console 鉴权范式：`@login_required` + `@rbac_permission_required(scope, permission, resource_required=...)`；权限 key 已落：`RBACPermission.CREDENTIAL_USE / CREDENTIAL_CREATE / CREDENTIAL_MANAGE`（[api/core/rbac/entities.py:76-78](../../../api/core/rbac/entities.py)）
- 请求响应 Schema Pydantic 化：`api/controllers/console/__init__.py` 顶部的 `_console_ns_models_registry`，通过 `console_ns.models[Model.__name__]` 引用
- 标准错误或返回结构：`{code, message, status}`，与 LoginForwardError 共用 return 形态（参照 [api/controllers/API_SCHEMA_GUIDE.md](../../../api/controllers/API_SCHEMA_GUIDE.md) 错误契约节）
- Redis 键模型 `run_binding:{tenant}:{session}` / `login_state:{tenant}:{user}:{registered_domain}`：见 [当前登录转发出站 — 接口与数据契约](./login-state-forward.md) §4.1/4.2
- OpenAPI schema 里的 `x-login-forward` / `x-login-exchange` 声明： [login_forward.py](../../../api/core/tools/utils/login_forward.py) `parse_login_forward` 已能完整提取声明

### 目标设计（本需求交付）

#### 新增 Console endpoint × 8

| Method | Path | 说明 |
|---|---|---|
| GET | `/apps/{app_id}/triggers/{trigger_id}/login-binding-eligibility` | **授权资格列表**（derived view; FR-3） |
| GET | `/apps/{app_id}/triggers/{trigger_id}/login-bindings` | 按 trigger 列出所有绑定 |
| GET | `/apps/{app_id}/trigger-login-bindings/{binding_id}` | 绑定详情 |
| POST | `/apps/{app_id}/triggers/{trigger_id}/login-bindings` | 创建（按 `declaration_type` 分流到 forward / exchange） |
| POST | `/apps/{app_id}/trigger-login-bindings/{binding_id}/recapture` | 重捕获（重新授权） |
| PATCH | `/apps/{app_id}/trigger-login-bindings/{binding_id}` | 调整过期策略 |
| POST | `/apps/{app_id}/trigger-login-bindings/{binding_id}/revoke` | 主动撤销 |
| DELETE | `/apps/{app_id}/trigger-login-bindings/{binding_id}` | 软删除（语义同 revoke） |

#### 新增数据类型

Pydantic schemas（写入 `_console_ns_models_registry`）：

```
TriggerLoginBindingEntity            — 详情/列表公用响应实体
TriggerLoginBindingListResponse      — 列表响应 envelope
TriggerLoginBindingEligibilityRow    — 资格列表行(derived view 元素)
TriggerLoginBindingEligibilityListResponse — 资格列表响应 envelope
TriggerLoginBindingCreatePayload     — POST body
TriggerLoginBindingRecapturePayload  — recapture POST body
TriggerLoginBindingUpdatePayload     — PATCH body
```

### 兼容保留项（不改）

- **不修改** 既有 `/apps/{app_id}/triggers` 及其下 schedule/webhook/plugin 三个子路径
- **不修改** login-state-forward 的入口与回放链路任何字段（其契约见 [login-state-forward.md](./login-state-forward.md)）
- **不修改** `trigger_subscriptions` 相关 `/console/api/workspaces/current/trigger-provider/*` 面（plugin OAuth 订阅管理是另一条线）

---

## 3. 认证与租户边界

### 认证主体

- 认证主体：`Account`（通过 `@login_required`）
- tenant 来源：从 `@login_required` 填充的 `current_user.current_tenant_id` 读取，**不信任任何 header/body 传值**
- app_id 校验：path 参数 `app_id` 用于定位 App，同时校验 `App.tenant_id == current_user.current_tenant_id`，不一致 → `404`（不区分"不存在"和"不属于你"——资源隐藏语义）

### RBAC 权限点

| Endpoint | 要求的权限点 | 备注 |
|---|---|---|
| GET eligibility / GET list / GET detail | `CREDENTIAL_USE` | 视 deserialize 阶段为"用" |
| POST create / POST recapture | `CREDENTIAL_CREATE` | |
| PATCH update | `CREDENTIAL_CREATE` | 修改等价于重新配置，走 create 档 |
| POST revoke / DELETE | `CREDENTIAL_MANAGE` | 撤销与删除是特权操作 |

### 资源隐藏语义

- `binding_id` / `trigger_id` / `app_id` 在 path 里传入时，后端**必须**校验其 tenant_id 隶属当前租户的上下文；否则返 `404`（不返 `403`，防字典探测）
- 配置者退出或账号 INACTIVE 后其名下 binding 仍存在（状态机 `expired`），但**只有配置者本人或租户 OWNER**能看到详情；其他成员只能看到「binding 存在但不可用」的占位

### 数据边界（字段级）

- **绝不在响应里返回**：
  - `wrapped_capture`（明文的 AES-GCM 封套）
  - 当前浏览器请求头中带到的 cookie 明文（仅在 `capture_forward` 流程的入栈期间存在，出栈后不落任何地方，包括响应体）
  - 目标站响应里的 Set-Cookie / token 明文
- **暴露打码字段**：
  - `credential_hint`：仅展示 capture 第一条 cookie 的 name + value 前 3 位 + 后 3 位（`tho***f5n`），前端已在多个地方使用同款打码约定
  - `item_expires_at`, `effective_expires_at`（epoch 秒整数）
  - `capture_source`: `forward` / `exchange`

---

## 4. 请求契约

### 4.1 通用约定

| 项 | 约定 |
|---|---|
| Body 格式 | `application/json` |
| 未知字段 | Pydantic v2 `model_config = ConfigDict(extra='forbid')`，未知字段 → `400 invalid_input` |
| Path UUID 格式 | `<uuid:app_id>` / `<uuid:trigger_id>` / `<uuid:binding_id>`（Flask 内置 UUID converter，非法 → `404`） |
| Header 需求 | `Authorization: Bearer <console_access_token>`；不需要 CSRF（console surface 走 bearer 不走 cookie）。**forward 类型在授权时还会额外读 `Cookie:` 请求头**（见 §4.3) |
| Size 限制 | request body ≤ 10 KiB |

**授权流程形态（自本需求 P5 起）**:新建授权改走 `preview` → `confirm` 两步（§4.3.0.1 / §4.3.0.2），前端 dialog 打开时立即调用 `preview` 拿到真实 cookie 自然寿命，用户据此选过期策略，再 `confirm` 一次性落 PG。旧 `POST /login-bindings` 单步创建路径（§4.3）**保留**以维持旧消费者兼容，不返回 410。

### 4.2 `GET /apps/{app_id}/triggers/{trigger_id}/login-binding-eligibility`（资格列表)

**Query 参数**：无。

**响应**（`200`,`TriggerLoginBindingEligibilityListResponse`):

```json
{
  "data": [
    {
      "tool_id": "open_api_jdd_pet_delivery",
      "tool_title": "达达业务开放平台",
      "tool_index": 2,
      "registered_domain": "example.com",
      "declaration_type": "forward",
      "cookie_name": "thor",
      "current_binding": {
        "id": "b6b6a1f3-...",
        "tenant_id": "...",
        "app_id": "...",
        "trigger_id": "...",
        "account_id": "...",
        "account_name": "张三",
        "account_email": null,
        "registered_domain": "example.com",
        "capture_source": "forward",
        "credential_hint": "tho***xyz",
        "item_expires_at": 1730000000,
        "user_expires_policy": "follow_cookie",
        "custom_days": null,
        "effective_expires_at": 1730000000,
        "actual_cookie_ttl_seconds": 604799,
        "was_capped": false,
        "status": "active",
        "revoked_at": null,
        "revoked_reason": null,
        "last_used_at": null,
        "created_at": "2026-10-25T08:00:00Z",
        "updated_at": "2026-10-25T08:00:00Z"
      }
    },
    {
      "tool_id": "open_api_other_tool",
      "tool_title": "达达其他工具",
      "tool_index": 0,
      "registered_domain": "api.example.com",
      "declaration_type": "exchange",
      "cookie_name": null,
      "current_binding": null
    }
  ],
  "total": 2
}
```

**规则**:
- 每一行 = 一个 `(tool, registered_domain)` 授权资格；同一 trigger 同一 domain **只出现一行**（域粒度去重，取该 trigger 工具集中第一个声明该 domain 的工具）
- `current_binding == null` 表示未绑定；前端只渲染「+ 授权」
- `current_binding != null` 时按 status + effective_expires_at 渲染 badge
- 后端在拼接时**校验** `current_binding.status == "active"` 且 `effective_expires_at <= now` → 响应里把 status 字段强制改为 `"expired"`(**不回写 DB**，契约见 TRD §8 第"读路径不写"原则）
- Binding 实体在两步授权（§4.3.0）后**新增两个 returned 字段**:
  - `actual_cookie_ttl_seconds: int | null` = `item_expires_at - created_at`(epoch 秒，cookie 的实际自然寿命，决策 4 UX 透明化）
  - `was_capped: bool` = 三层 min 后的 `effective_expires_at < user_requested_expires_at` (`user_requested` 由 `user_expires_policy` + `custom_days` 推出；`follow_cookie` 永远为 `false`)

**错误**：

| Code | 场景 |
|---|---|
| `401 unauthorized` | 未登录或 token 失效 |
| `403 forbidden` | RBAC 未授权 |
| `404 not_found` | app_id / trigger_id 不存在或非本人 tenant |
| `500 schema_unreadable` | 工具 schema 解析失败但至少一个 schema 成功 → 返回部分行；全部失败 → 500 |

### 4.3.0 两步授权入口（preview → confirm，本需求现行推荐）

> 注：`POST /login-bindings` 旧路径仍保留（向后兼容，老前端/老测试可用）；新前端走 `preview` → `confirm` 两步流程。

#### 4.3.0.1 `POST /apps/{app_id}/triggers/{trigger_id}/login-bindings/preview`

第一步授权 — 立即跑真正的 capture：forward 从请求头 `Cookie:` 取声明的 cookie，exchange 调目标站（决策 5.5 双轨保留）。**不写 PG**，把捕获 items 用一次性 `preview_token` 短 TTL 暂存 Redis（5 分钟，决策 8）。响应里返回真实 cookie 自然寿命，让前端据此渲染 expires-policy warnings（决策 4 UX 透明化）。

**Request body** (`TriggerLoginBindingPreviewPayload`):

```json
{
  "tool_id": "open_api_jdd_pet_delivery",
  "declaration_type": "forward",
  "registered_domain": "example.com"
}
```

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `tool_id` | string | 必填 | 服务端据此定位工具 schema 与 declaration |
| `declaration_type` | enum | 必填 | `forward` / `exchange` |
| `registered_domain` | string | 必填 | PSL 注册域格式 |

**响应**（`200`,`TriggerLoginBindingPreviewResponse`):

```json
{
  "preview_token": "uSvJ4WvD2bE0i8...",
  "capture_source": "forward",
  "registered_domain": "example.com",
  "cookie_natural_ttl_seconds": 604800,
  "cookie_natural_expires_at": 1899999999,
  "items_summary": [{ "kind": "cookie", "name": "thor" }]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `preview_token` | string | 一次性 32 字节 urlsafe token；5 min 后过期；confirm 一次性消费 |
| `capture_source` | enum | `forward` / `exchange`（与请求 `declaration_type` 一致） |
| `registered_domain` | string | 回显 |
| `cookie_natural_ttl_seconds` | int \| null | exchange: 捕获项含真实 Expires 时取 `max(items[*].expires_at) - now`,全为 session cookie(无 Expires)时为 `null`(2026-11-06 缺陷修复起,不再以 1h 兜底值定格)；forward: 浏览器 cookie 为合法 JWT 时取 `exp - now`，否则为 `null`（均走 forwardLifetimeUnknown 分支） |
| `cookie_natural_expires_at` | int \| null | exchange: 含真实 Expires 时取 `max(items[*].expires_at)` epoch 秒,全 session 时为 `null`；forward: 可解析 JWT exp 时为 `exp`，否则为 `null` |
| `items_summary` | list | 脱敏后的捕获摘要 `[{"kind", "name"}]`；**绝不**携带 value |

**错误**: 同 §4.3 错误表（400 missing_cookie / 400 invalid_input / 401 unauthorized / 403 forbidden / 404 not_found / 409 already_exists / 500 provider_invoke_error)。

#### 4.3.0.2 `POST /apps/{app_id}/triggers/{trigger_id}/login-bindings/confirm`

第二步授权 — 一次性消费 `preview_token`,落 PG。三层 min 算 `effective_expires_at`（决策 4 三层 min 不动：capture 落 PG 时仍 `min(item, user, TTL_CAP)`)。

**exchange session cookie 兜底(2026-11-06 缺陷修复)**:preview 暂存的捕获项若含 `expires_at=0`(目标站未返回 Expires/Max-Age 的 session cookie),confirm 先按选定 `user_expires_policy` 兜底重写再落库——`follow_cookie` → 1 天,`custom_days=N` → N 天(与 bulk `_exchange_session_fallback_ttl` 同一函数);含真实 Expires 的项不受影响,优先级 1 不变。UI 上 `natural=null` 时 follow_cookie 已禁用,此兜底是 API 层的宽松兼容(不新增错误码)。

**Request body** (`TriggerLoginBindingConfirmPayload`):

```json
{
  "preview_token": "uSvJ4WvD2bE0i8...",
  "user_expires_policy": "custom_days",
  "custom_days": 7
}
```

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `preview_token` | string | 必填 | preview 端点返回的一次性 token |
| `user_expires_policy` | enum | 必填 | `follow_cookie` / `custom_days`(`max_cap` 已下线，见下方说明） |
| `custom_days` | int \| null | 条件必填 | 同 §4.3 创建 |

**响应**（`200`,`TriggerLoginBindingEntity`):字段同 §4.2 行的 `current_binding`,**额外** 包含 `actual_cookie_ttl_seconds` 和 `was_capped`（见 §4.4 Binding 实体）。

**错误**:

| Code | 场景 |
|---|---|
| `400 invalid_input` | schema 非法；`preview_token` 无效 / 已过期（5 min)/ 已被消费（一次性语义） |
| `409 already_exists` | 同一 `(trigger, domain)` 已有 active binding（决策 5.6 唯一索引兜底） |
| 其他 | 同 §4.3 错误表 |

### 4.3 `POST /apps/{app_id}/triggers/{trigger_id}/login-bindings`（创建 + 首次捕获）

> 向后兼容路径，新前端请走两步授权（§4.3.0.1 / §4.3.0.2）。

**Request body** (`TriggerLoginBindingCreatePayload`):

```json
{
  "registered_domain": "example.com",
  "tool_id": "open_api_jdd_pet_delivery",
  "declaration_type": "forward",
  "user_expires_policy": "follow_cookie",
  "custom_days": null
}
```

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `registered_domain` | string | 必填 | PSL 注册域格式（`example.com` / `sub.example.co.uk`）；**必须**是该 trigger 关联工具的 `x-login-*` 声明里出现的域 |
| `tool_id` | string | 必填 | 服务端据此定位工具 schema 与 declaration；与 `registered_domain` 联合校验 |
| `declaration_type` | enum | 必填 | `forward` / `exchange`；服务端据此走 `capture_forward` 或 `capture_exchange` 分支 |
| `user_expires_policy` | enum | 必填 | `follow_cookie` / `custom_days` 二选一（`max_cap` 已下线，见下方说明） |
| `custom_days` | int \| null | 条件必填 | 当 `user_expires_policy == "custom_days"` 时必填，范围 `[1, 90]`；其他模式时**必须**为 `null` |

**关键差异**(forward / exchange):

- **`declaration_type == "forward"`**:
  - 后端从**当前 console 请求头**的 `Cookie:` 中按该工具的 `x-login-forward.cookie_name` 找出指定 cookie
  - 计算 `item_expires_at`: 优先 cookie 内置 TTL (`Expires / Max-Age`) → `_try_jwt_exp(value)` → `default_ttl_seconds` → 兜底 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`(P5 起从 3600s 改为平台上限）
  - 直接 `capture_source="forward"` 落库；**不调目标站**
  - 响应延迟 < 100ms

- **`declaration_type == "exchange"`**:
  - 后端构造 `LoginForwardContext`（决策 5.5 重构后）,userToken 来自系统侧既有凭证源
  - 调用 `perform_login_exchange(ctx, sink=write_captures_to_trigger_binding)`
  - 最长 30s 目标站调用 + 落库
  - `capture_source="exchange"`

**预校验**:
- `trigger_id` 存在 + `tenant_id == current_tenant_id` + `trigger.status == ENABLED`
- `tool_id + registered_domain` 在该 trigger 关联的工具集中存在（同时确定 `declaration_type` 是否与 declaration source 一致；不一致 → `400 invalid_input`)
- `(tenant_id, trigger_id, registered_domain)` **不重复**（duplicate → `409 conflict`)

**响应**（`201`,`TriggerLoginBindingEntity`):字段同 §4.2 行的 `current_binding` 部分。

**错误**:

| Code | 场景 |
|---|---|
| `400 invalid_input` | body schema 非法、`custom_days` 越界、policy 与 custom_days 不一致、`declaration_type` 与 declaration source 不匹配、tool_id 不存在 |
| `400 missing_cookie` | forward 类型且当前请求头缺少指定 cookie;body 带 `cookie_name` 字段 |
| `400 no_user_token` | exchange 类型且系统侧无该 account 的 userToken |
| `400 target_login_failed` | exchange 类型目标站返回 4xx （非 401)；响应 body 里 `detail` 带 target 返回文案（脱敏） |
| `400 target_login_transport_failed` | exchange 类型网络失败/超时 |
| `401 unauthorized` | exchange 类型目标站返回 401;body `detail` 只说 "登录失败： 凭证无效" |
| `403 forbidden` | RBAC 未授权 |
| `404 not_found` | app_id / trigger_id 不存在或非本人 tenant |
| `409 already_exists` | 同一 `(trigger, domain)` 已有 active binding |
| `500 provider_invoke_error` | 其他 source error |

### 4.4 `POST /apps/{app_id}/trigger-login-bindings/{binding_id}/recapture`（重捕获）

**Request body** (`TriggerLoginBindingRecapturePayload`):

```json
{
  "user_expires_policy": "custom_days",
  "custom_days": 7
}
```

(全部字段可选；不传则使用既有 binding 的 `user_expires_policy` / `custom_days`)

**语义**:
- 重用既有 binding 的 `registered_domain` + `capture_source` + `tool_id`（隐式 via `tool_index` 回溯）
  - `capture_source == "forward"` → 重新走 §4.3 forward 分支（读当前 console cookie)
  - `capture_source == "exchange"` → 重新走 §4.3 exchange 分支（调目标站）
- 成功 → 覆写 `wrapped_capture`、重算 `item_expires_at`、重算 `effective_expires_at`、`status` 从任何状态重置回 `active`、`revoked_at` / `revoked_by` / `revoked_reason` 清空
- 失败 → 不改原 binding（仅记 `updated_at=now`，不动其它字段）；返回原 binding（idempotent read）

**错误**：同 §4.3。

### 4.5 `PATCH /apps/{app_id}/trigger-login-bindings/{binding_id}`（调整过期策略）

**Request body** (`TriggerLoginBindingUpdatePayload`):

```json
{
  "user_expires_policy": "custom_days",
  "custom_days": 7
}
```

**语义**:
- 两个字段必填（不允许只传一个；要么整组调整或不调）
- 服务侧重新计算 `effective_expires_at`
- 若 `effective_expires_at <= now` → 状态立即转 `expired`，响应 `200`(body 里 `status="expired"`)

**错误**：同 §4.3（除 forward / exchange 类型相关错误，PATCH 不触发目标站调用）。

### 4.6 `GET /apps/{app_id}/triggers/{trigger_id}/login-bindings`（列表）

**Query 参数**：无（第一版不分页；若 trigger 下 binding 数 > 50 前端兜底 client 分页）

**响应**（`200`,`TriggerLoginBindingListResponse`):

```json
{
  "data": [
    { /* TriggerLoginBindingEntity */ }
  ],
  "total": 2
}
```

### 4.7 `GET /apps/{app_id}/trigger-login-bindings/{binding_id}`（详情）

无 query / body。响应同 `TriggerLoginBindingEntity`。

**权限细粒**：若当前用户 `account_id != binding.account_id` 且不是租户 OWNER → 返 `404`；否则返详情。

### 4.8 `POST /apps/{app_id}/trigger-login-bindings/{binding_id}/revoke`（主动撤销）

**Request body**: `{}`（无字段）

**响应**（`200`):

```json
{
  "id": "...",
  "status": "revoked",
  "revoked_at": "2026-10-25T12:00:00Z",
  "revoked_reason": "manual"
}
```

**语义**:
- 不可逆；状态永远单向
- **幂等**：无论 binding 是 active 还是已 expired / 已 revoked，**都返 `200` 并且 status=`revoked`**

### 4.9 `DELETE /apps/{app_id}/trigger-login-bindings/{binding_id}`（软删除）

语义与 revoke 完全相同，响应 `204 No Content`。
**选 DELETE 而非 revoke 的对接端**由 console 前端决定；后端两条路径等价。

---

## 5. 响应契约（统一）

### 5.1 成功响应 envelope

- 所有 Console endpoint **不包统一 envelope**（与 Dify 现有 console 风格一致）；body 直接是 `TriggerLoginBindingEntity` / `TriggerLoginBindingListResponse` / `TriggerLoginBindingEligibilityListResponse`
- `created_at` / `updated_at` / `revoked_at` / `last_used_at` 均为 RFC3339 UTC ISO 字符串（`Z` 结尾）
- `*_expires_at` 均为 epoch 秒整数
- `capture_source` 返回 `forward` / `exchange`
- `tool_id` 只在 EligibilityRow 里出现；详情/列表 entity 不展开 tool（避免 N+1)

### 5.2 错误响应 envelope

```json
{
  "code": "missing_cookie",
  "message": "Cookie `thor` is missing in the current session; please log in to the target site first",
  "status": 400,
  "cookie_name": "thor"
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` | string | 稳定 machine-readable code（见各 endpoint 错误表 + §4.3.0 两步授权专属错误） |
| `message` | string | 默认 en，带 `Accept-Language` 时可切 zh-CN / ja-JP;**不含** target URL / credential 原文 |
| `status` | int | HTTP status 冗余 |
| `cookie_name` | string? | `missing_cookie` 专属，帮助前端直接渲染 |
| `detail` | string? | `target_login_failed` / `target_login_transport_failed` 专属，带 target 返回文案（脱敏） |

**§4.3.0 两步授权专属错误**(目前由 console 翻译层把这两类都汇成 `400 invalid_input`,前端不要把展示文案绑死到 code):

| code 语义 | HTTP | 触发场景 |
|---|---|---|
| `preview_expired` | 400 | `preview_token` 在 Redis 已不存在（5 min TTL 过期 / 被一次性消费 / 凭空捏造） |
| `preview_tenant_mismatch` | 400 | 拿别人 tenant 的 preview_token 来 confirm;key 段含 tenant_id，触发器资源隐藏 |

---

## 6. 特殊传输

- **无 SSE / 无 multipart / 无上传下载**
- 列表 endpoint **不分页**（第一版）
- exchange 类型 POST 是**同步**调用（目标站调用 30s 超时），**不走异步任务**
- forward 类型 POST 是**快速**调用（< 100ms，服务端不调外站）

---

## 7. 内部数据契约（非对外 HTTP)

**落库加密边界总纲**:PG 仅 `wrapped_capture` 加密、Redis 触发器态 `login_state`(user 段 `trigger:` 前缀）必须加密、Redis `run_binding:` 不加密（TTL ≤ 15min + 一次性 `run_user_token` 控制暴露面）、浏览器 cookie 明文不落任何盘、`credential_hint` 由 service 在序列化时合成不落库。详见 [决策 8](../10-决策记录/trigger-login-binding-decisions.md#决策-8落库加密边界--敏感-capture-全加密元数据明文内存态按-ttl-区分) 与 [后端 TRD §2.5](../03-TRD/trigger-login-binding-backend.md)。

### 7.1 PG 表 `trigger_login_bindings`

见 [后端 TRD §1](../03-TRD/trigger-login-binding-backend.md) 完整字段表；此处只列**对外暴露**与**对外打码**的关键字段映射：

| PG 字段 | 暴露方式 | 备注 |
|---|---|---|
| `wrapped_capture` | **不返回** | |
| `item_expires_at` | 明文返回（epoch int） | |
| `user_expires_policy` + `custom_days` | 明文返回 | 取代 user_expires_at 冗余 |
| `effective_expires_at` | 明文返回 | |
| `capture_source` | 明文返回（`forward` / `exchange`) | 帮助前端展示文案 |
| `status` + `revoked_at` + `revoked_reason` | 明文返回 | |
| `registered_domain` | 明文返回 | |
| `account_id` | 明文返回 | 前端做「是不是我」的比对 |
| `account_name` / `account_email` | **冗余带出**（参见 §5.1 entity) | 供「配置者」展示 |
| `credential_hint` | **虚字段**，由 service 在序列化时从 `wrapped_capture` 解密后合成 | 绝不持久化 |

`TriggerLoginBindingEntity` 完整 schema:

```python
class TriggerLoginBindingEntity(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    tenant_id: UUID
    app_id: UUID
    trigger_id: UUID
    account_id: UUID
    account_name: str | None
    account_email: str | None
    registered_domain: str
    capture_source: Literal["forward", "exchange"]
    credential_hint: str
    item_expires_at: int
    user_expires_policy: Literal["follow_cookie", "custom_days"]
    custom_days: int | None
    effective_expires_at: int
    status: Literal["active", "revoked", "expired"]
    revoked_at: datetime | None
    revoked_reason: Literal["manual", "logout", "account_inactive", "policy_shrink", "cap_floor"] | None
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime
```

**第一期不引入 `notified_offsets`**（决策 5)；`TriggerLoginBindingEligibilityRow` 含 `tool_id` / `tool_title` / `declaration_type` / `cookie_name` / `current_binding` 字段，单独见 §4.2 响应例。

### 7.2 Redis 键（login_state 命名空间隔离，决策 7）

**run_binding `{tenant}:{session}`**：本需求写入时 `value.user_token = run_user_token`（本次 run 一次性 32-byte urlsafe token)，结构变化只在 `value.source` 和 `value.binding_id` 两个可选字段（用于审计与命名空间路由）:

```json
{
  "user_token": "<32-byte urlsafe token>",
  "items_by_domain": { "example.com": [ /* items */ ] },
  "instance_id": "...",
  "generation": 12,
  "source": "trigger_login_binding",
  "binding_id": "<binding_uuid>",
  "trigger_id": "<trigger_uuid>"
}
```

**login_state 命名空间分流**:

| 键 | 用途 | IKM | AAD | reader 入口 |
|---|---|---|---|---|
| `login_state:{tenant}:{user_id}:{registered_domain}` | 真实用户在场（既有，不动） | 真实 userToken | `tenant\0user:{user_id}\0{domain}` | 正常 console 调用 |
| `login_state:{tenant}:trigger:{trigger_id}:{registered_domain}` | **触发器态（本需求新增）** | `run_user_token`(run 一次性） | `tenant\0trigger:{trigger_id}\0{domain}` | 仅 worker run 内（`http_surface._execute` 检测 `run_binding.value.source == "trigger_login_binding"` 时切换） |

**reader 侧的最小加法（决策 7)**:`http_surface._execute` 入口在拿到 `run_binding` 后：
- 若 `value.source == "trigger_login_binding"` → 把后续 login_state 查找/解密时透传的 `user_id` 改写为 `f"trigger:{value.trigger_id}"`,Redis key 与 AAD 都随之切换；否则走真实账户 UUID 路径 (web 流程，不动）
- 否则走既有路径不变

**为什么是 trigger_id 而不是 binding.account_id 作为 user 段**：避面触发器写入与 web 用户写入在同一 `(tenant, user, domain)` 命名空间下互相 evict(digest mismatch）或互相冒充；trigger_id 与 user_id 是 UUID 命名空间但**前缀独立**,reader 通过 `run_binding.value.source` 字段路由。**绑定归属（配置者）信息**通过 `PG.binding.account_id` 表达，不需要落到 Redis 键结构。

**结构变化兼容性**:`value.source` / `binding_id` / `trigger_id` 三个字段都是**可选**;web 场景写入方不会带，reader 在缺省 / None 时走既有逻辑 → 完全向前兼容。

### 7.3 Celery task payload

**允许在 task payload 中传的字段**（白名单）:

| Task | Payload 允许字段 |
|---|---|
| `trigger_login_binding_revoke_tasks.cascade_revoke_trigger_login_bindings` | `account_id: str` |

**禁止**:`cookies`、`items`、`run_user_token`、`wrapped_capture`、`userToken`、以及任何凭证 / token 明文。

**第一期不引入** `trigger_login_binding_expiry_notify.*` 任务名义（决策 5：无主动通知）。

---

## 8. 兼容性 / breaking change 策略

- 本需求为**纯新增 surface**；没有已有消费者，没有 breaking change 风险
- AppTrigger trigger 相关 surface（`/apps/{app_id}/triggers` 与 `/apps/{app_id}/trigger-enable`）**不动**;trigger_id 作为外键约束接入
- Redis 键 schema `run_binding` 新增可选 `source` / `binding_id` 字段：reader 不需升级，向前兼容
- **后续扩展路径**（本需求未做）:
  - 若要多 domain 绑定同一 trigger：现表结构已支持；UI / API 不变
  - 若要 service API 暴露同一资源：需在 `openapi-v1` surface 补**独立协议面契约**（认证主体 ServiceToken)，不允许复用 console 这一套
  - 若要加主动到期提醒：通过 alter table 加 `notified_offsets` 列 + 新 Celery beat + 新 endpoint 字段（决策 5 的扩展位）

---

## 9. OpenAPI 与客户端影响

- **后端**：新增 Pydantic schema 注册进 `_console_ns_models_registry`;`@console_ns.expect` / `@console_ns.response` 装饰器写法与现 trigger.py 一致；OpenAPI/Swagger 自动生成
- **前端**：前端使用生成式 `@/service/client` 的 consoleQuery/consoleClient 直接拉 schema 对应类型；**不允许手写 REST helper**（前端规范详见 [web/CLAUDE.md](../../../web/CLAUDE.md) 与本需求 [前端 TRD §契约对齐](../03-TRD/trigger-login-binding-frontend.md)）
- **SDK / CLI 客户端**：本需求**不**对外提供 SDK 面

---

## 10. 验证矩阵

| 维度 | 验证手段 | 参考 |
|---|---|---|
| Controller 层 integration test | `api/tests/integration_tests/controllers/console/app/test_trigger_login_bindings.py` — 8 endpoint × RBAC 3 档 × 主路径 + 错误路径 | 决策 6 |
| Schema 校验 test | Postman collection 或 FastAPI TestClient + Pydantic schema snapshot test | API_SCHEMA_GUIDE §Spec 回归 |
| RBAC regression | 同 tenant 异用户、跨 tenant、无 token、过期 token 四组 | API_SCHEMA_GUIDE §AuthZ |
| Pydantic extra=forbid | request body 加随机字段必 `400 invalid_input` | §4.1 |
| 资源隐藏 | 跨 tenant 访问 → `404` 不返 `403` | §3 |
| 响应序列化 | `credential_hint` 有非空值且原 cookie value 不在响应体出现 | §7.1 |
| forward capture | mock request.cookies 命中/缺失两种 case；response 字段校验 | §4.3 |
| exchange capture | mock `perform_login_exchange` 返回 items；response 字段校验 | §4.3 |
| Redis 键兼容 | 写入后从 `load_playback` 路径读能解析、回放请求被目标站接受；web 用户态 login_state 与 trigger_login_state 互不影响（命名空间隔离） | §7.2 + login-state-forward 契约 §4 + 决策 7 |
| 命名空间隔离 | 触发器写入的 run_user_token 不能在 web 端 login_state 下被利用；web 用户正常调用不会 evict 触发器键 | 决策 7 |
| task payload 白名单 | Pytest 检查每个 `apply_async` 调用 kwargs keys 集合 ⊆ 允许集 | §7.3 |
