# Service API 登录态绑定 — 接口与数据契约

> 状态: 进行中 | 日期: 2026-11-01

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)(下称 ADR)
- 后端 TRD: [service-api-login-binding-backend](../03-TRD/service-api-login-binding-backend.md)
- 前端 TRD: [service-api-login-binding-frontend](../03-TRD/service-api-login-binding-frontend.md)
- 上游契约基线: [trigger-login-binding](./trigger-login-binding.md)(协议面/请求响应 envelope/错误协议/安全不变式以它为准,本文档不重复)
- 交互与流程: [service-api-login-binding](../06-交互与流程/service-api-login-binding.md)

## 概述

本文档是 Service API 脱机登录态绑定 **Console 管理面**(scope=`service_api`)的对外契约。与 [trigger-login-binding](./trigger-login-binding.md) 的最大关系是:**复用同一份协议、认证、错误、Redis/加密与安全不变式**,仅以下四点不同:

1. 路径从「挂在 trigger 资源下」改为「挂在 app 资源下的 scope 命名 REST」;
2. 实体行带 `scope_type`/`scope_id`,**不再回传 `trigger_id`**;
3. 声明源取 `load_desired_config(RuntimeRole.PUBLISHED)`(trigger 面板 PREVIEW 不动);
4. 无「调整过期策略」独立入口(该能力已随 recapture 两步收敛下线,下同 trigger 契约 §4.5 的现行口径)。

凡本文档未作修订之处,一律以 trigger 契约为基线。

## 1. 协议面与路径前缀

- **API surface**: Console(同 trigger 面板)
- **路径前缀**: `/console/api`,前端经共享传输层(`web/service/offline-login-bindings.ts` → `@/service/base`)携带登录态 Cookie 与 CSRF。
- **认证主体**: 已登录且完成初始化的人事账号(`@login_required` + `@account_initialization_required` + `@setup_required` + `@get_app_model`),与 trigger 面板同一套 wraps。
- **RBAC**: `RBACResourceScope.APP` 下 CREDENTIAL 三档,矩阵见 §3。
- **实体宿主**: `offline_login_bindings` 表(M1 由 `trigger_login_bindings` 泛化而来,见 ADR 决策 1/2);本面 `scope_type='service_api'`,不变式 `scope_id == app_id == path 中的 app_id`。

## 2. 当前契约状态

| 状态 | 说明 |
|---|---|
| 已实现 | M2 后端全部 10 个端点(commit `668e7aae`),`api/controllers/console/app/offline_login_bindings.py` |
| 进行中 | M2 前端 Modal 管理面(前端 TRD) |
| 已定未做 | M3 运行时消费链路(挂在 AgentServiceApiService,不占本文档路径) |

本文档描述的是**已实现形态**;作为契约基线前同样以代码与测试为准。

## 3. 认证、授权与资源隐藏

RBAC 矩阵(装饰器实测值):

| 端点 | 方法 | RBAC |
|---|---|---|
| `…/offline-login-bindings/eligibility` | GET | `CREDENTIAL_USE` |
| `…/offline-login-bindings` | GET(list) | `CREDENTIAL_USE` |
| `…/offline-login-bindings` | POST(创建) | `CREDENTIAL_CREATE` |
| `…/offline-login-bindings/preview` | POST | `CREDENTIAL_CREATE` |
| `…/offline-login-bindings/confirm` | POST | `CREDENTIAL_CREATE` |
| `…/offline-login-bindings/{binding_id}` | GET(详情) | `CREDENTIAL_USE` |
| `…/offline-login-bindings/{binding_id}` | DELETE | `CREDENTIAL_MANAGE` |
| `…/offline-login-bindings/{binding_id}/revoke` | POST | `CREDENTIAL_MANAGE` |
| `…/offline-login-bindings/{binding_id}/recapture` | POST | `CREDENTIAL_CREATE` |
| `…/offline-login-bindings/{binding_id}/recapture-preview` | POST | `CREDENTIAL_CREATE` |
| `…/offline-login-bindings/{binding_id}/recapture-confirm` | POST | `CREDENTIAL_CREATE` |

