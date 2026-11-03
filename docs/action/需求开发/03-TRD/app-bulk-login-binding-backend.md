# App 级一键登录态授权 — 后端 TRD

> 状态: 已完成 | 日期: 2026-11-03(v2 修订:行级策略 + items payload + 配置端点缩容,见 §9;v2.1 1 天兜底见 §5.5;M1-M7 已验收,commit f48d0668)

## 关联文档

- 需求来源: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)
- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)(FR 与验收矩阵以它为准)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)(下称 ADR,决策以编号引用)
- 前端 TRD: [app-bulk-login-binding-frontend](./app-bulk-login-binding-frontend.md)(M5 的 web 侧)
- 同源机制平移方: [service-api-login-binding-backend](./service-api-login-binding-backend.md)、[trigger-login-binding-backend](./trigger-login-binding-backend.md)
- 接口与数据契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)(错误 envelope / 字段语义以它为准)
- 交互与流程: [app-bulk-login-binding](../06-交互与流程/app-bulk-login-binding.md)
- 任务拆解: [app-bulk-login-binding](../07-任务拆解与排期/app-bulk-login-binding.md)

## 概述

本文档覆盖 `api/` 侧全部新增:**独立配置表 `app_login_binding_bulk_config`**(ADR 决策 6)、**配置读写 console API**、**服务层 `bulk_authorize` 批量协调器**(ADR 决策 7: 与传输解耦)、**Console bulk-authorize 端点**。所有改造**纯增量**,不改写 `OfflineLoginBinding` model、`capture_forward / capture_exchange / recapture / resume`、回放链路、trigger / service-api 面板后端。

本文档是实施方案,不是当前代码事实。实现前以代码和测试为准。**分支建议: `feat/app-bulk-login-binding`。**

## 修订记录(2026-11-03 TRD 评审)

评审发现初版 4 个 Blocker + 8 个 Major,按代码事实全部修正:

| 编号 | 初版问题 | 修订后 |
|---|---|---|
| B1 | 虚构 `BulkExpiresPolicy` 枚举(含代码已下线的 `max_cap`) | **直接复用 `UserExpiresPolicy`**(`api/models/offline_login_binding.py`),无新增枚举;取值域二值 |
| B2 | 假设 active 行重捕获抛 `UniqueConstraintError` 重试 | 真实语义:唯一约束是**硬约束**,`recapture()` 可对 any-status 行**幂等原位 UPDATE**;bulk 按行分流 `resume(无绑定)/recapture(有绑定)`,单行事务 revoke→capture 重试只留作并发安全网 |
| B3 | `ThreadPoolExecutor` 共享 Flask request proxy + SQLAlchemy Session | **串行执行**;Session 由 controller 注入、controller commit(与既有端点同构) |
| B4 | 私改 ADR 签名为 `cookie_provider: Callable` | 回退为 ADR 钉死的 `cookies: Mapping[str, str]`;`capture_forward/exchange` 本身按声明 cookie_name 从 dict 取值,不需要 provider 抽象 |
| M1 | 装饰器链残缺 | 完整链:`@login_required → @account_initialization_required → @setup_required → @rbac_permission_required(APP, CREDENTIAL_CREATE) → @get_app_model`,`current_account_with_tenant()` 取租户 |
| M2 | 错误信封自创 | 复用 console 既有风格:`BaseHTTPException` 子类 + `@console_ns.errorhandler` |
| M3 | 未交代 declaration / exchange_url 来源 | 每行显式 `load_declaration` / `load_exchange_url`(均接受 trigger 或 scope 参数) |
| M4 | 虚构 `list_triggers_of_app` | 直接 `select(AppTrigger).where(tenant_id=, app_id=)`;service_api 行 `runtime_role=PUBLISHED`、trigger 行缺省 PREVIEW |
| M5 | 虚构异常 `MissingForwardCookieError / TargetRejectedError / UniqueConstraintError` | 真实映射:`MissingCookieError` / `ToolInvokeError`(按 message 子串分 401/403→target_rejected、超时/连接→target_unreachable)/ `ToolSSRFError`→ssrf_blocked / `IntegrityError`(安全网) |
| M8 | 配置表加 FK CASCADE/SET NULL | 对齐兄弟表 `offline_login_bindings` 风格:**model 层无 ForeignKey**,纯 `StringUUID` 列 + 唯一约束 + 复合索引;边界由应用层 + PRD §6 条目负责 |

Minor 同步修: 异常命名 `BulkConfigMissingError / BulkDisabledError`、`BulkAuthorizeResult` 与响应 `summary` 增加 `duration_ms`、补审计结构化日志、删除虚构的 180s 超时。

**修订记录(2026-11-03 M2 实现期)**:

| 编号 | 问题 | 修订后 |
|---|---|---|
| M9 | 2 处声称错误信封由 `BaseHTTPException.data` 直接渲染 | 实测 `ExternalApi.handle_http_exception`(`api/libs/external_api.py:34`)对 `HTTPException` **忽略 `e.data`**,wire `code` 由**异常类名 snake_case 推导**(`UnauthorizedAndForceLogout` 同约定);因此 HTTP 异常类命名必须使 `snake_case(类名) == 契约 code`:`BulkConfigNotFound`(404)、`BulkConfigMissing`(404)、`BulkDisabled`(400)、`InvalidPolicy`(400),**不带 `HTTPError` 后缀**且**不在类名后加 `Error`**(否则 wire 出现 `..._error` / `..._http_error` 尾巴)。该约定由 wire 渲染测试锁定 |
| M10 | §7 骨架自创 `BulkConfigMissingHTTPError / BulkDisabledHTTPError` 于 sibling 文件 | T4 端点直接从 `controllers.console.app.login_binding_bulk_config` import 已实现的 `BulkConfigMissing` / `BulkDisabled`,保持单一定义 |
| M11 | 未提及测试基建的 `import X.Y.Z as w` 陷阱 | `controllers/console/__init__.py` 执行 `from .app import app` 后包属性 `controllers.console.app` 被重绑定为 `app.py` 子模块;测试/代码中必须用 `from controllers.console.app import <module>` 形态(`import a.b.c.d as x` 的 IMPORT_FROM 属性链会拿到 app.py)。controller 测试用 monkeypatch 模块级 `Session` + `db` stub 替换真实引擎 |

