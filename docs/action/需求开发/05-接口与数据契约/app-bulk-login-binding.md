# App 级一键登录态授权 — 接口与数据契约

> 状态: 已完成 | 日期: 2026-11-03(v2 修订:payload items 化 + 配置端点缩容,见 §12;v2M7 已实现验收,commit f48d0668)

## 关联文档

- 需求来源: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)
- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)(FR / 验收以它为准)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)(下称 ADR)
- 后端 TRD: [app-bulk-login-binding-backend](../03-TRD/app-bulk-login-binding-backend.md)(实现方;模块/Session/异常映射以它为准)
- 前端 TRD: [app-bulk-login-binding-frontend](../03-TRD/app-bulk-login-binding-frontend.md)(消费方;i18n / 组件)
- 交互与流程: [app-bulk-login-binding](../06-交互与流程/app-bulk-login-binding.md)
- 任务拆解: [app-bulk-login-binding](../07-任务拆解与排期/app-bulk-login-binding.md)
- 同源契约基线: [service-api-login-binding](./service-api-login-binding.md)、[trigger-login-binding](./trigger-login-binding.md)(单行绑定实体 / 安全不变式以它们为准,本文档不重复)
- 规范基线: [API_SCHEMA_GUIDE.md](../../../api/controllers/API_SCHEMA_GUIDE.md)(Console 错误 envelope / 状态码语义以它为准)

## 概述

本文档是 App 级一键登录态授权 **Console 管理面** 三个新端点的对外契约:

- `GET/PUT /console/api/apps/{app_id}/login-binding-bulk-config` — bulk 配置读写(upsert)
- `POST /console/api/apps/{app_id}/offline-login-bindings/bulk-authorize` — 一键批量授权触发

与单行绑定契约([service-api-login-binding](./service-api-login-binding.md) / [trigger-login-binding](./trigger-login-binding.md))的关系:

1. **只新增本文件三个端点**,单行契约(URL、payload、响应实体、错误协议)**零变更**;
2. bulk 授权只是"写入侧一次性分发",落库实体仍是 `OfflineLoginBinding` 同构行,读取路径(entity / status_view / 回放链路)完全复用;
3. 敏感不变式(决策 8 同源):cookie 明文只在 API worker 请求内存存活,**不**落日志、**不**进 Celery payload、**不**出现在任何响应体 —— 三个端点全部遵守。

## 1. 协议面与路径前缀

- **API surface**: Console
- **路径前缀**: `/console/api`(与所有既有 console 端点同源)
- **传输**: HTTPS;前端 `@/service/base` 携带登录态 Cookie + CSRF;`credentials: 'include'`
- **认证主体**: 已登录且完成初始化的人事账号
- **Owner**: `api/controllers/console/app/login_binding_bulk_config.py`(配置)、`api/controllers/console/app/offline_login_bindings.py`(bulk 触发,与单行同文件)

## 2. 认证、授权与资源隐藏

**装饰器链**(三个端点统一,顺序不可换):

```
@login_required
@account_initialization_required
@setup_required
@rbac_permission_required(RBACResourceScope.APP, <perm>)
@get_app_model
```

| 端点 | 方法 | RBAC 权限 |
|---|---|---|
| `…/login-binding-bulk-config` | GET | `CREDENTIAL_USE` |
| `…/login-binding-bulk-config` | PUT | `CREDENTIAL_CREATE` |
| `…/offline-login-bindings/bulk-authorize` | POST | `CREDENTIAL_CREATE` |

- **tenant 来源**:`current_account_with_tenant()`(session 推);**不**从 path/query/body 读 tenant。
- **App 归属**:`@get_app_model` 按 `app_id` 校验 app 归属当前 tenant,不符 → 404 资源隐藏。
- **资源隐藏语义**:app 不存在 / 跨租户 / binding config 不存在 → 404(有明确 body code 见 §6);不向调用方泄漏跨 tenant / 跨 app 行的存在性。

## 3. 当前契约状态

| 状态 | 说明 |
|---|---|
| 已实现 | 三个端点全部(v2 形态,2026-11-03 M7 commit `f48d0668`;浏览器烟测 200/items/响应契约验证通过) |
| 已实现 | 上游单行绑定 / trigger / service-api 面板端点(见同源契文档) |

## 4. 请求契约

**通用约定**:JSON body;所有 payload 模型 `extra="forbid"`(未知字段 → 400 `invalid_param`);**禁止** 任何 cookie 明文 / `wrapped_capture` / token 明文字段入参 —— forward 类型行的 cookie 由浏览器环境 `Cookie:` header 由传输层随身件携带,服务端从 `request.cookies` 读取。

### 4.1 `GET /console/api/apps/{app_id}/login-binding-bulk-config`

