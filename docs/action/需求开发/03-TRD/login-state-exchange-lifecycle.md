# 登录态交换与存储生命周期 — TRD（共享键模型）

> 状态: 已确认 | 日期: 2026-10-22

## 关联文档

- 需求池: [登录态交换与存储生命周期](../01-需求池/login-state-exchange-lifecycle.md)
- 母需求 PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)
- 母需求 TRD: [当前登录转发出站 — 后端](./login-state-forward-backend.md)
- 接口契约: [当前登录转发出站](../05-接口与数据契约/login-state-forward.md)

## 1. 本 TRD 与母需求 TRD 的关系

母需求 TRD 的键模型为 per-tool 隔离（`login_state:{tenant}:{user}:{tool}`）。本 TRD 将它**替换**为按注册域共享的键模型（`login_state:{tenant}:{user}:{registered_domain}`），同时引入索引层与按字段粒度的回放匹配。其他章节（actor 核对、B2/B3/B4 安全约束、SSRF 防线）不变，仍按母需求 TRD 执行。

## 2. 设计目标

1. **同用户跨工具共享**：同一 `(tenant, user)` 下同注册域的 cookie 跨工具共享，不需要每个工具各自调用交换接口。
2. **忠实保留服务端意图**：cookie 的 Domain/Path/header 的 source_host 按 Set-Cookie 响应原样保留，回放按 RFC 6265 严格匹配。
3. **性能可控**：Redis 键数量与服务端发的 cookie 数量无关，出站最多 `1 + K` 次 GET（K 为命中注册域数，通常 ≤ 3）。
4. **加密绑定不弱化**：AAD 绑定 `(tenant, user, registered_domain)`，跨租户/用户/域不可挪用。

## 3. Redis 键模型

### 3.1 数据键

```
login_state:{tenant}:{user}:{registered_domain}
```

- `registered_domain`：用 PSL（`publicsuffix2`）从主机名计算的注册域，如 `jd.com`、`example.co.uk`。三级四级域归并到同一注册域。
- 键内容（AES-256-GCM 密文，AAD = `tenant + user + registered_domain`）：

```jsonc
{
  "user_token_digest": "<hex>",          // HMAC-SHA256(key=userToken, msg=tenant+user+registered_domain)
  "cookies": [
    {
      "name": "sid",                     // cookie 名
      "value": "...",                    // cookie 值
      "domain": ".logistics.jd.com",     // 服务端 Set-Cookie Domain 原样保留；无 Domain 时填 source_host（Host-Only）
      "path": "/",                       // Set-Cookie Path 原样保留；缺省 "/"
      "host_only": false,                // 无 Domain 属性时为 true
      "secure": true,
      "http_only": true,
      "source_host": "login.jd.com",     // 种下该 cookie 的交换最终响应主机
      "expires_at": 1730000000,          // 时间戳（秒），按 §5 计算
      "created_at": 1729900000           // 捕获时间戳（秒），同 path 长度下次要排序键
    }
  ],
  "headers": [
    {
      "name": "X-Auth-Token",
      "value": "abc123",                 // body 类型已按 replay.template 渲染成最终值
      "source_host": "login.jd.com",     // header 唯一归属：来源主机
      "expires_at": 1730000000,
      "created_at": 1729900000
    }
  ],
  "updated_at": 1729900000
}
```

**唯一性约定**：
- cookie 按 RFC 6265 §5.3 三元组 `(name, domain, path)` 唯一——同名同 domain **不同 path 视为不同 cookie**，可共存
- header 按 `(name, source_host)` 二元组唯一

- **键 TTL** = 该键内所有项 `expires_at` 中最早的时间戳；写时不重置，到期自动失效。

### 3.2 索引键

```
login_state_idx:{tenant}:{user}
```

- 值：JSON 字符串数组，`[".jd.com", ".example.co.uk"]`——该用户当前持有的所有 registered_domain。
- 用途：出站时先 GET 索引，按 PSL 计算 target_host 的 registered_domain 是否在列表里；命中才 GET 对应数据键。
- TTL：跟随该用户所有数据键中最晚到期项。删除一个 domain 时同步从索引移除。

### 3.3 不变量

- 索引与数据键一致：`idx` 中的 domain 必须存在对应数据键；数据键存在必须在 idx 中有对应项（最终一致，允许读取时懒清理）。
- 每枚 cookie 的 `domain` 字段必须满足 `PSL(cookie.domain) ∈ {PSL(registered_domain) 键后缀}`；回放时各自用 cookie 自己的 domain 匹配。
- 每枚 header 的 `source_host` 严格相等才允许送出。

## 4. 域匹配与回放规则

### 4.1 PSL 计算

使用 `publicsuffix2`（不能用"最后两段"近似，`co.uk` / `github.io` 等例外会出错）：

