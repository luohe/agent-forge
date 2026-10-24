# 触发器登录态绑定 PRD

> 状态: 已确认 | 日期: 2026-10-25

## 关联文档

- 需求来源: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 前置 PRD: [login-state-forward](./login-state-forward.md)（登录态转发出站 PRD，本 PRD 的「既不动也不替代它的机制层」）
- 触发源承接: [schedule-trigger-agent](./schedule-trigger-agent.md)、[webhook-trigger-agent](./webhook-trigger-agent.md)、[plugin-trigger-agent](./plugin-trigger-agent.md)
- 共享底座: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)（决策 1: actor=tenant OWNER，本 PRD 在此边界内）

本文档是需求说明，不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

AgentForge 运行分区里 schedule / webhook / plugin 三类触发器已能唤起 Agent Session（决策见 [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)），但运行时 actor 固定为 tenant OWNER，**没有任何机制可以让触发器携带某个具体用户的登录态去调目标站**。

[login-state-forward](./login-state-forward.md) §2 第 4 条明确「定时任务和 Webhook 不在本需求内」；§10 同时留下扩展点「以后若单独做触发器登录态，再考虑用触发器自己的 token 加密」。本 PRD 即承接该扩展点：**触发器持久持有某用户对某注册域的登录 capture，可配置过期时间，控制台通过 status badge 提供过期感知，运行时用触发器专用 KEK 解密并注入 run-scoped 键**。

**做法上的四个硬性前提（按重要性排序）：**

1. **不与用户在场挂钩**:capture 的加密材料不能再用 userToken，否则用户不在位时拿不到明文。必须独立 KEK 派生（决策 1)。
2. **Redis 命名空间与 web 隔离**：触发器态 `login_state` 写到 `login_state:{tenant}:trigger:{trigger_id}:{domain}` 独立命名空间，与 web 用户 `login_state:{tenant}:{user_id}:{domain}` 完全隔离（决策 7)；否则会被 web 端 digest evict 互踢，且 `run_user_token` 可被用来冒充 web 用户。
3. **不破坏现有 login-state-forward 的设计**：它的加密材料（HKDF(userToken))、Redis 键模型（`run_binding` / `login_state`)、回放链路（`http_surface` / `load_playback`)**核心不动**；唯一例外是 `http_surface._execute` 入口加一个 source 检测分支决定从哪个命名空间读 login_state（决策 7 的最小加法），这不再算是"零修改"而是"加法式扩展"。
4. **敏感数据落库边界清晰**(decision 8):PG `wrapped_capture` 和 Redis `trigger_login_state` 全加密；PG 元数据（status / expires_at / ID）明文；Redis `run_binding` 不加密但 TTL ≤ 15min + run_user_token 一次性；浏览器 cookie 明文只在内存调用栈，不落任何持久化。

## 2. 目标

1. 触发器配置者可以把「自己对某注册域的登录态」绑定到某个具体 trigger 上，后台触发时同样能调用声明了 `x-login-exchange` 或 `x-login-forward` 的目标接口。
2. **授权对象粒度**：以 trigger 关联的 OpenAPI/Swagger 工具为单位枚举——只有声明了 `x-login-exchange` 或 `x-login-forward` 的工具才出现在授权面板上，**每个 (工具， 注册域) 对应一个「授权」按钮**。
3. 授权方式按声明类型分两类：
   - **`x-login-forward`**：当前用户浏览器 session 已带 cookie → 后端从请求头取出 → 直接落库，duration = cookie 自身的 `Expires/Max-Age` 或 JWT exp
   - **`x-login-exchange`**：复用会话级 `perform_login_exchange` 现有的目标站调用与捕获计算 → 把 items 落库，duration = 捕获 cookie 自然的最大寿命
4. 绑定有**可配置的过期时间**，受「capture 自然寿命」与「平台硬上限 90 天」三层取最小约束，**不许超过**。
5. 三类触发源在 task 入口处**统一**走同一取用与注入路径，不修改回放链路。
6. 用户退出 / 账号停用 / 手动撤销 都能让 binding 立即失效，正在跑的 run 不受影响。
7. **第一期不做任何主动通知/提醒**；过期感知完全靠控制台 badge 的"剩余时间"颜色变化（决策 5）。

## 3. 用户故事