请求:`path app_id`(UUID)。无 query,无 body。

### 4.2 `PUT /console/api/apps/{app_id}/login-binding-bulk-config`(upsert)

```json
{
  "default_expires_policy": "follow_cookie",
  "custom_days": null
}
```

字段契约:

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `default_expires_policy` | string enum | 是 | 精确二值:`"follow_cookie"` / `"custom_days"`;其他值 → 400 `invalid_param` |
| `custom_days` | int \| null | 否 | `policy="custom_days"` 时必须为 1..90 整数;`policy="follow_cookie"` 时必须为 `null` 或缺省 |

**联合校验**(Pydantic `model_validator`,后端 TRD §4.2):

- `policy=custom_days` ∧ `custom_days=null` → 400 `invalid_policy`
- `policy=follow_cookie` ∧ `custom_days` 非 null → 400 `invalid_policy`

**upsert 语义**:存在则 UPDATE 全部字段,不存在则 INSERT;`updated_by` 写当前 account id,`updated_at` 服务端自动刷新。

### 4.3 `POST /console/api/apps/{app_id}/offline-login-bindings/bulk-authorize`

请求 body:**固定为空 JSON `{}`(或缺省)**——所有执行参数从配置表读取;**不**接受 `policy` / `custom_days` / `scope` / 任何过滤参数(ADR 决策 4/6)。

## 5. 成功响应契约

### 5.1 `GET /login-binding-bulk-config` → `200`

```json
{
  "id": "…",
  "tenant_id": "…",
  "app_id": "…",
  "default_expires_policy": "follow_cookie",
  "custom_days": null,
  "enabled": true,
  "enabled_remote": false,
  "updated_by": "…",
  "created_at": "2026-11-03T08:00:00Z",
  "updated_at": "2026-11-03T08:00:00Z"
}
```

- `enabled_remote` 一期恒为 `false`(schema 默认,无 UI 写入口);未来开放时在同一字段上扩展,**不改** 端点 URL / 其他字段。
- 时间字段为 ISO8601 字符串(与 `OfflineLoginBinding` 实体 epoch int 形态不同 —— 本表是运维配置,沿用 console 配置实体惯例)。

**错误**:`404 bulk_config_not_found`(未显式 PUT 过)/ `401/403`。

### 5.2 `PUT /login-binding-bulk-config` → `200`

响应体与 GET **完全一致**(upsert 后的当前状态)。

**错误**:`400 invalid_param`(未知 policy / custom_days 越界或类型错)/ `400 invalid_policy`(policy × custom_days 不配套)/ `401/403`。

### 5.3 `POST /offline-login-bindings/bulk-authorize` → `200`

```json
{
  "summary": {
    "total_rows": 5,
    "succeeded": 3,
    "failed": 2,
    "duration_ms": 4231
  },
  "succeeded": [
    {
      "scope_type": "service_api",
      "scope_id": "…",
      "tool_id": "…",
      "tool_title": "达达业务开放平台",
      "registered_domain": "example.com",
      "binding_id": "…",
      "effective_expires_at": 1798765432
    }
  ],
  "failed": [
    {
      "scope_type": "trigger",
      "scope_id": "…",
      "tool_id": "…",
      "tool_title": "达达其他工具",
      "registered_domain": "api.example.com",
      "reason_code": "missing_cookie",
      "message": "cookie thor not in request"
    },
    {
      "scope_type": "service_api",
      "scope_id": "…",
      "tool_id": "…",
      "tool_title": "达达业务开放平台",
      "registered_domain": "example.com",
      "reason_code": "target_rejected",
      "message": "invoke failed, http request: post … failed, status code: 401"
    }
  ]
}
```

**字段语义**:

- `succeeded[].effective_expires_at`: epoch 秒 int(与 `OfflineLoginBinding.effective_expires_at` 同源)。
- `failed[].reason_code`: 稳定枚举 `missing_cookie | target_rejected | target_unreachable | ssrf_blocked | internal_error`;`message` 是人类可读原因(含 cookie_name / 目标站 HTTP 状态),**不**含 cookie / token 明文。
- `summary.duration_ms`: 端到端协调耗时,前端仅展示,不驱动行为。
- **行级失败不影响 HTTP 状态** —— 部分失败仍 `200`,由 `summary.failed` 和 `failed[]` 展示。

**错误**:见 §6。

**无分页**:全量返回(N ≤ 数十上限见 §9);**无 SSE / 流**;**无 multipart**。

## 6. 错误契约

Console `ExternalApi` 统一渲染,body 形态:

```json
{ "code": "<snake_case>", "message": "<human readable>", "status": <http_status> }
```

