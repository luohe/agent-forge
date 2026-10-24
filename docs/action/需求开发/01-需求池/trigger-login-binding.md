# 触发器登录态绑定（给触发器独立持有登录态 + 可配过期时间 + 控制台 badge 过期感知）

> 状态: 已确认 | 日期: 2026-10-25

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（运行分区 · 触发器能力扩展）
- 前置（强依赖）: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（`SystemTriggeredSessionService` 已落地，schedule/webhook/plugin 三类触发均走它）
- 前置（加密与回放机制参照）: [login-state-forward](./login-state-forward.md)、[login-state-exchange-lifecycle](./login-state-exchange-lifecycle.md)
- 触发源承接（同层参照）: [schedule-trigger-agent](./schedule-trigger-agent.md)、[webhook-trigger-agent](./webhook-trigger-agent.md)、[plugin-trigger-agent](./plugin-trigger-agent.md)
- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)（已确认）
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)（议题已全部收敛）
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)（已确认）
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)（已确认）
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)（已确认）
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)（已确认）
- 任务拆解与排期: [trigger-login-binding](../07-任务拆解与排期/trigger-login-binding.md)（已确认）
- 测试验收: [trigger-login-binding](../08-测试验收/trigger-login-binding.md)（已确认）

---

## 一句话

把 login-state-forward 的「用户本次登录 → 单次 run 用」扩展为「**触发器持久持有某用户对某注册域的登录 capture**」——定时任务 / webhook / plugin 触发时**用户不在场也能跑声明了 `x-login-forward` / `x-login-exchange` 的出站接口**；capture 用触发器专用 KEK 加密存 PostgreSQL，**可配置过期时间**，**控制台通过 badge 颜色提供过期感知**（第一期无任何主动通知），触发器运行时按需注入换成一次性 run-scoped token 走既有回放链路。

## 优先级

**P1（第二期 · 运行分区能力扩展）**——现有 login-state-forward（PRD §2 第 4 条明确"定时任务和 Webhook 不在本需求内"）和 login-state-exchange-lifecycle 已把登录态锁定在"当次对话会话 + 用户 token 在场"这一安全边界。触发器场景在需求文档 [plugin-trigger-agent.md](../01-需求池/plugin-trigger-agent.md) §14 后续需求里已留 "schedule/webhook 与 login-forward 的交叉授权" 一项，本需求承接该预留扩展点。

## 背景（实证）

### 现状：触发器「能调 agent，但携带登录态」这一环完全空缺

| 触发源 | 调用 agent 的入口 | 身份 | 能调工具带登录态？ |
|---|---|---|---|
| Schedule | `tasks/workflow_schedule_tasks.run_schedule_trigger` | `tenant OWNER account`（固定） | ❌ 没有任何登录态概念 |
| Webhook | `tasks/webhook_tasks.run_webhook_trigger` | 同上 | ❌ 同上 |
| Plugin | `tasks/trigger_processing_tasks.dispatch_triggered_workflow` | 同上 | ❌ 同上；`trigger_subscriptions.credentials` 在桥处被丢弃，不进入 agent runtime |

`system_triggered_session_service.py:77-97` 构造的 `RuntimePrincipal` 只有 `tenant_id / actor_id / authenticated_app_id`，**没有任何凭证字段**。

### 现状：login-state-forward 三层便把"用户在场"钉死

`login_forward_store.py` + `login_forward_crypto.py` 的键模型与加密结构：

| 键 | 存什么 | TTL | 解开用什么 |
|---|---|---|---|
| `run_binding:{tenant}:{session}` | userToken 明文 + 同域直传 Cookie | ≤ 15 min | 浏览器本次请求带回来的 userToken |
| `login_state:{tenant}:{user}:{registered_domain}` | AES-256-GCM 加密的 capture | ≤ 30 天（软上限） | `HKDF(userToken, tenant\0user\0domain)` |

