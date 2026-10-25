# 触发器登录态绑定 — 设计决策记录

> 状态: 已确认 | 日期: 2026-10-25

## 关联文档

- 需求来源: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 任务拆解与排期: [trigger-login-binding](../07-任务拆解与排期/trigger-login-binding.md)
- 测试验收: [trigger-login-binding](../08-测试验收/trigger-login-binding.md)
- 前置: [trigger-agent-runtime-bridge-decisions](./trigger-agent-runtime-bridge-decisions.md)
- 加密对照: [login-state-forward](../02-PRD/login-state-forward.md)、[login-state-exchange-lifecycle](../03-TRD/login-state-exchange-lifecycle.md)

本文件记录 [trigger-login-binding](../01-需求池/trigger-login-binding.md) 全部收敛决策。决策按编号排列，不按时序；后出决策在冲突时优先。每条决策都对应代码锚点或前置决策。

---

## 决策 1：存储位与加密材料 — PG 长期表 + 触发器专用 KEK

**选项：**
- A: PG 长期表 + HKDF 派生的触发器专用 KEK(`HKDF(ikm=SECRET_KEY, salt=tenant\0trigger\0domain, info="trigger-login-kek-v1")`)
- B: 复用 tenant RSA 对（同 [api/core/helper/encrypter.py](../../../api/core/helper/encrypter.py) `ProviderConfigEncrypter`)
- C: 存 Redis（沿用 login_state 的 AES-GCM 结构）

**选择：A**

**理由:**

1. **生命周期长（可配数天到 90 天）+ 需要审计**，这些 Redis 无法承担；Redis 只适合 run-scoped 暂存（见决策 3)。
2. **不复用 tenant RSA 对**：那是所有 provider credential 共用（[api/core/helper/provider_encryption.py](../../../api/core/helper/provider_encryption.py))；触发器登录态是新敏感类别，KEK 派生时混入 `tenant\0trigger\0domain`，破坏一个不解其它。
3. **不与用户 userToken 挂钩**:login-state 的 IKM 是 userToken([login_forward_crypto.py](../../../api/core/tools/utils/login_forward_crypto.py)),userToken 变 → 整键失效。触发器登录态必须**在用户不在位时也能解**，所以 IKM 只能是 `SECRET_KEY` 派生。
4. **风险已列**:SECRET_KEY 泄漏则全量 binding 可解；后续 `agent-secret-store`([01-需求池/agent-secret-store.md](../01-需求池/agent-secret-store.md)）落地后改为引用 key reference。当前接受平台层面对 SECRET_KEY 的守护责任。

**锚点:**
- KEK 派生代码范式参照 [login_forward_crypto.py](../../../api/core/tools/utils/login_forward_crypto.py) `_get_platform_salt`
- PG 表结构详见 [05-接口与数据契约/trigger-login-binding.md §7.1](../05-接口与数据契约/trigger-login-binding.md) 与 [后端 TRD §1](../03-TRD/trigger-login-binding-backend.md)

---

## 决策 2：明文如何进入 binding — 双轨路径（forward 浏览器 cookie / exchange 复用 perform_login_exchange)

**选项：**
- S1: 抄浏览器会话导出（web 端做好麻烦；职责边界复杂）
- S2: 后端透传用户凭证调既有 `x-login-exchange` 完整链路
- S3: console 复制 login_state 明文到 binding（依赖 userToken 在场，违背解耦原则）

**选择：根据声明类型分流（详见决策 5.5)**

- **`x-login-forward` 类型**：直接从当前 console 请求 `Cookie:` 头读出该工具声明的 cookie → 直接落库；**不调目标站**
- **`x-login-exchange` 类型**：复用既有 `perform_login_exchange` 调目标站 → 用 sink 参数化把"写盘目标"从 Redis login_state 换成 PG binding

**理由:**

1. **复用既有代码**:`login_forward_lifecycle` 已实现 SSRF 防护 / HTTPS-only / `_parse_captures` / `_resolve_item_expires_at` 四档优先级 / 30s 超时；不需要重写。
2. **信任边界清晰**：工具的 `x-login-*` 声明已说明凭证应在哪个 cookie/header 字段；后端并不认识具体 target 的登录 flow，但能按声明映射。
3. **职责最小**:console 端不需要解 Set-Cookie，也不需要回写浏览器；所有调用栈内的明文在请求结束后销毁。
4. **forward 类型零目标站调用**：浏览器自己已带 cookie，拷给触发器即可；这是最低延迟路径。

