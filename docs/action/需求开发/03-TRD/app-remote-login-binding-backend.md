# App 远程一键登录态授权 — 后端 TRD

> 状态: 进行中 (v3.5, 决策 12 方向调整已落地) | 日期: 2026-11-05

**v3.5 修订 (2026-11-05,决策 12):** ⚙ 设置弹窗与 `app_login_binding_bulk_config.selections`
持久化链路**整体下线**;一键授权改为**按 scope 粒度**(Service API 一个入口、Trigger
一个入口),console 与远程端点共用同一展开模块 `scope_bulk_items`。本文档已按 v3.5
代码事实改写;v3 selections 方案仅存于 git 历史(`8a48a7ff`~`8ad3c028`)。

## 关联文档

- PRD: [app-remote-login-binding](../02-PRD/app-remote-login-binding.md)
- **决策记录: [app-remote-login-binding-decisions](../10-决策记录/app-remote-login-binding-decisions.md)**(11 项决策为本 TRD 唯一权威依据)
- 前端 TRD: [app-remote-login-binding-frontend](./app-remote-login-binding-frontend.md)
- 同域 TRD: [agent-service-api-backend](./agent-service-api-backend.md)(Service API decorator / ApiTokenCache 模式参考)
- v2 TRD: [app-bulk-login-binding](./app-bulk-login-binding.md)(`bulk_authorize` 服务函数签名冻结源头)
- 接口契约(待写): [app-remote-login-binding](../05-接口与数据契约/app-remote-login-binding.md)

## 概述

为 app-bulk-login-binding v2 的**远程通路本体**实现后端。`OfflineLoginBindingService.bulk_authorize` 签名零变化(决策 7 的传输解耦兑现),所有新逻辑收敛到 controller + 共享展开模块 `scope_bulk_items`。

**新增 (v3.5 定稿形态)**:

1. `ApiTokenType.OFFLINE_LOGIN_BINDING = 'offline_login_binding'` 枚举值(token 前缀 `olb-`)
2. `api_tokens` 表 `created_by UUID NULL` + `name VARCHAR(255) NULL` 两列(决策 11 + name 标识)
3. `api_tokens.type` 列宽 `VARCHAR(16)` → `VARCHAR(32)`(枚举值 `'offline_login_binding'` 21 字符超出现有列宽)
4. Console 按 scope 一键授权端点 ×2:`POST /apps/<app_id>/offline-login-bindings/bulk-authorize/service-api` 与 `.../triggers`(决策 12)
5. Service API 远程按 scope 一键授权端点 ×2:`POST /v1/login-bindings/manage/service-api/bulk-authorize` 与 `.../triggers/bulk-authorize`(决策 12)
6. Console `POST /apps/<app_id>/api-keys` Payload 扩展(`type` + `name`)
7. `services/offline_login_binding/scope_bulk_items.py`:按 scope 从当前 eligibility 实时展开 `BulkAuthorizeItem`(行策略沿用现存 binding,缺失走 `follow_cookie`)

**v3.5 删除(冗余全清,决策 12)**:

- `controllers/console/app/login_binding_bulk_config.py`(GET/PUT selections 端点)
- `models/app_login_binding_bulk_config.py` + `app_login_binding_bulk_config` 表 DDL
  两条 migration(`20261103appbulk` / `20261105olbsel`;均**未推送**,直接删文件,
  `20261105olbkey.down_revision` 改回 `20261031offlb`)
- `services/offline_login_binding/bulk_config_service.py`
  (`validate_policy_consistency` / `BulkConfigInvalidPolicyError` 迁入 `service.py`)
- `services/offline_login_binding/remote_bulk_service.py`(selections 展开器)
- wire code `bulk_selection_not_found`(404)随之删除

## 模块结构