```python
from publicsuffix2 import get_sld
registered_domain(host: str) -> str  # 如 "api.logistics.jd.com" → "jd.com"
```

### 4.2 Cookie 域匹配（RFC 6265 §5.1.3）

回放时用**这枚 cookie 自己的 `domain` 字段**判断能否发给 `target_host`：

```python
def cookie_domain_match(cookie_domain: str, target_host: str) -> bool:
    d = cookie_domain.lstrip(".").lower()
    h = target_host.lower()
    return h == d or h.endswith("." + d)
```

| cookie.domain | target_host | 结果 |
|---|---|---|
| `.jd.com` | `jd.com` | ✓ |
| `.jd.com` | `api.jd.com` | ✓ |
| `.jd.com` | `api.logistics.jd.com` | ✓ |
| `.logistics.jd.com` | `api.logistics.jd.com` | ✓ |
| `.logistics.jd.com` | `login.jd.com` | ✗ |
| `login.jd.com`（Host-Only） | `login.jd.com` | ✓ |
| `login.jd.com`（Host-Only） | `api.login.jd.com` | ✗ |

### 4.3 Cookie 路径匹配（RFC 6265 §5.1.4）

```python
def cookie_path_match(cookie_path: str, target_path: str) -> bool:
    if not target_path.startswith("/"):
        target_path = "/" + target_path
    return target_path.startswith(cookie_path or "/")
```

### 4.3.1 多枚匹配 cookie 的回放排序

同 `name` 同 `domain` 不同 `path` / 不同 `host_only` 形态的 cookie 是**多枚独立**记录；回放时按以下规则排序后**全部**发出（服务端可能依赖顺序）：

1. **Path 更长的在前**（按 `len(path)` 降序）
2. **同 path 长度下 `host_only=True` 优先**（Host-Only 是更精确的归属，优先于宽 domain）
3. **同 path + 同 host_only 形态按 `created_at` 升序**（先到先发）

```python
def playback_sort(cookies: list) -> list:
    return sorted(
        cookies,
        key=lambda c: (
            -len(c["path"] or "/"),
            not c["host_only"],   # True 被视为更小，排前
            c["created_at"],
        ),
    )
```

例 1：访问 `https://api.jd.com/api/users`
- 命中：`sid=v1;Path=/api` 与 `sid=v2;Path=/`
- 出站 Cookie 头：`sid=v1; sid=v2`（`/api` 长优先）

例 2：访问 `https://login.jd.com/x` 且同时存在
- `sid=v_hostonly;Path=/;host_only=True;source_host=login.jd.com`
- `sid=v_domain;Path=/;host_only=False;domain=.jd.com`
- 两枚都命中 → 出站 Cookie 头：`sid=v_hostonly; sid=v_domain`（Host-Only 优先，与浏览器行为一致）

### 4.4 Header 匹配

```python
h["source_host"] == target_host  # 严格相等，不做子域放宽
```

## 5. TTL 计算（每枚捕获项）

每项捕获值独立计算 `expires_at`（按 PRD §6 优先级取到即停）：

1. Set-Cookie 的 `Max-Age` 或 `Expires`
2. Body 捕获的 `expiresPath`（秒数）
3. JWT 凭证的 `exp`
4. 都没有则用工具配置默认有效期（从写入起算）

键 TTL = 该 domain 键内所有项 expires_at 的最早值；索引 TTL = 所有 domain 键最晚到期项。**重复访问不重置过期时间**（不回写、不 ping）。

## 6. 写入流程（交换完成后）

1. 调用 `x-login-exchange` 声明的接口（独立 SSRF 守护）。
2. 解析响应捕获项：
   - `set-cookie`：遍历 Set-Cookie 头，抽出 name/value/Domain/Path/Max-Age/Expires/HttpOnly/Secure；用响应主机填 `source_host`。
   - `header`：取声明名对应的响应头值；记录 `source_host`。
   - `body`：按声明 `path` 取值；必须存在 `replay`，渲染模板转成 cookie 或 header；记录 `source_host`。
3. 按 cookie 自己 domain 的 PSL 分组（header 按其 source_host 的 PSL 分组）。
4. 对每个分组的 registered_domain：
   - 查现有键 → 解密 → 校验 `user_token_digest` 与当前 userToken 是否一致；不一致则**整键重写**（pt 行为：token 变了旧密文往往解不开，直接覆盖）。
   - 合并：(name, domain, path) 三元组相同的 cookie 按"新覆盖旧"；同名且同 source_host 的 header 同覆盖。
   - 清理已过期项、CR/LF 清洗（`strip_ctrl`）。
   - 计算键 TTL，加密写入。
   - 同步索引：把该 domain 加入 idx；TTL 取最晚到期项。

## 7. 读取流程（业务出站时）

