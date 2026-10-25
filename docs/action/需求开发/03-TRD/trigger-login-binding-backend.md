# 触发器登录态绑定 — 后端 TRD

> 状态: 已确认 | 日期: 2026-10-25

## 关联文档

- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 需求来源: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)
- 前端 TRD: [trigger-login-binding-frontend](./trigger-login-binding-frontend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 参照（加密与捕获机制）: [当前登录转发出站 — 后端](./login-state-forward-backend.md) / [登录态 Redis 键模型](./login-state-exchange-lifecycle.md)
- 参照（任务入口）: [webhook-trigger-agent-backend](./trigger-agent-runtime-bridge-backend.md)、[schedule-trigger-agent-backend](./schedule-trigger-agent-backend.md)、[plugin-trigger-agent-backend](./plugin-trigger-agent-backend.md)

本文档是技术方案，不是当前代码事实。实现前以代码和测试为准。

## 概述

新增「触发器登录态绑定」后端链路：在现有 `trigger_subscriptions`（plugin OAuth 订阅，与本需求是两件事）之外，新建 `trigger_login_bindings` 表 + KEK 加密封套 + Console 管理 API + 三个 task 入口取用 + 撤销级联。**完全不改** `http_surface._execute` 回放链路 —— 通过把明文替换成 run-scoped 一次性 `run_user_token` 写到既有 Redis 键模型，让现有回放机制零修改工作。

**授权路径双轨**（决策 5.5）：
- **`x-login-forward` 类型**：浏览器已在目标站登录 → Console 请求 `Cookie:` 头带出 → 后端从请求头读出指定 cookie → 直接落库。**不调目标站**。
- **`x-login-exchange` 类型**：复用现有 `perform_login_exchange` 的目标站调用（决策 2)，把 `_parse_captures` 与 `_resolve_item_expires_at` 抽出供复用（决策 5.5 的 sink 解耦）。落库前不再写 Redis `login_state`。

**第一期不做主动提醒**（决策 5）：过期感知靠控制台 eligibility 接口返回 `effective_expires_at` + 前端 badge 颜色阈值。无任何 Celery beat。

## 模块结构

新增文件：

| 文件 | 角色 |
|---|---|
| `api/models/trigger_login_binding.py` | `TriggerLoginBinding` SQLAlchemy TypeBase 模型（独立文件，不塞进 `trigger.py` 避免单表职责膨胀） |
| `api/migrations/versions/2026_10_25_xxxx-xxx_trigger_login_bindings.py` | Alembic 迁移，建表 + 三个索引 + 唯一约束 |
| `api/core/tools/utils/trigger_login_crypto.py` | KEK 派生 + AES-GCM 封套/解封；独立模块不复用 `login_forward_crypto`（info/AAD 语义不同） |
| `api/services/trigger/trigger_login_binding_service.py` | 核心业务：CRUD + 双轨 capture 封装 + 运行时取用 + 状态机 |
| `api/services/trigger/trigger_login_binding_crypto_service.py` | KEK 解封 + 明文转 `run_user_token` 写 Redis（决策 3 的 R2） |
| `api/controllers/console/app/trigger_login_bindings.py` | Console 路由（7 个 endpoint + 1 个 eligibility)，RBAC 走 `RBACPermission.CREDENTIAL_*` |
| `api/tasks/trigger_login_binding_revoke_tasks.py` | `logout` 触发的批量级联 revoke worker（异步，避免 logout 阻塞） |

修改文件：

| 文件 | 变更 | 原因 |
|---|---|---|
| `api/tasks/webhook_tasks.py` | 调 `SystemTriggeredSessionService.run()` 前插 `prepare_trigger_login_binding` | 决策 3 R2 |
| `api/tasks/workflow_schedule_tasks.py` | 同上 | 同上 |
| `api/tasks/trigger_processing_tasks.py` | 同上 | 同上 |
| `api/services/account_service.py` `logout` | 末尾触发 `cascade_revoke_trigger_login_bindings.delay(account_id=...)` | 决策 6 三条路径之一 |
| `api/core/tools/utils/login_forward_lifecycle.py` | 拆 `persist_exchange_captures` 为 `compute_captures` + sink 两步；`perform_login_exchange` 接受可选 `sink` 参数 | 决策 5.5 解耦（仅本文件签名微调） |
| `api/configs/feature/__init__.py` | `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS` （默认 7776000) | 决策 4 配置项 |

不改（关键）：
- `api/core/tools/utils/login_forward.py` / `login_forward_store.py` / `login_forward_crypto.py` —— 完全不动
- `api/services/login_forward_entry_service.py` —— 不动
- `api/services/system_triggered_session_service.py` —— 不动

最小加法（决策 7)：
- `api/core/agent_sdk/node/http_surface.py` 的 `_execute` 入口检测 `run_binding.value.source == "trigger_login_binding"`,true 时把 `LoginForwardContext.user_id` 改为 `f"trigger:{run_binding['trigger_id']}"`,Redis key 与 AAD 都随之切换；默认路径（run_binding 无 source 字段）行为完全不变。`load_playback` / 解密函数**不动**
- `api/core/tools/utils/login_forward_lifecycle.py` `persist_exchange_captures` 拆 sink(决策 5.5);`perform_login_exchange` 加可选 `sink` 参数；默认 sink 行为完全不变