`userToken` 是**这次请求**带回来的；`userToken` 一变 → digest 不匹配 → 整键 evict。**这个设计目标就是"用户在场"**，任何脱离用户的延长时间都是破坏它的边界。

### 结论：触发器要解出登录态，唯一路径是"**用自己的 KEK 重新捕获一份**"

PRD §10（本期不做）: "登录未到期也不能调用，因为解开登录态还要这次对话里的用户 token。**以后若单独做触发器登录态，再考虑用触发器自己的 token 加密。**"

本需求就是 PRD 预留的"以后"。

## 范围

**在范围内：**

- `trigger_login_bindings` PG 表 + alembic 迁移：一个绑定 = 一个触发器 × 一个注册用户 × 一个注册域名
- 触发器专用 KEK 派生：`HKDF(ikm=SECRET_KEY, salt=tenant\0trigger\0domain, info="trigger-login-kek-v1")`，与 login-state 的用户态密钥完全分离
- 控制台 API:
  - **授权资格列表** (`login-binding-eligibility`)：按 trigger 列出**所有声明了 `x-login-forward` / `x-login-exchange` 的工具 × 域**,LEFT JOIN 当前 binding 状态
  - 列表 / 详情 / 撤销 / 调整过期策略
  - **创建 + 重捕获**：双轨分流（决策 5.5)
    - `x-login-forward` 类型：直接读取当前浏览器请求的 `Cookie:` 中该声明指定 cookie,**不调目标站**
    - `x-login-exchange` 类型：**复用**现有 `perform_login_exchange` 既有目标站调用链，把捕获的 sink 从「写 Redis login_state」替换为「写 PG binding」（需要一次性解耦 `persist_exchange_captures` 为 `compute_captures + sink`)
- 触发器运行时取用链路：`tasks/webhook_tasks`、`workflow_schedule_tasks`、`trigger_processing_tasks` 在调 `SystemTriggeredSessionService.run()` 前查表 → 解 KEK → 写临时 `run_binding`（TTL ≤ min(15min, binding 剩余寿命)）→ 写临时 `login_state` 键 → 交给桥
- 过期时间策略：`effective_expires_at = min(item_expires_at, user_expires_at, TTL_CAP = 90d)`
- 控制台 badge：基于 `effective_expires_at - now` 渲染四色（正常 / ≤24h 即将过期 / ≤3h 紧急 / 已过期 / 已撤销）——**这是第一期唯一的过期感知渠道**

**不在范围内：**

- 不重构 `login_forward_store.py` 的回放链路（`http_surface._execute` / `load_playback`），仅复用既有 Redis 键模型做注入
- 不改 `login_forward_crypto.py`（用户态密钥派生路径已稳定）；新建 `trigger_login_crypto.py` 独立实现 KEK 派生
- 不动 plugin OAuth 订阅（那是 plugin trigger 第三方事件源的授权，与本需求是两件事；本需求关心的是触发器调任意声明了 `x-login-*` 的自定义 API 工具时的登录态）
- 不做 HMAC/webhook 入站签名（这是 [webhook-trigger-agent](./webhook-trigger-agent.md) 第二期后续需求，独立处理）
- 不做"以 end_user 身份运行触发器"（[trigger-agent-runtime-bridge](../10-决策记录/trigger-agent-runtime-bridge-decisions.md) 决策 1：触发器 actor 固定 tenant OWNER，本需求在该边界内工作）
- **第一期不做任何主动到期提醒**（决策 5)：无站内消息、无邮件、无 Celery beat、无 `notified_offsets` 字段；后续要加时通过 alter table + 独立 beat 增量

## 动机与边界

**动机**：现有 login-state-forward 只能覆盖"用户在位，本次对话触达"；AgentForge 目标形态中的「运行」分区要求 schedule / webhook / plugin 触发后 agent 能独立调用声明了 `x-login-*` 的目标接口，用户不一定在位。

**边界：**