**约束**: 原始凭证**绝不落库**；只有 capture 结果（cookie / header）被加密持久化到 PG；明文不进入 logger / Celery payload / API 响应。

**锚点:**
- 捕获计算与 `expires_at` 计算复用 [login_forward_lifecycle.py:96-210](../../../api/core/tools/utils/login_forward_lifecycle.py) `_resolve_item_expires_at`（优先级：`Set-Cookie Expires/Max-Age` > `expiresPath` > `jwt_exp` > `default_ttl_seconds` > 兜底 3600s)
- exchange 调用链参照 [login_forward_lifecycle.py:474](../../../api/core/tools/utils/login_forward_lifecycle.py) `perform_login_exchange`

---

## 决策 3：触发器运行时取用 — 在 task 入口注入 run-scoped 键

**选项：**
- R1: 改 `http_surface._execute` / `load_playback` 让它们在拿不到 `run_binding` 时改查 PG
- R2: 三个 task 入口在调 `SystemTriggeredSessionService.run()` **之前**查 binding，把明文换成本次 run 的一次性 `run_user_token`，写 run-scoped Redis 键，交给既有链路
- R3: 在 `SystemTriggeredSessionService.run` 里内嵌查 binding

**选择：R2**

**理由:**

1. **回放链路主流程不变**:`http_surface._execute` 与 `load_playback` 只依赖 Redis 键的存在，不关心键从哪来；唯一例外是 `_execute` 入口需要按 `run_binding.value.source` 切换命名空间（决策 7 的最小加法）。
2. **复用 run_binding 生命周期**:run 结束后的 `finally` DEL 已在 [http_surface.py](../../../api/core/agent_sdk/node/http_surface.py) 中实现；run-scoped 键 TTL ≤ 15 min 硬上限继续生效（`RUN_BINDING_MAX_TTL_SECONDS`,[login_forward_store.py:30](../../../api/core/tools/utils/login_forward_store.py))。
3. **桥与发送方的职责切分清晰**:task 入口是"知道 trigger_id 的人"，桥只懂 session；不往桥里塞 binding_id / trigger_id 违反单一职责。
4. **双保险判活**:task 入口校验 `binding.status == ACTIVE` AND `binding.effective_expires_at > now` AND `account.status == ACTIVE`（与 [system_triggered_session_service.py:80-85](../../../api/services/system_triggered_session_service.py) 现有 active 校验范式一致）。

**锚点:**
- 三个 task 入口：[tasks/webhook_tasks.py:40](../../../api/tasks/webhook_tasks.py) / [tasks/workflow_schedule_tasks.py:31](../../../api/tasks/workflow_schedule_tasks.py) / [tasks/trigger_processing_tasks.py:112](../../../api/tasks/trigger_processing_tasks.py)
- run_binding 写入接口复用：[login_forward_store.py:153-199](../../../api/core/tools/utils/login_forward_store.py) `write_run_binding`

---

## 决策 4：过期时间策略 — 三层取最小

**决策:**

```
effective_expires_at = min(
  item_expires_at,        -- 捕获项自然寿命,创建时 fixed,重捕获时刷新
  user_expires_at,        -- 用户配置: FOLLOW_COOKIE | CUSTOM_DAYS | MAX_CAP
  now + TTL_CAP           -- 平台硬上限 TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS = 7_776_000 (90d)
)
```

**关键规则:**

1. `item_expires_at` **是物理上限**:cookie 到期后 tool-call 会被目标站挡回（401/403)，本系统不兜底。
2. `user_expires_at` **只能缩小不能放大**:item=30d 时配 7 天就是 7 天；item=365d 时配 180 天仍被 `TTL_CAP = 90d` 削顶。
3. `effective_expires_at` **冗余持久化**到 PG；只在「创建 / 重捕获 / PATCH」三个时刻重算。
4. **允许"失效于现在"**：用户调小 user_expires_at 后，如果 `effective_expires_at ≤ now` → `status` 立即转 `expired`（写入路径 settle，不依赖独立 beat)。

