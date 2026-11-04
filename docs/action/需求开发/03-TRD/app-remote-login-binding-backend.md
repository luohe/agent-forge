# App 远程一键登录态授权 — 后端 TRD

> 状态: 已确认 | 日期: 2026-11-04

## 关联文档

- PRD: [app-remote-login-binding](../02-PRD/app-remote-login-binding.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(11 项决策为本 TRD 唯一权威依据)
- 前端 TRD: [app-remote-login-binding-frontend](./app-remote-login-binding-frontend.md)
- 同域 TRD: [agent-service-api-backend](./agent-service-api-backend.md)(Service API decorator / ApiTokenCache 模式参考)
- v2 TRD: [app-bulk-login-binding](./app-bulk-login-binding.md)(`bulk_authorize` 服务函数签名冻结源头)
- 接口契约(待写): [app-remote-login-binding](../05-接口与数据契约/app-remote-login-binding.md)

## 概述

为 app-bulk-login-binding v2 的**远程通路本体**实现后端。`OfflineLoginBindingService.bulk_authorize` 签名零变化(决策 7 的传输解耦兑现),所有新逻辑收敛到 controller + 新建 service adapter 层。

**新增**:

1. `ApiTokenType.OFFLINE_LOGIN_BINDING = 'offline_login_binding'` 枚举值(token 前缀 `olb-`)
2. `api_tokens` 表 `created_by UUID NULL` + `name VARCHAR(255) NULL` 两列(决策 11 + name 标识)
3. `api_tokens.type` 列宽 `VARCHAR(16)` → `VARCHAR(32)`(枚举值 `'offline_login_binding'` 21 字符超出现有列宽)
4. `app_login_binding_bulk_config` 表 `selections JSON NULL` 一列(决策 7)
5. Service API 远程端点 `POST /v1/login-bindings/manage/bulk-authorize`(决策 3)
6. Console `POST /apps/<app_id>/api-keys` Payload 扩展(`type` + `name`)
7. Console `GET/PUT /apps/<app_id>/login-binding-bulk-config` 改造为 selections 读写(决策 7/8)

**冻结语义(v2 不变)**:

- `enabled_remote` 字段保留在 DDL 与 GET 响应形状中(向后兼容),**任何代码路径不再读取/写入**(决策 5)
- `default_expires_policy / custom_days / enabled` 三冻结列同 v2 状态,不动

## 模块结构

```
api/
├── models/
│   ├── enums.py                                        [改] ApiTokenType + OFFLINE_LOGIN_BINDING
│   └── model.py                                        [改] ApiToken + created_by + name, type 列宽 32
├── migrations/versions/
│   ├── 2026_11_04_1500-20261105olbkey_api_tokens_olb_support.py         [新]
│   └── 2026_11_04_1501-20261105olbsel_bulk_config_add_selections.py     [新]
├── controllers/
│   ├── console/
│   │   ├── apikey.py                                   [改] POST 接 ApiKeyCreatePayload; ApiKeyItem + name/masked token
│   │   └── app/login_binding_bulk_config.py            [改] PUT 改 {selections}; GET 响应 + selections
│   └── service_api/
│       ├── __init__.py                                 [改] import offline_login_bindings
│       └── app/
│           ├── error.py                                [改] +4 个新错误类
│           └── offline_login_bindings.py               [新] POST /v1/login-bindings/manage/bulk-authorize
└── services/
    └── offline_login_binding/
        ├── bulk_config_service.py                      [改] upsert 接 selections; 增加 validate_row_selections
        ├── remote_bulk_service.py                      [新] selections → BulkAuthorizeItem 展开(决策 6)
        └── service.py                                  [不动] bulk_authorize 签名零变化(决策 7)
```

## 核心设计

### 3.1 `ApiTokenType` 扩展(决策 1)

`api/models/enums.py:386`:

```python
class ApiTokenType(StrEnum):
    APP = "app"
    DATASET = "dataset"
    OFFLINE_LOGIN_BINDING = "offline_login_binding"
```

**`EnumText` 列宽问题**:`ApiToken.type` 当前 `EnumText(ApiTokenType, length=16)`(api/models/model.py:2365),但 `'offline_login_binding'` 是 21 字符 — Postgres 上 INSERT 会被拒。migration 同步扩列宽到 32。

### 3.2 Schema 变更(决策 11 + 决策 7)

#### 3.2.1 migration A `20261105olbkey_api_tokens_olb_support`

```python
def upgrade():
    # 列宽 16 → 32,为 'offline_login_binding' 让位
    op.alter_column("api_tokens", "type", type_=sa.String(32), existing_type=sa.String(16), existing_nullable=False)
    op.add_column("api_tokens", sa.Column("created_by", StringUUID(), nullable=True))
    op.add_column("api_tokens", sa.Column("name", sa.String(255), nullable=True))

def downgrade():
    op.drop_column("api_tokens", "name")
    op.drop_column("api_tokens", "created_by")
    op.alter_column("api_tokens", "type", type_=sa.String(16), existing_type=sa.String(32), existing_nullable=False)
```

字段语义:

| 字段 | 来源 | 消费方 |
|---|---|---|
| `created_by` | console POST 时落 `current_account.id`(决策 11);历史行 / 旧类型可保持 NULL | 远程端点反查 `Account` 作 `bulk_authorize(account, ...)` |
| `name` | console POST 可选;`type='app'/'dataset'` 历史行 NULL | GET 列表展示;olb- 类型在多把 key 时区分用途 |

#### 3.2.2 migration B `20261105olbsel_bulk_config_add_selections`

```python
def upgrade():
    op.add_column(
        "app_login_binding_bulk_config",
        sa.Column("selections", sa.JSON(), nullable=True),
    )

def downgrade():
    op.drop_column("app_login_binding_bulk_config", "selections")
```

**`selections` blob 形状**(决策 7):

```json
{
  "version": 1,
  "items": [
    {
      "scope_type": "service_api" | "trigger",
      "scope_id": "<app_id 或 trigger_id>",
      "tool_id": "<ApiToolProvider id>",
      "registered_domain": "<注册域>",
      "declaration_type": "forward" | "exchange",
      "selected": true,
      "user_expires_policy": "follow_cookie" | "custom_days" | null,
      "custom_days": 30 | null
    }
  ]
}
```

- `version: 1` 是当前唯一版本;后续演进提供 schema 迁移兜底(决策 7)。
- `selected=true` 且 `user_expires_policy=NULL` 表示"本次一键授权沿用该行 binding 现存策略"(决策 6)。
- `selections=NULL` 表示**从未在 ⚙ 弹窗保存过**;`items=[]` 表示"保存过但全去勾" — 两者在语义上不同。

### 3.3 `ApiToken` 模型更新

`api/models/model.py:2353`:

```python
class ApiToken(Base):
    __tablename__ = "api_tokens"
    ...
    type: Mapped[ApiTokenType] = mapped_column(EnumText(ApiTokenType, length=32), nullable=False)  # 16→32
    token: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by = mapped_column(StringUUID, nullable=True)
    last_used_at = mapped_column(sa.DateTime, nullable=True)
    ...
```

### 3.4 Console `POST /apps/<app_id>/api-keys` 扩展

`api/controllers/console/apikey.py:69-132` 改造:

```python
class ApiKeyCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["app", "offline_login_binding"] = "app"
    name: str | None = Field(default=None, min_length=1, max_length=255)

class ApiKeyItem(ResponseModel):
    id: str
    type: str
    token: str          # POST 响应: 完整; GET 响应: olb- 类型 masked
    name: str | None = None
    last_used_at: int | None = None
    created_at: int | None = None
```

**关键设计**.

| 设计点 | 决策 |
|---|---|
| 上限 | 复用基类 `max_keys`,但改成 per-type 派生:`{"app": 10, "offline_login_binding": 2, "dataset": 10}`;超限 → 400 `max_keys_exceeded`(决策 10) |
| name 必填 | 仅对 `type='offline_login_binding'` 可省略,后端自动命名 `key-{N}`(N 从 1 递增);`type='app'/'dataset'` name 可填但不强制,为兼容旧 UI |
| token 完整值 | POST 响应用完整 token;GET 响应对 `olb-` 前缀做 mask(`olb-****XXXX` 后 4 位),决策 1 "一次性显示"|
| `created_by` | POST 总落 `current_account.id` |
| `type='dataset'` | 本期不接(由 `DatasetApiKeyListResource` 独立承担) |

**GET 列表的 mask 实现**(决策 1 「一次性显示不可回读」):

```python
def _mask_olb_token(token: str, type_: ApiTokenType) -> str:
    if type_ == ApiTokenType.OFFLINE_LOGIN_BINDING and token.startswith("olb-"):
        return token[:4] + "****" + token[-4:]
    return token
```

仅 `_get_api_key_list` 应用;`_create_api_key` 返回完整 token(post 一次性展示)。

**对既有 App/Dataset ApiKey 行为的兼容性保证**:
- 老 body(无) → `type='app'`,与现行 UI 一致
- `DatasetApiKeyListResource` 不动(独立资源)

### 3.5 Service API 远程端点(决策 3)

新文件 `api/controllers/service_api/app/offline_login_bindings.py`:

```python
"""POST /v1/login-bindings/manage/bulk-authorize — 远程一键授权 (v3)

凭证: `olb-{24}` (决策 1), 通过 `Authorization: Bearer` 传入。
cookies: `Cookie:` header 显式携带 (决策 2), 仅本调用栈存活, 不落 log/PG/Redis (B5.6 红线)。
items: 不接收 body — 由 server 从 `app_login_binding_bulk_config.selections` 展开 (决策 7)。
"""

@service_api_ns.route("/login-bindings/manage/bulk-authorize")
class OfflineLoginBindingBulkAuthorizeApi(Resource):
    @service_api_ns.doc("remote_bulk_authorize_login_bindings")
    def post(self):
        started = time.monotonic()
        api_token = _validate_olb_token()                # §3.5.1, 401 forbidden_token_type
        app_model, tenant_model = _load_app_and_tenant(api_token)
        _check_rate_limit(app_id=app_model.id)            # §3.5.2, 429 + Retry-After
        cookies = _request_cookies_dict()                 # §3.5.3, 400 invalid_param
        account = _load_key_owner(api_token)              # §3.5.4, 403 forbidden_operator
        # §3.5.5: 展开 selections (决策 7/9) → §3.5.6 bulk_authorize → §3.5.7 audit log → 200
```

#### 3.5.1 `_validate_olb_token()`(决策 1 / 9)

```python
def _validate_olb_token() -> ApiToken:
    auth_header = request.headers.get("Authorization")
    if not auth_header or " " not in auth_header:
        raise Unauthorized("Authorization header must be provided and start with 'Bearer'")
    scheme, token = auth_header.split(None, 1)
    if scheme.lower() != "bearer":
        raise Unauthorized("Authorization scheme must be 'Bearer'")
    api_token = db.session.scalar(select(ApiToken).where(ApiToken.token == token).limit(1))
    if api_token is None:
        raise Unauthorized("Invalid API token")
    if api_token.type != ApiTokenType.OFFLINE_LOGIN_BINDING:
        raise ForbiddenTokenTypeError()
    record_token_usage(token, "offline_login_binding")
    return api_token
```

**不走 ApiTokenCache**:60 次/分/ App 调用频率下 DB 压力可接受;保留 Cache 后续优化空间。删除 key 时 `ApiTokenCache.delete` 已经做但本路径不依赖。

#### 3.5.2 `_check_rate_limit()`(决策 10 / PRD US-6)

- 上限:**60 次/分/App**;key 级不限制(`max_keys=2` 已上限化)
- 实现:Redis ZSET 滑窗(`zadd` + `zremrangebyscore + zcard`),与 `wraps.py::cloud_edition_billing_rate_limit_check` 同模式
- key 形状:`olb_bulk_rate_limit:{app_id}`,TTL 120s
- 超限 → `RateLimitExceededError`(wire `rate_limit_exceeded`, 429),Response 头 `Retry-After: 60`

#### 3.5.3 `_request_cookies_dict()`(决策 2)

复用 console v2 同形 helper(`api/controllers/console/app/offline_login_bindings.py:263`),从 `flask.request.cookies` 取字典。

空 → 400 `invalid_param` "Cookie header must be provided"(决策 4 的远程等效:具象化必填凭证)。

#### 3.5.4 `_load_key_owner()`(决策 11)

```python
def _load_key_owner(api_token: ApiToken) -> Account:
    if api_token.created_by is None:
        raise ForbiddenOperatorError("token missing created_by — issued before v3?")
    account = db.session.get(Account, api_token.created_by)
    if account is None:
        raise ForbiddenOperatorError("olb- key owner no longer exists")
    return account
```

#### 3.5.5 selections 展开(决策 6 / 7 / 9)

新文件 `api/services/offline_login_binding/remote_bulk_service.py`:

```python
class RemoteBulkSelectionError(OfflineLoginBindingError):
    """selections blob 展开失败 — controller 翻 400 invalid_param。"""

def expand_selections_to_items(
    *, app: App, tenant_id: str, selection_settings: dict, session: Session,
) -> list[BulkAuthorizeItem]:
    """按决策 6 展开 selections 到 BulkAuthorizeItem。

    - `selected=false` 行跳过
    - 行内 `user_expires_policy` 非 NULL → 直接用
    - 行内 `user_expires_policy` NULL  → 回源 binding 现存 policy (决策 6 fallback);
      binding 行也不存在 → RemoteBulkSelectionError (理论不可达,防御)
    - 展开后 items 为空 → RemoteBulkSelectionError("no selected rows")
      (决策 4 在远程的对应物:管理员保存过但全去勾)
    """
```

controller 逻辑:

```python
session = Session(db.engine, expire_on_commit=False)
try:
    config = AppLoginBindingBulkConfigService.get_by_app(
        tenant_id=app_model.tenant_id, app_id=app_model.id, session=session,
    )
    if config is None or config.selections is None:
        raise BulkSelectionNotFoundError()  # 决策 9
    items = expand_selections_to_items(
        app=app_model, tenant_id=app_model.tenant_id,
        selection_settings=config.selections, session=session,
    )
    result = OfflineLoginBindingService.bulk_authorize(
        app=app_model, tenant_id=app_model.tenant_id,
        account=account, cookies=cookies, items=items, session=session,
    )
    session.commit()
    _audit(...)
    return _serialize_remote_bulk_result(result), 200
finally:
    session.close()
```

#### 3.5.6 `bulk_authorize` 调用(决策 7 兑现)

签名零变化 — 直接复用 [api/services/offline_login_binding/service.py:1521](../../../../api/services/offline_login_binding/service.py):

```python
OfflineLoginBindingService.bulk_authorize(
    app=app_model, tenant_id=..., account=..., cookies=..., items=..., session=session,
)
```

#### 3.5.7 Audit log(B5.6 红线)

```python
logger.info(
    "event=remote_bulk_authorize tenant_id=%s app_id=%s api_token_id_prefix=%s "
    "operator_account_id=%s items_count=%d succeeded_count=%d failed_count=%d duration_ms=%d result=%s",
    tenant_model.id, app_model.id, api_token.token[:12],
    account.id, result.total_rows, len(result.succeeded), len(result.failed),
    duration_ms, "ok" if not result.failed else "partial_failed",
)
```

- `api_token_id_prefix` = `token[:12]` = `'olb-Ab3dF9k2'`(8 位随机 + 'olb-' 前缀,决策 1 审计)
- **不**落完整 token / cookies / items 细节(PRD US-8 / Sticky 红线)

#### 3.5.8 200 响应序列化

与 console v2 `_serialize_bulk_result` 同形状(`api/controllers/console/app/offline_login_bindings.py:799`),`remote_bulk_service._serialize_remote_bulk_result` 收敛 — 不复用 console helper 以保持 Service API 模块独立。

### 3.6 Console `GET/PUT /apps/<app_id>/login-binding-bulk-config` 改造(决策 7/8)

`api/controllers/console/app/login_binding_bulk_config.py` 改造。

#### 3.6.1 PUT Payload 由 `{enabled_remote}` → `{selections}`

```python
class RowSelectionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_type: Literal["service_api", "trigger"]
    scope_id: str = Field(min_length=1)
    tool_id: str = Field(min_length=1)
    registered_domain: str = Field(min_length=1)
    declaration_type: Literal["forward", "exchange"]
    selected: bool
    user_expires_policy: Literal["follow_cookie", "custom_days"] | None = None
    custom_days: int | None = Field(default=None, ge=1, le=90)

class SelectionSettingsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    items: list[RowSelectionPayload] = Field(..., min_length=1)

class BulkConfigPayload(BaseModel):
    """v3 端点形状 (决策 7)。"""
    model_config = ConfigDict(extra="forbid")
    selections: SelectionSettingsPayload
```

**行级校验**(`services/offline_login_binding/bulk_config_service.py::validate_row_selections` 新函数):

- `selected=true` 且 `user_expires_policy` 非 NULL → 走 `validate_policy_consistency`(已有),不配套 → 400 `invalid_policy`
- `selected=true` 且 `user_expires_policy=NULL` → 接受(决策 6 fallback 到 binding)
- `selected=false` 行 → 校验其形状但不做策略校验
- `items` 至少 1 行(Pydantic `min_length=1`)

#### 3.6.2 `upsert` 签名变换

```python
@staticmethod
def upsert(
    *, tenant_id: str, app_id: str,
    selections: dict[str, Any],   # SelectionSettingsPayload.model_dump()
    updated_by: str, session: Session,
) -> AppLoginBindingBulkConfig:
    """v3: 单字段由 enabled_remote 改为 selections。
    `enabled_remote` 字段不再写(决策 5), INSERT 占位走 schema default False。
    """
    config.selections = selections
    config.updated_by = updated_by
    session.flush()
```

**不再接 `enabled_remote` 参数**;console 端 Pydantic `extra="forbid"` 拒绝旧字段(向后不兼容,但 v2 UI 已隐藏开关,无生产 caller)。v2 modal 隐藏 remote 开关说明见 [web/features/agent-v2/agent-detail/access/components/bulk-login-binding/bulk-authorize-modal.tsx:58-60](../../../../web/features/agent-v2/agent-detail/access/components/bulk-login-binding/bulk-authorize-modal.tsx).

#### 3.6.3 GET 响应形状扩展

```python
def _serialize_config(config: AppLoginBindingBulkConfig) -> dict[str, Any]:
    return {
        "id": config.id,
        "tenant_id": config.tenant_id,
        "app_id": config.app_id,
        # 冻结字段向后兼容返回 (决策 5 / 契约 §12.3)
        "default_expires_policy": config.default_expires_policy.value,
        "custom_days": config.custom_days,
        "enabled": config.enabled,
        "enabled_remote": config.enabled_remote,
        # 新字段
        "selections": config.selections,  # dict | None
        "updated_by": config.updated_by,
        "created_at": config.created_at.isoformat() if config.created_at else None,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }
```

`selections=NULL` 时前端解释为"从未设置"(与 `404 bulk_config_not_found` 等价但很新),决策 7。

### 3.7 Service API 错误类新增(决策 1/3/4/9/11)

`api/controllers/service_api/app/error.py` 追加:

```python
class ForbiddenTokenTypeError(BaseHTTPException):
    error_code = "forbidden_token_type"
    description = "This token type is not allowed for this endpoint"
    code = 401

class BulkSelectionNotFoundError(BaseHTTPException):
    error_code = "bulk_selection_not_found"
    description = "Bulk selection not configured for this app. Please ask an admin to configure via console."
    code = 404

class InvalidParamError(BaseHTTPException):
    error_code = "invalid_param"
    description = "Cookie header must be provided"
    code = 400

class ForbiddenOperatorError(BaseHTTPException):
    error_code = "forbidden_operator"
    description = "The olb- key owner account no longer exists"
    code = 403

class RateLimitExceededError(BaseHTTPException):
    error_code = "rate_limit_exceeded"
    description = "Too many requests for this app. Try again later."
    code = 429
```

### 3.8 Service API 路由注册

`api/controllers/service_api/__init__.py` 加到 import 列表:

```python
from .app import (
    annotation, app, audio, completion, conversation, file, file_preview,
    message, offline_login_bindings, site,
)
```

## 修改清单

| 文件 | 变更 | 决策依据 |
|---|---|---|
| `api/models/enums.py` | `ApiTokenType` + `OFFLINE_LOGIN_BINDING` | 决策 1 |
| `api/models/model.py` | `ApiToken` + `created_by` + `name`;`type` 列宽 32 | 决策 11 + 列宽问题 |
| `api/migrations/versions/20261105olbkey_*` | ALTER `api_tokens` | 决策 11 |
| `api/migrations/versions/20261105olbsel_*` | ALTER `app_login_binding_bulk_config` | 决策 7 |
| `api/services/offline_login_binding/bulk_config_service.py` | `upsert` 签名换 selections;+ `validate_row_selections` | 决策 7 |
| `api/services/offline_login_binding/remote_bulk_service.py` | 新:`expand_selections_to_items` | 决策 6 |
| `api/controllers/console/apikey.py` | POST 接 payload;GET 响应 mask olb- token;`max_keys` per-type | 决策 1/10 |
| `api/controllers/console/app/login_binding_bulk_config.py` | PUT 接 `{selections}`;GET 加 `selections` | 决策 7/8 |
| `api/controllers/service_api/app/error.py` | +5 错误类 | 决策 1/4/9/11 |
| `api/controllers/service_api/app/offline_login_bindings.py` | 新:远程端点 + rate limit + audit | 决策 1-11 |
| `api/controllers/service_api/__init__.py` | import 新模块 | 决策 3 |

## 配置变更

无新增环境变量。Redis 复用现有 `redis_client`(rate limit key 前缀 `olb_bulk_rate_limit:{app_id}`)。

## 验证方式

分层 TDD(`uv run --project api pytest`):

| 层 | 覆盖目标 | 测试文件 |
|---|---|---|
| model | migration 应用;`ApiTokenType` 新枚举 round-trip | `tests/unit_tests/services/offline_login_binding/test_migrations.py` |
| service(`remote_bulk_service`) | 展开规则(selected 过滤 / policy fallback / 空 selection / 行无 binding 回源时失败) | `tests/unit_tests/services/offline_login_binding/test_remote_bulk_service.py` |
| service(`bulk_config_service`) | `upsert(selections)` 收敛为 UPDATE / 并发首配置 IntegrityError SAVEPOINT 退路径 | `tests/unit_tests/services/offline_login_binding/test_bulk_config_service.py`(扩展) |
| Controller(Service API) | `/v1/login-bindings/manage/bulk-authorize` HTTP 契约全错码(401/403/404/400/429) + 200 路径;Session cookie 不落 log | `tests/unit_tests/controllers/service_api/app/test_offline_login_bindings.py` |
| Controller(Console) | `PUT /login-binding-bulk-config` selections 校验/合作形状;`POST /api-keys` 上限 / 命名 / type 分流 / GET mask | `tests/unit_tests/controllers/console/app/test_login_binding_bulk_config.py` + `tests/unit_tests/controllers/console/test_apikey.py` |
| 红线 | 调用栈外 cookies 泄漏扫描(log capture,response body,redis key 命名) | 单测断言 |

完整端到端手测清单(08-测试验收时整理):颁发 → 调用 → 删除 → 再调;跨设备 ⚙ 弹窗同步;rate limit 突破观察 header;olb- 与 app- 混用拦截。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `EnumText` 列宽扩充在存量大表上锁表 | migration 慢/拒绝写入 | Postgres `ALTER COLUMN TYPE VARCHAR(32)` 同 varchar → 一般 instant;低峰执行 |
| `enabled_remote` PUT breaking | 老前端 400 | v2 UI 已隐藏 remote 开关(modal.tsx:58),无生产 caller;返回形状保留该字段向后兼容 |
| rate limit Redis 故障 | 429 误拦 | Redis fallback 模式同既有;catch `RedisError` 放行并 log warning(fail-open 与本系统其他路径一致) |
| `expand_selections_to_items` binding 回源竞态 | 行被撤销瞬间展开错 | `really rare path` → RemoteBulkSelectionError → 400;caller 重试时会因 binding 不存在让 service 抛 not_eligible |
| `created_by` Account 删除 | 403 forbidden_operator | 决策 11 明示此语义;运维 Runbook 要求 key 删除前确认 owner 身份 |
| Cookie 中混入调用方自己的 session | 把 console session 当业务 session | 文档明示"caller 必须显式构造 Cookie header,不要默认 client session cookie";UI 颁发展示样例警告 |

## 不做(本端/本需求)

- 消费侧自动化(trigger runtime 感知 401 主动回调):v4 立项
- OpenAPI / SDK / doc site 接线
- `allowed_remote_callers` 白名单启用
- `api_token_grants` / scope 层机制
- 删除 DDL 中 `enabled_remote` 列(二期)