**US-1 配置者首次绑定登录态（forward 类型）**
作为触发器（如「每天早会抓数」的 schedule trigger）的配置者，我在 trigger 配置页打开「登录态」tab，看到当前 trigger 关联工具列表里有"达达业务开放平台"这条工具（schema 声明了 `x-login-forward`)。我点对应行的「授权」按钮。
后端从当前 console 请求头里取出该工具的 `x-login-forward.cookie_name` 指定的 cookie（典型如 `thor`)、解析其 `Expires/Max-Age` 得到 `item_expires_at` → 用 trigger 专用 KEK 加密 → 落 PG `trigger_login_bindings` 表 → 返回 binding_id 与「自然到期日」。
**验收**：binding 入库后 `account_id=我`、`status=active`、`item_expires_at` 明确不为空、duration = 该 cookie 自然寿命（≤90d)；cookie 明文不落 log/DB 之外。

**US-2 配置者首次绑定登录态（exchange 类型）**
我点另一个声明 `x-login-exchange` 的工具的「授权」按钮时，系统将复用既有「会话级 exchange」流程：构造和正常 tool 调用一致的 `x-login-exchange` 请求 → 调目标站 → 拿到 Set-Cookie / Header / Body 捕获集 → 走相同的 `_resolve_item_expires_at` 计算 → KEK 加密落 PG。
**验收**：用户无任何额外输入；授权 button 显示 loading（目标站调用可能 5-10s)；成功后 binding 状态 active；失败时按既有 login-state 的"401 / 4xx / 网络失败"分类文案提示。

**US-3 调整过期时间**
我打开 binding 详情页，在「过期时间」下拉中选择「跟随 cookie 寿命 / 自定义天数 / 永不超过 90 天」中的一种；选「自定义天数」时辅输入 1-90 的整数。
后端按决策 4 的三层取最小重算 `effective_expires_at`，返回新到期时间给我确认。
**验收**：如果我把自定义天数调到比现在小，`status` 立即变 `expired`，不再允许 run；调大后 binding 仍 active。

**US-4 控制台查看绑定状态与剩余时间**
我在「登录态」tab 看到当前 trigger 所有 (工具， 域) 列表，每行显示：
- 工具名（来自 swagger 工具详情里 `info.title`）
- 注册域
- credential_hint（如 `tho***xyz`)
- 剩余有效时间（`effective_expires_at - now`)，按决策 5 的 badge 阈值渲染（正常 / ≤24h 即将过期 / ≤3h 紧急 / 已过期 / 已撤销）
- 操作菜单：重新授权、调整过期、撤销
**验收**：UI 无需刷新就能看到剩余时间倒数（前端定时计算）；过期的行显示「重新授权」主操作。

**US-5 触发器后台运行**
schedule 在 9:00 触发 → worker 在 task 入口先查 binding(`effective_expires_at > now` AND `status=active` AND `account.status=active`)→ 解 KEK → 生成本次 run 的一次性 `run_user_token`(secrets.token_urlsafe(32))→ 写 `run_binding:{tenant}:{session}` (TTL 取 `min(15min, binding 剩余寿命)`，value 含 `source="trigger_login_binding"` + `binding_id` + `trigger_id`）和触发器态 `login_state:{tenant}:trigger:{trigger_id}:{domain}`(user 段是 trigger_id，与 web 用户态 `login_state:` 完全隔离，决策 7)→ 交给 `SystemTriggeredSessionService.run()` → `http_surface._execute` 按 `run_binding.value.source` 路由到 `trigger_login_state` 命名空间与 `trigger:{trigger_id}` AAD，回放 cookie 调 target → run 结束 `finally` 清理 run-scoped 键 → binding `last_used_at = now` 落库。
**验收**:
- Agent 在 SDK 内调用声明了 `x-login-exchange`/`x-login-forward` 的工具，**能**携带 capture 成功调通；
- 解 KEK 拿到明文的环节不落任何日志(logger.debug/exception 都不带明文)，不走 Celery task 参数，不进入 RuntimePrincipal;
- 同一条 binding 同一时刻**最多**有一个 worker 在解密写入 run-scoped 键(PG `SELECT … FOR UPDATE`)。

**US-6 用户主销与系统自动失效**
场景 A：我点控制台「撤销」按钮，binding 立刻 `status=revoked`，下次触发器运行时拒绝下发；
场景 B：我调 `/console/api/logout` 退出本站（`AccountService.logout`)，级联把我名下所有 binding 全置为 `revoked`；
场景 C：管理员停用我的账号，任何路径（task 入口 / console GET/PATCH）都会校验 `Account.status != active` → binding 在被拉取时即被识别为不可用；后台不依赖独立 beat。
**验收**：三种场景下，**正在跑的 run 无感知**(run-scoped 键仍在内存，按既有 15min TTL 兜底）；新起的 run 在 task 入口即被拒绝，错误文案「触发器的登录态已过期或已撤销，请联系配置者重新授权」。

**US-7 平台管理员风控后事**
作为平台管理员，我看到 binding 是唯一一个独立于用户 userToken 的加密容器。SECRET_KEY 泄漏时**可以**整批轮换 KEK 派生的 `info` 字符串（如把 v1 升到 v2)，旧 binding 通过重捕获或者人工迁移而不是平滑过渡（见决策 1 风险）。
**验收**:`info` 字符串是配置不硬编码，迁移窗口可控。