**理由**: 把"自然寿命"和"用户配置"和"平台约束"分开存放；冗余持久化消除"每次取用时都算一遍"的重复劳动与计算 bug。

**锚点:**
- TTL 优先级规则复用 [login_forward_lifecycle.py:96-110](../../../api/core/tools/utils/login_forward_lifecycle.py)
- env 配置范式参照 [configs/feature/__init__.py:1447-1455](../../../api/configs/feature/__init__.py)

---

## 决策 5：过期管理与提醒 — 状态机置 expired + 控制台 badge，第一期不做任何主动通知

**用户输入**:「提醒用户先不做」。

**决策:**
- 第一期**不发任何主动通知**（无站内信 / 邮件 / webhook / Celery beat)。
- 过期感知渠道 = 控制台「登录态」面板的 status badge（四色），前端基于 `effective_expires_at - now` 渲染：>24h 绿 / ≤24h 黄 / ≤3h 橙 / expired 红 / revoked 灰。
- 状态机推进：
  - 后端：写入路径（创建/重捕获/PATCH）在算新 `effective_expires_at` 时立即落终态；task 入口 `prepare_for_run` 时按 `effective_expires_at <= now` 拒绝
  - 前端：badge 阈值渲染，提醒用户主动重捕获
- **预留扩展位**:`trigger_login_bindings.last_used_at` + `effective_expires_at` 足以让第二期补 beat 提醒，不需要预迁表。

**理由:**

1. 触发器登录态是配置者私有物，感知粒度天然是"打开控制台看一眼"；第一期通知价值密度低
2. 少一个 Celery beat + 通知集成，验收闭环能提前 1-2 天
3. `notified_offsets` 字段在没有 beat 的情况下变成死字段，第一版 PG 不引入此列；第二期需要时 alter table 加列，迁移成本远低于先写好又不用
4. 无 beat 时无需"清空 notified_offsets"的状态机分支

**锚点**: 第二期需要主动通知时回到本决策的扩展位 + alter table 增量。

---

## 决策 5.5：exchange 与 forward 双路径的统一处置

**用户输入**:「只有 x-login-exchange、x-login-forward 的才需要列出来授权」「login-state-forward 在用户直接访问页面的场景下每次都取是为了鲁棒性，现在触发器调用 agent 的时候，没有 token 没法用，用 cookie 最长时间」「路径 B = x-login-exchange 类型：现在已经有交互的代码了。在会话级别的请求中，你可以找一下代码」。

**决策**: 两类 `x-login-*` 声明在同一 PG 表与同一控制台面板，授权时"明文来源"路径不同：