1. binding 有 `ttl_cap_seconds = 90d` 硬上限，不允许"永久"。`item_expires_at` 由被捕获的 cookie / JWT / expiresPath 自然算出，用户配置**只能缩小不能放大**。
2. 用户退出本站或账户 INACTIVE 时，**该用户名下所有 binding 立即识别为不可用**:
   - 登出 → 级联 revoke
   - INACTIVE → task 入口 `prepare_for_run` 校验 + Console 接口响应前廉价调整视图（决策 6 + 决策 5 一致：第一期无独立 beat)
3. binding 的明文只在"创建 / 重捕获 / 触发器运行时取用"这三个环节存在内存，不落日志不进审计快照，绝不通过 API 返回明文。
4. `item_expires_at` 是**物理上限**——目标站 cookie 到期后，就算用户配的时间再长，tool-call 也会因 cookie 失效被目标站挡回（`401/403`），错误文案是目标站返回的，不兜底也不吞掉。

**主角边界确定（和 trigger-agent-runtime-bridge 决策 1 保持一致）：**
- binding 归属于 `account`（即配置该 trigger 并授权的用户),`PG.binding.account_id` 用于审计与权限校验
- 触发器运行时 actor 仍是 tenant OWNER;run-scoped Redis 键**不**使用 `binding.account_id` 作为 user 段——为避免与 web 用户态 `login_state` 互踢 / `run_user_token` 冒充 web 用户，触发器态键写入独立的 `login_state:{tenant}:trigger:{trigger_id}:{domain}` 命名空间，user 段就是 `trigger_id`（决策 7)。绑定归属仅由 `PG.binding.account_id` 承载，不再下沉到 Redis 键结构
- 撤销不影响正在跑的 run：run 在运行时已把明文换成临时 token，后续 tool-call 使用临时 token 继续，run 结束后 DEL

## 关键设计点（后续 PRD/TRD 细化）

| 议题 | 选择 | 理由 |
|---|---|---|
| 存哪 | PG 长期表 `trigger_login_bindings` | 有生命周期、审计需求；Redis 只适合当 run-scoped 暂存 |
| 加密（PG) | 新建 trigger 专用 KEK `HKDF(SECRET_KEY, salt=tenant\0trigger\0domain, info="trigger-login-kek-v1")` → AES-256-GCM | 与 login-state 的用户态密钥物理隔离；不复用 tenant RSA 对 |
| 列出哪些可授权项 | trigger 关联的 OpenAPI 工具集 + 声明了 `x-login-forward` 或 `x-login-exchange` 的 (tool, domain) 对，域去重 | 只对真正需要登录态的工具展示授权按钮 |
| 首次绑定 (forward) | 浏览器已在目标站登录，console 请求从 `Cookie:` 读出声明指定 cookie → 直接落库；duration = cookie 自身 Expires/Max-Age 或 JWT exp | 不调目标站，最快路径 |
| 首次绑定 (exchange) | 复用 `perform_login_exchange` 调目标站与 `_parse_captures` 计算，通过新增 `sink` 参数把"写盘目标"从 Redis login_state 改成 PG binding | 完全复用既有 SSRF / HTTPS / captures 解析 |
| 重捕获 | recapture 接口；按原 binding 的 `capture_source` 走相同分支 | 与首次创建共用 capture 函数 |
| 触发器运行时取用 | 三个任务入口 `runs → 注入 Redis 键 → 调桥`；run 结束时按既有 finally 主动 DEL | 不改动回放链路主流程 |
| **`login_state` 命名空间隔离** | 触发器态写 `login_state:{tenant}:trigger:{trigger_id}:{domain}`(**不再**用 `binding.account_id` 作为 user 段）；与 web 用户 `login_state:{tenant}:{user_id}:{domain}` 完全隔离 | 避免 digest mismatch evict + run_user_token 冒充 web 用户的双重风险（决策 7) |
| **落库加密边界** | PG `wrapped_capture` 全加密；PG 元数据明文；Redis `run_binding` 不加密（TTL≤15min + 一次性 run_user_token);Redis `trigger_login_state` 必须加密；浏览器 cookie 明文不落库 | 任何跨进程/跨请求存活的敏感数据必加密；短 TTL 内存态可以放宽（决策 8) |
| item_expires_at 语义 | 创建时一次性写入；重捕获时可被**同时**刷大或刷小 | 与 login_forward_lifecycle 的 TTL 优先级规则一致 |
| 过期感知 | **控制台 badge 颜色**(decision 5)：基于 `effective_expires_at - now` 渲染，阈值 24h / 3h / 0；第一期无任何主动通知 | 用户输入要求「提醒用户先不做」 |
| TTL_CAP 平台硬上限 | 默认 90 天，`TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS` env 可调 | 给一个上限但有 escape hatch |
| 绑定数量限制 | 同 `tenant_id + trigger_id + registered_domain` 唯一 | 防止用户在同一 trigger 上对同一域重复捕获产生不一致 |