```
api/
├── models/
│   ├── enums.py                                        [改] ApiTokenType + OFFLINE_LOGIN_BINDING
│   └── model.py                                        [改] ApiToken + created_by + name, type 列宽 32
├── migrations/versions/
│   └── 2026_11_04_1500-20261105olbkey_api_tokens_olb_support.py         [新] down_revision=20261031offlb
├── controllers/
│   ├── console/
│   │   ├── apikey.py                                   [改] POST 接 ApiKeyCreatePayload; ApiKeyItem + name/masked token
│   │   └── app/offline_login_bindings.py               [改] bulk-authorize 拆 service-api/triggers 两端点
│   └── service_api/
│       ├── __init__.py                                 [改] import offline_login_bindings
│       └── app/
│           ├── error.py                                [改] +4 个新错误类(不带 Error 后缀)
│           └── offline_login_bindings.py               [新] 远程 manage/{service-api,triggers}/bulk-authorize
└── services/
    └── offline_login_binding/
        ├── scope_bulk_items.py                         [新] 按 scope eligibility 展开 items(决策 12)
        └── service.py                                  [改] +validate_policy_consistency/_list_eligibility_all_scopes 加 scope_filter;bulk_authorize 签名不变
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

#### 3.2.2 ~~migration B `20261105olbsel_bulk_config_add_selections`~~【v3.5 已删除】

v3 的 `app_login_binding_bulk_config.selections` 持久化链路随决策 12 整体下线;
`20261103appbulk`(建表)与 `20261105olbsel`(加列)两条 migration **从未推送**,
直接删除文件,`20261105olbkey.down_revision` 改回 `20261031offlb`。
已应用过这两条 migration 的本地库需手工修复:

```sql
UPDATE alembic_version SET version_num='20261105olbkey';
DROP TABLE IF EXISTS app_login_binding_bulk_config;
```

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

### 3.5 Service API 远程端点(决策 3 / 12)

新文件 `api/controllers/service_api/app/offline_login_bindings.py`,**v3.5 拆两个无 body 端点**:

```python
"""POST /v1/login-bindings/manage/{service-api,triggers}/bulk-authorize — 远程按 scope 一键授权

凭证: `olb-{24}` (决策 1), 通过 `Authorization: Bearer` 传入。
cookies: `Cookie:` header 显式携带 (决策 2), 仅本调用栈存活, 不落 log/PG/Redis (B5.6 红线)。
items: 不接收 body — 由 server 按 scope 从当前 eligibility 实时展开 (决策 12),
       与 console 按钮端点共用 scope_bulk_items 模块。
"""

@service_api_ns.route("/login-bindings/manage/service-api/bulk-authorize")
class OfflineLoginBindingServiceApiBulkAuthorizeApi(Resource):
    def post(self):
        return _run_remote_bulk_authorize(scope_type=OfflineLoginBindingScope.SERVICE_API)

@service_api_ns.route("/login-bindings/manage/triggers/bulk-authorize")
class OfflineLoginBindingTriggerBulkAuthorizeApi(Resource):
    def post(self):
        return _run_remote_bulk_authorize(scope_type=OfflineLoginBindingScope.TRIGGER)
```

共享 handler `_run_remote_bulk_authorize(scope_type)`:

```python
api_token = _validate_olb_token(session=session)    # §3.5.1, 401 forbidden_token_type
app_model = _load_app(api_token=api_token, ...)     # token.app_id 反查
_check_rate_limit(app_id=app_model.id)              # §3.5.2, 429 + Retry-After
cookies = _request_cookies_dict()                   # §3.5.3, 空 → 400 invalid_param
account = _load_key_owner(api_token=api_token, ...) # §3.5.4, 403 forbidden_operator
items = build_scope_bulk_items(scope_type=...)      # §3.5.5, 空展开 → 400 invalid_param
result = OfflineLoginBindingService.bulk_authorize(...)  # §3.5.6
session.commit()
# §3.5.7 audit log → 200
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

#### 3.5.5 按 scope 展开 items(决策 12)

新文件 `api/services/offline_login_binding/scope_bulk_items.py`(替代 v3 已删除的
`remote_bulk_service.expand_selections_to_items`,console 与远程端点共用):

```python
class ScopeBulkItemsError(OfflineLoginBindingError):
    """展开后为空 — scope 下没有任何可授权行;controller 翻 400 invalid_param。"""

def build_scope_bulk_items(
    *, app: App, tenant_id: str, cookies: Mapping[str, str],
    scope_type: OfflineLoginBindingScope, session: Session,
    desired_config_loader: Callable[..., Any] | None = None,
) -> list[BulkAuthorizeItem]:
    """把 scope_type 段当前 eligibility 行展开成 BulkAuthorizeItem。

    - 展开链复用 service.py::_list_eligibility_all_scopes(scope_filter=...)
      (与 bulk_authorize 同一条展开路径,不自建第二份避免语义漂移);
    - 行策略(v3.5 决策): eligibility 行命中现存 binding → 沿用其
      policy/custom_days(一键授权是重捕获,不重置用户策略);binding 缺失
      → follow_cookie;
    - 空展开 → ScopeBulkItemsError。
    """
```

`service.py::_list_eligibility_all_scopes` 新增 `scope_filter` 参数 — 过滤
`TRIGGER` 时跳过 service_api 段 schema 解析,过滤 `SERVICE_API` 时跳过
AppTrigger 循环,避免按钮语义之外的无用展开开销。

controller 逻辑(共享 handler):