| 声明类型 | 授权时来源 | 捕获计算 | 落库字段 | 运行时使用 |
|---|---|---|---|---|
| `x-login-forward` | 当前浏览器会话 cookie(console 请求头自带） | 直接以 cookie 的 `Expires/Max-Age` 或 JWT exp 为物理上限 | `kind=cookie/header` 入库；`capture_source="forward"` | run 时 KEK 解 → 写 Redis 键 → 既有回放 |
| `x-login-exchange` | 复用 `perform_login_exchange` 流程，通过 sink 替换持久化 | 照旧走 `_parse_captures` + `_resolve_item_expires_at` | `kind=cookie/header` 入库；`capture_source="exchange"` | 同上 |

**关键差异**:
- forward 类型**不调目标站**，授权延迟 < 100ms
- exchange 类型**复用** [login_forward_lifecycle.py:474](../../../api/core/tools/utils/login_forward_lifecycle.py) 既有目标站调用与捕获计算；把 `persist_exchange_captures` 拆为 `compute_captures`（纯函数）+ sink 写入两步；本需求新增"写 PG binding" sink（决策 5.5 的代码侧落地）
- **不再接受** `user_credentials` 字段提交；任何提交将被 Pydantic `extra='forbid'` 拒绝

**理由:**
1. forward 本来就是"浏览器 cookie → 目标站"，落到触发器的等价物就是"console 调用时把当前 cookie 拷给触发器"
2. 复用既有 exchange 函数能避免重复写 SSRF / HTTPS-only / 状态码归因 / TTL 优先级；唯一的新工作是把 sink 接口抽出来
3. 不需要为触发器设计新的"用户输入用户名密码后端模拟登录"流程

---

## 决策 5.6：工具列表粒度的授权资格清单

**用户输入**:「只有 x-login-exchange、x-login-forward 的才需要列出来授权」，来源是 Swagger/OpenAPI 工具。

**决策**:「授权资格」 = 当前 trigger 关联工具集中**所有声明了 `x-login-exchange` 或 `x-login-forward` 的 (tool_id, registered_domain) 对**。

- 一个工具声明多域按多个项列出；一个域被多工具覆盖只列一次（域粒度去重，因为绑定按 `(tenant_id, trigger_id, registered_domain)` 唯一）
- **列表来源** = 服务端 `login-binding-eligibility` endpoint：拉取工具 schema → 解析 `x-login-*` 声明 → LEFT JOIN PG `trigger_login_bindings`
- **后端一致性要求**：工具的 `x-login-*` 声明必须出现在该 trigger 关联 app 的 schema 快照中

**理由:**
1. 一次绑定对应一条 PG 行；以"资格列表"形式呈现让用户能看清"哪些已绑、哪些未绑、哪些失效"
2. 工具级粒度让 UI 更清晰（加上 `tool_title` 提示用户配置位置）
3. 不需要新增独立的 domain model,eligibility 是 derived view

---

## 决策 6：撤销路径 — 显式退出 / 账号 INACTIVE / 用户主动撤销

**三条路径:**

| 触发点 | 动作 | 运行中 run 影响 |
|---|---|---|
| 用户在控制台点「撤销」按钮 | `status=revoked`；审计字段 `revoked_at` / `revoked_by` 记入 | 无——run 已在内存，被 15min TTL 兜底 |
| 用户 `AccountService.logout` ([account_service.py:660](../../../api/services/account_service.py)) | 同步 hook：该用户名下所有 binding `status=revoked`(Celery `cascade_revoke_trigger_login_bindings`) | 无 |
| `account.status != ACTIVE`（被管理员停用、租户转移） | task 入口 `prepare_for_run` 时 JOIN `Account` 校验，不通过则拒绝（同步保证）+ 控制台 GET/PATCH 接口响应前把视图调整为 `expired`（不回写 DB，避免读路径写扩散） | task 入口处拒绝 |

**约定:**
- 撤销/过期都是**终态**：状态机单向 `active → revoked / expired`，不允许复活
- `revoked` 与 `expired` 语义上同为"不可用"；分开存因为 UI 提示语义不同
- **没有独立 beat**：与决策 5 一致，状态推进完全落在写入路径与 task 入口校验上

**不实现的（明确）:**
- 不实现软删除；`revoked` / `expired` 记录保留 30 天供审计；第一期不新增专属清理 task，后续随表增长由运维统一处理

---

## 决策 7：login_state 命名空间隔离 — user 段加 `trigger:` 子前缀

**背景**: 决策 3 原本的方案是 worker 把明文写成 `login_state:{tenant}:{binding.account_id}:{domain}`(user 段填配置者）。两类严重问题：

1. **digest mismatch evict 风险**:`persist_exchange_captures` 在合并写入时校验 userToken digest([login_forward_lifecycle.py:301-320](../../../api/core/tools/utils/login_forward_lifecycle.py))。同 `(tenant, user, domain)` 键若先由触发器写入（用 `run_user_token` 派生 IKM)，后续配置者本人在 web 页面发起真实请求（真实 userToken 派生 IKM),digest 不匹配，**触发器写入的键被 evict**——下次跑登录态消失。
2. **凭证冒充风险**: 触发器写入的 `run_user_token` 是一次性随机字符串，但结构上和真实 userToken 无法区分。该 token 若经任何旁路泄漏，攻击者可以**在 web 端 reader 路径下冒充配置者**对目标站发起调用。

**决策**: 触发器态与 web 用户态在 user 段通过 `trigger:` 子前缀天然隔离，**复用** 既有 `login_state:` 顶级键空间：