**显式不做**：
- 不新建任何 `api/schedule/trigger_login_binding_*.py`（第一期无 beat)
- 不新建 `api/tasks/trigger_login_binding_expiry_notify.py`（第一期无主动通知）
- 不改 `api/extensions/ext_celery.py`（不注册新 beat / 队列）

## 核心设计

### 1. 数据模型

```python
class TriggerLoginBindingStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"

class UserExpiresPolicy(StrEnum):
    FOLLOW_COOKIE = "follow_cookie"  # user_expires_at = NULL, effective = item
    CUSTOM_DAYS  = "custom_days"     # user_expires_at = now + custom_days * 86400
    MAX_CAP      = "max_cap"         # user_expires_at = now + TTL_CAP

class CaptureSource(StrEnum):
    FORWARD = "forward"   # 从浏览器 console 请求头直接拷贝
    EXCHANGE = "exchange" # 复用 perform_login_exchange 流程产出

class TriggerLoginBinding(TypeBase):
    __tablename__ = "trigger_login_bindings"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="trigger_login_bindings_pkey"),
        sa.UniqueConstraint("tenant_id", "trigger_id", "registered_domain",
                            name="unique_trigger_login_binding"),
        Index("idx_trigger_login_binding_tenant_status", "tenant_id", "status"),
        Index("idx_trigger_login_binding_effective_expires", "effective_expires_at"),
        Index("idx_trigger_login_binding_account", "tenant_id", "account_id"),
    )

    id: Mapped[str] = mapped_column(StringUUID, ...)
    tenant_id: Mapped[str] = mapped_column(StringUUID, ForeignKey("tenants.id"), nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, ForeignKey("apps.id"), nullable=False)
    trigger_id: Mapped[str] = mapped_column(StringUUID, ForeignKey("app_triggers.id"), nullable=False)
    account_id: Mapped[str] = mapped_column(StringUUID, ForeignKey("accounts.id"), nullable=False)

    registered_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    capture_source: Mapped[CaptureSource] = mapped_column(EnumText(CaptureSource), nullable=False)
    wrapped_capture: Mapped[str] = mapped_column(LongText, nullable=False)  # AES-GCM(nonce||ct||tag), base64
    tenant_capture_version: Mapped[int] = mapped_column(Integer, default=1)

    # TTL 三要素（决策 4）
    item_expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)      # 自然寿命,不动
    user_expires_policy: Mapped[UserExpiresPolicy] = mapped_column(EnumText(...), default=FOLLOW_COOKIE)
    custom_days: Mapped[int | None] = mapped_column(Integer, nullable=True)       # 仅 CUSTOM_DAYS 模式
    effective_expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False) # 冗余持久化

    # 状态机（决策 6）
    status: Mapped[TriggerLoginBindingStatus] = mapped_column(EnumText(...), default="active")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)  # manual|logout|account_inactive|policy_shrink|cap_floor

    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = ...
    updated_at: Mapped[datetime] = ...
```

**说明**：
- 唯一约束不含 `app_id`：因为 `trigger_id` 已唯一，`app_id` 只是冗余便于 JOIN
- `user_expires_at` 不落表；语义存 `user_expires_policy` + `custom_days`，实际值在每次策略修改时算成 `effective_expires_at` 落
- `status` 单向机：`active → {revoked, expired}`；不允许复活
- **第一期不引入 `notified_offsets`**（决策 5)；未来需要 beat 时通过 alter table 加列

### 2. KEK 派生与封套

`trigger_login_crypto.py` 参考 `login_forward_crypto.py` 的 HKDF 范式，但 **info 字符串与 AAD 都不同**:

```python
_KEK_INFO_PREFIX = "trigger-login-kek-v"  # 与 login-state "login-state-salt-v0" None不同
_AAD_SEPARATOR = b"\0"

def derive_kek(tenant_id: str, trigger_id: str, domain: str, version: int = 1) -> bytes:
    salt = tenant_id.encode() + b"\0" + trigger_id.encode() + b"\0" + domain.encode()
    return hkdf_sha256(
        ikm=dify_config.SECRET_KEY.encode(),
        salt=salt,
        info=f"{_KEK_INFO_PREFIX}{version}".encode(),
        length=32,
    )

def seal_capture(kek: bytes, items: list[dict], *, aad: bytes) -> str:
    nonce = secrets.token_bytes(12)
    plaintext = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()
    aesgcm = AESGCM(kek)
    ct = aesgcm.encrypt(nonce, plaintext, aad)
    return base64.urlsafe_b64encode(nonce + ct).decode()

def open_capture(kek: bytes, wrapped: str, *, aad: bytes) -> list[dict]:
    raw = base64.urlsafe_b64decode(wrapped)
    nonce, ct = raw[:12], raw[12:]
    return json.loads(AESGCM(kek).decrypt(nonce, ct, aad).decode())

def build_aad(tenant_id: str, trigger_id: str, domain: str, version: int) -> bytes:
    return (tenant_id + "\0" + trigger_id + "\0" + domain + "\0v" + str(version)).encode()
```