```
target_host = parse_target(url).host
target_rd   = registered_domain(target_host)
idx         = GET login_state_idx:{t}:{u}         # list of domain strings
if target_rd not in idx:
    该域无登录态（business 走空 capture 流程）
else:
    blob  = GET login_state:{t}:{u}:{target_rd}
    state = decrypt(blob, AAD=(t,u,target_rd))
    if state["user_token_digest"] != HMAC(current_userToken, t+u+target_rd):
        # userToken 变了 → 视为新登录：删键 + 重新交换（不写回报的 cookie）
        DELETE key + idx sync; 触发重交换
    else:
        cookies = [c for c in state["cookies"]
                   if cookie_domain_match(c["domain"], target_host)
                   and cookie_path_match(c["path"], target_path_or_slash)
                   and not expired(c)]
        headers = [h for h in state["headers"]
                   if h["source_host"] == target_host
                   and not expired(h)]
        回放 cookies + headers（CR/LF 清洗在 _inject_login_state 出口处统一做）
```

**复杂度**：1 次索引 GET + 1 次数据键 GET = **2 次 Redis 往返**，与 cookie 总数无关。

## 8. 重交换触发

业务出站遇到以下场景且 `userToken` 当前有效：

1. 业务请求响应 401 / 403
2. 连接失败、超时、对端重置等传输失败（httpx.RequestError）
3. 读取时 `user_token_digest` 不一致（视为新登录）

触发：删除该 domain 数据键 → 调用 `x-login-exchange` → 按 §6 写入 → 重试业务请求（默认上限 3 次）。

**不重交换**：其他 4xx（除 401/403）、明确名单/SSRF 拒绝、`userToken` 缺失或为空。

## 8.1 并发行为（本期默认）

**本期不做并发去重**：同 `(t, u, domain)` 同 session 内多个 login 工具并发首调时各自触发 `x-login-exchange`、各自写键——`login_state:{t}:{u}:{domain}` 采用"读合并写"：各自解密 → 合并 → 加密写回。

- 同 `(name, domain, path)` cookie / 同 `(name, source_host)` header：后到一方覆盖先到
- 交换接口可能被并发调 N 次（同 user 同 domain N 个并发工具首次）
- 已知技术债，见需求池条目"已知缺口"，待后续加分布式锁

**写入合并函数**（必须遵守，避免破坏其他工具的捕获）：

```python
def merge_captures(existing: list, new: list, key_fields: tuple) -> list:
    """按 key_fields 多元组冲突解决：新覆盖旧；其他键不同则追加（保留多 path 同名 cookie）。"""
    index = {tuple(c[k] for k in key_fields): c for c in existing}
    for c in new:
        index[tuple(c[k] for k in key_fields)] = c
    return list(index.values())

# 使用：cookie 合并 key_fields = ("name", "domain", "path")     # RFC 三元组唯一
#       header 合并 key_fields = ("name", "source_host")
```

**说明**：cookie 同名同 domain 但 path 不同 → 三元组不同 → 都保留（不是覆盖），符合 RFC 6265 多枚同名 cookie 共存语义。回放时按 §4.3.1 规则排序后全部带上。

## 9. 加密契约（AAD 维度调整）

延用 `LoginForwardCrypto`，但 AAD 从 `(tenant, user, tool)` 改为 `(tenant, user, registered_domain)`：

| 项 | 内容 |
|---|---|
| 平台盐 | `HKDF-SHA256(ikm=SECRET_KEY, salt=None, info="login-state-salt-derive-v1")` |
| 用户绑定 | `user_token_digest = HMAC-SHA256(key=userToken, msg=(tenant, user, registered_domain))` |
| 数据密钥 | `HKDF-SHA256(ikm=digest, salt=平台盐, info="login-state-salt-v0", 32)` |
| AAD | `(tenant + "\x00" + user + "\x00" + registered_domain).encode()` |
| Nonce | 每次写入随机 12 字节（重用会导致 GCM 失效，单测锁定不变量） |
| 版本头 | 0（为盐轮换预留） |

`LoginForwardCrypto.derive_key` / `encrypt` / `decrypt` 三个方法的 `tool_key` 参数更名为 `domain_key`，语义同步调整（仍保留接口位置，避免大改）。

## 10. 实施拆分