**修订记录(2026-11-03 M3 实现期)**:

| 编号 | 问题 | 修订后 |
|---|---|---|
| M12 | §5.5 直接调 `recapture()` → 缺 cookie 行会被误报成功 | 实测 `recapture()`(`service.py`)`except OfflineLoginBindingError` **内部吞咽**含 `MissingCookieError` 在内的全部领域异常并返回原 binding(单行端点"失败 → 不改原 binding 返原行"语义);bulk 决策 3 的行级失败信号会丢。修订:`_capture_row_in_txn` 分流 A 在调用 `recapture` **之前**按 recapture 自身取值规则自检声明 cookie(`source_user_token_in != "cookie"` 或值缺失 → `MissingCookieError` 冒泡),失败码精确保真。已知残余:exchange sink 空捕获(`"exchange 未捕获到任何 cookie/header"`)同样被吞咽记"成功",与单行端点信号质量一致,接受 |
| M13 | §5.1 签名漏测试注入缝;结果模型落点未定 | ① `bulk_authorize` 追加 `perform_exchange_fn: Callable \| None = None`,与 `capture_exchange`/`recapture` 同位置"仅测试注入"习惯一致,单测不 mock 模块全局;② `BulkRowSuccess/Failure/BulkAuthorizeResult/_BulkRowInput` 以 `@dataclass(frozen=True)` 落在 `service.py`,与 `EligibilityRow` 同址,不新开 `bulk_types.py`;③ `service.py` ↔ `bulk_config_service.py` 循环 import(bulk_config 已 import 本模块 `OfflineLoginBindingError`)由 `bulk_authorize` **体内延迟 import** 消解,controller 侧直接从 `bulk_config_service` import 配置异常 |
| M14 | §8 矩阵未提示注册域折叠对多行用例几何的影响 | eligibility 按**注册域**(PSL 折叠)去重是既有行为(决策 5.6);"1 forward 成功 + 1 forward 缺 cookie + 1 exchange 失败"这类多行用例里,三行必须占**三个独立注册域**(`alpha.io` / `beta.io` / `gamma.io`);同族子域(`ok.example.com` / `boom.example.com`)会折叠成同一域被去重成一行,用例几何静默坍缩 |

## 1. 范围与里程碑映射

| 里程碑(PRD §11) | 本文档章节 | 说明 |
|---|---|---|
| M1 配置表 + service upsert/get | §2 Migration、§3 Model 与配置服务 | model 单测 + 服务单测 |
| M2 Console 配置读写 API | §4 GET/PUT 端点 | curl 走通两种策略 + 404 + 400 + 403 |
| M3 服务层 bulk_authorize | §5 协调器 + §6 行捕获 | 服务层单测:forward/exchange/部分失败/recapture/并发重试安全网 |
| M4 Console bulk-authorize 端点 | §7 路由 + errorhandler | curl 走通全场景 |
| M5 前端按钮 + 配置 Modal | 见前端 TRD | — |
| M6 验收 | PRD §7 全勾 + 回归 | — |

各里程碑独立提交(stage commits),不 push 由用户决定。

## 2. Migration(M1)

新 revision,`down_revision` = 当前主线 head(实施时取最新)。

`upgrade()`:

```python
def upgrade() -> None:
    op.create_table(
        "app_login_binding_bulk_config",
        sa.Column("id", StringUUID, primary_key=True),
        sa.Column("tenant_id", StringUUID, nullable=False),
        sa.Column("app_id", StringUUID, nullable=False),
        sa.Column("default_expires_policy", sa.String(16), nullable=False),
        sa.Column("custom_days", sa.Integer, nullable=True),
        sa.Column("enabled", sa.Boolean, server_default=sa.text("true"), nullable=False),
        sa.Column("enabled_remote", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column("updated_by", StringUUID, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime,
            server_default=sa.func.current_timestamp(),
            onupdate=sa.func.current_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("tenant_id", "app_id", name="uq_app_login_binding_bulk_config"),
        sa.Index("idx_app_login_binding_bulk_config_app", "tenant_id", "app_id"),
    )
```

**约束决策(ADR 决策 6):**

- **model 层无 ForeignKey**:与兄弟表 `offline_login_bindings`(`api/models/offline_login_binding.py` 的 `__table_args__` 只有主键 + 唯一约束 + 索引,无任何 FK)保持同风格。App 删除时的清理策略在 PRD §6 条目记录,不在 schema 层建级联。
- **`policy × custom_days` 一致性逻辑放应用层**(Pydantic validator + service 防御),不下推 DB CHECK。
- **`enabled / enabled_remote` 由 schema 默认值承担**(TRUE / FALSE);一期无 UI 修改入口。
- **不**为 `app_id` 加单独索引——`(tenant_id, app_id)` 复合索引已覆盖。
- **不**与 `offline_login_bindings` 建外键——一对一关系由 `(tenant_id, app_id)` 唯一约束承担。

`downgrade()`:`DROP TABLE app_login_binding_bulk_config`。新表无存量数据,降级零成本。

## 3. Model 与配置服务(M1)

### 3.1 新 model 文件

`api/models/app_login_binding_bulk_config.py`:

```python
"""App 级一键登录态授权配置。

领域定位:
- 与 `OfflineLoginBinding` 同级,是「该 App 的批量授权策略」领域对象,不是 App 本体属性
- 配置演化与未来远程调用扩展(allowed_remote_callers 等)的预期存储点
- updated_by/updated_at 独立审计,不污染 App.updated_*
- 风格对齐 OfflineLoginBinding:无 ForeignKey,纯 StringUUID 列 + 应用层校验

参考 ADR 决策 6/7。
"""

from api.models.offline_login_binding import UserExpiresPolicy  # 复用,不新枚举

class AppLoginBindingBulkConfig(TypeBase):
    __tablename__ = "app_login_binding_bulk_config"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="app_login_binding_bulk_config_pkey"),
        sa.UniqueConstraint("tenant_id", "app_id", name="uq_app_login_binding_bulk_config"),
        sa.Index("idx_app_login_binding_bulk_config_app", "tenant_id", "app_id"),
    )

    id: Mapped[str] = mapped_column(StringUUID, insert_default=lambda: str(uuid4()), init=False)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    default_expires_policy: Mapped[UserExpiresPolicy] = mapped_column(
        EnumText(UserExpiresPolicy, length=16), nullable=False
    )
    custom_days: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    enabled_remote: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    updated_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp(), init=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.current_timestamp(), onupdate=func.current_timestamp(), init=False
    )
```

注册到 `api/models/__init__.py` 导出清单;**同时 import 进 `api/models/__init__.py` 供 Alembic autogenerate 比对**(与既有 model 同样式)。

### 3.2 配置服务(独立文件)

`api/services/offline_login_binding/bulk_config_service.py`,与 `OfflineLoginBindingService` 同级、职责单一:

```python
class BulkConfigError(OfflineLoginBindingError):  # 与领域异常同基类
    """bulk 配置错误基类。"""

class BulkConfigMissingError(BulkConfigError):
    """未配置 → controller 翻 404 bulk_config_missing / bulk_config_not_found。"""

class BulkConfigInvalidPolicyError(BulkConfigError):
    """策略与 custom_days 不配套 → controller 翻 400 invalid_policy。"""

class BulkDisabledError(BulkConfigError):
    """config.enabled=False → controller 翻 400 bulk_disabled。"""


class AppLoginBindingBulkConfigService:
    @staticmethod
    def get_by_app(*, tenant_id: str, app_id: str, session: Session) -> AppLoginBindingBulkConfig | None: ...

    @staticmethod
    def require(*, tenant_id: str, app_id: str, session: Session) -> AppLoginBindingBulkConfig:
        """未配置 → 抛 BulkConfigMissingError。被 bulk_authorize 使用。"""

    @staticmethod
    def upsert(
        *,
        tenant_id: str,
        app_id: str,
        default_expires_policy: UserExpiresPolicy,
        custom_days: int | None,
        updated_by: str,
        session: Session,
    ) -> AppLoginBindingBulkConfig: ...
```

`upsert` 实现:**先 `SELECT ... FOR UPDATE` 按 (tenant_id, app_id) 查,有则 UPDATE、无则 INSERT**;并发首配置时由唯一约束兜底,INSERT 在 `session.begin_nested()` SAVEPOINT 内 flush,catch `IntegrityError` 后仅回退 SAVEPOINT(不动外层事务,与 §5 行隔离红线同机制)并重读对手行改走 UPDATE——两个并发 PUT 收敛为单行、都成功。policy × custom_days 一致性在 service 内再校验一次(防御 controller 绕过),不一致抛 `BulkConfigInvalidPolicyError`。

RBAC 与 tenant 边界:调用方(controller)已完成 `credential.create` 校验与 tenant 推导,service 只按显式参数执行(与 `OfflineLoginBindingService` 同约定)。

## 4. Console 配置读写 API(M2)

新文件 `api/controllers/console/app/login_binding_bulk_config.py`,与 `offline_login_bindings.py` 同级包;注册进 `api/controllers/console/app/__init__.py`。

**装饰器链(与既有端点完全一致,顺序不可换):**

```python
@login_required
@account_initialization_required
@setup_required
@rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
@get_app_model
```

读取类(GET)可用 `CREDENTIAL_USE`;写入类(PUT)与 bulk-authorize 用 `CREDENTIAL_CREATE`。租户与账号经 `current_account_with_tenant()` 取得,**不**从请求体/header 读。

### 4.1 GET

```
GET /console/api/apps/<uuid:app_id>/login-binding-bulk-config
→ 200 { id, tenant_id, app_id, default_expires_policy, custom_days, enabled,
        enabled_remote, updated_by, created_at, updated_at }
→ 404 bulk_config_not_found
```

### 4.2 PUT(upsert)

```
PUT /console/api/apps/<uuid:app_id>/login-binding-bulk-config
Body: { default_expires_policy: "follow_cookie" | "custom_days", custom_days: int? }
→ 200 同 GET
→ 400 invalid_policy(策略与 custom_days 不配套)
→ 400 invalid_param(Pydantic 校验失败,ExternalApi ValueError 处理器)
→ 403 RBAC 不足
```

**Pydantic schema**:

```python
class BulkConfigPayload(BaseModel):
    default_expires_policy: Literal["follow_cookie", "custom_days"]   # 与 UserExpiresPolicy 对齐,二值
    custom_days: int | None = Field(default=None, ge=1, le=90)

    @model_validator(mode="after")
    def _consistency(self):
        if self.default_expires_policy == "custom_days":
            if self.custom_days is None:
                raise ValueError("custom_days required when policy=custom_days")
        elif self.custom_days is not None:
            raise ValueError("custom_days must be null unless policy=custom_days")
        return self
```

