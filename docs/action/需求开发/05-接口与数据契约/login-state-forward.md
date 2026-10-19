# 当前登录转发出站 — 接口与数据契约

> 状态: 已完成 | 日期: 2026-10-19

## 关联文档

- 需求来源: [当前登录转发出站](../01-需求池/login-state-forward.md)
- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)
- 后端 TRD: [当前登录转发出站 — 后端](../03-TRD/login-state-forward-backend.md)
- 后置关联需求: [登录态平台盐可轮换](../01-需求池/login-state-salt-rotation.md)
- 工具执行拓扑: [Agent Dify 工具桥接 — 架构与网络拓扑](../04-架构设计/agent-tool-bridge-topology.md)
- 任务拆解: [当前登录转发出站](../07-任务拆解与排期/login-state-forward.md)

本文档记录本需求的数据契约与内部协议面，不新增对外的 Console/Web/Service/openapi-v1 endpoint。实现前以代码和测试为准。

---

## 1. 协议面与定位

本需求**不新增对外 HTTP surface**。契约主体是三类：

| 类型 | 表面 | 说明 |
|---|---|---|
| 数据契约 | Redis 键模型（登录态密文键 + 运行键） | 本文 §4，Source of Truth 为加解密模块 + 键名常量 |
| 内部协议面 | 发消息入口读入站凭证 | 本文 §5（Flask 层，`web`/`console` completion） |
| 内部协议面 | 容器 → Node `tool-call` 回调 payload 扩展 `session_id` | 本文 §6（aiohttp Node 层） |

无新增 HTTP endpoint；无 Console/Web/Service/openapi-v1 surface；无生成 contract 变更。

---

## 2. 当前契约基线

### 已实现事实（可复用，不改）

- `_tool_call` 走 `ToolManager.get_agent_tool_runtime` + `Tool.invoke`（`http_surface.py:684-701`），成功返回 `_tool_result_text` → `{"content":[...]}`（`http_surface.py:611`），异常返回 `{"content":[...], "is_error": True}`（`http_surface.py:707`）。本需求不改变这两条成功/失败形态。
- 容器 → Node 的 tool-call payload 当前字段：`provider_type/provider_id/tool_name/credential_ref_id/tool_parameters/instance_id/generation`（`node_dify_tool_invoker.py:59-60` + 构造处）。**缺 `session_id`**，本需求补齐。
- `_session_actor` / `_record_session_actor` / `_SESSION_ACTOR_KEY` 已在 Node 侧存在，知识检索回调（`_knowledge_retrieval_call`）已用它反查 caller（`http_surface.py:764-772`）。本需求复用，不新造。
- `ApiTool.do_http_request` 已支持 `in: cookie` 参数组装（`tool.py:209-210`）与 `follow_redirects=True`（`tool.py:304`）；出站经 `ssrf_proxy`。
- `SessionActor._finish_run` 是运行终态汇聚点（`session_actor.py:893`，success/failed/aborted 均 converge），TTL 兜底与主动删除并存。

### 目标设计（本需求交付）

- Redis 登录态密文键（HKDF-SHA256 + AES-256-GCM，`info` 预埋 `salts-version`）+ 运行绑定键（跨进程，明文 userToken + 同域 Cookie，短 TTL）。
- tool-call 回调 payload 增 `session_id`；`_tool_call` 分支接 `_session_actor` 核对操作者；登录态上下文经 `LoginForwardContext` 注入 `ApiTool`（见 TRD 已收敛决策 D1）。

### 兼容保留项（不改，保护行为不回归）

- 未使用 `x-login-exchange`/`x-login-forward` 的现有自定义 API 工具，出站行为（含 `follow_redirects=True`）**保持不变**（验收标准第 9 条）。
- `_tool_call` 的成功/失败 wire 形态不变；`user_id` 语义保持「请求者 Account.id / EndUser.id」，不被登录态上下文污染。

---

## 3. 认证与租户边界

- **tenant 来源**：`_tool_call` 复用 `_resolve_tenant_id_from_app(key.app_id)` 从可信 `apps` 行重建 tenant（`http_surface.py:655`），不信任回调 payload 里的 tenant。
- **操作者身份**：从 `body["session_id"]` + `_session_actor` 反查会话操作者（actor 在发消息/run/events 入口由容器透传的 `actor_type`/`actor_id` 记录，never 从 untrusted tool-call payload 读）。核对失败 → 返回 `unknown_session_actor`，不解密、不转发。
- **资源隐藏语义**：登录态密文按 `tenant + user + tool` 键名定位，AAD 带同样三元组；密文不可跨租户/用户/工具挪用。
- 发消息入口读入站 cookie：仅在应用含 `x-login-exchange`/`x-login-forward` 工具时读取；`userToken` 缺失/为空 → 不交换、不解密、不写运行键。