| 子项 | 文件 | 说明 |
|---|---|---|
| ① PSL 依赖与工具 | `api/core/tools/utils/login_forward.py` 或新模块 `login_domain.py` | 引入 `publicsuffix2`；`registered_domain(host)` / `cookie_domain_match` / `cookie_path_match` / Set-Cookie 解析器 |
| ② 加密 AAD 调整 | `api/core/tools/utils/login_forward_crypto.py` | `derive_key/encrypt/decrypt` 参数语义改为 domain；保留旧函数位置 |
| ③ Store 键模型 | `api/core/tools/utils/login_forward_store.py` | 新增 `write_login_state(t,u,domain,state)` / `read_login_state(t,u,domain)` / `delete_login_state(t,u,domain)` / 索引读写；旧的 `(t,u,tool)` 接口下线 |
| ④ 交换执行 | `api/core/tools/utils/login_forward_outbound.py` 新增 `perform_login_exchange(ctx)` | 独立 SSRF 守护；调用 exchange 接口；按 §6 解析与写入 |
| ⑤ 出站匹配回放 | `api/core/tools/utils/login_forward_outbound.py` `perform_login_forward_request` 重构 | 按 §7 流程：索引 → 数据键 → 匹配 → `_inject_login_state` 回放 |
| ⑥ B2 run 归属绑定 | `api/core/tools/utils/login_forward_store.py` + `http_surface.py` | run_binding 值加上 `instance_id`/`generation` 字段；callback 命中比对 |
| ⑦ 单测 | `api/tests/unit_tests/core/tools/utils/test_login_forward_lifecycle.py`（新） | 覆盖：PSL、cookie domain/path 匹配、TTL、AAD 跨域不解密、跨工具共享、token 变化重交换、Nonce 不重复 |

## 11. 审计日志（结构化 INFO + 元数据白名单）

为合规追溯 / 故障定位 / 滥用监控保留审计日志，但**绝不暴露敏感值**。

### 11.1 事件枚举与日志字段

| 事件 | 触发点 | 必记字段 |
|---|---|---|
| `exchange.ok` | 交换调用成功 + 写键完成 | `tenant_id` `user_id` `registered_domain` `cookies_count` `headers_count` `expires_at_min` `expires_at_max` |
| `exchange.fail` | 交换调用失败（4xx/5xx/传输失败） | 同上 + `exchange_status`（HTTP 状态码或异常类型） |
| `playback.ok` | 出站匹配并回放成功 | `tenant_id` `user_id` `registered_domain` `target_host` `cookies_used` `headers_used` |
| `playback.miss` | 出站时无该 domain 登录态（未触发交换）| `tenant_id` `user_id` `registered_domain` `target_host` |
| `evict.expired` | 读取时清理已过期项 | `tenant_id` `user_id` `registered_domain` `expired_count` |
| `evict.token_mismatch` | digest 不匹配整键清除 | `tenant_id` `user_id` `registered_domain` `cookies_dropped` `headers_dropped` |
| `attach.ok` / `attach.fail` | 工具回调 actor 核对 | `tenant_id` `user_id` `session_id` `tool_key` |
| `decrypt.fail` | AES-GCM 解密失败（异常路径） | `tenant_id` `user_id` `registered_domain` `error_type` |

### 11.2 字段白名单（**允许**写入）

- 维度：`tenant_id` `user_id` `session_id` `registered_domain` `source_host` `target_host` `tool_key`
- 事件：`event` `status`
- 计数：`cookies_count` `headers_count` `cookies_used` `headers_used` `expired_count`
- 时间：`expires_at_min` `expires_at_max`（时间戳）
- 错误：`exchange_status`（HTTP code） `error_type`（异常类名，不带 message）

### 11.3 字段黑名单（**绝不**写入）

- `userToken` 原文 / digest 值
- cookie/header 的 `name` / `value` 任何一项
- 平台盐、Nonce、密钥任何片段
- 完整 URL（含 query/path），只记 host
- 完整 Set-Cookie 头原文
- 错误堆栈中可能含敏感值的 message（异常 message 必须用 `{error_type}` 替代）

### 11.4 日志格式

INFO 级 + 结构化 KV：

```
login_state event=exchange.ok tenant_id=t1 user_id=u1 registered_domain=jd.com cookies_count=5 headers_count=2 expires_at_min=1730000000 expires_at_max=1730086400
```

PRD §8 要求"登录态的值、userToken 不出现在日志"——本方案通过白名单精确控制，开发/评审/CI 必要时人工 grep `logger.*login_state` 复核。

### 11.5 日志点位（与 §6 / §7 对应）

- 写入流程完成后 → `exchange.ok` 或 `exchange.fail`
- 出站匹配回放后 → `playback.ok` 或 `playback.miss`
- 读取时清理过期项 → `evict.expired`
- digest 不匹配删键 → `evict.token_mismatch`

## 12. 边界与禁区

- 跨注册域不共享（`.jd.com` ≠ `.example.com`）。
- Header 不跨主机借；cookie 严格按自己 domain 判定。
- 交换接口地址不进业务出站 allowlist（B3）。
- `is_ssrf_proxy_configured()` 为假时登录工具一律拒绝（B4）。
- Cron / Webhook 入口不写 run_binding / login_state（验收 12）。
- `userToken` 原文不进容器进程、不进 login_state 键；只进 run_binding（短 TTL + 主动删 + 上限 TTL 三路兜底）。