| HTTP | body code | 触发 |
|---|---|---|
| `400` | `invalid_param` | Pydantic payload 校验失败(policy 未知值、custom_days 类型/越界、未知字段)|
| `400` | `invalid_policy` | `default_expires_policy` × `custom_days` 不配套(联合校验)|
| `400` | `bulk_disabled` | `bulk_authorize` 遭遇 `config.enabled = false` |
| `404` | `bulk_config_not_found` | `GET /login-binding-bulk-config` 未显式 PUT |
| `404` | `bulk_config_missing` | `POST /offline-login-bindings/bulk-authorize` 未显式 PUT(前端据此弹配置 Modal)|
| `404` | `not_found`(Werkzeug 默认)| app 不存在 / 跨租户(资源隐藏)|
| `401` | console 标准 | 未登录 |
| `403` | `credential_create` / `credential_use` RBAC 拒绝(console 标准)|
| `429` | `too_many_requests`(console 标准)| 全局配额命中(如已有)|
| `500` | `internal` | 未识别 `OfflineLoginBindingError` 之外的整体兜底(任何行级错误不会升格到整体 500)|

**注意**:`bulk_config_not_found` 与 `bulk_config_missing` **是两个独立 code**(同一语义域但早晚不同):GET 无前向副作用走 `not_found` 后缀,POST 会引导写路径走 `missing` 后缀 —— 两者都可靠判别,前端按钮点击只关心 `bulk_config_missing`。

**行级错误**不会以 HTTP 错误码暴露 —— 全部入 `failed[]`(§5.3)。

**与单行契约的错误隔离**:三个端点的 code 全部带 `bulk_` 前缀或新定义;单行绑定的 `missing_cookie / already_exists / preview_expired / not_found`(sibling contract §5.3)在本面**不出现**(但 `invalid_param` 是会与其他 console 端点共享的通用参数校验 code,前端需结合 `message` 与调用路径鉴别)。

## 7. 数据契约:`app_login_binding_bulk_config` 表

| 列 | 类型 | NULL | 约束 |
|---|---|---|---|
| `id` | StringUUID | NOT NULL | PK |
| `tenant_id` | StringUUID | NOT NULL | — |
| `app_id` | StringUUID | NOT NULL | — |
| `default_expires_policy` | `VARCHAR(16)` | NOT NULL | EnumText(`UserExpiresPolicy`)二值:`follow_cookie / custom_days` |
| `custom_days` | Integer | NULL | 应用层 `1..90` ∨ `policy ≠ custom_days 时为 NULL` |
| `enabled` | Boolean | NOT NULL | `server_default=true` |
| `enabled_remote` | Boolean | NOT NULL | `server_default=false`(ADR 决策 7 预留)|
| `updated_by` | StringUUID | NULL | 最近写者 account id |
| `created_at` | DateTime | NOT NULL | `server_default=current_timestamp` |
| `updated_at` | DateTime | NOT NULL | `server_default=current_timestamp`,onupdate |

**索引与唯一**:

- `PRIMARY KEY (id)`
- `UNIQUE (tenant_id, app_id)` AS `uq_app_login_binding_bulk_config` —— 一个 App 至多一个 bulk 配置
- `INDEX (tenant_id, app_id)` AS `idx_app_login_binding_bulk_config_app`

**无 ForeignKey**(对齐兄弟模块 `offline_login_bindings` 的风格);app / tenant 生命周期与绑定清理由应用层负责(未来如需"App 删除时级联清配置",独立小需求处理,**不**在本契约范围)。

**不在范围**:与 `offline_login_bindings` 的外键、CHECK 约束、trigger 覆盖。

## 8. 兼容性与版本策略

- 三个端点是 **net-new**,无存量消费者,**无 breaking**;
- 单行绑定契约(见同源契约)零变更:URL、payload、实体字段、错误 code 全部保留;
- 未来 `enabled_remote=true` 放开时需要的改动**全部落在配置表字段和 service 层**,**不**改本契约 URL / body / 响应字段 —— 已是 forward-compatible;
- 删除字段一律视为 breaking,先立 ADR 再动;

## 9. OpenAPI 与客户端影响

- 端点经 `console_ns`(flask-restx)挂出,payload `register_schema_models` 注册(与单行同模式),Swagger UI 可见;
- generated `@/service/client` 当前**不携带**这些路径(与单行面板既有局面一致);前端经 `web/service/bulk-login-binding.ts` 直连(`@/service/base` axios-ky 传输 + `oxlint-disable no-restricted-imports` 豁免注释,与 `offline-login-bindings.ts` 同模式);
- wire 类型维护在 `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/types.ts`,**本文件 §5 为事实源**;
- 不手工编辑任何生成的 OpenAPI / TS contract;未来这些路径进入 `@dify/contracts` 时以本文件为对齐基线。