Pydantic `ValidationError` 是 `ValueError` 子类,冒泡到 `ExternalApi` 已注册的 `handle_value_error` → **400 `{"code": "invalid_param", "message": str(e), "status": 400}`**(console 统一风格,见 `api/libs/external_api.py`);service 层 `BulkConfigInvalidPolicyError` 由 controller 显式翻译为 `InvalidPolicy`(400,类名 snake_case 即 wire code `invalid_policy`);GET 未配置翻 404 `BulkConfigNotFound`(wire code `bulk_config_not_found`)。**不注册**任何 per-endpoint `@console_ns.errorhandler`——`BaseHTTPException` 子类经 api 级 `handle_http_exception` 渲染为 `{"code","message","status"}`;**关键机制(修订记录 M9)**:`handle_http_exception` 对 `HTTPException` 忽略 `e.data`,wire `code` 由**异常类名 snake_case 推导**,故本需求全部 HTTP 异常类按"类名 == 契约 code"命名(如 `class BulkConfigNotFound(BaseHTTPException)`,不带 `Error` / `HTTPError` 后缀),并用 wire 渲染测试锁定。

**读写语义**:PUT 是 upsert(存在更新、不存在创建),GET 未配置返回 404,不隐式默认。

## 5. 服务层 bulk_authorize(M3,核心)

在 `api/services/offline_login_binding/service.py` 的 `OfflineLoginBindingService` 上新增静态方法。**不改写**既有 `capture_forward / capture_exchange / list_eligibility / recapture / resume`。

### 5.1 公开签名(ADR 决策 7: 传输解耦)

```python
@dataclass
class BulkRowSuccess:
    scope_type: OfflineLoginBindingScope
    scope_id: str
    tool_id: str
    tool_title: str
    registered_domain: str
    binding_id: str
    effective_expires_at: int

@dataclass
class BulkRowFailure:
    scope_type: OfflineLoginBindingScope
    scope_id: str
    tool_id: str
    tool_title: str
    registered_domain: str
    reason_code: str   # missing_cookie | target_rejected | target_unreachable | ssrf_blocked | internal_error
    message: str

@dataclass
class BulkAuthorizeResult:
    total_rows: int
    succeeded: list[BulkRowSuccess]
    failed: list[BulkRowFailure]
    duration_ms: int

@staticmethod
def bulk_authorize(
    *,
    app: App,
    tenant_id: str,
    account: Account,
    cookies: Mapping[str, str],          # caller 显式携带(console controller 从 request.cookies 提取的 dict)
    session: Session,                     # controller 注入;capture flush 到该 session,controller 统一 commit
    desired_config_loader: Callable[..., Any] | None = None,   # 测试注入,与 list_eligibility 对齐
    perform_exchange_fn: Callable[..., bool] | None = None,    # 仅测试注入(修订记录 M13),透传 capture_exchange / recapture
) -> BulkAuthorizeResult: ...
```

**签名约束(决策 7,不得偏离):**

- **不**接受 `policy / custom_days` 参数——从 `app_login_binding_bulk_config` 内部读;
- **不**接触 Flask `request` / `session` 对象——cookies 已抽象成 `Mapping[str, str]`;
- **不**开远程调用路径(一期无远程 caller)。

### 5.2 实现流程(串行)

```python
started = time.monotonic()

# 1) 配置读取(决策 6)
cfg = AppLoginBindingBulkConfigService.require(tenant_id=tenant_id, app_id=str(app.id), session=session)
if not cfg.enabled:
    raise BulkDisabledError("bulk authorize disabled for this app")
policy, custom_days = cfg.default_expires_policy, cfg.custom_days

# 2) 枚举全部 scope 的 eligibility 行(静态helper,见 §5.3)
rows = OfflineLoginBindingService._list_eligibility_all_scopes(
    tenant_id=tenant_id, app=app, session=session,
    cookies=dict(cookies),                      # 顺算 cookie_natural_* 不影响,透传即可
    desired_config_loader=desired_config_loader,
)

# 3) 串行行隔离(决策 3 尽力而为 + Blocker 3 修订:不开线程池)
succeeded: list[BulkRowSuccess] = []
failed: list[BulkRowFailure] = []
for row in rows:
    outcome = OfflineLoginBindingService._capture_row_safe(
        row=row, app=app, tenant_id=tenant_id, account=account,
        cookies=cookies, policy=policy, custom_days=custom_days, session=session,
    )
    if isinstance(outcome, BulkRowSuccess):
        succeeded.append(outcome)
    else:
        failed.append(outcome)

result = BulkAuthorizeResult(
    total_rows=len(rows), succeeded=succeeded, failed=failed,
    duration_ms=int((time.monotonic() - started) * 1000),
)

# 4) 审计结构化日志(每次 bulk 一条,无明文)
logger.info(
    "bulk_authorize tenant_id=%s app_id=%s account_id=%s total=%d succeeded=%d failed=%d duration_ms=%d",
    tenant_id, app.id, account.id, result.total_rows, len(succeeded), len(failed), result.duration_ms,
)
return result
```

**串行合理性(B3 修订理由)**:`capture_exchange` 走 SSRF 有超时控制,典型 App 3-5 个 trigger × 1-3 工具,总耗时秒级;线程池共享 SQLAlchemy Session + Flask 请求 proxy 的复杂度/风险远超收益。未来行数上去再评估异步端点(PRD §10 已列)。

### 5.3 静态 helper: 全 scope 枚举