## 已收敛决策

需求池阶段列出的议题已收敛到 [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)（共 8 条），结论索引：

1. **存储与加密**: PG + trigger 专用 KEK，见 [决策 1](../10-决策记录/trigger-login-binding-decisions.md#决策-1存储位与加密材料--pg-长期表--触发器专用-kek)
2. **明文进入 binding**: 双轨路径（forward 浏览器 cookie / exchange 复用 perform_login_exchange)，见 [决策 2](../10-决策记录/trigger-login-binding-decisions.md#决策-2明文如何进入-binding--双轨路径forward-浏览器-cookie--exchange-复用-perform_login_exchange)
3. **触发器运行时取用**: task 入口注入 run-scoped 键，不改回放主流程，见 [决策 3](../10-决策记录/trigger-login-binding-decisions.md#决策-3触发器运行时取用--在-task-入口注入-run-scoped-键)
4. **过期时间策略**: 三层取最小，见 [决策 4](../10-决策记录/trigger-login-binding-decisions.md#决策-4过期时间策略--三层取最小)
5. **过期管理与提醒**: 第一期无主动提醒，控制台 badge 兜底，见 [决策 5](../10-决策记录/trigger-login-binding-decisions.md#决策-5过期管理与提醒--状态机置-expired--控制台-badge第一期不做任何主动通知)
6. **双轨声明处置**: forward / exchange 同表同面板，明文捕获路径不同，见 [决策 5.5](../10-决策记录/trigger-login-binding-decisions.md#决策-55exchange-与-forward-双路径的统一处置)
7. **工具列表粒度授权**: eligibility derived view，见 [决策 5.6](../10-决策记录/trigger-login-binding-decisions.md#决策-56工具列表粒度的授权资格清单)
8. **撤销路径**: 主动撤销 / 登出级联 / 账号 INACTIVE 同步校验，见 [决策 6](../10-决策记录/trigger-login-binding-decisions.md#决策-6撤销路径--显式退出--账号-inactive--用户主动撤销)
9. **login_state 命名空间隔离**: `login_state:` user 段用 `trigger:` 子前缀与 web 真实用户 UUID 完全隔离，见 [决策 7](../10-决策记录/trigger-login-binding-decisions.md#决策-7login_state-命名空间隔离--trigger_login_statetenanttrigger_iddomain)
10. **落库加密边界**: 敏感 capture 全加密，元数据明文，内存键按 TTL 区分，见 [决策 8](../10-决策记录/trigger-login-binding-decisions.md#决策-8落库加密边界--敏感-capture-全加密元数据明文内存态按-ttl-区分)

## 依赖

| 依赖项 | 状态 | 说明 |
|---|---|---|
| `trigger-agent-runtime-bridge` | 已完成 | `SystemTriggeredSessionService.run()` 接入口 |
| `login-state-forward` `x-login-*` 解析 | 已完成 | capture / replay / TTL 优先级规则 |
| `login-state-exchange-lifecycle` Redis 键模型 | 已完成 | 本需求在其上扩大 user 维度语义（user=配置者） |
| `perform_login_exchange` 现有调用链 | 已完成 | exchange 路径完全复用；仅 `persist_exchange_captures` 重构为 sink |
| `schedule-trigger-agent` / `webhook-trigger-agent` / `plugin-trigger-agent` | 已完成 | 调用入口 |
| Alembic migration 基础设施 | 已实现 | 常规 |

**第一期不需要**: Celery beat（决策 5)、BillingService notifications、新 Celery 队列。

**最小加法（决策 7)**: `api/core/agent_sdk/node/http_surface.py` `_execute` 入口加 source 检测，用于选择 login_state 命名空间；回放链路主流程（`load_playback` 与解密函数）不变。

## 风险（TRD 阶段逐项回表）

| 风险 | 等级 | 缓解 |
|---|---|---|
| 用 HKDF 从 SECRET_KEY 派生 KEK 后，一旦 SECRET_KEY 泄漏 → 全量 binding 可解 | 高 | 后续 `agent-secret-store`（见 01-需求池/agent-secret-store.md）落地后，binding 的 KEK 改为引用其加密 key reference；当前接受平台层面 SECRET_KEY 的守护责任 |
| 用户退出后 binding 残留、tags 在跑 | 高 | 退出 hook 级联 revoke；运行时再校验 account.status 双保险 |
| binding 明文仅内存存活，多 worker 竞争时的一致性 | 中 | PG 行锁 + `FOR UPDATE`，同一 binding 同一时间只有一个 worker 能解密并写 run-scoped 键 |
| 目标站 cookie 策略变更（如同一个域多个 tool 的 cookie 交集） | 中 | 同一 `tenant+trigger+domain` 唯一约束强制收敛；replay 走 `load_playback` 的 RFC 6265 匹配不变 |
| 明文通过 Celery 任务参数传递 | **绝对禁止** | 临时 token 只写 Redis，task payload 只带 binding_id + 派生材料元数据；解密发生在 worker 侧 |
| forward 类型以"浏览器 cookie 当前寿命为准"，浏览器登出即失效 | 中 | 前端在授权按钮旁明确文案（`trigger.loginBinding.dialog.forwardWarn`);AC 用文案兜底 |
| `perform_login_exchange` 增加 sink 参数后被误改默认值 | 高 | 单测锁定 sink 缺省时行为完全等同既有调用；对 `login_state` 写盘路径单独 e2e |

## 与 login-state-forward 的关系图

```
                        加密材料
        用户态 login_state           触发器态 trigger_login_bindings
       ┌──────────────────┐          ┌────────────────────────┐
       │ HKDF(            │          │ HKDF(                  │
       │   ikm=userToken  │          │   ikm=SECRET_KEY,      │
       │   salt=平台盐,    │          │   salt=tenant\0trigger │
       │   info=v0)       │          │          \0domain,     │
       └────────┬─────────┘          │   info="trigger-login- │
                │                    │            kek-v1")    │
                │                    └───────────┬────────────┘
                │                                │
                ▼                                ▼
   Redis: login_state:{t}:{user}:{d}    PG: trigger_login_bindings
   ≤30d, 用户在场 15min 上限             ≤CAP=90d, 控制台 badge 感知
   单次会话强归属                         跨 run 持久 (wrapped_capture 加密)
                │                                │
                │         触发器运行              │
                │      ┌──────────────────────┐ │
                │      │ 解 wrapped_capture   │ │
                │      │ → run_user_token     │ │
                │      │ → 写 run_binding     │ │
                │      │   ({t}:{session} 共用)│
                │      │   带 source/trigger_id │
                │      │ → 写 trigger_login_state
                │      │   ({t}:{trigger}:{d}) │
                │      │   ↑ 命名空间隔离(决策7)│
                │      └────────┬─────────────┘ │
                │               │               │
                │               ▼               │
                │      http_surface._execute    │
                │      (检测 value.source → 选   │
                │       login_state / trigger_  │
                │       login_state 命名空间)    │
                └───────────────┬───────────────┘
                                │
                                ▼
                          load_playback
                        (回放链路主流程不变)
```