---

## 4. 数据契约（Source of Truth：加解密模块 + 键名常量）

### 4.1 登录态密文键

```
键名:  login_state:{tenant}:{user}:{tool}
值:    { AES-256-GCM 密文 } + { 认证标签 } + { 12B 随机 nonce } + 版本头；另存 userToken 哈希（非原文）
TTL:   第 6 节逐项到期取最早，且 ≤ 工具配置上限
```

- **平台盐派生**：`salt = HKDF-SHA256(ikm=SECRET_KEY, salt=None, info="login-state-salt-derive-v1")`，派生 info 与登录态密钥 info 严格不同；平台盐是派生值非原值直用。
- **钥匙派生**：`user_token_digest = HMAC-SHA256` → 修正为 `HMAC-SHA256(key=userToken, msg=(tenant, user, tool))`；`key = HKDF-SHA256(ikm=user_token_digest, salt=平台盐, info="login-state-salt-v0")`。userToken 是身份绑定材料、非高熵源；高熵来自平台盐，缺一不可解。
- **AAD**：`tenant_id + user_id + tool_key`，密文不能挪到别的租户/用户/工具名下。
- **Nonce**：每次写入密码学随机 12 字节，不从 userToken/平台盐推导；与密文、标签、版本头一起入值。覆盖重写时另生成新 Nonce，「新 Nonce ≠ 旧 Nonce」为单测锁定不变量。
- **键内只存 `user_token_digest`，不存 userToken 原文**。
- **userToken 哈希变化**（新登录）：删除旧键，重新交换，按新捕获结果重算到期（PRD §6）。
- 后写覆盖先写；并发会话以最后一次成功交换为准，本期不做跨会话合并。

### 4.2 运行绑定键

```
键名:  run_binding:{tenant}:{session}
值:    userToken（明文）；同域直传时另存这次请求的 Cookie
TTL:   绝对上限 TTL（≤ 15 分钟）兜底；主动删除见「删除」行
写入:  发消息入口（Console 层，`console/agent/preview_sessions.py`），仅在应用含声明且 userToken 非空时
删除:  回调进程每次 login tool-call 结束主动 DEL（D3）+ TTL 兜底；运行终态跨进程收口（runner `_finish_run`）因 runner 无 tenant context，本期以 TTL 保证终态收敛，不做跨进程端到端删除
```

- **必须 Redis 跨进程键**（`extensions.ext_redis.redis_client` + `serialize_redis_name_arg` 前缀），不是进程内 dict —— 发消息入口（Console Flask 请求）与工具回调（aiohttp Node 进程）是两个进程。
- **归属强绑定（B2 修复）**：键名含 `instance_id`/`generation` 归属，命中时必须比对「session + run 实例」一致——持 runner token 伪造 session_id 跨会话读取必被拒绝；读取侧从可信 run 状态重建引用，**不信任回调 body 的 session_id**。
- 值含 HKDF 输入材料（userToken），读到即能推导钥匙 → 不得写日志、不进入模型可见字段；除运行结束删除外必须有上限 TTL，且每次 tool-call 结束由回调进程主动 DEL。
- userToken 原文**不进入 Agent SDK 容器进程**，明文只在本站后端侧短命流转。
- 只有 `x-login-forward` 而无 `x-login-exchange` 时：**不写** 4.1 密文键，只在运行键里放这次请求的 Cookie（PRD §4.4）。

### 4.3 SSRF 与交换地址隔离（出站白名单）

- 交换操作地址**不进业务出站允许名单**（业务名单仅由 `servers` 构成），交换地址只在交换阶段允许出站并单独走 SSRF 检查（B3）。
- 交换与业务出站都走 `ssrf_proxy` + `validate_outbound_url`；`is_ssrf_proxy_configured()` 为假时登录工具一律拒绝，不退直连（B4）。

---

## 5. 发消息入口读入站凭证（内部协议面，Console 层）

**触发点**：`api/controllers/console/agent/preview_sessions.py` 的 `PreviewSessionMessagesApi.post`（新 Agent SDK runtime 发消息入口），在 `facade.send` 之前写入运行键。这是本需求的**唯一运行键写入点**（不再走 legacy `web/completion.py` / `console/app/completion.py`，二者无法与新 runtime 的 `session_id` 关联）。

**作用域**：仅当该应用使用了带 `x-login-exchange` 或 `x-login-forward` 的工具时才读取/写入；否则零改动。

