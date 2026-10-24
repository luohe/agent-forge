> 状态: 已确认 | 日期: 2026-10-25

# 测试验收:trigger-login-binding

## 关联文档

- 需求池: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)
- 任务拆解: [trigger-login-binding](../07-任务拆解与排期/trigger-login-binding.md)

本验收文档与 PRD §7 验收标准（AC-1 至 AC-14)、接口与数据契约 §10 验证矩阵、TRD §验证方式互相对应;每条用例必须可确定性复现。

**关键边界（第一期）**:
- **不**验收任何 Celery beat / 主动通知通道（决策 5)
- **不**验收 `notified_offsets` 字段（决策 5)
- **不**验收 Plugin OAuth 订阅改动（与本需求是两件事）
- **必须**验收决策 7 命名空间隔离 + 决策 8 落库加密边界

---

## 1. 单元测试

### 1.1 KEK 派生与封套(`api/core/tools/utils/trigger_login_crypto.py`)

| # | 用例 | 输入 | 期望 |
|---|---|---|---|
| U1.1.1 | 相同入参派生相同 KEK | derive_kek(tenant, trigger, domain, version=1) 调两次 | 长度相等 + 字节相等 |
| U1.1.2 | 不同 tenant 派生不同 KEK | 同 trigger / domain / version，换 tenant | 字节不等 |
| U1.1.3 | 不同 trigger 派生不同 KEK | 换 trigger | 字节不等 |
| U1.1.4 | 不同 domain 派生不同 KEK | 换 domain | 字节不等 |
| U1.1.5 | 不同 version 派生不同 KEK | version=1 vs version=2 | 字节不等（KEK 轮换基础） |
| U1.1.6 | 同 items 每次 seal 得不同密文 | seal_capture(kek, items, aad) 调两次 | nonce 随机 → 输出 base64 不等 |
| U1.1.7 | AAD 任一字节被改 → InvalidTag | open_capture(kek, ct, aad=modified) | raise `cryptography.exceptions.InvalidTag` |
| U1.1.8 | 错误 KEK（模拟 SECRET_KEY 不同 tenant)→ InvalidTag | tenant_a kek 解 tenant_b 密文 | raise `InvalidTag` |
| U1.1.9 | round-trip | seal → open | plaintext == items |

### 1.2 eligibility 聚合(`TriggerLoginBindingService.list_eligibility`)

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.2.1 | 单工具单域 `x-login-forward` | 1 tool 声明 forward 单域 | 1 行 EligibilityRow,declaration_type=forward,cookie_name 来自 declaration |
| U1.2.2 | 单工具多域 `x-login-exchange` | 1 tool 声明 exchange 多域 | 多行，每行 1 个 domain |
| U1.2.3 | 同一域被多工具声明（域去重） | 2 工具都声明 forward example.com | 1 行，tool_id 取 schema 顺序第一个 |
| U1.2.4 | 工具无 `x-login-*` 声明 | 工具 schema 无任何声明 | 不出现在 EligibilityRow |
| U1.2.5 | 已有 active binding LEFT JOIN | DB 有 (tenant, trigger, domain) binding | row.current_binding 非空，字段完整（含 credential_hint) |
| U1.2.6 | 已有 expired binding 视图修正 | binding.status=active 但 effective <= now | 响应 status 强制遮盖为 expired(**不**回写 DB) |
| U1.2.7 | schema 解析失败行级 tolerate | 单 schema 解析 raise | 该 schema 跳过，其余行正常返回，接口 200 |
| U1.2.8 | 反向：全部 schema 解析失败 | 所有 schema 解析 raise | 接口 500 `schema_unreadable` |
| U1.2.9 | tool_index 排序 | 多工具混合顺序 | 行按 tool_index 升序，再按 domain 字典序 |