资源隐藏:binding 定位失败 / app 不符 / **`scope_type` 或 `scope_id` 与路径 app 不符**(四重断言)→ `404 binding not found`,不向调用方泄漏跨 scope / 跨 app 行的存在性(`_load_binding_or_404`)。两步流程的 preview_token/low 级别:`scope_type='service_api'` 且 `scope_id != app.id` → `400 invalid_input + code=preview_expired`(对外不区分"token 过期"与"scope 不符")。

## 4. 请求契约

通用约定(沿用 trigger 契约 §4.1):JSON body;所有 payload 模型 `extra="forbid"`;**禁止** `wrapped_capture`、`user_credentials`、`cookie` 值等明文字段入参;forward 链路依赖浏览器环境 Cookie 由传输层随身件携带。

### 4.1 `GET /apps/{app_id}/offline-login-bindings/eligibility`

查询参数:无。响应 `200`:

```json
{
  "data": [
    {
      "tool_id": "…", "tool_title": "…", "tool_index": 0,
      "registered_domain": "example.com",
      "declaration_type": "forward" ,
      "cookie_name": "thor",
      "cookie_natural_ttl_seconds": 2592000,
      "cookie_natural_expires_at": 1798765432,
      "current_binding": { /* OfflineLoginBinding 实体,见 §5.2,或 null */ },
      "current_binding_status_view": "active"
    }
  ],
  "total": 1
}
```

- 声明源 `load_desired_config(PUBLISHED)`;仅含声明了 `login_forward` 的 API 工具。
- `current_binding` 为本 `(tenant, scope=service_api:{app_id}, domain)` 的现存绑定(无则 null)。

### 4.2 `POST /apps/{app_id}/offline-login-bindings`(创建 + 首次捕获)

```json
{
  "registered_domain": "example.com",
  "tool_id": "…",
  "declaration_type": "forward",
  "user_expires_policy": "follow_cookie",
  "custom_days": null
}
```

- `declaration_type`: `forward | exchange`;`user_expires_policy`: `follow_cookie | custom_days`(`custom_days` 模式必填,其余必须为 null)。
- 同 (scope_type, scope_id, domain) 已有 active 行 → `409 {"error": "already_exists"}`。
- 响应 `200`: OfflineLoginBinding 实体(§5.2)。

### 4.3 两步授权:preview → confirm

#### 4.3.1 `POST /apps/{app_id}/offline-login-bindings/preview`

body `{tool_id, declaration_type, registered_domain}`。立即执行捕获,明文暂存 Redis(`trigger_login_capture_preview:{tenant}:{token}`,TTL 5 分钟,scope 路径 payload 含 `scope_type/service_api` 与 `scope_id` 键)。响应 `200`:

```json
{
  "preview_token": "…",
  "capture_source": "forward",
  "registered_domain": "example.com",
  "binding_id": null,
  "cookie_natural_ttl_seconds": 2592000,
  "cookie_natural_expires_at": 1798765432,
  "items_summary": [{"kind": "cookie", "name": "thor"}]
}
```

- `binding_id` 仅 recapture-preview 返回;创建路径为 null/缺省。
- preview 响应**不含** `cookie_is_session`:该字段恒 `false`(捕获层 session cookie 恒有兜底),已于 2026-11-06 连同前端死分支一并删除(breaking-but-scoped,消费者仅此面板弹窗)。同日缺陷修复(ttl-floor)后 exchange 行 `cookie_natural_*` 也可能为 `null`(全为无 Expires 的 session cookie 时),`natural=null` 统一禁用 follow_cookie——forward/exchange 同一信号,API 层直发 follow_cookie 仍宽松兜底 1 天。

#### 4.3.2 `POST /apps/{app_id}/offline-login-bindings/confirm`

body `{preview_token, user_expires_policy, custom_days?}`。一次性消费 token → KEK 加密 `wrapped_capture` 落表。响应 `200`: OfflineLoginBinding 实体。