| 键 | 用途 | user 段 | AAD 第二组分 | reader 入口 |
|---|---|---|---|---|
| `login_state:{tenant}:{user_id}:{domain}` | 真实用户在场 session（既有，不动） | 真实账户 id (UUID) | `user:{user_id}`(AAD 形如 `tenant\0user:{user_id}\0{domain}`) | 正常 web 调用 |
| `login_state:{tenant}:trigger:{trigger_id}:{domain}` | 触发器态 | `trigger:{trigger_id}`(string prefixed) | `trigger:{trigger_id}`(AAD 形如 `tenant\0trigger:{trigger_id}\0{domain}`) | 仅 worker run 内 |

**关键**: user 段以 `trigger:` 字面量开头，与 UUID 形态的真实 user_id 在**字符串层面**就不会冲突；同时 AAD 第二组分从 `user:{user_id}` 变成 `trigger:{trigger_id}`，即使密钥碰撞也无法解出明文。

**配套约束:**
- 不新增顶级 Redis 前缀，不改 `login_forward_store._login_state_key` 拼装
- `LoginForwardCrypto.encrypt(tenant, user_id, domain, user_token)` 的 `user_id` 参数与 key 拼装 user 段保持一致——`persist_exchange_captures` 与 `load_playback` 都通过 `ctx.user_id` 透传
- 同一 `(tenant, domain)` 下，`user:uuid-A` 与 `trigger:uuid-B` 完全独立，digest-evict 锁在各自命名空间内
- 攻击者拿到触发器的 `run_user_token` 也无法在 web reader 路径下使用——web reader 入口构造的 `user_id` 来自真实 session actor，不可能是 `trigger:` 前缀

**reader 侧最小化加法**:`http_surface._execute` 在准备 `LoginForwardContext` 前检测 `run_binding.value.source == "trigger_login_binding"`,true 时把 `ctx.user_id` 改写为 `f"trigger:{run_binding['trigger_id']}"`；否则走既有 `user_id = real_account_id` 路径。**这是加法**：默认路径行为完全不变。

**理由（为什么接受 reader 侧加法）:**
- "隔离 user 段命名空间"是本质复杂度，不是遗漏
- 决策 3 的"零修改"承诺应当限定为"_execute 主流程不变"，不是"一个字节不动"
- 跨命名空间 evict / 冒充的安全风险远大于一处入口判断的成本
- 顶级前缀方案（独立 `trigger_login_state:`）需要在 `login_forward_store` 内分支 key 拼装与索引维护，改动面大于子前缀方案且隔离语义等价；故采纳 `login_state:` user 段 `trigger:` 子前缀方案

**锚点:**
- `run_binding.value.source` 字段已在 [05-接口与数据契约 §7.2](../05-接口与数据契约/trigger-login-binding.md) 定义，本决策复用做命名空间路由
- digest evict 代码参照 [login_forward_lifecycle.py:301-320](../../../api/core/tools/utils/login_forward_lifecycle.py) `persist_exchange_captures`

---

## 决策 7 R2 修订：同一 run 共享 `run_user_token`，多 binding 不再 per-binding 隔离

**背景（2026-10-25 实测暴露）**: 决策 7 初版实现把 `run_user_token = secrets.token_urlsafe(32)` 放在 `prepare_for_run` 的 for-loop 内，且每个 binding 独立写一次 `run_binding:{tenant}:{session}`。当 `(tenant, trigger)` 下挂载多个 binding（例如 `jd.com` 与 `imdada.cn` 同时授权），出现两类失败：

1. **run_binding 相互覆盖** — 循环最后一次写入把前面的覆盖，`items_by_domain` 只剩最后一个 domain,reader 拿不到其他域 items。
2. **AES-GCM IKM 不一致 → `evict.token_mismatch`** — 每个 binding 自己的 login_state 用各自的 IKM 加密；agent_node 凭 run_binding 里那份"最后写入"的 `run_user_token` 解所有域，前 N-1 个 binding 的 `login_state` 因 `user_token_digest` 不匹配被 [login_forward_lifecycle.py](../../../api/core/tools/utils/login_forward_lifecycle.py) 的 digest-check 直接 evict，下次跑再读，明文已无，表现为「用户登陆凭证为空」。

**决策（覆盖决策 7 在该点的初版实现）**: 同一 `(tenant, trigger, session)` run 内**共享**一份 `run_user_token`，循环外生成一次：