### 1.3 forward capture(`capture_forward`)

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.3.1 | cookie 命中(JWT 带 exp)| request.cookies = {"thor": "<jwt_with_exp=T+30d>"} | binding 入库；`item_expires_at = T+30d`;capture_source=forward |
| U1.3.2 | cookie 命中（JWT 无 exp)| request.cookies = {"thor": "<jwt_no_exp>"} | item_expires_at = default_ttl_seconds 或 3600s 兜底 |
| U1.3.3 | cookie 命中（普通 string)| request.cookies = {"thor": "abc123"} | item_expires_at = default_ttl_seconds 或 3600s 兜底 |
| U1.3.4 | cookie 缺失 | request.cookies = {} | raise `MissingCookieError(cookie_name="thor")` |
| U1.3.5 | cookie 命中但 PSL 不符 | cookie 值含恶意字符串 | service 不调任何外站；仅做 base 校验 |
| U1.3.6 | lifetime > TTL_CAP | cookie 自带 365d JWT | effective_expires_at = now + 90d（被 cap 削顶） |
| U1.3.7 | 延迟 | end-to-end | < 100ms（不调外站） |

### 1.4 exchange capture(`capture_exchange`)

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.4.1 | 目标站 200 + Set-Cookie | mock `perform_login_exchange` 返回 [cookie=thor] | sink 被调；binding 入库；capture_source=exchange |
| U1.4.2 | 目标站 200 多 capture | mock 返回 cookie + header 混合 | items 全量入库；`item_expires_at = max(...)` |
| U1.4.3 | 目标站 401 | mock 抛 LoginFailed("credentials invalid") | raise `401 unauthorized`；不产生 binding |
| U1.4.4 | 目标站 4xx（非 401) | mock 抛 TargetRejected("restriction") | raise `400 target_login_failed` + 脱敏 detail |
| U1.4.5 | 网络失败 | mock 抛 ConnectTimeout | raise `400 target_login_transport_failed` |
| U1.4.6 | SSRF 防护：declaration 指向内网 | declaration target = `http://127.0.0.1/...` | 拦截 + raise（既有 SSRF 检查，不重复实现） |
| U1.4.7 | HTTPS only | declaration target = `http://...` | 拦截 + raise（既有 HTTPS-only 检查） |

### 1.5 统一持久化 `_persist_binding`

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.5.1 | 三层 min:item=30d, user=7d | item_expires_at=now+30d, user_expires_policy=custom_days, custom_days=7 | effective = now + 7d |
| U1.5.2 | 三层 min:item=120d, user=180d → cap | item=120d, custom_days=180 | effective = now + 90d(TTL_CAP 削顶） |
| U1.5.3 | user 调小到过去 → expired | user_expires_policy=custom_days=1, item=30d | effective <= now → status=expired, revoked_reason=policy_shrink |
| U1.5.4 | user_expires_policy=follow_cookie | follow_cookie | effective = min(item, now+cap) |
| U1.5.5 | user_expires_policy=max_cap | max_cap | effective = min(item, now+cap) |
| U1.5.6 | 字段不变量 | 创建后尝试 UPDATE id / tenant_id | 不允许（model 层 forbidden) |
| U1.5.7 | logger 不带敏感字段 | 调用栈内 logger 全 mock | 不出现 `items / cookie_value / wrapped_capture / kek` 关键词 |

### 1.6 状态机 + recapture + patch_expiry + revoke

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.6.1 | revoke 幂等：已 revoked 也 200 | binding 已 revoked | revoke 调用 → 200，字段不变 |
| U1.6.2 | revoke 设置完整字段 | active binding | status=revoked, revoked_at 非空， revoked_by=current_user, revoked_reason=manual |
| U1.6.3 | patch_expiry 不允许只传 1 个字段 | body 只传 `user_expires_policy` | 400 invalid_input |
| U1.6.4 | patch_expiry 调小 → 立即 expired | custom_days=0（非法）→ 用例改为 past-dated policy | status=expired, reason=policy_shrink |
| U1.6.5 | recapture 重置 status / 清空 revoked_* | binding 已 revoked | recapture 成功后 status=active, revoked_at=revoked_by=revoked_reason=None |
| U1.6.6 | recapture 按 capture_source 分流 | capture_source=forward | 走 capture_forward；capture_source=exchange 走 capture_exchange |
| U1.6.7 | recapture 失败不改原 binding | mock perform_login_exchange raise | binding 字段不变，仅 updated_at 刷 |
| U1.6.8 | 状态机单向 | 已 expired → 试图 PATCH 改回 active | 无效（expired 状态只接受 recapture) |