**不变量**（单测锁定）：
- 相同（tenant, trigger, domain, version）→ 相同 KEK
- 不同 tenant / 不同 trigger / 不同 domain / 不同 version → 不同 KEK
- 同 items 每次 seal 得不同 `wrapped_capture`(nonce 随机）
- AAD 任一字段被改，解封必抛 `cryptography.exceptions.InvalidTag`

### 2.5 落库加密边界（决策 8)

按存储位置划清加密边界，避免「不知道该不该加密」的二次决策漂移：

| 存储位置 | 数据 | 是否加密 | 加密方式 |
|---|---|---|---|
| **PG `trigger_login_bindings.wrapped_capture`** | 完整 capture 明文（cookie / header 值） | ✅ **全量加密** | AES-256-GCM,KEK = `derive_kek(tenant, trigger, domain, version)` |
| **PG `trigger_login_bindings` 其他字段** | tenant_id / app_id / trigger_id / account_id / registered_domain / *_expires_at / status / capture_source 等元数据 | ❌ 不加密 | 明文（业务必须；查询/索引/审计需要） |
| **Redis `run_binding:{tenant}:{session}`** | `run_user_token` + `items_by_domain`(cookie 明文） | ❌ 不加密 | TTL ≤ 15min + run 结束 finally DEL + `run_user_token` 一次性已控制暴露面（沿用 login-state-forward 既有设计） |
| **Redis `login_state:{tenant}:trigger:{trigger_id}:{domain}`** | items(cookie / header 明文） | ✅ **全量加密** | AES-256-GCM,IKM = `HKDF(run_user_token, 平台盐)`,AAD = `tenant\0trigger:{trigger_id}\0{domain}`(决策 7 命名空间） |
| **浏览器 cookie / 请求 body 明文** | forward / exchange 捕获源的原始值 | ❌ 不落库 | 仅活在调用栈内存，函数返回即销毁 |

**关键约束**:

1. **PG 唯一敏感字段是 `wrapped_capture`**；其他业务字段（状态、时间戳、ID、外键）允许明文持久化
2. **Redis `run_binding` 故意不加密**(login-state-forward 既有设计）：回放路径要把 cookie 直接拼到 HTTP 请求，加解密多一跳无意义；TTL ≤ 15min + 一次性 `run_user_token` 已控制暴露面
3. **Redis `trigger_login_state` 必须加密**：跨 delivery 存活（可能跨多个 run 直到 TTL 到期），对明文有保护责任
4. **`credential_hint` 不落库**:Console 响应时由 service 从 `wrapped_capture` 解密合成（`{name_prefix_3}***{value_tail_3}`)，响应发出即销毁
5. **items / cookie / userToken 明文绝不进入**:logger / Sentry / Celery task payload / API 响应；唯一被允许"出栈"的形式是 `wrapped_capture`（已加密）或 `credential_hint`（已脱敏）

**理由**：任何**可能跨进程 / 跨请求生命周期存活的敏感 capture，必须加密**；短 TTL (< 15min）内存键与单次调用栈内的可以放宽。这是最小化暴露面 + 不引入冗余加密开销的平衡。

**锚点**:[决策 8](../10-决策记录/trigger-login-binding-decisions.md#决策-8落库加密边界--敏感-capture-全加密元数据明文内存态按-ttl-区分)

### 3. 授权资格（eligibility）聚合

**入口**:`TriggerLoginBindingService.list_eligibility(tenant, app, trigger) -> list[EligibilityRow]`

```python
def list_eligibility(tenant, app, trigger) -> list[EligibilityRow]:
    # 1. 拉取该 app 的所有 OpenAPI 工具(本需求第一版只支持 OpenAPI Provider Type)
    schemas = api_tool_service.list_tool_schemas(tenant_id=tenant.id, app_id=app.id)
    
    rows = []
    for idx, schema in enumerate(schemas):
        # 2. 解析每个 schema(复用 login_forward.py 的 parser)
        declaration = parse_login_forward(schema.openapi_document)
        
        # 3. 取出该 schema 触达的所有 (registered_domain, source) 对
        for decl in declaration.iter_decls():  # iter 出 exchange 或 forward
            if decl.source not in ("x-login-forward", "x-login-exchange"):
                continue
            rd = decl.registered_domain  # 从 replay.host 或 captures 中 PSL 计算
            if not rd:
                continue
            
            # 4. LEFT JOIN trigger_login_bindings
            binding = session.scalar(
                select(TriggerLoginBinding).where(
                    TriggerLoginBinding.tenant_id == tenant.id,
                    TriggerLoginBinding.trigger_id == trigger.id,
                    TriggerLoginBinding.registered_domain == rd,
                )
            )
            
            rows.append(EligibilityRow(
                tool_id=schema.tool_id,
                tool_title=schema.title,
                tool_index=idx,
                registered_domain=rd,
                declaration_type="forward" if decl.source == "x-login-forward" else "exchange",
                cookie_name=decl.cookie_name if decl.source == "x-login-forward" else None,
                current_binding=binding,
            ))
    
    # 5. 域去重(同 trigger 同 domain 只有一行; 取先遇到的)
    seen = set()
    return [r for r in rows if not (r.registered_domain in seen or seen.add(r.registered_domain))]
```

**EligibilityRow**(Pydantic，非 ORM):

```python
class EligibilityRow(BaseModel):
    tool_id: str
    tool_title: str
    tool_index: int            # 该 trigger 关联 schema 中的序号(排序用)
    registered_domain: str
    declaration_type: Literal["forward", "exchange"]
    cookie_name: str | None    # forward 类型专属; exchange 类型为 null
    current_binding: TriggerLoginBindingEntity | None
```

### 4. 双轨 Capture 封装（决策 5.5 + 决策 2)

**4.1 `capture_forward` — 直接复用当前会话 cookie**

入口:`TriggerLoginBindingService.capture_forward(tenant, app, trigger, account, schema_declaration, request_cookies, expires_policy) -> TriggerLoginBinding`

```python
def capture_forward(tenant, app, trigger, account, decl, request_cookies, expires_policy) -> TriggerLoginBinding:
    # decl 是 x-login-forward 声明; request_cookies 是当前 console 请求的 cookies 字典
    
    if decl.cookie_name not in request_cookies:
        raise MissingCookie(name=decl.cookie_name)
    
    cookie_value = request_cookies[decl.cookie_name]
    # cookie_value 是明文 cookie 值, e.g., "tho=abc.xyz..."
    
    # 1. 计算 item_expires_at: 
    #    优先 _try_jwt_exp(cookie_value) → 否则用 decl.default_ttl_seconds
    #    → 否则兜底 _EXCHANGE_DEFAULT_TTL_SECONDS (3600s)
    item_expires_at = _resolve_item_expires_at_from_value(
        value=cookie_value,
        capture_kind="cookie",
        default_ttl_seconds=decl.default_ttl_seconds,
        now=int(time.time()),
    )
    
    # 2. 构造 items(与 login-state 的 dict schema 完全一致)
    items = [{
        "kind": "cookie",
        "name": decl.cookie_name,
        "value": cookie_value,
        "domain": decl.domain,                # 工具 schema 里的 cookie.domain
        "path": decl.path or "/",
        "secure": decl.secure if decl.secure is not None else True,
        "http_only": decl.http_only if decl.http_only is not None else True,
        "expires_at": item_expires_at,
        "source_host": decl.registered_domain,
    }]
    
    # 3. 后续与 capture_exchange 相同:计算 effective_expires_at / 加密 / 落库
    return _persist_binding(
        tenant=tenant, app=app, trigger=trigger, account=account,
        registered_domain=decl.registered_domain,
        capture_source="forward", items=items, item_expires_at=item_expires_at,
        expires_policy=expires_policy,
    )
```

**4.2 `capture_exchange` — 复用会话级 exchange 流程**

入口：`TriggerLoginBindingService.capture_exchange(tenant, app, trigger, account, schema_declaration, expires_policy) -> TriggerLoginBinding`

```python
def capture_exchange(tenant, app, trigger, account, decl, expires_policy) -> TriggerLoginBinding:
    # decl 是 x-login-exchange 声明
    
    # 1. 构造临时 LoginForwardContext(与正常 tool 调一致)
    #    userToken 来源 = 平台侧既有凭证源(决策 2 复用现有 perform_login_exchange 的信任链)
    #    **本需求第一版** userToken 来源:从 account 持有的既有凭证位读取(具体位由系统登录态产生)
    #    **若平台侧无该 account 的 userToken** → 抛 NoUserToken 异常,前端文案「无法完成交互授权」
    ctx = _make_login_forward_ctx_for_trigger_capture(
        tenant=tenant, app=app, trigger=trigger, account=account, exchange_declaration=decl,
    )
    
    # 2. 调 perform_login_exchange,但传入 sink=write_captures_to_trigger_binding
    #    原流程中 persist_exchange_captures 是新 sink,这里替换之
    perform_login_exchange(ctx, sink=lambda ctx_inner, items: _persist_binding(
        tenant=tenant, app=app, trigger=trigger, account=account,
        registered_domain=decl.registered_domain,
        capture_source="exchange", items=items,
        item_expires_at=max(c["expires_at"] for c in items),
        expires_policy=expires_policy,
    ))
```

**关键**：复用 [login_forward_lifecycle.py:474](../../../api/core/tools/utils/login_forward_lifecycle.py) 的 `perform_login_exchange` 全部既有逻辑（SSRF 防护、HTTPS-only、30s 超时、`_parse_captures`、状态码归因），仅**把持久化的"写盘目标"换成 PG**。

**4.3 `persist_exchange_captures` 拆分（决策 5.5 代码落地）**

`api/core/tools/utils/login_forward_lifecycle.py` 重构后签名：

```python
def compute_captures(
    declaration: LoginForwardDeclaration,
    response: httpx.Response,
    *,
    source_host: str,
    now: int,
) -> list[dict]:
    """纯函数:解析 response 的 Set-Cookie / Header / Body → items 列表 + 每项 expires_at
    (原 _parse_captures 内部逻辑迁移到公开函数,不再写盘)"""
    ...

def write_captures_to_login_state(ctx: LoginForwardContext, items: list[dict]) -> None:
    """原 persist_exchange_captures 的核心:按 per-domain 合并写入 Redis login_state 键"""
    ...

def perform_login_exchange(
    ctx: LoginForwardContext,
    *,
    sink: Callable[[LoginForwardContext, list[dict]], None] | None = None,
) -> bool:
    """默认 sink = write_captures_to_login_state;触发器场景传 trigger sink"""
    sink = sink or write_captures_to_login_state
    # ... 既有逻辑 ...
    items = compute_captures(ctx.declaration, response, source_host=..., now=int(time.time()))
    sink(ctx, items)
    return True
```

**对现有调用点的向后兼容**:`http_surface._execute` 内部调用 `perform_login_exchange(ctx)` 不传 `sink` → 默认走 `write_captures_to_login_state`，行为完全不变。

### 5. 统一持久化（`_persist_binding`)

```python
def _persist_binding(
    *, tenant, app, trigger, account,
    registered_domain: str,
    capture_source: Literal["forward", "exchange"],
    items: list[dict],
    item_expires_at: int,
    expires_policy: UserExpiresPolicy,
    custom_days: int | None = None,
) -> TriggerLoginBinding:
    # 1. 算 effective_expires_at
    ttl_cap = int(dify_config.TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS)
    user_computed = (
        None if expires_policy == FOLLOW_COOKIE else
        int(time.time()) + custom_days * 86400 if expires_policy == CUSTOM_DAYS else
        int(time.time()) + ttl_cap  # MAX_CAP
    )
    now = int(time.time())
    effective = min(
        item_expires_at,
        user_computed if user_computed is not None else item_expires_at,
        now + ttl_cap,
    )
    
    # 2. (tenant, trigger, domain) 冲突检测
    existing = session.scalar(select(TriggerLoginBinding).where(...))
    if existing and existing.status == "active":
        raise ConflictError("binding already active for (trigger, domain)")
    
    # 3. KEK 加密
    kek = derive_kek(tenant.id, trigger.id, registered_domain, version=1)
    aad = build_aad(tenant.id, trigger.id, registered_domain, version=1)
    wrapped_capture = seal_capture(kek, items, aad=aad)
    
    # 4. 落库(或事务内 UPDATE; 但本需求第一版仅 INSERT,撤销后必须重 capture)
    binding = TriggerLoginBinding(
        id=uuid4(), tenant_id=tenant.id, app_id=app.id, trigger_id=trigger.id,
        account_id=account.id, registered_domain=registered_domain,
        capture_source=capture_source,
        wrapped_capture=wrapped_capture, tenant_capture_version=1,
        item_expires_at=item_expires_at,
        user_expires_policy=expires_policy, custom_days=custom_days,
        effective_expires_at=effective,
        status="active",
    )
    session.add(binding)
    return binding
```

**status 立即转 expired**：若 `effective <= now`，写入时 `status = "expired"` + `revoked_reason = "cap_floor"`，提示用户调整 user_expires_policy。

**安全**:
- 浏览器 cookie 明文 / items 仅活在调用栈，绝不落 log/Sentry
- `wrapped_capture` 是唯一出栈的封装
- `_persist_binding` 所有 logger.X **不允许**带 `items / cookie_value / wrapped_capture / kek`

### 6. 运行时取用（决策 3 R2)

`TriggerLoginBindingService.prepare_for_run(tenant_id, trigger_id, session_id) -> InjectResult`

```python
@dataclass
class InjectResult:
    all_rejected: bool
    active_count: int           # 成功注入的 domain 数
    skipped: list[SkippedBinding]
    # SkippedBinding = {binding_id, registered_domain, reason}

def prepare_for_run(tenant_id: str, trigger_id: str, session_id: str) -> InjectResult:
    now = int(time.time())
    bindings = db.session.scalars(
        select(TriggerLoginBinding).where(
            TriggerLoginBinding.tenant_id == tenant_id,
            TriggerLoginBinding.trigger_id == trigger_id,
            TriggerLoginBinding.status == "active",
            TriggerLoginBinding.effective_expires_at > now,
        )
    ).all()
    skipped, active_count = [], 0

    # 决策 7 R2 修订:同 run 共享一份 run_user_token,循环外生成 1 个。
    # 原实现 per-binding 各生成一份会导致:
    #   - run_binding 循环覆盖,items_by_domain 只剩最后一个 binding 的域
    #   - 每个 binding 的 login_state 用不同 token 加密,agent_node 拿 run_binding 里的
    #     token 只能解开 last binding 的 login_state,其余 evict.token_mismatch
    # 修订后一次写 run_binding、所有 login_state 用同一 token IKM。
    run_user_token = secrets.token_urlsafe(32)
    items_by_domain_acc: dict[str, list] = {}
    injected_binding_ids: list[str] = []
    injected_ttl_seconds = 0

    for binding in bindings:
        account = session.get(Account, binding.account_id)
        if account is None or account.status != AccountStatus.ACTIVE:
            skipped.append(SkippedBinding(binding.id, binding.registered_domain, "account_inactive"))
            continue

        # 行级锁:同时仅一个 worker 能解 KEK
        locked = session.scalar(
            select(TriggerLoginBinding).where(TriggerLoginBinding.id == binding.id).with_for_update()
        )

        kek = derive_kek(locked.tenant_id, trigger_id, locked.registered_domain, locked.tenant_capture_version)
        aad = build_aad(locked.tenant_id, trigger_id, locked.registered_domain, locked.tenant_capture_version)
        try:
            items = open_capture(kek, locked.wrapped_capture, aad=aad)
        except InvalidTag:
            skipped.append(SkippedBinding(binding.id, locked.registered_domain, "decrypt_failed"))
            logger.warning("login_binding decrypt failed binding=%s", binding.id)
            continue

        binding_ttl = max(60, min(RUN_BINDING_MAX_TTL_SECONDS, locked.effective_expires_at - now))
        items_by_domain_acc[locked.registered_domain] = items
        injected_binding_ids.append(str(locked.id))
        injected_ttl_seconds = max(injected_ttl_seconds, binding_ttl)

        # per-domain login_state 单独写(命名空间 ``trigger:{trigger_id}`` 决策 7);
        # IKM 用同一 run_user_token,保证 agent_node 拿一个 token 对所有域都对得上。
        write_login_state(
            tenant_id=tenant_id,
            trigger_id=trigger_id,
            domain=locked.registered_domain,
            user_token=run_user_token,    # 共享 IKM(loop 外生成)
            items=items,
            ttl=binding_ttl,
        )

        binding.last_used_at = datetime.utcnow()
        session.add(binding)  # 调用方 commit
        active_count += 1

    # 循环外统一一次写 run_binding,items_by_domain 聚合本 run 全部注入域。
    # value 含 ``binding_ids`` 列表(替代旧 per-binding ``binding_id`` 单值),
    # reader 路径不变(reader 不读 binding_ids)。
    if active_count > 0:
        login_forward_store.write_run_binding(
            tenant_id=tenant_id,
            session_id=session_id,
            value={
                "user_token": run_user_token,
                "items_by_domain": items_by_domain_acc,
                "instance_id": instance_id,
                "generation": generation,
                "source": "trigger_login_binding",
                "binding_ids": injected_binding_ids,
                "trigger_id": trigger_id,
            },
            ttl_seconds=injected_ttl_seconds,
        )

    return InjectResult(all_rejected=(active_count == 0 and len(skipped) > 0), active_count, skipped)
```

**关键规则（决策 7 后修订）**：
- `login_forward_store.write_run_binding` 的 `value` 结构与发消息入口写入的结构**保持一致**(`user_token` + `items_by_domain` + `instance_id` + `generation`)，新增 `source` / `binding_ids` / `trigger_id` 三个可选字段；web 场景缺省 None,reader 走既有路径
- **login_state 命名空间隔离**：写入触发器态键 `login_state:{tenant}:trigger:{trigger_id}:{domain}`(**不再**用 `binding.account_id` 作为 user 段）,IKM 用 `run_user_token` 派生，AAD 用 `tenant\0trigger:{trigger_id}\0{domain}`。reader 侧（`http_surface._execute`）根据 `run_binding.value.source` 选择命名空间
- reader 侧改动**仅限 `_execute` 入口的命名空间路由**(source 检测）,`load_playback` / 解密主流程不变
- 绑定归属（配置者 account_id）只在 PG 表表达；Redis 键结构里**不放配置者信息**——避免跟 web 用户态握手
- **决策 7 R2 修订：run_user_token 在循环外生成一次，同一 run 多 binding 共享**。早期 per-binding 各自生成 token + 循环里覆盖写 run_binding,**多 binding 场景只剩最后一个 binding 的 items_by_domain 且只有它的 login_state 能匹配上 agent_node 拿到的 token**;N-1 个域 evict.token_mismatch 直观表现就是"业务报『用户登陆凭证为空』"。修订后 items_by_domain 聚合所有域,binding_ids 列表代替单值,**reader(http_surface)只检 source / trigger_id,完全不读 binding_ids**,零破坏兼容性

### 7. task 入口注入

三个入口统一接入。以 webhook_tasks.py 为例（其它两个相同）：

```python
# api/tasks/webhook_tasks.py

def run_webhook_trigger(...):
    # ... 既有逻辑,拿到 app_model / tenant_id / session_id ...

    inject_result = prepare_for_run(
        tenant_id=app_model.tenant_id,
        trigger_id=trigger.id,
        session_id=session_id,
    )
    metadata["login_binding_inject"] = {
        "active_count": inject_result.active_count,
        "skipped": [s.dict() for s in inject_result.skipped],
    }

    result = build_system_triggered_session_service().run(app_model, owner, context)
    # ...
```

**失败语义**:
- 所有 binding 都被跳过且 trigger 强依赖 (`x-login-*` 是必需能力） → run 仍发，但 `workflow_trigger_logs.metadata.login_binding_inject.skipped` 记录原因，由 agent 自然语言回报用户
- **不允许** task Celery 任务参数里携带明文、`items`、token：task payload 只含 `trigger_id + session_id`，明文由 worker 侧重新解密

### 7.5 `_execute` 入口的命名空间路由（决策 7 的最小加法）

`api/core/agent_sdk/node/http_surface.py` 的 `_execute` 在拿到 `run_binding` 之后、`load_playback` 调用之前插入 source 检测：

```python
# 既有(未改):
run_binding = login_forward_store.read_run_binding(tenant_id, session_id)
if not run_binding:
    return None  # 无运行键,跳过登录态回放

# 新增(决策 7):根据 source 路由 login_state 命名空间
namespace_prefix = "login_state"
aad_actor = f"user:{user_id}"
if run_binding.get("source") == "trigger_login_binding":
    namespace_prefix = "trigger_login_state"
    aad_actor = f"trigger:{run_binding['trigger_id']}"

# 既有(未改):load_playback 调 login_state 时把 namespace_prefix / aad_actor 传下去
# load_playback / 解密的主流程不变;只是命名空间与 AAD 组分切换
```

**关键不变量**（单测锁定）：
- `run_binding.value.source` 缺失 / 不等于 `"trigger_login_binding"` → 走既有 `login_state:` + `user:` 路径，行为与改造前**完全一致**
- `source == "trigger_login_binding"` 且 `value.trigger_id` 缺失 → 安全降级为不注入登录态 + logger.warning（防御性兜底）
- web 触发器共用同一 Redis（同实例）时，两条命名空间互不干扰

### 7.7 写触发器态 login_state 的辅助函数

放在 `trigger_login_binding_crypto_service.py`，签名：

```python
def write_login_state(
    *, tenant_id: str, trigger_id: str, domain: str,
    user_token: str,  # run-scoped 一次性 IKM 材料
    items: list[dict],
    ttl: int,
) -> None:
    """写 `login_state:{tenant}:trigger:{trigger_id}:{domain}` Redis 键。
    
    - AES-GCM 加密,IKM 由 user_token 派生(与 login_forward_crypto 同套 HKDF 工具)
    - AAD = tenant\\0trigger:{trigger_id}\\0{domain}
    - TTL = min(15min, binding 剩余寿命),run 结束后由 Redis 自然到期清理
    - 不调用 login_forward_store.write_login_state (那是 web 命名空间)
    """
```

**复用**:`login_forward_crypto.py` 的 HKDF / AES-GCM primitive；**新写**:key 名前缀 + AAD 拼装（触发器态两个字面量字符串与 web 场景不同）。

### 8. 撤销级联（决策 6)

三条路径：

```python
# 路径 A: 用户主动撤销 → Console API 同步完成
def revoke(...):
    binding.status = "revoked"
    binding.revoked_at = now
    binding.revoked_by = account.id
    binding.revoked_reason = "manual"
    # 无 Celery 任务

# 路径 B: 用户登出 → AccountService.logout 末尾
def logout(*, account):
    # ... 既有逻辑 ...
    from tasks.trigger_login_binding_revoke_tasks import cascade_revoke_trigger_login_bindings
    cascade_revoke_trigger_login_bindings.delay(account_id=account.id)

# Celery task(独立但简单)
@shared_task(queue="dataset")  # 复用既有 dataset 队列,避免为本需求新建队列
def cascade_revoke_trigger_login_bindings(account_id: str):
    session.query(TriggerLoginBinding).filter(
        TriggerLoginBinding.account_id == account_id,
        TriggerLoginBinding.status == "active",
    ).update({
        "status": "revoked",
        "revoked_at": datetime.utcnow(),
        "revoked_reason": "logout",
    })
    session.commit()

# 路径 C: 账号 INACTIVE → 不依赖独立 beat
#       - task 入口在 prepare_for_run 时校验 account.status,不通过则跳过(并记 skipped.reason="account_inactive")
#       - console GET/PATCH 接口在响应前廉价校验 account.status + effective_expires_at,
#         对 active 行返回 status=expired 视图,但不回写 DB(避免读路径写扩散)
#       - 用户调整 user_expires_policy 时 service 显式重算 effective_expires_at,
#         若 <= now 则同时 status=expired + revoked_reason=cap_floor
```

**说明**：第一期**没有独立 Celery beat**;`Account.status != ACTIVE` 的兜底依赖 task 入口和 console 接口的同步检查，不再扩散。

### 9. `effective_expires_at` 重算触发点

**重算的源**:
- 首次创建（决策 5.5 capture_forward / capture_exchange)
- 重捕获（recapture，与首次创建完全同路径）
- 用户调整 `user_expires_policy` 或 `custom_days`(PATCH endpoint)
- **不**在每次读接口上重算（避免读路径写扩散）

**永远不变的量**:
- `item_expires_at` 只在 capture 时设置
- `tenant_capture_version` 只在 KEK 轮换时（平台操作）+1
- `id` / `tenant_id` / `trigger_id` / `registered_domain` / `account_id` 不可变

### 10. Console API（契约详见 [05-接口与数据契约/trigger-login-binding.md](../05-接口与数据契约/trigger-login-binding.md)）

8 个 endpoint（决策 6 + PRD FR-3 + FR-4):

```
GET    /console/api/apps/{app_id}/triggers/{trigger_id}/login-binding-eligibility
GET    /console/api/apps/{app_id}/triggers/{trigger_id}/login-bindings
GET    /console/api/apps/{app_id}/trigger-login-bindings/{binding_id}
POST   /console/api/apps/{app_id}/triggers/{trigger_id}/login-bindings
POST   /console/api/apps/{app_id}/trigger-login-bindings/{binding_id}/recapture
PATCH  /console/api/apps/{app_id}/trigger-login-bindings/{binding_id}
POST   /console/api/apps/{app_id}/trigger-login-bindings/{binding_id}/revoke
DELETE /console/api/apps/{app_id}/trigger-login-bindings/{binding_id}
```

全部走 `@console_ns` + `@login_required` + `@rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_* 三档)`。

## 修改清单汇总

| 文件 | 变更 | 原因 |
|---|---|---|
| `api/models/trigger_login_binding.py` | 新建模型 + 状态机 + `capture_source` 字段 | FR-1 |
| `api/migrations/versions/2026_10_25_*.py` | 建表 + 索引 + 唯一约束 | FR-1 |
| `api/core/tools/utils/trigger_login_crypto.py` | 新建 KEK 派生与封套模块 | FR-2、决策 1 |
| `api/services/trigger/trigger_login_binding_service.py` | 新建业务服务（eligibility + 双轨 capture + CRUD + 取用 + 状态机） | FR-3 ～ FR-7 |
| `api/services/trigger/trigger_login_binding_crypto_service.py` | 新建封套解封 + run token 生成 + Redis 写入 | 决策 3 |
| `api/controllers/console/app/trigger_login_bindings.py` | 新建 Console 8 endpoint(7 资源 + 1 eligibility) | FR-3 / FR-4 |
| `api/tasks/trigger_login_binding_revoke_tasks.py` | 新建用户登出级联 task（入 `dataset` 队列） | 决策 6 |
| `api/tasks/webhook_tasks.py` | 插 `prepare_for_run` 调用 | 决策 3 |
| `api/tasks/workflow_schedule_tasks.py` | 同上 | 决策 3 |
| `api/tasks/trigger_processing_tasks.py` | 同上 | 决策 3 |
| `api/services/account_service.py` `logout` | 末尾触发级联 revoke | 决策 6 |
| `api/core/tools/utils/login_forward_lifecycle.py` | 拆 `persist_exchange_captures` 为 `compute_captures` + sink;`perform_login_exchange` 接 `sink` 参数 | 决策 5.5 |
| `api/core/agent_sdk/node/http_surface.py` | `_execute` 入口加 source 检测（决策 7 最小加法，默认路径不变） | 决策 7 |
| `api/configs/feature/__init__.py` | 新增 1 个 env 配置项 | 决策 4 |

## 配置变更

新增 env:

```python
TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS: int = Field(
    description="Hard cap (seconds) on trigger login binding effective_expires_at",
    default=7776000,  # 90 days
)
```

**不新增**任何与 beat / notifier / 通知 offset 相关的 env。

## 验证方式

1. **单测**
   - `trigger_login_crypto`: 相同 salt 派生相同 KEK；不同 tenant/trigger/domain/version 派生不同 KEK；同 items 每次 seal 得不同密文；AAD 改动 → `InvalidTag` 抛
   - `list_eligibility`: 工具 schema 含 `x-login-forward`（单域）、`x-login-exchange`（多域）、不含声明三种情况；LEFT JOIN 行数；tool_index 排序正确
   - `capture_forward`: 模拟 request.cookies `{"thor": "..."}`，验证 binding `capture_source=forward` + `item_expires_at` 来自 JWT exp;cookie 缺失 → `MissingCookie`
   - `capture_exchange`: 模拟 `_parse_captures` 返回 items，验证 sink 被调 + binding `capture_source=exchange`；目标站 401 / 4xx / 网络失败 → 按既有错误归因抛
   - `_persist_binding`: 三层 min 边界；`effective <= now` 时 status 立即 `expired` + reason `cap_floor`
   - `compute_captures` 与 `write_captures_to_login_state` 拆分后，原 `perform_login_exchange(ctx)` 调用行为不变（sink 参数缺省）
   - `prepare_for_run`: 多 binding / 部分 domain 失效 / `FOR UPDATE` 死锁策略 / Redis TTL 精确性（≤ RUN_BINDING_MAX_TTL_SECONDS 且 ≤ binding 剩余寿命）
2. **集成测试**
   - Alembic migration 期望表结构（含 `capture_source` 列）
   - 端到端：
     - `POST` (forward) → `PATCH` 调整过期 → `POST revoke` → `GET` 详情
     - `POST` (exchange) 走 mock 的 `perform_login_exchange`，断言 sink 被调
   - `login-binding-eligibility` 接口稳定性：schema 解析失败时 degradation（空列表 + HTTP 200)
   - schedule trigger 注入路径：模拟 celery 任务调 `prepare_for_run`，断言 Redis 键存在 + TTL 范围正确 + task 完成后 finally 清理
3. **手测**
   - 用真实 cookie 与目标站（staging 环境），验证 forward、exchange 双轨
   - 撤销后下个 schedule trigger run 在 task 入口返回 `account_inactive` / `revoked` skip
4. **安全测试**
   - SECRET_KEY 泄漏模拟：不能跨租户解出明文（单测锁定 AAD 失败）
   - cookie 明文 / items 不落任何日志（默认 logger + sentry capture_exception 双重检查）
   - **命名空间隔离（决策 7)**：模拟同一 (tenant, domain) 下 web 用户写入 login_state、触发器写入 trigger_login_state;web 用户后续访问不会 evict 触发器键；触发器写入的 run_user_token 即使被拿到也不能在 web reader 路径下解开 login_state（路径不命中）

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `SECRET_KEY` 泄漏 → 全量 binding 可解 | 高 | 决策 1 已列；`INFO_PREFIX` 可 +1 强制升级全部 binding；后续 `agent-secret-store` 落地改为 key reference |
| Celery 参数携带 `binding_id`（无明文） | 中 | 绝无 items/credentials 明文走 task payload |
| `FOR UPDATE` 长事务 | 中 | 行级锁 + 函数内最速路径；显式 `session.commit()` 放 try 末尾 |
| forward 类型把浏览器 cookie 长期托管，浏览器登出即失效 | 中 | 前端在授权按钮旁明确文案（FR-3 第 7 项 + i18n);AC-2 用文案兜底 |
| 目标站 cookie 策略变更致 capture 提前失效 | 中 | task 入口 tool 401 → prompt 提示配置者重新授权（在 run 系统消息中） |
| exchange 类型 `perform_login_exchange` 的 sink 参数被误改默认值 | 高 | 单测锁定 `perform_login_exchange(ctx)` 不传 sink 时行为完全等同既有调用；对 `login_state` 写盘路径单独 e2e |