| 项 | 决策 7 初版 | 决策 7 R2 修订 |
|---|---|---|
| `run_user_token` 生成时机 | 每个 binding 各一份 | **run 级别一份**，循环外生成 |
| `run_binding` 写入次数 | per-binding 各写一次（互相覆盖） | **循环外统一写一次**,`items_by_domain` 聚合全部注入域 |
| `login_state` 每域 IKM | per-binding 独立 | 与 `run_binding.user_token` 同一份（reader 一次对账全部域） |
| `run_binding.value.binding_id` | 单值 `<uuid>` | **list** `binding_ids: ["<uuid>", ...]`，向后兼容（老 reader 不读该字段） |
| `run_binding.value.ttl_seconds` | per-binding 本域 TTL | 取 `max(per-domain TTLs)`，确保覆盖最久那个域 |

**理由**:
- `run_user_token` 的设计意图本来就是"agent_node 一次性对账本次 run 的 login_state"——同 run 应当一份；per-binding 反而割裂了"一次 run 一次 token"的语义。
- 共享后 aad 仍按 `(tenant, trigger:{id}, domain)` 三元组构造，**域间密文仍不可互换**，命名空间隔离的强度不变。
- reader 侧（[http_surface.py](../../../api/core/agent_sdk/node/http_surface.py) 读取路径）不变 —— 它只看 `source == "trigger_login_binding"` 与 `trigger_id`，然后拿 `user_token` 对各 `items_by_domain[domain]` 做 digest-check 解各域 login_state，正好与新形态契合。
- 老数据无需迁移：`binding_id` → `binding_ids` 是 value 形态的向后兼容扩展（老 reader 忽略新字段）。

**影响面（不改）**:
- HKDF/AES-GCM 加密原语不动
- AAD 三元组拼法不动（`tenant\0trigger:{trigger_id}\0{domain}`)
- login_state Redis 键路径不动（`login_state:{t}:trigger:{trigger_id}:{domain}`)
- run_binding Redis 键路径不动（`run_binding:{tenant}:{session}`)
- `decision 8` 的"哪些字段加密、哪些字段明文"边界不动

**单测锚点**: `test_multi_binding_shares_run_user_token_and_writes_run_binding_once`（同 run 两 domain 共享 token,run_binding 写一次，`items_by_domain` 含两域，`binding_ids` 是两个 binding id 排序后的列表）。

---

## 决策 8：落库加密边界 — 敏感 capture 全加密，元数据明文，内存态按 TTL 区分

**背景**: 用户提问「落库是否都加密了」需要明确各存储位的加密边界。

**决策**（按存储位置分类）:

| 存储位置 | 数据 | 是否加密 | 加密方式 |
|---|---|---|---|
| **PG `trigger_login_bindings.wrapped_capture`** | 完整 capture 明文（cookie / header 值） | ✅ **全量加密** | AES-256-GCM,KEK = HKDF(SECRET_KEY, salt=tenant\0trigger\0domain, info="trigger-login-kek-v1") |
| **PG `trigger_login_bindings` 其他字段** | tenant_id / app_id / trigger_id / account_id / registered_domain / *_expires_at / status 等元数据 | ❌ 不加密 | 明文（业务必须） |
| **Redis `run_binding:{tenant}:{session}`** | `run_user_token` + items_by_domain(cookie 明文） | ❌ 不加密 | TTL ≤ 15min + run 结束 finally DEL + run_user_token 一次性（控制暴露面） |
| **Redis `login_state:{tenant}:trigger:{trigger_id}:{domain}`**（触发器态，user 段 `trigger:` 前缀） | items(cookie / header 明文） | ✅ **全量加密** | AES-256-GCM,IKM = HKDF(run_user_token, 平台盐）,AAD = `tenant\0trigger:{trigger_id}\0{domain}` |
| **浏览器 cookie / 请求 body 明文** | forward / exchange 捕获源的原始值 | ❌ 不落库 | 仅活在调用栈内存，函数返回即销毁 |

**关键约束:**

1. **PG 中唯一敏感数据是 `wrapped_capture`**；其它字段（状态、时间戳、ID）业务必须明文
2. **Redis `run_binding` 故意不加密**(login-state-forward 既有设计）:reader 路径要把 cookie 直接拼到 HTTP 请求中，加解密多一跳无意义；TTL ≤ 15min + run_user_token 一次性已控制暴露面
3. **Redis `trigger_login_state` 必须加密**：跨 delivery 存活（可能跨多个 run)，有责任保护明文
4. **`credential_hint` 不落库**:Console 响应时由 service 从 `wrapped_capture` 解密合成（`{name_prefix_3}***{value_tail_3}`)，响应发出即销毁
5. **Cookie / items / userToken 明文绝不进入**:logger / Sentry / Celery task payload / API 响应；唯一被允许"出栈"的形式是 `wrapped_capture`（已加密）或 `credential_hint`（已脱敏）

**理由**: 任何**可能跨进程 / 跨请求生命周期存活的敏感 capture，必须加密**；短 TTL (< 15min）内存键或单次调用栈内的可以放宽。这是最小化的暴露面 + 不引入冗余加密开销。

**锚点:**
- 加密 primitive 复用 [login_forward_crypto.py](../../../api/core/tools/utils/login_forward_crypto.py) 既有 HKDF / AES-GCM 工具
- 单测覆盖：跨命名空间解失败（AAD 不对）、SECRET_KEY 不同租户解失败、items 不在 log/sentry/celery payload 出现

---

## 已明确**不**做的事

1. **不做** `user_expires_at` 超过 `item_expires_at` 的放大
2. **不做** "以 end_user 身份运行触发器"(trigger-agent-runtime-bridge 决策 1 不变：actor = tenant OWNER)
3. **不做** 跨 trigger 共享 binding
4. **不在** Redis 会话进行中做"绑定者 userToken 变更即 evict"(binding 与 userToken 解耦是根基）
5. **不实现** webhook 入站签名（webhook-trigger-agent 第二期后续）
6. **不做** 明文导出 API: 所有返回 binding 的接口都返回 `credential_hint`，绝不返回明文
7. **第一期不做**任何主动到期提醒（无 Celery beat / 站内信 / 邮件）;badge 兜底（决策 5)
8. **第一期不做** `notified_offsets` 字段（决策 5)
9. **第一期不做** 任何独立 Celery beat（决策 5 + 决策 6 一致）

---

## 关联到代码的改动面（TRD 起点）

新增模块：
- `api/models/trigger_login_binding.py` SQLAlchemy model（独立文件，不塞进 `trigger.py`)
- `api/migrations/versions/2026_10_25_xxxx-xxx_trigger_login_bindings.py` 建表 + 索引 + 唯一约束
- `api/core/tools/utils/trigger_login_crypto.py` KEK 派生 + AES-GCM 封套
- `api/services/trigger/trigger_login_binding_service.py` CRUD + 双轨 capture + eligibility + prepare_for_run + 状态机
- `api/services/trigger/trigger_login_binding_crypto_service.py` KEK 解封 + run token 生成 + 写 `trigger_login_state` 命名空间
- `api/controllers/console/app/trigger_login_bindings.py` Console 8 endpoint
- `api/tasks/trigger_login_binding_revoke_tasks.py` 用户登出级联 revoke task

改动模块（错行就近接入）:
- `api/tasks/webhook_tasks.py` / `workflow_schedule_tasks.py` / `trigger_processing_tasks.py`：插入 `prepare_for_run` 钩子（决策 3)
- `api/services/account_service.py` `logout` 末尾：触发 `cascade_revoke_trigger_login_bindings.delay`（决策 6)
- `api/core/tools/utils/login_forward_lifecycle.py`：拆 `persist_exchange_captures` 为 `compute_captures` + sink;`perform_login_exchange` 加 `sink` 参数（决策 5.5)
- `api/core/agent_sdk/node/http_surface.py` `_execute` 入口：检测 `run_binding.value.source == "trigger_login_binding"` 切换 login_state 命名空间（决策 7)
- `api/configs/feature/__init__.py`: `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS = 7_776_000` （决策 4)

不改（重要）:
- `api/core/tools/utils/login_forward.py` / `login_forward_store.py` / `login_forward_crypto.py`（完整不动；`login_forward_lifecycle.py` 仅做 sink 参数化加法）
- `api/services/login_forward_entry_service.py`（完整不动）
- `api/services/system_triggered_session_service.py`（完整不动）
- `api/services/trigger/trigger_provider_service.py`(plugin OAuth 订阅与本需求是两件事，完整不动）