```python
@dataclass
class _BulkRowInput:
    scope_type: OfflineLoginBindingScope      # trigger | service_api
    scope_id: str
    trigger: AppTrigger | None                 # service_api 行为 None
    runtime_role: RuntimeRole | None           # service_api 显式 PUBLISHED;trigger 缺省 None(内部 PREVIEW)
    tool_id: str
    tool_title: str
    registered_domain: str
    declaration_type: Literal["forward", "exchange"]
    cookie_name: str | None                    # forward 且 source_user_token_in=="cookie" 时有值
    current_binding: OfflineLoginBinding | None

@staticmethod
def _list_eligibility_all_scopes(*, tenant_id, app, session, cookies, desired_config_loader=None) -> list[_BulkRowInput]:
    rows: list[_BulkRowInput] = []

    # service_api scope(与 console PUBLISHED 面板一致)
    for er in OfflineLoginBindingService.list_eligibility(
        tenant_id=tenant_id, app=app,
        scope_type=OfflineLoginBindingScope.SERVICE_API, scope_id=str(app.id),
        runtime_role=RuntimeRole.PUBLISHED, session=session,
        desired_config_loader=desired_config_loader, request_cookies=cookies,
    ):
        rows.append(_BulkRowInput(
            scope_type=OfflineLoginBindingScope.SERVICE_API, scope_id=str(app.id),
            trigger=None, runtime_role=RuntimeRole.PUBLISHED,
            tool_id=er.tool_id, tool_title=er.tool_title, registered_domain=er.registered_domain,
            declaration_type=er.declaration_type, cookie_name=er.cookie_name,
            current_binding=er.current_binding,
        ))

    # 所有 trigger scope(trigger 面板 runtime_role 缺省 PREVIEW)
    triggers = session.scalars(
        select(AppTrigger).where(AppTrigger.tenant_id == tenant_id, AppTrigger.app_id == app.id)
    ).all()
    for trigger in triggers:
        for er in OfflineLoginBindingService.list_eligibility(
            tenant_id=tenant_id, app=app, trigger=trigger, session=session,
            desired_config_loader=desired_config_loader, request_cookies=cookies,
        ):
            rows.append(_BulkRowInput(
                scope_type=OfflineLoginBindingScope.TRIGGER, scope_id=str(trigger.id),
                trigger=trigger, runtime_role=None,
                tool_id=er.tool_id, tool_title=er.tool_title, registered_domain=er.registered_domain,
                declaration_type=er.declaration_type, cookie_name=er.cookie_name,
                current_binding=er.current_binding,
            ))
    return rows
```

**决策:**

- **工具粒度保留,域粒度按 scope 去重已由 `list_eligibility` 完成**;bulk 行 = `list_eligibility` 输出原样搬运。
- **`EligibilityRow.current_binding` 直接复用**——bulk 行 recapture / 新授权的分流凭据就是它,不需再查 PG。
- **枚举失败 tolerate**:`list_eligibility` 内部已做单 schema 解析失败的行级容错,整体不抛;AppTrigger 查询失败则整体 500(配置级错误,不是行级)。

### 5.4 行级 `_capture_row_safe`(行隔离 + 真实分流)

```python
@staticmethod
def _capture_row_safe(*, row, app, tenant_id, account, cookies, policy, custom_days, session):
    """行隔离包装:任何异常翻成 BulkRowFailure,不向上传播。"""

    def _fail(reason_code: str, message: str) -> BulkRowFailure:
        return BulkRowFailure(
            scope_type=row.scope_type, scope_id=row.scope_id,
            tool_id=row.tool_id, tool_title=row.tool_title,
            registered_domain=row.registered_domain,
            reason_code=reason_code, message=message,
        )

    # 行级 SAVEPOINT:begin_nested 的 __exit__ 负责 ROLLBACK TO SAVEPOINT,
    # except 分支**不需要也无法**显式 session.rollback()(那会毁掉前面成功行的 flush)。
    try:
        with session.begin_nested():
            binding = OfflineLoginBindingService._capture_row_in_txn(
                row=row, app=app, tenant_id=tenant_id, account=account,
                cookies=cookies, policy=policy, custom_days=custom_days, session=session,
            )
        return BulkRowSuccess(
            scope_type=row.scope_type, scope_id=row.scope_id,
            tool_id=row.tool_id, tool_title=row.tool_title,
            registered_domain=row.registered_domain,
            binding_id=binding.id, effective_expires_at=binding.effective_expires_at,
        )

    # ─── 并发安全网(正常 bulk 内不触发;与单行授权并发时才可能撞)───
    except IntegrityError:
        try:
            with session.begin_nested():
                binding = OfflineLoginBindingService._capture_row_in_txn(
                    row=row, app=app, tenant_id=tenant_id, account=account,
                    cookies=cookies, policy=policy, custom_days=custom_days, session=session,
                    retry_after_conflict=True,
                )
            return BulkRowSuccess(...同上...)
        except OfflineLoginBindingError:
            logger.warning("bulk_authorize row retry failed scope=%s/%s domain=%s tool=%s",
                           row.scope_type.value, row.scope_id, row.registered_domain, row.tool_id)
            return _fail("internal_error", "retry after conflict failed")

    # ─── 行级失败映射(真实异常;SAVEPOINT 已自动回滚该行)───
    except MissingCookieError as e:
        return _fail("missing_cookie", f"cookie {e.cookie_name} not in request")
    except ToolSSRFError as e:
        return _fail("ssrf_blocked", str(e))
    except ToolInvokeError as e:
        msg = (e.message or "").lower()
        reason = "target_rejected" if any(k in msg for k in ("401", "403", "unauthor", "forbidden", "状态码: 4"))
                 else "target_unreachable"
        return _fail(reason, str(e))
    except OfflineLoginBindingError as e:
        return _fail("internal_error", type(e).__name__)
    except Exception as e:  # 兜底:不崩溃整个 bulk
        logger.exception("bulk_authorize row unexpected error scope=%s/%s domain=%s",
                         row.scope_type.value, row.scope_id, row.registered_domain)
        return _fail("internal_error", type(e).__name__)
```

**SAVEPOINT 语义**:`session.begin_nested()` 为每行开 `SAVEPOINT`,成功离开 `with` 时 `RELEASE`,异常时自动 `ROLLBACK TO SAVEPOINT`——只回滚该行 flush,前面成功行的 flush 状态保留;controller 最后 `session.commit()` 一次性落库。**实现红线:`_capture_row_safe` 及其下游禁止调用 `session.rollback()` / `session.commit()`**(那会破坏行隔离语义或越过 controller 的 commit 边界);`capture_*` / `recapture` 全部是 flush-only,符合该约束。

### 5.5 行内分流 `_capture_row_in_txn`