### 1.7 prepare_for_run

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.7.1 | 单 binding active → 全成功 | 1 个 active binding，未过期 | run_binding + trigger_login_state 均写 Redis |
| U1.7.2 | binding 已 revoked → rejected | binding.status=revoked | PrepareResult=rejected("revoked");Redis 不写 |
| U1.7.3 | binding effective 已过期 → rejected | effective <= now | rejected("expired");**不**回写 DB(读路径不写） |
| U1.7.4 | account INACTIVE → rejected | Account.status=suspended | rejected("account_inactive") |
| U1.7.5 | 多 binding 部分失效 | 3 domain,1 失效 | 2 个写入 Redis，失败那个 skip，整体返回 ok() |
| U1.7.6 | 全部失效 → rejected | 3 domain 全 expired | rejected("no active domain") |
| U1.7.7 | FOR UPDATE 死锁防护 | 并发 2 个 prepare_for_run 同 binding | 第二个等第一个 COMMIT,看到 Redis 已写则幂等退回 |
| U1.7.8 | Redis TTL 精确 | binding.effective = now + 600s | run_binding TTL = 600s；若 effective = now + 3600s,TTL = 900s(RUN_BINDING_MAX_TTL_SECONDS 兜底） |
| U1.7.9 | run_binding.value 结构 | 写入后读回 | 含 `source="trigger_login_binding"` + `binding_id` + `trigger_id` + `user_token=32 byte urlsafe` + `items_by_domain` |
| U1.7.10 | last_used_at 落库 | run 成功 | binding.last_used_at = now |

### 1.8 sink 拆分(回归；决策 5.5)

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.8.1 | `perform_login_exchange(ctx)` 缺省 sink 行为不变 | 缺省调用 | 与 main 分支既有 e2e 行为完全一致（cookie 写 `login_state:{t}:{user}:{domain}`) |
| U1.8.2 | `perform_login_exchange(ctx, sink=noop)` 不写 login_state | sink=lambda *a, **kw: None | login_state Redis 键不写 |
| U1.8.3 | `compute_captures` 是纯函数 | 输入相同 → 输出相同；不写 Redis / PG | 通过 mock Redis 断言零调用 |
| U1.8.4 | `write_captures_to_login_state` 与既有写盘等价 | 调用前后 | Redis `login_state` 键结构与 main 分支一致 |

### 1.9 `http_surface._execute` 命名空间路由（决策 7)

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.9.1 | web 用户调用：session 无 source 字段 | run_binding.value 无 source | 走 `login_state:{t}:{user}:{domain}`,AAD=`tenant\0user:{user_id}\0{domain}` |
| U1.9.2 | trigger 态调用：source=trigger_login_binding | run_binding.value.source="trigger_login_binding", trigger_id=xxx | 走 `login_state:{t}:trigger:{trigger_id}:{domain}`(user 段 `trigger:` 前缀）,AAD=`tenant\0trigger:{trigger_id}\0{domain}` |
| U1.9.3 | source=任意未知值 | source="unknown_xyz" | 走默认 `login_state:` 路径（兼容 fallback) |
| U1.9.4 | web 用户与 trigger 态并发互不干扰 | 同 tenant + domain，两种 source 并发 | 两个命名空间独立读写，互不影响 |
| U1.9.5 | digest mismatch 跨命名空间不发生 | trigger 态写入 trigger_login_state,web 用户写同 (t, domain) login_state | web 用户 digest evict 不删 trigger 键；反之亦然 |

### 1.10 logout 级联 revoke

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.10.1 | logout 触发 task | AccountService.logout(account_id) | Celery `cascade_revoke_trigger_login_bindings.delay(account_id=...)` 被调 |
| U1.10.2 | task 只 revoke 该 account 名下 binding | 多 tenant 多 account | 其他 tenant 与 account 的 binding 不变 |
| U1.10.3 | task 不 revoke 已 revoked 的 binding | binding.status=revoked | 不重复 UPDATE(行数匹配） |
| U1.10.4 | task payload 白名单 | 检查 apply_async kwargs | keys ⊆ {`account_id: str`}，无任何 credentials |

---

## 2. 集成测试

需要真实 PG + 真实 Redis + 真实 worker（或 stub)。

### 2.1 Migration

| # | 用例 | 步骤 | 期望 |
|---|---|---|---|
| I2.1.1 | migration up | `alembic upgrade head` | 表建立；4 索引；UNIQUE(tenant_id, trigger_id, registered_domain) 生效 |
| I2.1.2 | migration down → up 重复 | downgrade 再 upgrade | 幂等，无数据残留报错 |
| I2.1.3 | 表结构比对 | `\d trigger_login_bindings` | 与后端 TRD §1 字段表一致；**不**含 `notified_offsets` 列 |

### 2.2 Console endpoint 集成（决策 6 + 契约 §10)

| # | 用例 | 步骤 | 期望 |
|---|---|---|---|
| I2.2.1 | 主路径：forward 创建 → 详情 → patch → revoke → 删除 | 顺序调 6 个 endpoint | 契约 §4 / §5 状态流转正确 |
| I2.2.2 | 主路径：exchange 创建 → recapture → 详情 | mock 目标站 OK | capture_source=exchange,recapture 重置字段 |
| I2.2.3 | RBAC：未授权 `credential.create` POST | 用户仅有 USE | 403 forbidden |
| I2.2.4 | RBAC：跨 tenant 访问 | 用户 tenant_a 拿 tenant_b 的 binding_id | 404 not_found（不返 403,资源隐藏） |
| I2.2.5 | RBAC：未登录 | 无 token | 401 unauthorized |
| I2.2.6 | RBAC：过期 token | token 已过期 | 401 unauthorized |
| I2.2.7 | Pydantic extra=forbid | POST body 加未声明字段 `foo=1` | 400 invalid_input |
| I2.2.8 | 重复绑定 409 | 同 (trigger, domain) 已有 active binding 时再 POST | 409 already_exists |
| I2.2.9 | forward cookie 缺失 400 | POST 但 request.cookies 无该 cookie_name | 400 missing_cookie + cookie_name 字段 |
| I2.2.10 | 4xx 错误形态 | mock 目标站 401 | 401 unauthorized,body 不含 detail 含 credentials 原文 |

### 2.3 端到端（决策 3 / 决策 7)

| # | 用例 | 步骤 | 期望 |
|---|---|---|---|
| I2.3.1 | forward 绑定 → schedule trigger 触发 → run 成功 | 创建 binding → 等 schedule 触发 | run_binding + trigger_login_state 写 Redis;agent tool-call 回放 cookie 成功 |
| I2.3.2 | run 结束后 run-scoped 键已清理 | run 完成后查 Redis | run_binding 键不存在；trigger_login_state 键 TTL 仍存活（决策 2) |
| I2.3.3 | 撤销后下个 schedule 拒绝 | 先创建并运行一次 → console revoke → 等到下个 schedule | task 入口 rejected("revoked");workflow_trigger_logs.error="revoked" |
| I2.3.4 | account INACTIVE 后下个 schedule 拒绝 | 创建 → admin 停用账号 → 等下个 schedule | rejected("account_inactive") |
| I2.3.5 | 多 domain 同 trigger 场景 | 1 trigger 配 3 个 domain binding | run 内 3 个域都可回放 |
| I2.3.6 | web 用户与触发器并发互不干扰 | 同时跑 web 用户 session + trigger run，同 tenant + domain | login_state 与 trigger_login_state 命名空间独立；web 用户 retry 不 evict trigger 键 |
| I2.3.7 | run_user_token 不能用于 web reader 路径 | 拿到 run_user_token 模拟 web 调用 | 无法解开 login_state（键 prefix 不命中） |
| I2.3.8 | workflow_trigger_logs.metadata.login_binding_id 落库 | run 完成后查 logs | metadata 含本次 run 用到的 binding_id 数组 |