```python
with session_factory.create_session() as session:
    api_token = _validate_olb_token(session=session)
    app_model = _load_app(api_token=api_token, session=session)
    _check_rate_limit(app_id=app_model.id)
    cookies = _request_cookies_dict()
    if not cookies:
        raise InvalidParam("Cookie header must be provided")
    account = _load_key_owner(api_token=api_token, session=session)
    try:
        items = build_scope_bulk_items(
            app=app_model, tenant_id=str(api_token.tenant_id),
            cookies=cookies, scope_type=scope_type, session=session,
        )
    except ScopeBulkItemsError as e:
        raise InvalidParam(str(e)) from e
    result = OfflineLoginBindingService.bulk_authorize(
        app=app_model, tenant_id=..., account=account,
        cookies=cookies, items=items, session=session,
    )
    session.commit()
return _serialize_remote_bulk_result(result), 200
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

与 console v2 `_serialize_bulk_result` 同形状(`api/controllers/console/app/offline_login_bindings.py:799`),本模块自带 `_serialize_remote_bulk_result` — 不复用 console helper 以保持 Service API 模块独立。

### 3.6 Console 按 scope 一键授权端点(决策 12)

`GET/PUT /apps/<app_id>/login-binding-bulk-config`(v3 selections 配置端点)
**随决策 12 整组删除**,`controllers/console/app/login_binding_bulk_config.py`
文件不存在。前端两个操作入口(Service API 卡片 / Trigger 卡片)各调一个无 body 端点:

```
POST /apps/<uuid:app_id>/offline-login-bindings/bulk-authorize/service-api
POST /apps/<uuid:app_id>/offline-login-bindings/bulk-authorize/triggers
```

实现在 `controllers/console/app/offline_login_bindings.py`,共享 handler
`_run_scope_bulk_authorize(app_model, scope_type)`:

```python
items = build_scope_bulk_items(app=app_model, tenant_id=..., cookies=..., scope_type=..., session=session)
result = OfflineLoginBindingService.bulk_authorize(app=..., tenant_id=..., account=..., cookies=..., items=..., session=session)
session.commit()
return _serialize_bulk_result(result), 200
```

错误翻译:

| service 异常 | HTTP | 说明 |
|---|---|---|
| `ScopeBulkItemsError`(空展开) | 400 `invalid_param` | scope 下无可授权行,捕获不触达,rollback |
| `BulkConfigInvalidPolicyError` | 400 `invalid_policy` | policy × custom_days 不配套(现居 `service.py`) |
| `BulkItemsDuplicateError` / `BulkItemNotEligibleError` | 400 `invalid_param` | items 与 eligibility 漂移(防御性,展开自同一条路径理论不可达) |
| 行级失败 | 200 + `failed[]` 聚合 | best-effort,成功行照常提交 |

`InvalidParam` / `InvalidPolicy` 两个 HTTP 异常类从被删的
`login_binding_bulk_config` **迁入** `offline_login_bindings.py`
(类名 snake_case = wire code 的命名约定不变)。

旧 v2 items 驱动端点 `POST /offline-login-bindings/bulk-authorize`(body 带
items)同步下线 — 前端 modal/settings-store 在 Stage C 一并删除。

### 3.7 Service API 错误类新增(决策 1/3/4/9/11)

`api/controllers/service_api/app/error.py` 追加。**类名刻意不带 `Error` 后缀** —
`ExternalApi.handle_http_exception` 的 wire `code` 由**类名 snake_case 推导**
(不读 `error_code` 字段);v3 文本中的 `*Error` 命名被实测驳回,重命名即破坏契约:

```python
class ForbiddenTokenType(BaseHTTPException):   # 401 forbidden_token_type
    error_code = "forbidden_token_type"
    description = "This token type is not allowed for this endpoint"
    code = 401

class InvalidParam(BaseHTTPException):         # 400 invalid_param
    error_code = "invalid_param"
    description = "Cookie header must be provided"
    code = 400

class ForbiddenOperator(BaseHTTPException):    # 403 forbidden_operator
    error_code = "forbidden_operator"
    description = "The olb- key owner account no longer exists"
    code = 403

class RateLimitExceeded(BaseHTTPException):    # 429 rate_limit_exceeded + Retry-After: 60
    error_code = "rate_limit_exceeded"
    description = "Too many requests for this app. Try again later."
    code = 429