## 4. 功能需求（Function Requirements)

### FR-1 数据模型

`trigger_login_bindings` 表，唯一约束 `tenant_id + app_id + trigger_id + registered_domain`;

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | StringUUID (PK) | |
| `tenant_id` | StringUUID, NOT NULL, FK → tenants.id | 归属租户 |
| `app_id` | StringUUID, NOT NULL, FK → apps.id | 归属应用（冗余便于查询） |
| `trigger_id` | StringUUID, NOT NULL, FK → app_triggers.id | 归属触发器（schedule / webhook / plugin 均可） |
| `account_id` | StringUUID, NOT NULL, FK → accounts.id | 配置者/授权人 |
| `registered_domain` | String(255), NOT NULL | PSL 注册域；与工具 `x-login-*` 所在域对齐 |
| `capture_source` | String(16), NOT NULL | `"forward"` / `"exchange"`，标识捕获来源（决策 5.5 双路径） |
| `wrapped_capture` | LongText, NOT NULL | AES-256-GCM 封套的 capture JSON(items 数组）;KEK 派生见决策 1 |
| `tenant_capture_version` | Integer, NOT NULL DEFAULT 1 | KEK `info` 版本位，便于以后轮换 |
| `item_expires_at` | BigInteger, NOT NULL | 捕获项自然寿命，创建/重捕获时计算 |
| `user_expires_at` | BigInteger, NULL | 用户配置的过期时间；NULL = 跟随 `item_expires_at` |
| `effective_expires_at` | BigInteger, NOT NULL | 冗余持久化，三层取最小 |
| `status` | String(32), NOT NULL DEFAULT 'active' | `active` / `revoked` / `expired`；状态机单向 |
| `revoked_at` / `revoked_by` | DateTime / StringUUID, NULL | 撤销审计 |
| `last_used_at` | DateTime, NULL | 最近一次被 task 入口取用的时间戳 |
| `created_at` / `updated_at` | DateTime, NOT NULL | 常规审计 |

**第一期不引入**: `notified_offsets`、`last_notified_at` 等任何 beat 提醒相关字段（决策 5：第一期不做主动通知；后续要加时通过 alter table 增量迁移）。

索引：`(tenant_id, status)`、`(effective_expires_at)`、`(tenant_id, account_id)`。

### FR-2 KEK 派生与封套

新增 `api/core/tools/utils/trigger_login_crypto.py`:

```python
INFO_PREFIX = "trigger-login-kek-v"

def derive_kek(tenant_id: str, trigger_id: str, domain: str, *, version: int = 1) -> bytes:
    salt = f"{tenant_id}\0{trigger_id}\0{domain}".encode("utf-8")
    return hkdf_sha256(ikm=dify_config.SECRET_KEY.encode(), salt=salt,
                       info=f"{INFO_PREFIX}{version}".encode(), length=32)

def seal_capture(kek: bytes, items: list[dict], *, aad: bytes) -> str: ...
def open_capture(kek: bytes, wrapped: str, *, aad: bytes) -> list[dict]: ...
```

`aad = f"{tenant_id}\0{trigger_id}\0{domain}\0v{version}".encode()`（与 KEK 的 salt 同源异名，防 AES-GCM 重定向）。

### FR-3 控制台授权资格列表（关键 endpoint)

**GET `/console/api/apps/{app_id}/triggers/{trigger_id}/login-binding-eligibility`**

返回该 trigger 关联工具的「可授权项」清单，前端据此渲染授权面板：

```json
{
  "data": [
    {
      "tool_id": "open_api_jdd_pet_delivery",
      "tool_title": "达达业务开放平台",
      "registered_domain": "example.com",
      "declaration_type": "forward",
      "cookie_name": "thor",
      "tool_index": 2,
      "current_binding": {
        "id": "b6b6a1f3-...",
        "status": "active",
        "item_expires_at": 1730000000,
        "effective_expires_at": 1730000000,
        "last_used_at": null,
        "account": { "id": "...", "name": "张三" },
        "credential_hint": "tho***xyz"
      }
    },
    {
      "tool_id": "open_api_other_tool",
      "tool_title": "达达其他工具",
      "registered_domain": "api.example.com",
      "declaration_type": "exchange",
      "cookie_name": null,
      "tool_index": 0,
      "current_binding": null
    }
  ],
  "total": 2
}
```

**字段语义**:
- `declaration_type`: 该工具在 OpenAPI schema 中声明的类型；决定前端授权按钮的行为（forward → 立即触发； exchange → 显示 loading 并等待目标站响应）
- `cookie_name`: `x-login-forward` 类型专属，授权时后端从请求头里的该 cookie 读取明文
- `current_binding`: 该 (trigger, domain) 当前已有的绑定；null 表示未绑；非 null 时渲染状态与操作按钮
- `tool_index`: 在 trigger 关联 schema 中的工具序号，供前端排序

服务端职责：
- 拉取该 trigger 关联 App 当前的 OpenAPI 工具 schema → 解析出所有 `x-login-exchange`/`x-login-forward` 声明 → 与 PG `trigger_login_bindings` LEFT JOIN → 返回清单
- **不**新增独立的 domain model，只是 derived view

### FR-4 授权接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/apps/{app_id}/triggers/{trigger_id}/login-bindings` | 按 trigger 列出所有 binding |
| GET | `/apps/{app_id}/trigger-login-bindings/{binding_id}` | 详情（不含明文；含 `credential_hint` 打码） |
| POST | `/apps/{app_id}/triggers/{trigger_id}/login-bindings` | 创建 + 首次 capture（按 `declaration_type` 分流） |
| POST | `/apps/{app_id}/trigger-login-bindings/{binding_id}/recapture` | 重新授权（重捕获） |
| PATCH | `/apps/{app_id}/trigger-login-bindings/{binding_id}` | 调整 `user_expires_at` |
| POST | `/apps/{app_id}/trigger-login-bindings/{binding_id}/revoke` | 撤销 |
| DELETE | `/apps/{app_id}/trigger-login-bindings/{binding_id}` | 软删除 = `revoke`（30 天保留） |

**POST 创建/重捕获的语义**（决策 5.5 双路径）:

```json
{
  "registered_domain": "example.com",
  "tool_id": "open_api_jdd_pet_delivery",
  "declaration_type": "forward | exchange",
  "user_expires_policy": "follow_cookie | custom_days | max_cap",
  "custom_days": null
}
```

- `declaration_type == "forward"`：后端从**当前 console 请求头**的 `Cookie:` 中按工具 schema 的 `x-login-forward.cookie_name` 找出指定 cookie → 计算 `Expires/Max-Age` → 直接落库。**不调目标站**，请求耗时 < 100ms。
- `declaration_type == "exchange"`：后端把 `x-login-exchange` 请求构造完整 → 走 SSRF proxy 调目标站 → 用 `_parse_captures` 得到 items → 落库。**不调**用户提供任何凭证 —— userToken 在 `perform_login_exchange` 内部由 ctx 传入（系统侧既有凭证源）。
- **两者都不接受** `user_credentials` 提交。任何提交的 `username/password/token` 字段都将被 Pydantic `extra='forbid'` 拒绝（契约 §4.1 + 决策 2 弱化）。

**`x-login-forward` 不存在的边缘场景**:
- 工具只在 schema 里声明了 `x-login-forward`、且当前 console request `Cookie:` 中没有该 cookie → 返 `400 invalid_input`，文案「当前会话缺少 {cookie_name}，请先在目标站登录后再回来授权」
- 工具既声明 forward 又声明 exchange → 优先取 `exchange`（因为 forward 只覆盖同名 cookie，能拿到更强的 exchange 结果更安全）

### FR-5 `login_forward_lifecycle` 解耦（决策 5.5 的代码侧落地）

把 [login_forward_lifecycle.py:276](../../../api/core/tools/utils/login_forward_lifecycle.py) 的 `persist_exchange_captures` 拆分为两步：

```python
def compute_captures(ctx: LoginForwardContext, response) -> list[dict]:
    """纯函数:解析 response(Set-Cookie/Header/Body)→ items 列表 + 每项 expires_at"""
    ...

def write_captures_to_login_state(ctx: LoginForwardContext, items: list[dict]) -> None:
    """默认 sink:按 per-domain 合并写入 login_state Redis 键(原有逻辑)"""
    ...

def write_captures_to_trigger_binding(
    ctx: LoginForwardContext,
    items: list[dict],
    *, tenant_id: str, app_id: str, trigger_id: str,
    account_id: str, registered_domain: str,
    capture_source: Literal["forward", "exchange"],
) -> str:
    """触发器 sink:KEK 加密 + PG 落库,返回 binding_id"""
    ...
```

`perform_login_exchange` 需要改为接受可选的 `sink` 参数（默认仍写 login_state)；触发器场景传入 `write_captures_to_trigger_binding`。

