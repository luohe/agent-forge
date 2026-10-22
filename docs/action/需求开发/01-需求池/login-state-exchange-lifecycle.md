# 登录态交换与存储生命周期（x-login-exchange）

> 状态: 已确认 | 日期: 2026-10-22

## 关联文档

- 母需求: [当前登录转发出站](./login-state-forward.md)
- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)（§4.2 capture、§5 在线调用、§6 寿命、§7 加密）
- TRD: [登录态交换与存储生命周期 — 后端](../03-TRD/login-state-exchange-lifecycle.md)（共享键模型 + 回放匹配规则）

## 一句话

完成 `x-login-exchange` 声明的全生命周期：交换请求、捕获值加密存入 Redis（按 cookie.Domain / registered_domain 组织）、同用户跨工具共享（不再 per-tool 隔离）、业务请求重用时优先读取加密存储、支持按规则计算 TTL、userToken 变化时失效重交换。

## 已知缺口（待后续回顾）

| 缺口 | 现象 | 影响 | 修复方案（待定） |
|------|------|------|------|
| **并发去重缺失** | 同 `(t, u, domain)` 同 session 内多个 login 工具并发首调，会各自触发一次 `x-login-exchange` 调用并各自写键（N 次冗余交换 + 写写竞争）| ① 目标站压力大可能限流；② 短暂窗口内同 `(name, domain, path)` cookie 互相覆盖；③ 同 `source_host` header 互相覆盖 | 加 Redis 分布式锁 `login_exchange_lock:{t}:{u}:{domain}`（TTL 30s），抢锁调交换 + 写键；抢不到时 3 次指数等待 + 重读 login_state |
| **同 domain 跨并发写合并** | 即便各自交换完成，写入合并阶段也可能因时序导致覆盖 | 同 `(name, domain, path)` 三元组冲突时序靠后到的一方获胜（业务上多为可接受） | 在交换锁内串通 "读-改-写" 阶段，避免外部干扰 |
| **登出被动清理** | 用户在浏览器手动登出 jd.com 或换账号，平台**不主动感知**：旧 login_state 密文继续在 Redis 占用空间，直到（a）用户重新发消息触发 digest 不一致被清除，或（b）自然到期 | 旧密文短期残留（空间占用 + 体验上"登出后状态没立刻消失"）；不影响安全性（无 userToken 解不开） | 索引键加 `current_user_token_hash` 字段，每次发消息时刷新；出站读取前比对：hash 不一致 → 一致性清理所有 domain 键（方案 D） |

> **决策记录**：本期"并发去重"与"登出感知"均走 **被动方案 A**——不主动监听、不加锁、不加字段；借助重交换流程自然消化。流程优先打通，性能/空间优化留作后续。

| **容量无显式上限** | 单用户 domain 数与单键捕获项数均**无硬上限**： extreme case 下同一 user 可能积累大量 domain 键 / 单键积累大量 cookie/header，长期 Redis 内存膨胀 | ① 极端用户耗尽 Redis 内存触发实例 OOM / 性能退化；② 单键超大（>1MB）影响单次 GET/SET 性能；③ 缺少观测"哪个 user 占了多少登录态空间"的指标 | 加硬上限 + FIFO 淘汰（单用户最多 20 个 domain / 单键最多 100 项，超过按 `created_at` 最早淘汰）；或依赖 Redis `maxmemory-policy` 兜底，加监控告警 |

> **决策记录**：本期"并发去重" / "登出感知" / "容量控制"均走 **被动方案 A**——不主动监听、不加锁、不设上限；借助重交换流程与 TTL 过期自然消化。流程优先打通，性能/空间优化留作后续。


| 决策项 | 结论 |
|------|------|
| **键粒度** | `login_state:{tenant}:{user}:{registered_domain}`——按 PSL 计算的注册域分键，不按 tool 分 |
| **跨工具共享** | 同 `(tenant, user)` 下同注册域的 cookie 跨工具共享，无需重复交换 |
| **Cookie.Domain** | 服务端 Set-Cookie 给什么存什么（含三级/四级域，如 `.logistics.jd.com`），不规范化 |
| **Header 归属** | 严格按 `source_host`（完整主机名）绑定，跨主机不送 |
| **Cookie 与 Header 共键** | 同一把 per-registered_domain 键里同时存 cookies 和 headers，回放时按各自规则过滤 |
| **索引层** | 维护 `login_state_idx:{t}:{u}` 列出该用户所有 registered_domain，出站先读索引再精准 GET |
| **加密 AAD** | 绑定 `(tenant, user, registered_domain)`，跨租户/用户/域不可挪用 |
| **TTL 来源** | 每枚 cookie / header 单独按 PRD §6 计算 expires_at，键 TTL = 最早到期项 |
| **回放匹配** | Cookie 按 RFC 6265 domain-match + path-match；Header 严格 source_host 相等 |

详见 [TRD](../03-TRD/login-state-exchange-lifecycle.md)。

## 优先级

P1。这是登录态转发的核心闭环，当前代码仅完成声明解析，存储与交换逻辑未接线。

## 范围

做：
1. **捕获值存储结构**：
   - Redis 键 `login_state:{tenant}:{user}:{registered_domain}`，per-domain 分桶。
   - 索引键 `login_state_idx:{tenant}:{user}` 存 domain 列表（JSON）。
   - 键内同时存 cookies / headers，各项带各自匹配字段。
2. **捕获解析**：
   - Set-Cookie：解析 name/value/Domain/Path/Max-Age/Expires/HttpOnly/Secure，domain 原样保留。
   - Header：取声明名 + 值，记录 `source_host`。
   - Body：按 `replay` 模板渲染后转成 cookie 或 header 落盘（无 replay 声明不存）。
3. **出站匹配回放**：
   - Cookie：RFC 6265 domain-match + path-match（cookie 自己 domain 字段 + 路径字段），过期剔除。
   - Header：严格 `source_host == target_host`，过期剔除。
4. **生命周期**：
   - `user_token_digest` 存键内（HMAC(userToken, tenant+user+domain)），userToken 变化 → 删键重交换。
   - 键 TTL 取该 domain 内所有项中最早 expires_at。
   - 重复访问不重置过期时间。
5. **重交换触发**：业务请求 401/403 / 传输失败 / userToken 哈希不一致——重新调用交换接口，覆盖写入。
6. **B2 run 归属绑定**：`run_binding` 键值包含 `instance_id`/`generation`，回调时核对 session + run 实例一致。
7. **交换操作隐藏**：`x-login-exchange` 不在模型可见工具列表。
8. **单元测试**：覆盖加密、TTL 计算、域匹配、跨工具共享、userToken 失效。

不做：
- `forward` 规则的 header/cookie 剥离与 sanitize（见 [login-state-forward-outbound](./login-state-forward-outbound.md)）。
- 定时任务和 Webhook 触发场景。
- 跨注册域共享（如 `.jd.com` 与 `.example.com` 互不共享，符合浏览器模型）。
- per-tool 隔离（已被共享模型替代）。