```

v3 的 `BulkSelectionNotFound`(404 `bulk_selection_not_found`)随 selections
链路下线删除;v3.5 空展开落在 `invalid_param`。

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
| `api/migrations/versions/20261105olbkey_*` | ALTER `api_tokens`;`down_revision=20261031offlb` | 决策 11 + v3.5 链重接 |
| ~~`api/migrations/versions/2026110{3appbulk,5olbsel}_*`~~ | **已删除**(未推送,直接删文件) | 决策 12 |
| ~~`api/models/app_login_binding_bulk_config.py`~~ | **已删除** | 决策 12 |
| ~~`api/services/offline_login_binding/bulk_config_service.py`~~ | **已删除**;`validate_policy_consistency` / `BulkConfigInvalidPolicyError` 迁入 `service.py` | 决策 12 |
| ~~`api/services/offline_login_binding/remote_bulk_service.py`~~ | **已删除**,由 `scope_bulk_items.py` 替代 | 决策 12 |
| `api/services/offline_login_binding/scope_bulk_items.py` | 新:`build_scope_bulk_items`(按 scope eligibility 展开,console/远程共用) | 决策 12 |
| `api/services/offline_login_binding/service.py` | +`validate_policy_consistency`;`_list_eligibility_all_scopes` 加 `scope_filter`;`bulk_authorize` 签名**不变** | 决策 7/12 |
| `api/controllers/console/apikey.py` | POST 接 payload;GET 响应 mask olb- token;`max_keys` per-type | 决策 1/10 |
| ~~`api/controllers/console/app/login_binding_bulk_config.py`~~ | **已删除** | 决策 12 |
| `api/controllers/console/app/offline_login_bindings.py` | bulk-authorize 拆 service-api/triggers 两端点;迁入 `InvalidParam`/`InvalidPolicy` | 决策 12 |
| `api/controllers/service_api/app/error.py` | +4 错误类(不带 Error 后缀) | 决策 1/4/9/11 |
| `api/controllers/service_api/app/offline_login_bindings.py` | 新:远程 manage/{service-api,triggers}/bulk-authorize + rate limit + audit | 决策 1-12 |
| `api/controllers/service_api/__init__.py` | import 新模块 | 决策 3 |

## 配置变更

无新增环境变量。Redis 复用现有 `redis_client`(rate limit key 前缀 `olb_bulk_rate_limit:{app_id}`)。

## 验证方式

分层 TDD(`uv run pytest`,在 `api/` 目录执行):

| 层 | 覆盖目标 | 测试文件 |
|---|---|---|
| model / apikey | `olb-` type 创建 / mask / per-type 上限(2 把) | `tests/unit_tests/controllers/console/test_apikey.py` |
| service(`scope_bulk_items`) | scope 过滤(互不混入 / 多 trigger 各一行)/ binding 策略沿用 / 无 binding 走 follow_cookie / 空展开 / 租户不穿越 | `tests/unit_tests/services/offline_login_binding/test_scope_bulk_items.py` |
| service(`bulk_authorize`) | items 校验 / SAVEPOINT 行级隔离 / best-effort 聚合 | `tests/unit_tests/services/offline_login_binding/test_bulk_authorize.py`(v2 既有,零变化) |
| Controller(Service API) | token 校验 / owner / rate limit / scope 端点分派 / wire envelope;**404 `bulk_selection_not_found` 用例已删** | `tests/unit_tests/controllers/service_api/app/test_offline_login_bindings.py` |
| Controller(Console) | 两端点 scope 透传 / items 直通 / 错误翻译(invalid_param / invalid_policy) / wire envelope | `tests/unit_tests/controllers/console/app/test_offline_login_bindings_bulk.py` |
| 红线 | 调用栈外 cookies 泄漏扫描(log capture,response body,redis key 命名) | 单测断言 |

完整端到端手测清单(08-测试验收时整理):颁发 → 两 scope 端点分别调用 → 删除 → 再调;rate limit 突破观察 header;olb- 与 app- 混用拦截;空 scope 400。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `EnumText` 列宽扩充在存量大表上锁表 | migration 慢/拒绝写入 | Postgres `ALTER COLUMN TYPE VARCHAR(32)` 同 varchar → 一般 instant;低峰执行 |
| 本地库残留已删 migration 版本号 | `db upgrade` 报 Can't locate revision | §3.2.2 手工两条 SQL 修复(仅影响应用过 v3 中间态的本地库) |
| rate limit Redis 故障 | 429 误拦 | Redis fallback 模式同既有;catch `RedisError` 放行并 log warning(fail-open 与本系统其他路径一致) |
| 按钮时刻与捕获时刻 eligibility 漂移 | 行被撤销瞬间捕获失败 | 行级失败聚合 reason_code 返回 200(best-effort),UI 提示重试 |
| `created_by` Account 删除 | 403 forbidden_operator | 决策 11 明示此语义;运维 Runbook 要求 key 删除前确认 owner 身份 |
| Cookie 中混入调用方自己的 session | 把 console session 当业务 session | 文档明示"caller 必须显式构造 Cookie header,不要默认 client session cookie";UI 颁发展示样例警告 |

## 不做(本端/本需求)

- 消费侧自动化(trigger runtime 感知 401 主动回调):v4 立项
- OpenAPI / SDK / doc site 接线
- `allowed_remote_callers` 白名单启用
- `api_token_grants` / scope 层机制
- 删除 DDL 中 `enabled_remote` 列(二期)