| 项 | 规则 |
|---|---|
| 入站凭证来源 | `request.cookies` / `request.headers`，按 schema 声明的 `userToken.in`/`name` 与 `forward` 点名项读取 |
| `userToken` 缺失/为空 | 不交换、不解密、不写运行键，提示「请从登录入口重新进入本站」 |
| 写运行键 | 存 userToken + （同域直传时）这次请求 Cookie，设上限 TTL；写入非致命（失败不阻断发消息） |
| 清洗 | 入站值写运行键前剥离 CR/LF/控制字符，非法即丢弃该项 |

---

## 6. 容器 → Node `tool-call` 回调 payload（内部协议面，aiohttp Node 层）

**路径**：`/nodes/apps/{app_id}/roles/{runtime_role}/internal/tool-call`

**扩展字段**（本需求唯一 wire 变更，non-breaking：新增可选字段，旧客户端仍可工作）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `session_id` | str | 否（本需求后对登录工具必填） | 新增。用于 `_session_actor` 反查会话操作者；**由服务端随机生成，不可由模型或工具参数指定**；缺失时登录态工具核对失败 |

**既有字段不变**：`provider_type` / `provider_id` / `tool_name` / `credential_ref_id` / `tool_parameters` / `instance_id` / `generation`。

**错误契约（新增两个稳定错误码）**：

| 错误码 | 触发 | 返回形态 |
|---|---|---|
| `unknown_session_actor` | `body["session_id"]` 反查不到操作者，或非 str | 复用知识检索分支现有形态（`http_surface.py:768-772`） |
| `login_forward_denied` | 目标地址不在允许名单 / 非 https / SSRF 拒绝 / 无 userToken 且换不成 | `{"code":"login_forward_denied"}`，工具失败不转发 |

**错误信息面向用户的文案**按 PRD §8 表，不作为 stack trace 暴露；登录态值/userToken/Nonce/平台盐不进入模型可见参数、不写日志。

---

## 7. OpenAPI 与客户端影响

- 无新增 openapi/v1、console、web、service surface；无生成 contract、前端/SDK 迁移。
- 唯一 wire 变更在**容器内部回调 payload**（§6 增 `session_id`），是 `node_dify_tool_invoker` / Node 之间的内部协议，对用户可见的 API/前端零影响。

---

## 8. 验证矩阵

| 层 | 验证 |
|---|---|
| 加解密 | HKDF/AES-GCM 往返、Nonce 非空且每次唯一、平台盐与 userToken 缺一不可解、AAD 跨键拘束 |
| 键模型 | `login_state:{tenant}:{user}:{tool}` 与 `run_binding:{tenant}:{session}` 键名 + TTL；运行键跨进程可读 |
| 回调核对 | `_tool_call` 带/不带 `session_id` 的 `unknown_session_actor` 分支；伪造 payload 不信任 |
| 出站注入 | `do_http_request` 注入 capture cookie/header；受控跳转停在名单外；去本站会话 cookie/禁转发头 |
| 拒绝路径 | 名单外/非 https/SSRF 拒绝 → `login_forward_denied`；无 userToken → 提示重新进入 |
| 兼容回归 | 未用声明的现有工具 `follow_redirects=True` 行为不变；非登录工具不受受控跳转影响 |
| 生命周期 | 每次 login tool-call 结束由回调进程主动 `DEL run_binding`（D3）；进程崩溃 / 未走到回调终点靠写入侧上限 TTL 兜底残留 |

---

## 9. 风险与边界

| 风险 | 缓解 |
|---|---|
| 运行键若误存进程内 dict → 跨进程丢失 | §4.2 强制 Redis + 上限 TTL；单测覆盖跨进程读取 |
| `session_id` 新增字段被旧容器忽略 → 登录工具核对失败 | 该字段对登录工具必填；旧容器不接 `_session_actor` 时登录态工具显式报 `unknown_session_actor` |
| 密文 AAD 不绑定租户/用户/工具 → 可挪用 | §4.1 AAD 三元组；单测锁定不可跨键解 |
| 跳转跟随与名单核对冲突 | 仅登录工具走受控跟随（TRD D2），非登录工具保持现状 |
| userToken 泄入日志/模型字段 | 禁止写日志与模型可见参数；review 覆盖日志路径 |

## 相关契约

- [Agent 工具桥接](./agent-tool-bridge-backend.md)（如已落）或 [Agent Dify 工具桥接 — 架构与网络拓扑](../04-架构设计/agent-tool-bridge-topology.md)：`_tool_call` / `Tool.invoke` 的承接链
- [登录态平台盐可轮换](../01-需求池/login-state-salt-rotation.md)：`salts-version` 占位字段的后续演进