- exchange 捕获项含 `expires_at=0`(session cookie,preview 不兜底暂存)时,confirm 按选定 policy 兜底重写(`follow_cookie` → 1 天;`custom_days=N` → N 天),与 bulk 同一函数;真实 Expires 项优先不变。

- preview 归属校验:scope 路径要求 `scope_type='service_api'` 且 `scope_id == path.app_id`,任一不符 → `400 invalid_input + code=preview_expired`(fail closed;旧 trigger_id 形态 token 在本面不可用于确权到本 scope,trigger 面板路径不受影响)。

### 4.4 `GET /apps/{app_id}/offline-login-bindings`(列表)

响应 `200`: `{"data": [实体…]}`(本 scope 全部行,按创建时间;**无** total 键)。

### 4.5 `GET /apps/{app_id}/offline-login-bindings/{binding_id}`(详情)

响应 `200`: 实体。四重归属断言(tenant/app/scope_type/scope_id)不符 → 404。

### 4.6 `POST …/{binding_id}/revoke`

body `{}`。响应 `200`:

```json
{ "id": "…", "status": "revoked", "revoked_at": 1798765432, "revoked_reason": "manual" }
```

### 4.7 `DELETE …/{binding_id}`

软删除(标记删除态)。响应 `200`: `{"result": "ok"}`。删除后唯一键 `(tenant, scope_type, scope_id, domain)` 释放,可重新授权。

### 4.8 `POST …/{binding_id}/recapture`

body 可选 `{user_expires_policy?, custom_days?}`(单步即时重捕获,按原 `capture_source`)。响应 `200`: 实体。**本面与 trigger 面板一致偏好两步;单步保留给简单流。**

### 4.9 两步重捕获:recapture-preview → recapture-confirm

#### 4.9.1 `POST …/{binding_id}/recapture-preview`,body `{}`

探测目标站点并暂存,响应同 §4.3.1(**含** `binding_id`,confirm 用以与 URL 双重匹配)。

#### 4.9.2 `POST …/{binding_id}/recapture-confirm`

body `{preview_token, user_expires_policy, custom_days?}`。一次性消费 → **UPDATE 同行**(`binding_id` 不变,刷新 `wrapped_capture`/过期字段,清 revoked_*)。响应 `200`: 实体。

- 防御:preview 内 scope 必须等于 binding 行 scope(`scope_type`/`scope_id`;旧 `trigger_id` 键按 trigger 判定),不符 → `400 invalid_input + code=preview_expired`。

## 5. 响应契约

### 5.1 成功 envelope

本面各端点**直接返回实体或专用 dict 作为顶层响应体**(无外层 `{data:…}` 单对象包装;列表/资格列表见各自 §4)。

### 5.2 OfflineLoginBinding 实体(scope 形态)

```json
{
  "id": "…",
  "tenant_id": "…",
  "app_id": "…",
  "scope_type": "service_api",
  "scope_id": "…",
  "account_id": "…",
  "registered_domain": "example.com",
  "capture_source": "forward",
  "user_expires_policy": "custom_days",
  "custom_days": 30,
  "status": "active",
  "revoked_reason": null,
  "revoked_at": null,
  "revoked_by": null,
  "item_expires_at": 1798765432,
  "effective_expires_at": 1798765432,
  "actual_cookie_ttl_seconds": 2592000,
  "was_capped": false,
  "last_used_at": null,
  "created_at": 1796173432,
  "updated_at": 1796173432
}
```

- **time 字段全部为 epoch 秒 int(或 null)**;前端类型据此标注,勿沿用 trigger web types 的 `string` 误标。
- 与 trigger 面板实体的差异:`trigger_id` 键**不存在**;新增 `scope_type`(`'trigger' | 'service_api'`)、`scope_id`。
- **永不出现** `wrapped_capture` / cookie 明文 / token 明文。
- `was_capped`: 用户 custom_days 被三层 min(TTL cap/env/cookie 自然寿命)压缩时置 true(决策 4 UX 透明化)。
- `actual_cookie_ttl_seconds`: cookie 自然寿命秒(`item_expires_at - created_at`),可能为 null。