### FR-6 触发器运行时取用

三个 task 入口统一接一个 helper:

```python
prepare_trigger_login_binding(app, trigger_id, session_id) -> PrepareResult
  # PrepareResult = ok() | rejected(reason)
```

实现位置 `api/services/trigger/trigger_login_binding_service.py`:

1. 查询 binding：按 `tenant_id + trigger_id` 匹配，可能有多个 domain（每个工具一个）;loop
2. 每个 binding 依次：
   - 校验 `status=active` AND `effective_expires_at > now` AND `account.status=active`(JOIN `Account`)
   - PG `SELECT … FOR UPDATE` 锁定（单 worker)
   - 解 KEK,AES-GCM 打开 `wrapped_capture` → 得到 items(list[dict])
   - 生成 `run_user_token = secrets.token_urlsafe(32)`
   - 写 `run_binding:{tenant_id}:{session_id}` = `{userToken: run_user_token, cookies: items, instance_id, generation, source: "trigger_login_binding", binding_id, trigger_id}`,TTL = `min(15*60, binding.effective_expires_at - now)`（决策 3 决策 7 一致的 run_binding value 结构）
   - 写 `login_state:{tenant_id}:trigger:{trigger_id}:{registered_domain}` = AES-GCM(HKDF(run_user_token, 平台盐）, AAD=`tenant\0trigger:{trigger_id}\0{domain}`, items）密文，TTL 同上（决策 7: 独立命名空间，与 web `login_state:` 完全隔离）
   - 更新 `last_used_at`,PG COMMIT，释放行锁
3. 任一 binding 校验失败 → 不停所有 domain，该 domain 跳过；全部失败 → `rejected("no active domain")`

**并发与锁**：同一 binding 在 `FOR UPDATE` 内解锁 KEK，行内状态查询、解密、写 Redis 三者一致；Redis `SET key value Ex ttl` 原子。

**失败的错误形态**:`rejected` 返回结构化的 reason(`status=revoked / expired / account_inactive / no_binding`)，由 task 入口转成 docker log + `workflow_trigger_logs.status=failed, error=…`（见 [models/trigger.py:224](../../../api/models/trigger.py) workflow_trigger_logs 已有 status 字段）。

### FR-7 状态机与操作时限

```
active -(用户撤销 / 用户 logout / 账号 INACTIVE / PATCH 把 user_expires 调小过期)→ revoked/expired
active -(每次 run 成功)→ last_used_at 更新
```

- **写入路径**（POST/PATCH/recapture）在算出新 `effective_expires_at` 时立即落终态
- **task 入口**（FR-6）在 `prepare_for_run` 时读取 PG 行并校验 `effective_expires_at > now`，不通过则跳过；此时**不主动** `UPDATE status='expired'`（避免写扩散），只让 run 失败
- **console 列出/详情接口**在响应前可做廉价的 status 修正：`active AND effective_expires_at <= now` 即时返回 `status=expired`，但**不**回写 DB（避免读路径写）

## 5. 端到端时序（高层）

**首次绑定（forward 类型，US-1)**:

```
[Browser] 点工具行的「授权」 → POST /console/api/apps/{app_id}/triggers/{trigger_id}/login-bindings
    ↓             Cookie: thor=abc...
[Console] 校验 RBAC(credential.use) + 参数
    ↓
[Service] trigger_login_binding_service.capture_forward(...)
    ├─ 根据 tool 里 x-login-forward.cookie_name 从 request.cookies 读取明文
    ├─ 计算 item_expires_at(Set-Cookie Expires/Max-Age 或 JWT exp)
    ├─ derive_kek + seal_capture
    └─ PG INSERT
    ↓
[Console] 返回 binding_id + item_expires_at
```

**首次绑定（exchange 类型，US-2)**:

```
[Browser] 点工具行的「授权」 → POST /console/api/apps/{app_id}/triggers/{trigger_id}/login-bindings
    ↓
[Console] 校验 RBAC + 参数
    ↓
[Service] trigger_login_binding_service.capture_exchange(...)
    ├─ 构造 LoginForwardContext(actor = 配置者, userToken = 系统侧既有凭证源)
    ├─ 调 perform_login_exchange(ctx, sink=write_captures_to_trigger_binding)
    ├─ 拿到 items → compute_captures → derive_kek + seal_capture → PG INSERT
    ↓
[Console] 返回 binding_id + item_expires_at
```

**触发器运行（US-5)**:

```
[Celery beat / webhook / plugin] ───► [task 入口]
    ↓
prepare_trigger_login_binding(app, trigger_id, session_id)
    ├─ PG SELECT FOR UPDATE
    ├─ 每项 binding: derive_kek → open_capture → run_user_token → 写 Redis
    │   ├─ run_binding:{t}:{s}    (共用,value 带 source + trigger_id)
    │   └─ login_state:{t}:trigger:{trigger_id}:{domain}  (user 段 trigger: 前缀隔离,决策 7)
    ├─ UPDATE last_used_at; COMMIT
    ↓
SystemTriggeredSessionService.run(app_model, owner_account, ctx)
    ↓
[Agent SDK] tool_call → http_surface._execute
    ├─ 读 run_binding (取 run_user_token + source + trigger_id)
    ├─ _execute 入口:source == "trigger_login_binding" ?
    │       ├─ true  → LoginForwardContext.user_id 改写为 trigger:{trigger_id},Redis key 与 AAD 第二组分用 trigger:{trigger_id}
    │       └─ false → 走既有 login_state: + AAD=user:{user_id}
    ├─ load_playback(target_host) 用相应命名空间解密 → 返回 capture items
    ├─ 发 HTTP 请求到 target(按 replay 形态)
    ↓
finally: delete_run_binding(tenant, session_id)
```