```python
@staticmethod
def _capture_row_in_txn(*, row, app, tenant_id, account, cookies, policy, custom_days, session, retry_after_conflict=False):
    """在 caller 给的 SAVEPOINT 事务里完成一行的捕获。flush-only,不 commit。"""

    # 决策 2: 无短路、无选项——有既有行(任意 status)一律 recapture,
    # effective_expires_at 按当前时间和配置策略重算(weekly 刷新的意义所在)
    b = row.current_binding
    if retry_after_conflict:
        # 并发安全网:行枚举后 binding 可能已被并发请求改变,重查最新行
        b = OfflineLoginBindingService._find_binding_by_domain(
            session, tenant_id=tenant_id, scope_type=row.scope_type,
            scope_id=row.scope_id, registered_domain_value=row.registered_domain,
        )

    # 分流 A: 有既有行(任意 status)→ recapture 幂等原位 UPDATE
    if b is not None:
        # recapture 需要 declaration + (exchange 时) exchange_url
        declaration = OfflineLoginBindingService.load_declaration(
            tenant_id=tenant_id, app=app, trigger=row.trigger,
            tool_id=row.tool_id, declaration_type=row.declaration_type,
            runtime_role=row.runtime_role, session=session,
        )
        if declaration is None:
            raise DeclarationNotFoundError(f"tool {row.tool_id} no longer declares x-login-{row.declaration_type}")
        exchange_url = ""
        if row.declaration_type == "exchange":
            exchange_url = OfflineLoginBindingService.load_exchange_url(
                tenant_id=tenant_id, app=app, trigger=row.trigger,
                tool_id=row.tool_id, runtime_role=row.runtime_role, session=session,
            )
        return OfflineLoginBindingService.recapture(
            tenant_id=tenant_id, binding=b, declaration=declaration,
            request_cookies=dict(cookies), user_expires_policy=policy, custom_days=custom_days,
            exchange_url=exchange_url, exchange_method="post",
            session=session,
        )

    # 分流 B: 无既有行 → 新授权(capture_forward / capture_exchange)
    declaration = OfflineLoginBindingService.load_declaration(
        tenant_id=tenant_id, app=app, trigger=row.trigger,
        tool_id=row.tool_id, declaration_type=row.declaration_type,
        runtime_role=row.runtime_role, session=session,
    )
    if declaration is None:
        raise DeclarationNotFoundError(...)
    if row.declaration_type == "forward":
        return OfflineLoginBindingService.capture_forward(
            tenant_id=tenant_id, app=app, account=account, declaration=declaration,
            registered_domain_value=row.registered_domain,
            request_cookies=dict(cookies),
            user_expires_policy=policy,
            scope_type=row.scope_type, scope_id=row.scope_id,
            custom_days=custom_days, session=session,
        )
    exchange_url = OfflineLoginBindingService.load_exchange_url(
        tenant_id=tenant_id, app=app, trigger=row.trigger,
        tool_id=row.tool_id, runtime_role=row.runtime_role, session=session,
    )
    return OfflineLoginBindingService.capture_exchange(
        tenant_id=tenant_id, app=app, account=account, declaration=declaration,
        registered_domain_value=row.registered_domain,
        user_expires_policy=policy,
        scope_type=row.scope_type, scope_id=row.scope_id,
        exchange_url=exchange_url, exchange_method="post",
        request_cookies=dict(cookies),
        custom_days=custom_days, session=session,
    )
```

**`retry_after_conflict=True`**(并发安全网专用):`_find_binding_by_domain` 重查该 (scope, domain) 的既有行(可能已被并发单行授权改成 revoked / 新 active),然后走分流 A 的 `recapture()`——recapture 对任意 status 行幂等原位 UPDATE,**不需要**显式先 revoke。**正常 bulk 流程不会进入此路径。**

**v2.1 exchange 未知自然寿命降级(决策 10,2026-11-03;兜底天数同日修订 30 天 → 1 天)**:bulk 不做逐行 preview,捕获前无法预知 exchange 行 Cookie 是否带 Expires;捕获层 `_parse_captures` 对无 Expires/Max-Age 的 session cookie 兜底为 `now + default_ttl_seconds`。实现接线:`_capture_row_in_txn` 对 exchange 行(分流 A/B 同规则)传 `default_ttl_seconds = _bulk_exchange_fallback_ttl(policy, custom_days)`——`follow_cookie` → 1 天(用户确认保守默认);`custom_days=N` → N 天(用户显式天数不被 lifecycle 1h 缺省地板截断)。真实 Expires 仍按捕获层优先级 1 胜出;三层 min 语义不变。单行端点不接该线(存量行为不动)。

### 5.6 cookies 提取(controller 侧职责,回退到 ADR 钉死的 Mapping)

Controller 从 flask `request.cookies` 提取**全量** cookie dict,直接透传给 service。**不**按 forward 行过滤——`capture_forward` / `capture_exchange` 内部已按声明的 `source_user_token_name` 从 dict 单键取值:

```python
# controller (复用既有 _request_cookies_dict 模式)
cookies = {str(k): str(v) for k, v in (request.cookies or {}).items()}
result = OfflineLoginBindingService.bulk_authorize(
    app=app_model, tenant_id=tenant_id, account=account, cookies=cookies, session=session,
)
```

`MissingCookieError` 在行级捕获,归入该行 failure;**不**尝试"预先扫描所有 forward 行所在 cookie 是否齐"——多此一举且会把行级错误前置成整体错误。

## 6. 数据流(端到端)