### 5.3 错误响应(与 trigger 面板同一协议)

| HTTP | body | 触发 |
|---|---|---|
| 400 | `{"error": "invalid_input"}` | payload 非法 / 声明不存在 |
| 400 | `{"error": "missing_cookie", "cookie_name": "…"}` | forward 捕获缺目标 cookie |
| 400 | `{"error": "invalid_input", "code": "preview_expired"}` | preview_token 不存在/过期/一次性已消费/**scope 不符**(资源隐藏同构) |
| 404 | `{"error": "not_found"}` 类 | app/binding 不存在或越界(资源隐藏) |
| 409 | `{"error": "already_exists"}` | 同 (scope_type, scope_id, domain) 已有 active 行 |
| 401/403 | 标准 console | 未登录 / RBAC 拒绝 |
| 500 | `{"error": "internal"}` | 其他 `OfflineLoginBindingError` |

错误分类细节与 retry 指引沿用 trigger 契约 §5.2/§10。

## 6. 内部数据契约

- 表、唯一键、索引、迁移:ADR 决策 1/2 + 后端 TRD §2(本面新增行 `scope_type='service_api'`, `scope_id = app_id`)。
- preview Redis 键、TTL、一次性: 触发器契约 §7.2 同键前缀 `trigger_login_capture_preview:{tenant}:{token}`(**键名不改**,泛化只扩展 payload 键位,见后端 TRD §6)。
- KEK/AAD/加密:`TRIGGER_LOGIN_KEK_INFO_PREFIX` env 与 `"trigger-login-kek-v"` 前缀**冻结**;AAD 盐使用行内 `scope_id`。
- 敏感边界(决策 5.5):明文明细只在 API worker 请求内存,不进日志、不进 Celery payload、不进任何响应体。

## 7. 特殊传输

无。本面无分页边界(列表/资格全量返回),无 SSE、multipart、上传下载或自定义缓存/重连语义;preview_token 的一次性消费语义见 §4.3/§4.9,不是传输层机制。

## 8. OpenAPI 与客户端影响

- 端点经 `console_ns` flask-restx 挂出且 payload 以 `register_schema_models` 注册(flask-restx swagger 可见)。
- generated `@/service/client` **当前不携带**这些路径(同 trigger 面板既有局面);前端经服务层 `web/service/offline-login-bindings.ts`(`@/service/base` + oxlint 豁免注释)直连,wire 类型维护在 `web/features/agent-v2/agent-detail/access/components/offline-login-binding-modal/types.ts`(本文件 §5.2 为事实源;时间字段 epoch int)。
- 不手工编辑任何生成的 OpenAPI/TS contract;若未来这些路径进入 `@dify/contracts`,以本文件为对齐基线并同步迁移前端服务层。

## 9. 验证矩阵

| 验证 | 位置 | 覆盖 |
|---|---|---|
| scope 门禁/隔离单测(11 用例) | `api/tests/unit_tests/services/offline_login_binding/test_service_api_scope.py` | KEK 行内 scope_id、双 scope 共存/409、PUBLISHED 角色分发、两步 scope 键位、跨 app token 拒绝、旧 trigger token 兼容、controller serializer/404 |
| trigger 面板回归(58+ 用例) | `api/tests/unit_tests/services/offline_login_binding/` 等既有目录 | trigger 调用形态/响应零变化 |
| 前端类型/组件 | `web/` typecheck + 平移单测 | entity 无 `trigger_id`、只渲 service_api 行 |
| 手测 | 前端 TRD 手测清单 | Service API 卡片入口 → Modal → 两步授权/重捕/吊销/删除 |

## 10. 兼容性与 breaking-change 策略

- 本面是 net-new 路径,无存量消费者;**不许**把 `trigger_id` 键加回本面响应。
- trigger 面板契约(URL、payload 键、`trigger_id` 回填)零变更,由它的契约文档与回归测试背书。
- 后续演进:新增 scope 类型必须同时扩展实体 `scope_type` 枚举与前端防御过滤;删除字段一律视为 breaking,先废再删。