**过期感知（控制台 badge,US-4)**:

```
[Console 渲染列表] → GET login-binding-eligibility
    ├─ 服务侧拉工具 schema + LEFT JOIN trigger_login_bindings
    ├─ 返回每项 {current_binding: {effective_expires_at, status, ...}}
[前端] 按 (effective_expires_at - now) 渲染四色 badge
    ├─ >24h: 绿「正常」
    ├─ ≤24h: 黄「即将过期」
    ├─ ≤3h:  橙「紧急」
    ├─ expired: 红「已过期」 + 「重新授权」主操作
    └─ revoked: 灰「已撤销」 + 撤销原因 tooltip
```

## 6. 非功能需求

| 类别 | 要求 |
|---|---|
| **安全** | 浏览器 cookie / 请求中带的其他凭证仅活在 HTTP request 内存；binding 明文仅在 worker 解锁后的局部变量内存；不落 log；不走 Celery 参数；不进 Sentry（决策 8) |
| **安全** | PG `wrapped_capture` AES-256-GCM 加密；PG 元数据明文；Redis `run_binding` 不加密但 TTL ≤ 15min + run_user_token 一次性；Redis `trigger_login_state` AES-256-GCM 加密（决策 8) |
| **安全** | **login_state 命名空间隔离**：触发器态 `login_state:{tenant}:trigger:{trigger_id}:{domain}` 与 web `login_state:{tenant}:{user_id}:{domain}` 完全隔离；reader 通过 `run_binding.value.source == "trigger_login_binding"` 路由；ressource 不互踢不冒充（决策 7) |
| **安全** | AES-GCM 每次 seal 用全新 nonce(cryptography lib 默认）;nonce 嵌在密文头（12 bytes IV + ciphertext + 16 bytes tag) |
| **安全** | RBAC: `credential.use` 才能查看资格列表与详情（脱敏）;`credential.create` 才能首次绑定/重捕获/调整过期；`credential.manage` 才能撤销 |
| **性能** | task 入口注入路径：单 binding ≤ 50ms,3 个 domain ≤ 150ms；超过则认为后端链路异常，fail run |
| **性能** | eligibility 接口：schema 解析 + DB LEFT JOIN ≤ 200ms(tools 数 ≤ 5) |
| **多租户** | 所有查询带 `tenant_id`，字段级 KEK salt 混入 `tenant_id`，绝不允许跨租户解密 |
| **审计** | `workflow_trigger_logs.metadata` 增加 `login_binding_id` 列（JSON)，便于"这次 run 用了哪些 binding"的追溯 |

## 7. 验收标准