```
[Browser] 点"一键授权"
    │
    ▼
[Console Controller /bulk-authorize]
    ├─ @login_required → @account_initialization_required → @setup_required
    │   → @rbac_permission_required(APP, CREDENTIAL_CREATE) → @get_app_model
    ├─ account, tenant_id = current_account_with_tenant()
    ├─ cookies = {k: v for k, v in request.cookies.items()}     ← 仅当前 request 栈
    ├─ session = Session(db.engine, expire_on_commit=False)
    │   try:
    │       result = OfflineLoginBindingService.bulk_authorize(
    │           app=app_model, tenant_id=tenant_id, account=account,
    │           cookies=cookies, session=session,
    │       )
    │       session.commit()              ← 单行成功 flush 统一落库
    │   except BulkConfigMissingError:    ← 404 bulk_config_missing
    │   except BulkDisabledError:         ← 400 bulk_disabled
    │       session.rollback()
    │   finally: session.close()
    └─ return _serialize_result(result), 200
        │
        ▼
[Service bulk_authorize]
    ├─ cfg = AppLoginBindingBulkConfigService.require(...)             ← PG
    ├─ rows = _list_eligibility_all_scopes(app, session, cookies)      ← PG + schema
    │     ├─ service_api: list_eligibility(scope=SERVICE_API, runtime_role=PUBLISHED)
    │     └─ for trigger in AppTrigger.where(tenant, app):
    │            list_eligibility(trigger=trigger)  (runtime_role 缺省 PREVIEW)
    ├─ for row in rows:                       # 串行,行级 SAVEPOINT
    │     try:
    │         with session.begin_nested():
    │             binding = _capture_row_in_txn(row, ...)   ← flush-only
    │             → 分流(决策 2:无短路,一律重捕获):
    │                 有行(任意 status) → recapture()              ← 原位 UPDATE
    │                 无行              → capture_forward/exchange() ← INSERT
    │         succeeded.append(BulkRowSuccess(binding.id, ...))
    │     except MissingCookieError       → failed.append(reason=missing_cookie)
    │     except ToolInvokeError          → failed.append(reason=target_rejected|target_unreachable)
    │     except ToolSSRFError            → failed.append(reason=ssrf_blocked)
    │     except IntegrityError           → SAVEPOINT 内 revoke→capture 重试(并发安全网)
    │     except Exception                → failed.append(reason=internal_error) + 结构化日志
    ├─ logger.info("bulk_authorize tenant=%s app=%s total=%d succeeded=%d failed=%d duration_ms=%d")
    └─ return BulkAuthorizeResult(...)
        │
        ▼
[Controller] 翻译 → 200 { summary:{total_rows,succeeded,failed,duration_ms}, succeeded[], failed[] }
[Browser] toast 摘要 + 失败列表 + 逐行重试
```

**明文边界(与单行授权完全同红线)**:cookie value 仅在 console request 栈 → service 局部 `dict` → `capture_*` 内部 AES-GCM 封到 `wrapped_capture` 后立即出作用域。**不**落日志、**不**进 Celery、**不**经响应返回。`logger.info` 只含 metadata(tenant/app/row count/reason_code),**禁止** `cookies` dict 出现在任何 logger 调用。

## 7. Console bulk-authorize 端点(M4)

```
POST /console/api/apps/<uuid:app_id>/offline-login-bindings/bulk-authorize
Body: {}   // 空 body(策略全部从配置读)
→ 200 { summary, succeeded[], failed[] }
→ 404 bulk_config_missing
→ 400 bulk_disabled
→ 403 RBAC 不足
```

**Controller 骨架**(追加到 `api/controllers/console/app/offline_login_bindings.py`):

```python
# 错误 envelope 类在 M2 的 login_binding_bulk_config.py 中唯一定义并直接 import
# (命名约定见修订记录 M9:类名 snake_case == wire code,不带 Error/HTTPError 后缀)
from controllers.console.app.login_binding_bulk_config import BulkConfigMissing, BulkDisabled

# BaseHTTPException 经 api.errorhandler(HTTPException)(handle_http_exception) 统一
# 渲染为 {"code","message","status"};**不需要**在本模块注册任何 @console_ns.errorhandler。


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/bulk-authorize")
class OfflineLoginBindingBulkAuthorizeResource(Resource):
    @console_ns.doc("bulk_authorize_offline_login_bindings")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App):
        account, tenant_id = current_account_with_tenant()
        cookies = {str(k): str(v) for k, v in (request.cookies or {}).items()}

        session = Session(db.engine, expire_on_commit=False)
        try:
            result = OfflineLoginBindingService.bulk_authorize(
                app=app_model, tenant_id=str(tenant_id), account=account,
                cookies=cookies, session=session,
            )
            session.commit()
        except BulkConfigMissingError:
            session.rollback()
            raise BulkConfigMissing()
        except BulkDisabledError:
            session.rollback()
            raise BulkDisabled()
        finally:
            session.close()

        return {
            "summary": {
                "total_rows": result.total_rows,
                "succeeded": len(result.succeeded),
                "failed": len(result.failed),
                "duration_ms": result.duration_ms,
            },
            "succeeded": [
                {
                    "scope_type": r.scope_type.value,
                    "scope_id": r.scope_id,
                    "tool_id": r.tool_id,
                    "tool_title": r.tool_title,
                    "registered_domain": r.registered_domain,
                    "binding_id": r.binding_id,
                    "effective_expires_at": r.effective_expires_at,
                }
                for r in result.succeeded
            ],
            "failed": [
                {
                    "scope_type": r.scope_type.value,
                    "scope_id": r.scope_id,
                    "tool_id": r.tool_id,
                    "tool_title": r.tool_title,
                    "registered_domain": r.registered_domain,
                    "reason_code": r.reason_code,
                    "message": r.message,
                }
                for r in result.failed
            ],
        }, 200
```

**RBAC 边界**:`credential.create` 与单行授权一致(决策 5/7)。**tenant 边界**:`tenant_id` 从 `current_account_with_tenant()` 推出,**不**从请求读;所有 PG 查询(service 内部)按 `tenant_id` 过滤。

## 8. 测试计划

**新增单测(`api/tests/unit_tests/services/offline_login_binding/`):**