## 10. 验证矩阵

| 验证 | 位置 | 覆盖 |
|---|---|---|
| 配置单测 | `api/tests/unit_tests/services/offline_login_binding/test_bulk_config_service.py` | upsert / get / require / 联合校验 / 并发首配置 |
| 服务单测 | `api/tests/unit_tests/services/offline_login_binding/test_bulk_authorize.py` | forward / exchange / 部分失败 / recapture 原位 / SAVEPOINT / 未配置 / disabled / 审计日志 |
| Controller 测试 | `api/tests/unit_tests/controllers/console/app/test_login_binding_bulk_config.py` + `test_offline_login_bindings_bulk.py` | 200 / 400 `invalid_param` / 400 `invalid_policy` / 404 `bulk_config_not_found` / 404 `bulk_config_missing` / 400 `bulk_disabled` / 403 |
| 前端组件 | `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/__tests__/` | 三状态按钮 / 配置 Modal 二选一校验 / 失败列表 / 单行重试 hook 接线 |
| Migration | CI `alembic upgrade head` + `downgrade -1` | 表 / 唯一约束 / 索引往返 |
| 手测 | 前端 TRD 手测清单 | 首次未配置 → 引导 / 已配置一键 → 摘要 / 失败重试 / 改配置后 badge 刷新 |
| 回归 | `pytest api/tests/unit_tests/services/offline_login_binding -q` | trigger / service-api 单行路径零变化 |

## 11. 本期不做

- `GET` 响应不含 `enabled_remote` 的 UI 字段描述(前端以只读 badge 硬编码展示);
- 无配置时 `POST bulk-authorize` **不**尝试隐式创建默认配置(必须显式 PUT);
- 无 bulk 进度推送 / SSE / 异步任务(本期串行同步,见后端 TRD §5.2/§10);
- 无远程 Service API 入口(ADR 决策 7 预留,未来另立契约);
- 无配置历史 / 版本(仅最新一份,`updated_by / updated_at` 审计)。

---

## 12. v2 修订契约(2026-11-03,随 ADR 决策 8/9 生效)

v2 实现落地后本节为权威契约;§4/§5/§6/§7 中与之冲突的旧内容以本节为准。

### 12.1 `PUT /login-binding-bulk-config` 缩容(决策 9)

- payload 仅接受 `{"enabled_remote": boolean}`;Pydantic `extra="forbid"`,传 `default_expires_policy/custom_days/enabled` 等旧字段 → 400 `invalid_param`;
- `enabled_remote` 非 bool → 400;**允许写 True**(不再拒绝);
- 响应 200 保持 §5.2 全字段形状(冻结字段返回存量值),向后兼容;
- GET 契约不变(未配置仍 404 `bulk_config_not_found`)。

### 12.2 `POST /offline-login-bindings/bulk-authorize` payload v2(决策 8)

```json
{
  "items": [
    {
      "scope_type": "service_api | trigger",
      "scope_id": "<trigger_id;service_api 恒等于 app_id>",
      "tool_id": "<string>",
      "registered_domain": "<string>",
      "declaration_type": "forward | exchange",
      "user_expires_policy": "follow_cookie | custom_days",
      "custom_days": 1-90 // 仅 policy=custom_days 时必传;否则必须省略/null
    }
  ]
}
```

- `items` 缺失 → 400 `invalid_param`;`items: []` → 200 `total_rows=0`(不执行任何捕获);
- 每行 policy 联合校验(与单行 confirm 同规则):不一致 → 400 `invalid_policy`;
- 行去重键 = `(scope_type, scope_id, tool_id, registered_domain)`,重复键 → 400 `invalid_param`;
- **exchange 行 `follow_cookie` 乐观放开(决策 10,v2.1)**:不再按 declaration_type 校验;捕获时若目标站未提供 Cookie 有效期(session cookie),服务端按 **1 天**兜底(`custom_days` 行则以该行用户天数兜底)——不判行失败,三层 min(`min(item, user, TTL cap)`)语义不变,真实 Expires 胜出;
- **不再读取 app 级配置;`bulk_config_missing` 与 `bulk_disabled` 错误 code 下线**(403/401/429/500 等沿用 §6);
- 成功响应契约 §5.3 不变(summary/succeeded/failed 形状不动);
- 服务层 `bulk_authorize` 签名改为接收 `items` 序列(传输解耦结构保留,决策 7)。

### 12.3 数据契约冻结(决策 8)

`app_login_binding_bulk_config` 表(§7):`default_expires_policy/custom_days/enabled` 冻结停用——代码不再读写,DDL 不动、存量数据保留,后续清理另立任务;唯一活字段 `enabled_remote`。