| # | 场景 | 通过标准 |
|---|---|---|
| AC-1 | forward 类型，console 请求头带 cookie thor=xxx,Set-Cookie 有 Expires | binding 入库 `status=active`,`item_expires_at` = Expires 值，duration ≤ 30d(login_state TTL 上限） |
| AC-2 | forward 类型，console 请求头**不**带指定 cookie | 返回 400,「当前会话缺少 thor，请先登录后再授权」 |
| AC-3 | exchange 类型，目标站响应 200 + Set-Cookie | binding 入库 `status=active`,`item_expires_at` = max(Set-Cookie Expires)，明文不落库 |
| AC-4 | exchange 类型，目标站响应 401 | 返回 400 + "登录失败"，**不产生** binding |
| AC-5 | 创建后 user_expires_at=7d,item=30d | `effective_expires_at = now + 7d` |
| AC-6 | 创建后 user_expires_at=100d,item=120d | `effective_expires_at = now + 90d`(TTL_CAP 压顶） |
| AC-7 | PATCH 把 user_expires_at 调到比 item_expires_at 小 | `effective_expires_at` 立即按 user 值更新，返回新值；同响应 `status=active` 或 `expired`（按新值与 now 比价） |
| AC-8 | schedule trigger 到点，binding active | run 开始时 run_binding 落 Redis,TTL≤15min;run 内 tool-call 成功调 target（集成测试） |
| AC-9 | 触发器运行中 binding 被撤销 | 该 run 继续到结束；下一个 run 在 task 入口被拒绝 |
| AC-10 | 用户 logout | 用户名下所有 binding `status=revoked` |
| AC-11 | 密钥隔离测试 | 用 tenant A 的绑定 + tenant B 的 SECRET_KEY 不能解出明文（AAD 也变） |
| AC-12 | RBAC 测试 | 未授 `credential.create` 的用户 POST/PATCH 返回 403 |
| AC-13 | eligibility 接口 | trigger 关联的 schema 中含 x-login-forward 和 x-login-exchange 的工具各占一行；一个工具多域各占一行 |
| AC-14 | 审计追溯 | run 结束后 `workflow_trigger_logs.metadata.login_binding_id` 列表与 binding.id 对应 |

## 8. 边界（Out of Scope)

下列不在本 PRD 内，不进入实现范围：

- 明文导出 / 跨 trigger 共享 binding / API 直接返回 cookie 明文
- 以 end_user 身份运行触发器（决策已锁，bridge 决策 1 不变）
- webhook 入站 HMAC 签名（[webhook-trigger-agent](./webhook-trigger-agent.md) 第二期）
- **任何主动到期提醒（第一期声明）**：站内消息、邮件、企微、webhook 通知全不做（决策 5）；未来需要做时通过 alter table 加 `notified_offsets` + 独立 beat 增量
- 邮件、短信等任何通道
- 明文 cookie 短期缓存在 console 展示「有效期剩余 cookie 的图标」等 UI（第一期只显示日期）
- 用户态 login_state 键的「导出为 binding」（违背 userToken 解耦原则，必须重捕获）
- KEK 轮换工具（v2 版本升级是平台管理员手动流程，不做自动滚动迁移）
- 独立的 Celery beat 任务（任何形态，包括清理）

## 9. 依赖与前置

| 依赖 | 状态 | 说明 |
|---|---|---|
| trigger-agent-runtime-bridge | 已完成 | 三类触发器注入入口 |
| login-state-forward（回放链路） | 已完成 | 不动；但 item TTL 优先级 / cookie 合并 / set-cookie 解析都复用 |
| login-state-exchange-lifecycle（键模型） | 已完成 | Redis 键 schema(`run_binding` / `login_state`) |
| `perform_login_exchange` + `persist_exchange_captures` | 已完成 | 通过 FR-5 解耦后被本需求复用 |
| RBAC `credential.use/create/manage` | 已实现 | [core/rbac/entities.py:76-78](../../../api/core/rbac/entities.py)；前端 `useCredentialPermissions` 已落 |
| 工具 schema 中 `x-login-*` 声明已存在的工具列表 | 已实现 | eligibility 接口直接读 |
| Alembic migration 基础设施 | 已实现 | 常规 |

## 10. 风险

| 风险 | 等级 | 缓解 |
|---|---|---|
| SECRET_KEY 泄漏 → 全量 binding 可解 | 高 | 决策 1 风险已列；`agent-secret-store` 落地后改 key reference;`INFO_PREFIX` 可整体升级 |
| Task payload 泄露敏感数据 | 高 | 决策 3 禁止 Celery 参数带明文；binding_id 走 task,payload 在 worker 侧解 |
| **`run_user_token` 被旁路泄漏后用于冒充配置者 / 触发器** | **高** | 决策 7 命名空间隔离 + 决策 8 加密边界:`trigger_login_state` 用 trigger_id 作为 user 段，与 web 用户态 `login_state` 隔离；reader 路径基于 `run_binding.value.source` 路由；`run_user_token` 即使被拿到也无法在 web reader 路径下解 login_state（找不到键） |
| **web 用户与触发器互踢 login_state** | **高** | 决策 7:login_state user 段用 `trigger:` 子前缀,`persist_exchange_captures` 的 digest evict 锁在 `user:{uuid}` 与 `trigger:{uuid}` 各自命名空间内 |
| 用户把 forward 类型绑定当长期授权，浏览器登出导致 cookie 提前失效 | 中 | 前端在授权按钮旁明确说「以下 cookie 将以浏览器当前寿命为准，浏览器登出后此绑定随即失效」；后续有需要再增加 scheme 提示 |
| 目标站 cookie 策略变更致 capture 提前失效 | 中 | task 入口「tool 401 → prompt 提示配置者重新授权」 |
| 正在跑的 run 期间被撤销 | 低 | run-scoped 键 15min 自然淘汰；不接受强制中断 |

## 11. 里程碑

任务拆解与排期将独立落到 [07-任务拆解与排期/trigger-login-binding.md](../07-任务拆解与排期/trigger-login-binding.md)（实施前补齐）。本 PRD 已对齐的上下游文档：

- 后端技术方案：[trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端技术方案：[trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 接口与数据契约：[trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)

| 里程碑 | 内容 | 出口 |
|---|---|---|
| M1 | 数据模型 + KEK 派生 + 加密封套（无业务逻辑） | `TriggerLoginBinding` 表可手工 CRUD;`trigger_login_crypto` 单测过 |
| M2 | `login_forward_lifecycle` sink 解耦 + Console `capture_forward` / `capture_exchange` + eligibility 接口 | 能用 curl 通完 forward / exchange 两种授权链路 |
| M3 | task 入口注入 + 端到端 | schedule trigger 能带 capture 调中 target |
| M4 | 控制台 UI（授权面板 + badge) | US-1/2/4 走通 |
| M5 | 撤销级联 hook + state 一致 | US-6 走通 |

## 相关决策

本 PRD 的所有非显式决策均以 [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md) 为准；任何 PRD 文字与 ADR 冲突时 ADR 优先。

- [决策 1: 存储位与加密材料 — PG + 触发器专用 KEK](../10-决策记录/trigger-login-binding-decisions.md#决策-1存储位与加密材料--pg-长期表--触发器专用-kek)
- [决策 2: 明文进入 binding — forward 浏览器 cookie / exchange 复用 perform_login_exchange](../10-决策记录/trigger-login-binding-decisions.md#决策-2明文如何进入-binding--双轨路径forward-浏览器-cookie--exchange-复用-perform_login_exchange)
- [决策 3: 触发器运行时取用 — task 入口注入 run-scoped 键](../10-决策记录/trigger-login-binding-decisions.md#决策-3触发器运行时取用--在-task-入口注入-run-scoped-键)
- [决策 4: 过期时间策略 — 三层取最小](../10-决策记录/trigger-login-binding-decisions.md#决策-4过期时间策略--三层取最小)
- [决策 5: 过期管理 — 不做主动提醒，控制台 badge 兜底](../10-决策记录/trigger-login-binding-decisions.md#决策-5过期管理与提醒--状态机置-expired--控制台-badge第一期不做任何主动通知)
- [决策 5.5: forward / exchange 双路径统一处置](../10-决策记录/trigger-login-binding-decisions.md#决策-55exchange-与-forward-双路径的统一处置)
- [决策 5.6: 工具列表粒度的授权资格清单](../10-决策记录/trigger-login-binding-decisions.md#决策-56工具列表粒度的授权资格清单)
- [决策 6: 撤销路径 — 三条入口](../10-决策记录/trigger-login-binding-decisions.md#决策-6撤销路径--显式退出--账号-inactive--用户主动撤销)
- [决策 7: login_state 命名空间隔离](../10-决策记录/trigger-login-binding-decisions.md#决策-7login_state-命名空间隔离--trigger_login_statetenanttrigger_iddomain)
- [决策 8: 落库加密边界](../10-决策记录/trigger-login-binding-decisions.md#决策-8落库加密边界--敏感-capture-全加密元数据明文内存态按-ttl-区分)
