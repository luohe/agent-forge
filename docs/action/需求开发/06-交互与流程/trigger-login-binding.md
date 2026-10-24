# 触发器登录态绑定 — 交互与流程

> 状态: 已确认 | 日期: 2026-10-25

## 关联文档

- 需求来源: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)

本文档聚焦"系统行为时序"——PRD §5 已给**高层时序**；本文档把每条打开到**组件调用粒度**，标清阻塞点、失败分支、并发约束，供实现时对照。

## 1. 关键场景索引

| 场景 | 失败风险点 | 决策来源 |
|---|---|---|
| US-1 首次绑定 (forward) | 请求头缺 cookie；cookie 已过期 | [决策 5.5](../10-决策记录/trigger-login-binding-decisions.md#决策-55forward--exchange-双路径统一处置) |
| US-2 首次绑定 (exchange) | target 401 / 超时;无系统侧用户 userToken | [决策 2](../10-决策记录/trigger-login-binding-decisions.md#决策-2) + [决策 5.5](../10-决策记录/trigger-login-binding-decisions.md#决策-55) |
| US-3 调整过期策略 | 有效期比现在小 → 立即 expired | [决策 4](../10-决策记录/trigger-login-binding-decisions.md#决策-4) |
| US-4 触发器后台运行 | 解密失败 / Redis 写失败 / 行锁竞争 | [决策 3](../10-决策记录/trigger-login-binding-decisions.md#决策-3) |
| US-5 撤销 (主动 / 登出 / INACTIVE) | 撤销时 run 并发 | [决策 6](../10-决策记录/trigger-login-binding-decisions.md#决策-6) |
| US-4b 控制台 eligibility 渲染 | 多个 schema 解析、左联稀疏 | [决策 5.6](../10-决策记录/trigger-login-binding-decisions.md#决策-56) |

**重要**：第一期**没有**"到期提醒 (Celery beat)"场景（决策 5)。过期感知完全靠控制台 eligibility 接口 + 前端 badge 颜色。

---

## 2. US-1 首次绑定（forward 类型)

```text
[React]CaptureDialog (declaration_type="forward")
[Console]POST /apps/{}/triggers/{}/login-bindings
[Flask]login_required + rbac_check + Cookie: thor=abc...
[Service]TriggerLoginBindingService.capture_forward
[Crypto]trigger_login_crypto
[Store]PG
[Target](不调用)

React          Console           Service           Crypto         PG
 │ submit        │                 │                 │              │
 │  POST create  │                 │                 │              │
 │ + Cookie: thor│                 │                 │              │
 │ ─────────────>│                 │                 │              │
 │               │ login_required  │                 │               │
 │               │ ──────────×     │                 │               │
 │               │            401 unauthorized (会话过期)              │
 │               │ RBAC(CREDENTIAL_CREATE)           │               │
 │               │ ──────────×     │                                  │
 │               │            403 forbidden                           │
 │               │ path校验+body校验                                  │
 │               │ ──────────×     │                                  │
 │               │            404 / 400 invalid_input                  │
 │               │ 唯一约束检查 (tenant,trigger,domain)                  │
 │               │ ──────────×     │                                  │
 │               │            409 already_exists                       │
 │               │                 │                                  │
 │               │ capture_forward(...)                              │
 │               │ ──────────────> │                                  │
 │               │                 │ 1) parse tool.x-login-forward    │
 │               │                 │    → cookie_name="thor"          │
 │               │                 │ 2) read request.cookies["thor"]  │
 │               │                 │    ├─ missing → 400 missing_cookie
 │               │                 │    │   body.cookie_name="thor"   │
 │               │                 │    └─ hit → 继续                  │
 │               │                 │                                 │
 │               │                 │ 3) _try_jwt_exp(value)           │
 │               │                 │    ├─ JWT 内有 exp → exp         │
 │               │                 │    ├─ 非 JWT → default_ttl       │
 │               │                 │    └─ 兜底 3600s                  │
 │               │                 │                                 │
 │               │                 │ 4) compute_effective_expires_at  │
 │               │                 │    (min(item, user, now+CAP))    │
 │               │                 │                                 │
 │               │                 │ 5) derive_kek + seal_capture     │
 │               │                 │ ───────────────> │               │
 │               │                 │ <─────────────── wrapped_capture│
 │               │                 │                                 │
 │               │                 │ 6) INSERT (capture_source=forward)
 │               │                 │ ──────────────────────────────> │
 │               │                 │                            PG 唯一约束 → 409
 │               │                 │ <────────────────────────────── │
 │               │                 │                                 │
 │               │ <── entity (id / item_expires / credential_hint / no secrets)
 │ <─ 201        │                 │                                  │
 │ invalidate    │                 │                                  │
 │ toast success │                 │                                  │
 │               │                 │                                 │
 │ cleanup: cookie_value 与 items 在 Service 返回后即销毁,不出 request context
```

**关键约束**：
- 浏览器 cookie 明文全程**只在请求一次调用栈内存**；不进 logger / sentry / Celery payload / Redis / DB wrapped_capture
- 唯一一致性边界是 PG INSERT 的事务原子；失败副作用为零
- 与 exchange 类型分流由 request body 的 `declaration_type` 决定；服务端在 service 层校验该值与 tool declaration source 一致性

---

## 3. US-2 首次绑定（exchange 类型 — 复用会话级 exchange)

```text
[React]CaptureDialog (declaration_type="exchange")
[Console]POST /apps/{}/triggers/{}/login-bindings
[Flask]login_required + rbac_check
[Service]TriggerLoginBindingService.capture_exchange
[login_forward_lifecycle]perform_login_exchange
[Crypto]trigger_login_crypto
[Target]第三方目标站(via SSRF proxy)

React          Console           Service               Lifecycle        Target
 │ submit        │                 │                      │                │
 │  POST create  │                 │                      │                │
 │ ─────────────>│                 │                      │                │
 │               │ 校验链 同 §2     │                      │                │
 │               │                 │                      │                │
 │               │ capture_exchange(...)                                   │
 │               │ ──────────────> │                      │                │
 │               │                 │ 1) 构造 LoginForwardContext           │
 │               │                 │    actor=配置者, account_id          │
 │               │                 │    userToken 来源:                   │
 │               │                 │      系统侧既有凭证位(平台持有)        │
 │               │                 │    ├─ 系统侧无 userToken → 400 no_user_token
 │               │                 │    └─ 在场 → 继续                     │
 │               │                 │                      │                │
 │               │                 │ 2) perform_login_exchange(ctx,        │
 │               │                 │       sink=write_captures_to_binding)│
 │               │                 │ ────────────────────> │                │
 │               │                 │                      │ SSRF + HTTPS   │
 │               │                 │                      │ POST target   │
 │               │                 │                      │ ────────────> │
 │               │                 │                      │  200 OK        │
 │               │                 │                      │ <────────────  │
 │               │                 │                      │  401 → abort   │
 │               │                 │                      │  4xx/5xx → abort
 │               │                 │                      │  timeout → abort
 │               │                 │                      │                │
 │               │                 │                      │ 3) compute_captures(response)
 │               │                 │                      │    (抽出 _parse_captures 的纯函数)
 │               │                 │                      │    items + expires_at
 │               │                 │                      │                │
 │               │                 │                      │ 4) sink(ctx, items)
 │               │                 │ <──────────────────── │                │
 │               │                 │                      │                │
 │               │                 │ 5) _persist_binding: │                │
 │               │                 │    compute_effective_expires         │
 │               │                 │    derive_kek + seal_capture         │
 │               │                 │    INSERT (capture_source=exchange)  │
 │               │                 │                      │                │
 │               │ <── entity (no secrets)                │                │
 │ <─ 201        │                 │                      │                │
```

**关键差异（与 forward 类型相比）**:
- **耗时显著**：目标站 30s 超时；前端 CaptureDialog 在该类型时显示 loading & disable 提交按钮
- **错误分类严格按既有 login-state**：目标站 401 → "凭证无效"；4xx/5xx → "目标站拒绝"；网络失败 → "连接失败"
- **复用相同代码**: `compute_captures` 与 `_resolve_item_expires_at` 都从 [login_forward_lifecycle.py](../../../api/core/tools/utils/login_forward_lifecycle.py) 抽出（决策 5.5)，只是 sink 从 `write_captures_to_login_state` 替换为 `write_captures_to_trigger_binding`

**若请求里带 `user_credentials` → 400 invalid_input**(payload 强 schema; extra='forbid')

---

## 4. US-3 调整过期策略

```text
[React]ExpiryConfigForm     [Console]PATCH /bindings/{id}      [Service]update_expiration()

React        Console         Service         PG
 │             │               │              │
 │ PATCH       │               │              │
 │ ──────────> │ login+RBAC    │              │
 │             │ (CREATE档)     │              │
 │             │ path/body校验 │              │
 │             │               │              │
 │             │ update_expiration(binding_id, policy, custom_days)
 │             │ ─────────────>│              │
 │             │               │ SELECT ... FOR UPDATE
 │             │               │ ──────────────────────────> │
 │             │               │                    row lock │
 │             │               │               binding.status│
 │             │               │               ├─ revoked/expired → 409 already_terminal
 │             │               │               └─ active → 继续         │
 │             │               │                             │          │
 │             │               │ compute_effective_expires_at │
 │             │               │ (min(item / user / now+CAP)) │
 │             │               │                             │          │
 │             │               │ if effective <= now:        │          │
 │             │               │   status = expired          │          │
 │             │               │   revoked_reason = policy_shrink        │
 │             │               │ UPDATE effective_expires_at + status
 │             │               │ ──────────────────────────> │
 │             │               │                             │          │
 │             │               │ COMMIT  → 行锁释放           │          │
 │             │ <── 200 entity│                             │          │
 │ <─ 200       │               │                             │          │
 │ invalidate   │               │                             │          │
 │ toast success│               │                             │          │
```

**并发安全**:
- UPDATE 前 `SELECT ... FOR UPDATE` 强制行锁；两个并发 PATCH 不会竞争
- PostgreSQL 行锁自动序列化；不需要分布式锁

**业务语义**:
- 状态机单向：`active → {revoked, expired}`；无反向
- 调小让 effective <= now 时单行 settle：同事务同时更新 `effective_expires_at + status + revoked_reason`

---

## 5. US-4 触发器后台运行（按 schedule 示例）

```text
[beat] beat schedule →          [worker] run_schedule_trigger    [SystemTriggeredSessionService]
[payload] session_id+trigger_id+app_id
                                   │
                                   │ (1) AppTrigger / App lookup
                                   │ (2) prepare_for_run(tenant_id, trigger_id, session_id)
                                   │       │
                                   │       ├── SELECT bindings WHERE tenant_id=? AND trigger_id=?
                                   │       │     AND status='active' AND effective_expires_at > now
                                   │       │
                                   │       ├── for each binding:
                                   │       │     ├── JOIN account → account.status ? ACTIVE
                                   │       │     │     ├─ INACTIVE → skipped.append("account_inactive"), continue
                                   │       │     │     └─ ACTIVE   → continue
                                   │       │     │
                                   │       │     ├── SELECT ... FOR UPDATE
                                   │       │     ├── derive_kek + build_aad
                                   │       │     ├── open_capture() ───╮ InvalidTag
                                   │       │     │   OK → items        │→ skipped.append("decrypt_failed")
                                   │       │     │                     │+ logger.warning
                                   │       │     │                     + 不中断其他 binding,继续
                                   │       │     │
                                   │       │     ├── run_user_token = secrets.token_urlsafe(32)
                                   │       │     ├── binding_ttl = min(RUN_BINDING_MAX_TTL=900,
                                   │       │     │                     binding.effective_expires_at - now)
                                   │       │     │
                                   │       │     ├── Redis SET run_binding:{t}:{s}
                                   │       │     │   value: {user_token, items_by_domain,
                                   │       │     │           instance_id, generation,
                                   │       │     │           source='trigger_login_binding',
                                   │       │     │           binding_id, trigger_id}
                                   │       │     │   EX binding_ttl
                                   │       │     │
                                   │       │     ├── Crypto: HKDF(run_user_token) → run_kek
                                   │       │     ├── Crypto: AES-GCM plaintext items → ct
                                   │       │     ├── Redis SET login_state:{t}:trigger:{trigger_id}:{domain}
                                   │       │     │   (决策 7:独立命名空间,与 web 用户 login_state 隔离)
                                   │       │     │   EX binding_ttl
                                   │       │     │
                                   │       │     ├── UPDATE binding.last_used_at = now
                                   │       │     │   COMMIT (行锁释放)
                                   │       │     │
                                   │       │     └─ active_count += 1
                                   │       │
                                   │       └── return InjectResult(all_rejected, active_count, skipped)
                                   │
                                   │ (3) metadata['login_binding_inject'] = {
                                   │       active_count, skipped:[{binding_id,domain,reason},...]
                                   │     }
                                   │ (4) SystemTriggeredSessionService.run(app, owner, ctx)
                                   │       │
                                   │       └── SessionActor 生命周期内:http_surface._execute
                                   │             读 run_binding (拿 run_user_token + source + trigger_id)
                                   │             ├─ source != trigger_login_binding → 走 login_state: + AAD=user:<id>
                                   │             └─ source == trigger_login_binding → ctx.user_id 改为 trigger:<id> → 走 login_state:user=trigger:<id> + AAD=trigger:<id>
                                   │             → load_playback 用相应命名空间解密 → 回放 cookie
                                   │             ToolCall 进行 → finally delete_run_binding
                                   │             Run 结束 → Redis TTL 到期自然清理
                                   │
                                   │ (5) workflow_trigger_logs:
                                   │     metadata.login_binding_inject 落库
```

**关键并发 / 一致性**:

| 情形 | 行为 | 理由 |
|---|---|---|
| 两个 worker 同 tick 都起同一 binding | PG 行锁序列化；第二个 worker 在 SELECT FOR UPDATE 处阻塞直到第一个 COMMIT；它看到的 Redis 键已写入，会直接跳过写入分支（检查 run_binding EXISTS) | 重复 SET 同 key 无害，但行锁避免双解密浪费 |
| 运行中 binding 被撤销 | 已写入的 Redis 键 continue,run 完整跑完；工具回调期间 `load_playback` 不复查 PG；结束前 finally DEL 生效 | 决策 6 第 2 条 |
| `decrypt_failed` (AAD 不一致) | skip 该 binding,记 skipped,继续其他 binding | 平台秘密可能轮换；不能因一 binding 坏跑全 run |
| Redis 写失败 | logger.exception + 不记 active_count + binding.last_used_at 不动 | 防"标记已用但实际没写入" |

---

## 6. US-4b 控制台 eligibility 渲染（辅助时序）

```text
[React]LoginBindingPanel mount
  │
  └── GET /apps/{app_id}/triggers/{trigger_id}/login-binding-eligibility
            │
            [Service]list_eligibility(...)
            │
            ├── tool_service.list_tool_schemas(app_id)
            │     → [{tool_id, tool_title, openapi_document}, ...]
            │
            ├── for each schema:
            │     ├── parse_login_forward(openapi_document)
            │     │     → LoginForwardDeclaration {forward_or_exchange_decls}
            │     ├── for each decl:
            │     │     ├── extract registered_domain (PSL of replay.host or captures)
            │     │     ├── extract cookie_name (if x-login-forward)
            │     │     └── yield EligibilityRow(tool, decl)
            │     │
            │     └── schema 解析失败 → log + tolerate(不让整个接口 500)
            │
            ├── SELECT bindings WHERE trigger_id=? AND tenant_id=?
            ├── LEFT JOIN by (tenant_id, trigger_id, registered_domain)
            │     current_binding 填充
            │
            ├── 状态视图调整:binding.status=active AND effective_expires_at <= now
            │     → 响应里写 status='expired' (不回写 DB,读路径不写)
            │
            ├── 域粒度去重:同 trigger 同 domain 多工具时取第一个
            │
            └── return TriggerLoginBindingEligibilityListResponse
```

**关键约束**:
- schema 解析失败 degrade 到「跳过该 schema」，不返回 500
- `current_binding.status = "active"` 但 `effective_expires_at <= now` 时，响应字段强改 `status="expired"`，但**不**回写 PG（避免读路径写扩散）

---

## 7. US-5 撤销路径

### 7.A 主动撤销（Console POST /revoke)

```text
[React]RevokeConfirmDialog → POST /revoke
[Flask] login + RBAC(MANAGE) + path校验404 + 资源404
[Service] revoke(binding_id, account)
           │
           ├── SELECT ... FOR UPDATE
           ├─ binding.status == 'revoked' or 'expired'
           │   → 已是终态 → 幂等返回 current (200)
           ├─ binding.status == 'active'
           │   → UPDATE status='revoked', revoked_at=now, revoked_by=account.id,
           │     revoked_reason='manual'
           │   → COMMIT
           │   → return updated entity (200)
           │
           ⚠ 对正在运行的 run:无影响 (Redis 键已写入,15min TTL 自然到期)
```

### 7.B 用户主动登出（级联）

```text
[User] /console/api/logout
[Service] AccountService.logout(account=...)
           │
           ├── 既有:删除 refresh_token...
           ├── 新增: cascade_revoke_trigger_login_bindings.delay(account_id=account.id)
           └── return 200 to browser (不等 Celery)

[Celery] cascade_revoke_trigger_login_bindings(account_id)
           │
           ├── UPDATE trigger_login_bindings
           │     SET status='revoked', revoked_at=now, revoked_reason='logout'
           │     WHERE account_id=? AND status='active'
           │   (无行锁;批量 UPDATE 是单 SQL,PG 自身就是原子)
           │
           ├─ logger.info("cascade_revoked", affected_rows=N)
           │
           │ 失败重试策略:
           │ autoretry_for=(OperationalError,),
           │ retry_backoff=True, max_retries=3
```

**为什么不阻塞 logout**:
- 用户登出响应不应被 Celery 排队延迟影响；logout 本身的工作（refresh_token 删除）已经完成
- 若 Celery 任务失败，3 次重试后若仍失败 → Sentry 告警

### 7.C 账号 INACTIVE（同步检查，第一期无独立 beat)

```text
三个时机同步检查 account.status != ACTIVE → binding 不可用:

1) prepare_for_run 时:
   JOIN Account.status == ACTIVE 校验失败 → skipped.append("account_inactive")

2) Console 详情/列表/lligibility 响应前:
   service 在序列化 entity 时廉价检查 (status=active AND (account_inactive OR effective_expires_at <= now))
   → 视图层把 status 改为 'expired'; 不回写 DB

3) PATCH 路径(_persist_binding/update_expiration):
   算出新 effective_expires_at 时立即落终态
```

**说明**：第一期**没有"账号 INACTIVE 兜底 beat"**；本场景依赖上述同步路径。等到第二期需要主动通知时再统一引入 beat。

---

## 8. 并发矩阵

| 并发情形 | 保护机制 |
|---|---|
| 两个 console 请求同 (trigger, domain) 并发 create | PG `UNIQUE(tenant_id, trigger_id, registered_domain)`；第二个 `409 already_exists` |
| 两个 worker 并发 prepare_for_run 同 binding | `SELECT ... FOR UPDATE` 序列化；第二个等第一个 COMMIT；第二个直接看到 Redis 键已存在 → no-op |
| Console 撤销 vs worker 取用 | 行锁串行；谁先到 FOR UPDATE 谁赢；worker 先则 last_used_at 已更新；console 先 revoke 则 worker 看到 status 已变 |
| trigger run 写入 trigger_login_state vs web 用户写入 login_state（同 tenant+domain） | 命名空间隔离（决策 7），互不影响；web 写入侧 `persist_exchange_captures` digest evict 不跨命名空间 |
| 用户 logout 级联 vs worker 取用 | 同一逻辑；级联 revoke 是单 SQL，行锁由 PG 管理 |
| Console PATCH vs prepare_for_run | 行锁串行 |
| forward 类型多个用户同 trigger 同域授权 | UNIQUE 约束 + 第二个 409；用户需先 revoke 再重 capture |

---

## 9. 错误状态机总览

```text
                          [active]
                              │
         ┌────────────┬───────┼───────────┬──────────────┐
         │            │       │           │              │
         ▼            ▼       ▼           ▼              ▼
     manual       recapture  policy   effective      account
     revoke       success    shrink   <= now         INACTIVE
         │            │       │           │              │
         ▼            ▼       ▼           ▼              ▼
    [revoked]      [active] [expired] [expired]      [expired]

[active] 状态出口仅五条,全部单向,无环;
```

(过期物理删除由后续运维统一处理，第一期不做）

---

## 10. 时序纪律约束（TRD / 实现参考）

1. **每个事务单一资源域**:Console 写 PG 时不调 Redis;worker 写 Redis 时不 UPDATE PG binding（除 `last_used_at`)；这样 PG 事务与 Redis 调用不会交错导致两阶段一致性问题
2. **行锁作用域**:`SELECT ... FOR UPDATE` 的事务必须尽量短；`FOR UPDATE` → `UPDATE` → `COMMIT` 序列不允许中间夹杂 target 调用（目标站调用必须在锁外）
3. **目标站调用不进锁域**:forward 类型不调目标站，但 exchange 类型必须在 SELECT FOR UPDATE **之前**完成 `perform_login_exchange`,capture 流程完整后才能进入写入事务
4. **读路径不写**:eligibility / list / detail 接口对"实际已 expired 但 DB 仍写 active"的边缘情况，**只在响应字段层调整，不回写 DB**
5. **打码字段不进日志**:`logger.exception` 与 `logger.info` 在任何捕获 / 取用 / 故障路径中**绝不**记录 cookie 明文 / `items` / `wrapped_capture` / `run_user_token`;**落库加密边界**遵循 [决策 8](../10-决策记录/trigger-login-binding-decisions.md#决策-8落库加密边界--敏感-capture-全加密元数据明文内存态按-ttl-区分)——PG 仅 `wrapped_capture` 加密、Redis 触发器态 login_state(user 段 `trigger:` 前缀）必须加密、Redis `run_binding:` 不加密（TTL ≤ 15min + 一次性 token 控制暴露面）、浏览器 cookie 明文不落任何盘