### 2.4 回归测试（决策 5.5 一次性解耦）

| # | 用例 | 期望 |
|---|---|---|
| I2.4.1 | login-state-forward e2e 不回归 | 既有 web 用户 login_forward / login_exchange 全部通过 |
| I2.4.2 | login-state-exchange-lifecycle e2e 不回归 | 既有 lifecycle 演化路径通过 |
| I2.4.3 | system_triggered_session_service e2e 不回归 | bridge 接口契约不变；prepare_for_run 是 hook，不改桥本身 |

---

## 3. 安全测试（决策 7 + 决策 8)

| # | 用例 | 期望 |
|---|---|---|
| S3.1 | SECRET_KEY 隔离 | tenant_a 的 SECRET_KEY 解 tenant_b 的 binding → InvalidTag |
| S3.2 | trigger_login_state 键必须加密 | 从 Redis 直接读 → 是密文，不可读 |
| S3.3 | run_binding 短 TTL 兜底 | run_binding 未清理时，15min 后 TTL 到期自动 evict | 
| S3.4 | cookie / items / userToken 明文不落 log | grep 所有 logger 输出（含 Sentry capture_exception)，不出现 items / cookie_value / wrapped_capture / run_user_token 关键词 |
| S3.5 | Celery task payload 白名单 | 静态扫描 trigger_login_binding_revoke_tasks.apply_async kwargs,keys ⊆ {`account_id`} |
| S3.6 | API 响应不含明文 | 所有 8 endpoint 响应体 grep，不出现 cookie_value / items[0].value 字段；credential_hint 形如 `{prefix_3}***{tail_3}` |
| S3.7 | run_user_token 一次性 | 同 binding 连续两次 prepare_for_run，两次 token 不等 |
| S3.8 | binding 明文不出栈 | mock service 与方法调用栈快照断言：items 仅存在 capture / persist / prepare_for_run 三段调用栈局部变量，闭包外不出现 |
| S3.9 | `wrapped_capture` 不暴露 | 所有 endpoint 响应 grep → 不出现 `wrapped_capture` 字段名 |