- `test_bulk_config_service.py`:upsert / get / require / 唯一约束并发 upsert(第二次 SELECT FOR UPDATE 拿锁)/ policy × custom_days 一致性(service 防御层)
- `test_bulk_authorize.py`:
  - forward-only 全成功(3 行,跨 service_api + 2 trigger;断言 cookies dict 只被读不修改)
  - exchange-only 全成功(2 行,`perform_exchange_fn` mock 200)
  - 混合:1 forward 成功 + 1 forward `MissingCookieError` + 1 exchange `ToolInvokeError("状态码: 401")` → 1 成功 2 失败,reason_code 分别 `missing_cookie` / `target_rejected`
  - `ToolSSRFError` → `ssrf_blocked`
  - active 行:一律 recapture 原位 UPDATE(binding.id 不变),effective_expires_at 按当前时间与配置策略重算;重复点击无 BindingConflictError、无重复行
  - revoked 行 → recapture 重置为 active
  - 单行失败不影响其他行(SAVEPOINT 语义断言:失败行 rollback,成功行落库)
  - 未配置 → `BulkConfigMissingError`;`enabled=False` → `BulkDisabledError`
  - 审计日志断言:`bulk_authorize` 单行 logger.info 调用,字段含 total/succeeded/failed/duration_ms,**不**含 cookies dict(用 `caplog` 检查)

**Controller 集成测试(`api/tests/unit_tests/controllers/console/app/`):**

- `test_login_binding_bulk_config.py`:GET 404 / PUT upsert / PUT invalid 400 / 无 RBAC 403 / `custom_days` 与 policy 不配套 400
- `test_offline_login_bindings_bulk.py`:POST 404 未配置 / POST 200 全成功 / POST 200 部分失败聚合 / POST 400 bulk_disabled / 403 / session.commit 调用一次成功 / BulkConfigMissingError 时 rollback

**Migration 测试(CI-owned)**:
- `alembic upgrade head` + `downgrade -1` 双向往返
- 既有 `offline_login_bindings` 行不受迁移影响

**回归:**
```
uv run --project api pytest api/tests/unit_tests/services/offline_login_binding -q
uv run --project api pytest api/tests/unit_tests/controllers/console/app -q
dev/reformat && dev/ty-check
```

## 9. 配置变更

**无新增 env**。复用既有 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`(默认 90d,platform 兜底)。

未来远程调用开启时如需新 env(如远程路径专属 token TTL / allowlist),落在那时 ADR 里,本期不加。

## 10. 风险与回滚

| 风险 | 等级 | 缓解 |
|---|---|---|
| bulk 串行长耗时 console 请求超时 | 中 | 每行 SSRF 有超时;典型 N ≤ 20;若超时改异步端点 + Celery(本期不做) |
| 明文 cookie 落日志 | **禁止** | 行级失败日志无消息体明文;审计 `logger.info("bulk_authorize ...")` 字段白名单;单测断言 logger 调用参数无 cookies dict;`pytest -q` 检查 `caplog` |
| 单行 SAVEPOINT 失败把整批脏数据回滚 | 低 | `begin_nested()` 隔离;单测断言失败行不影响其他行 |
| 与单行授权并发写同 (scope, domain) | 低 | 唯一约束兜底 → `IntegrityError` → 行级重试(revoke→capture);仍失败归入 `internal_error` |
| Migration 失败 | 低 | 新表零存量,直接 DROP / recreate |
| `enabled_remote=True` 但远程路径未实现 | 低 | 一期无 UI 修改 `enabled_remote`;schema 默认 False;远程端点实现时另立 ADR |

**回滚预案**:一期内如发现 bulk_authorize 有 bug,前端把「一键授权」按钮隐藏(feature flag)即可;配置模块与单行授权零改动,不影响任何既有功能(bulk 是纯增量)。

## 11. 本期不做

与 PRD §8 + ADR 决策一致:

- `scope='app'` 共享级 binding
- 远程调用 Service API 端点 / API key 模型 / cookies 字段协议
- `allowed_remote_callers / last_remote_trigger_at` 等远程扩展字段
- 主动到期提醒(邮件/站内/Celery beat)
- 跨 App 一键
- 配置 versioning / history(一期仅 latest,`updated_by/updated_at` 审计)
- 改写 trigger / service-api 面板的单行交互
- 独立重试 API(单行重试走既有 preview/confirm)
- `enabled` / `enabled_remote` 的 UI 编辑(schema 就位,UI 关闭)
- 异步 bulk(Celery)—— 若本章节的性能预算被突破再单独立需求

---

## 9. v2 修订(2026-11-03,随 ADR 决策 8/9)

M1-M4 已验收。本节覆盖 v2 后端变化,与上文冲突处以本节为准:

1. **`bulk_authorize` 签名改为 items 驱动**:`items: Sequence[BulkAuthorizeItem]`(scope_type/scope_id/tool_id/registered_domain/declaration_type/user_expires_policy/custom_days),不再经 `desired_config_loader` 读 app 级配置;每行 policy 联合校验沿用 `UserExpiresPolicy` 规则,不一致 → `BulkConfigInvalidPolicyError` → controller 翻译 400 `invalid_policy`;行去重键重复 → 400 `invalid_param`;空 items → total=0 直接返回。
2. **错误下线**:`BulkConfigMissing`(`bulk_config_missing`)/`BulkDisabled`(`bulk_disabled`)路径删除;`bulk_config_service.require/upsert` 缩容为 `enabled_remote` 单字段读写;`app_login_binding_bulk_config` 的 `default_expires_policy/custom_days/enabled` 冻结(不再读写,DDL 不动)。
3. **配置端点**:PUT payload Pydantic 模型改为 `{enabled_remote: bool}` extra=forbid;GET 响应形状不变(冻结字段回存量值)。
4. 行分流/失败映射/SAVEPOINT 隔离/审计单行聚合(决策 2/3)不变;recapture 后行级 `user_expires_policy/custom_days` 持久化为 item 传入值(与单行同语义)。