---

## 4. 性能测试（非功能需求）

| # | 用例 | 期望 |
|---|---|---|
| P4.1 | eligibility 接口延迟 | tools ≤ 5 时 P99 ≤ 200ms |
| P4.2 | capture_forward 延迟 | 单次调用 ≤ 100ms（不调外站） |
| P4.3 | prepare_for_run 单 binding | P99 ≤ 50ms |
| P4.4 | prepare_for_run 3 domain | P99 ≤ 150ms |
| P4.5 | login-binding-eligibility 并发 | 100 qps × 30s,P99 不涨；schema 解析走 app-level 缓存 |

---

## 5. 手测脚本（staging)

提前联络 QA/SRE 申请 staging 环境：

| # | 步骤 | 期望 |
|---|---|---|
| H5.1 | 创建 schedule trigger 关联 OpenAPI 工具（声明 x-login-forward cookie=thor) | trigger 入库 |
| H5.2 | 浏览器登真实目标站 → 打开 trigger 卡片「登录态」tab → 点授权（forward) → 选 follow_cookie | UI 出现 1 行，badge 绿色，剩余时间显示 |
| H5.3 | 等 schedule 触发；查 Redis `login_state:{t}:trigger:{trigger}:{domain}` 是密文；worker 日志不出现 cookie 明文 | 符合 |
| H5.4 | tool-call 是否成功调目标站 | run 成功，目标站返回 200 |
| H5.5 | 点撤销 → 等下个 schedule | run 失败，error=revoked |
| H5.6 | 重新授权（forward) → 等下个 schedule | run 恢复成功 |
| H5.7 | 调整过期到 1 天 → badge ↑ 变橙色 | UI 反馈即时 |
| H5.8 | PATCH body 加 `custom_days=0` → 立即变红色 expired | UI 红色；下个 schedule 失败 'expired' |
| H5.9 | exchange 类型工具（x-login-exchange）：先 logout 目标站 → 点授权 → 后端调目标站 → 成功 | binding capture_source=exchange |
| H5.10 | 同一 (trigger, domain) 已有 binding 时再点授权 → 前端 409 提示 revoke 已存在 | 友好文案 |

---

## 6. 验收 Definition of Done

1. §1 单元测试全绿
2. §2 集成测试全绿
3. §3 安全测试全绿（决策 7 + 决策 8 锁定）
4. §4 性能测试 P99 全过
5. §5 手测完成，手测记录附本文件（日期 + 操作员 + 结果）
6. 既有回归（login-state-forward / login-state-exchange-lifecycle / system_triggered_session_service）不回归
7. 决策 5 / 决策 6 约束守住：无 Celery beat / 无 notified_offsets / 无主动通知通道（grep 验证）
