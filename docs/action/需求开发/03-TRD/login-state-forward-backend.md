# 当前登录转发出站 — 后端 TRD

> 状态: 已完成 | 日期: 2026-10-19

## 关联文档

- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)
- 需求来源: [当前登录转发出站](../01-需求池/login-state-forward.md)
- 后置关联需求: [登录态平台盐可轮换](../01-需求池/login-state-salt-rotation.md)
- 工具执行链路: [Agent Dify 工具桥接 — 后端](../03-TRD/agent-tool-bridge-backend.md)
- 工具执行拓扑: [Agent Dify 工具桥接 — 架构与网络拓扑](../04-架构设计/agent-tool-bridge-topology.md)
- 接口与数据契约: [当前登录转发出站](../05-接口与数据契约/login-state-forward.md)

本文档是技术方案，不是当前代码事实。实现前以代码和测试为准。

## 概述

在自定义 API 工具出站执行链路中，加入「登录态转发」：工具作者在 OpenAPI schema 里用 `x-login-exchange` / `x-login-forward` 声明登录交换；发消息时把访问者带到本站的登录凭证写入本次运行绑定；工具回调时按会话操作者核对用户，用它解开 Redis 中加密的登录态（或重新交换），再向白名单内的目标地址出站。登录态只放 Redis（HKDF-SHA256 + AES-256-GCM），不建表。涵盖 schema 解析扩展、Redis 加密键、运行键、回调 actor 接入、出站注入与 SSRF、可重试失败与提示。纯后端改动，前端在本需求内无改动（前端仅显示后端返回的错误语义，走既有错误展示路径）。

## 模块结构

新增/修改文件（建议）：

| 文件 | 角色 |
|---|---|
| `api/core/tools/utils/login_forward.py`（新） | 声明解析 + 出站注入：从 `openapi` dict 读出 `x-login-exchange`/`x-login-forward`，产出登录态上下文，供 `ApiTool` 使用 |
| `api/core/tools/utils/login_forward_crypto.py`（新） | HKDF-SHA256 + AES-256-GCM 加解密、Nonce 生成、用户 token 哈希、`info` + `salts-version` 组装 |
| `api/core/tools/custom_tool/tool.py`（改） | `ApiTool.do_http_request` 出站前注入登录态、受控跳转、失败重试钩子、错误提示 |
| `api/core/agent_sdk/adapters/node_dify_tool_invoker.py`（改） | 回调 payload 增补 `session_id` 透传 |
| `api/core/agent_sdk/node/http_surface.py`（改） | `_tool_call` 分支接 `_session_actor` 核对会话操作者，并把「本次运行登录态上下文」传入工具执行 |
| `api/core/agent_sdk/application/...`（发消息入口，改） | 发消息处写运行绑定 Redis 键（用户 token + 同域直传 Cookie） |

前端无需改动。

## 核心设计

### 1. schema 声明解析

复用 `ApiBasedToolSchemaParser`：它在 `parse_openapi_to_tool_bundle` 里已把每个操作的 `openapi` 原始 dict 塞进 `ApiToolBundle.openapi`（`parser.py:216`）。`x-login-exchange` 落在某操作的 dict 里，`x-login-forward` 落在 schema 根 dict 里。新增 `login_forward.py` 负责：

- 从 schema 根读 `x-login-forward`（同域直传声明），无则读各操作上的 `x-login-exchange`。
- 校验 `userToken` 必填、格式（`in` ∈ {cookie, header}、`name` 非空字符串）。
- 解析 `forward`（默认 `all`）、`capture` 各条目（`set-cookie`/`header`/`body` + `replay`）。
- 产出「允许名单」：schema 的 `servers` 主机 + 交换操作地址，协议/主机/端口一致，仅 `https`。

带 `x-login-exchange` 的操作在 `parse_openapi_to_tool_bundle` 产出 bundle 后，由调用方（`_tool_call` 或工具列表生成处）过滤，不进入模型可见工具列表。判定点在 `api_tools_manage_service.py` / 工具能力列表组装处，而非 parser 内部（parser 保持纯粹）。

### 2. 登录态加密与 Redis

- **平台盐派生（确定性单一实现，不许二选一）**：`salt = HKDF-SHA256(ikm=SECRET_KEY, salt=None, info="login-state-salt-derive-v1")`。平台盐是派生值，**不是 `SECRET_KEY` 原值直用**；派生 info 与下面登录态密钥 info **严格不同字面量**。单测断言「盐 ≠ SECRET_KEY 原值」且「盐派生 info ≠ 登录态密钥 info」。
- **钥匙派生**：`user_token_digest = HMAC-SHA256(key=userToken, msg=(tenant, user, tool))`（身份绑定、非高熵密钥源）；`key = HKDF-SHA256(ikm=user_token_digest, salt=平台盐, info="login-state-salt-v0")`（`info` 预埋 `salts-version` 占位，本期恒为固定值，为盐轮换预留）。userToken 是身份绑定材料、非高熵源；高熵来自平台盐，两样同时在场才推得出钥匙。
- **加密**：AES-256-GCM，每次写入生成 12 字节随机 Nonce，`密文 + 认证标签 + nonce` 一起入 Redis 值；另存 userToken 哈希（非原文）用于比对。Nonce 不从 userToken 或平台盐推导；覆盖重写的跨调用「新 Nonce ≠ 旧 Nonce」是单测锁定的不变量。
- **关联数据**：AAD 带 tenant_id + user_id + tool_key，密文不能被挪到别的租户/用户/工具名下。
- **Redis 键**：
  - 登录态键 `login_state:{tenant}:{user}:{tool}`，TTL 依 PRD 第 6 节逐项到期取最早、且 ≤ 工具配置上限。键内**只存 `user_token_digest`，不存 userToken 原文**。
  - 运行键 `run_binding:{tenant}:{session}`，值只放本次运行 userToken 原文（及同域直传 Cookie）。**密钥设计**：run 级短命键，键名含 `instance_id`/`generation` 归属，命中时必须比对「session + run 实例」一致，杜绝持 runner token 伪造 session_id 跨会话读取（B2 修复：运行键读取不信任回调 body 的 session_id，从可信 run 状态重建）。除运行结束删除外必须有上限 TTL（≤15 分钟），且**每次 tool-call 结束时由回调进程主动 DEL**；userToken 原文不进入 Agent SDK 容器进程、不得写日志或模型可见字段。**必须 Redis，不是进程内 dict**（发消息与工具回调是两个进程）。
- 复用 `extensions.ext_redis.redis_client` + `serialize_redis_name_arg` 前缀；设 TTL 用 `setex` 或 `set(nx=…)` 模式，参照 `account_service.py:274`。

### 3. 发消息入口写入运行绑定

新 Agent SDK runtime 入口 `console/agent/preview_sessions.py`（`PreviewSessionMessagesApi.post`，`facade.send` 之前）发消息时：若应用含 `x-login-exchange`/`x-login-forward` 工具，读 `request.cookies`/`request.headers` 取 `userToken` 值与同域直传 Cookie，写运行键。缺失/为空则不进入交换。同一次运行的每次工具调用经 `session_id` 反查这份运行键。

> 入口已改为新 runtime（原 TRD 初稿写 legacy `web/completion.py` / `console/app/completion.py`，二者走旧 workflow 路径、无法与新 runtime 的 `session_id` 关联，已按决策改为 `preview_sessions.py`）。

### 4. 工具回调 actor 核对 + 出站

- `node_dify_tool_invoker.__call__` 的 `payload` 增补 `session_id`（现在只带 `instance_id`/`generation`）。
- `http_surface._tool_call` 分支（现在 `user_id` 硬编码 `""`）：用 `body["session_id"]` + `_session_actor` 反查会话操作者，核对失败则返回工具错误（不解密、不转发）。核对通过后，把操作者 + 运行键里的登录态上下文传入工具执行层。
- 工具执行层：`_tool_call` 内部现在走 `ToolManager.get_agent_tool_runtime` + `Tool.invoke`（不落 Message，见工具桥接拓扑 C1 方案）。登录态上下文需从 `_tool_call` 传进 `ApiTool`，落地方式见已收敛决策 D1（request-scoped `LoginForwardContext`，`_attach_login_forward_context` 直接挂 `self._login_forward_ctx` 到 `get_agent_tool_runtime` 解析出的同一实例，不扩 `ToolRuntime`、不引入 fork）。

### 5. 出站注入 + SSRF + 受控跳转

- 注入点：`ApiTool.do_http_request`，在 `_METHOD_MAP` 发请求前。
- 去掉本站会话 cookie（PRD 4.1 清单，含 `__Host-`/`__Secure-` 形式）与禁止转发的 header；`forward: all` 时 Header 仅 `Accept`/`Accept-Language` 白名单。
- `capture` 值（cookie/header）注入出站 `cookies`/`headers`；名字/值已在写入前剥离 CR/LF 与控制字符；`forward` 透传的 cookie/header 值同样在出站前统一 sanitize。
- SSRF：出站仍走 `ssrf_proxy`，`validate_outbound_url` 已拦内网/环回/非 http(s)；白名单（允许名单）由 login_forward.py 计算，出站前显式核对目标协议/主机/端口在名单内且是 https，名单外不发出请求。
- **交换地址与业务出站分属两个名单**：交换操作地址**不进业务出站的允许名单**，只在「发消息/重试时的交换阶段」允许出站且单独走 SSRF 检查，业务允许名单仅由 `servers` 构成（B3 修复：防止把交换地址并入业务名单，使「工具作者写 schema 即控制业务出站白名单」。交换地址本身也经 `validate_outbound_url` 与部署级 SSRF 代理检查，不得被 schema 变量诱导到任意 host）。
- **SSRF 兜底（B4）**：出站 SSRF 防线依赖部署级代理（Squid）在连接时拦 DNS rebinding；当 `is_ssrf_proxy_configured()` 为假（未配 `SSRF_PROXY_*`）时，登录工具一律拒绝（`login_forward_denied`），**不得退化为直连**。
- **跳转差异（必须对齐）**：现状 `do_http_request` 用 `follow_redirects=True`（`tool.py:304`）自动跟随，不核对名单。本需求要求「跳转先核对名单再跟随、每一跳 Set-Cookie 按来源主机归属」。实现上不能沿用默认 `follow_redirects=True`，需改为受控跟随（禁用自动跟随，逐跳核对并手工沉淀 Set-Cookie），或对非登录工具保持现有 `follow_redirects=True`、仅登录工具走受控跟随。TRD 落地倾向后者（最小侵入）。

### 6. 可重试失败 + 重试 + 提示

- 可重试失败仅：HTTP 401/403、连接失败/超时/对端重置等传输层失败。
- 不重试：其他 4xx、业务 2xx/3xx 之外明确拒绝、名单/SSRF 拒绝、无 userToken。
- 重试：用本次运行里仍在的 userToken 重新交换、覆盖 Redis，再发一次业务请求，默认最多 3 次。
- 失败提示依 PRD 第 8 节文案表，不作为 stack trace 暴露；登录态值/userToken/Nonce/平台盐不入模型可见参数、不写日志。

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `api/core/tools/utils/login_forward.py` | 新增：声明解析 + 白名单 + `LoginForwardContext` | 解析 Source of Truth + request 上下文 |
| `api/core/tools/utils/login_forward_store.py` | 新增：Redis 键模型（登录态键 + 运行键 + TTL + DEL） | 跨进程存储封装 |
| `api/core/tools/utils/login_forward_crypto.py` | 新增：HKDF/AES-GCM + Nonce + 哈希 | 加解密与钥匙派生 |
| `api/core/tools/utils/login_forward_outbound.py` | 新增：登录工具出站执行（注入 + SSRF 守卫 + 受控跳转 + 重试） | 出站链路收敛 |
| `api/services/login_forward_entry_service.py` | 新增：`app_has_login_forward_declaration` / `maybe_write_run_binding` | 发消息入口编排 |
| `api/controllers/console/agent/preview_sessions.py` | `PreviewSessionMessagesApi.post` 在 `facade.send` 前写运行键 | 新 runtime 发消息入口（唯一写入点） |
| `api/core/tools/custom_tool/tool.py` | `do_http_request` 登录工具分支（委托 outbound 模块） | 出站点接入 |
| `api/core/agent_sdk/adapters/node_dify_tool_invoker.py` | payload 增 `session_id` | actor 核对前置 |
| `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` | Dify 工具也透传 `session_id` | 与 knowledge 工具一致 |
| `api/core/agent_sdk/node/http_surface.py` | `_attach_login_forward_context` + `_delete_login_run_binding` + 错误文案映射 | actor 核对 + D3 删键 + §8 提示 |
| 工具能力列表/`api_tools_manage_service` | 过滤 exchange 操作不出现在模型工具列表 | 语义隔离 |

## 配置变更

- 工具配置新增默认有效时长（TLL 上限）配置项，可选。
- 无新环境变量必需；引用现有 `SECRET_KEY`、`SSRF_PROXY_*`。

## 验证方式

- 单测 `login_forward_crypto`：HKDF/AES-GCM 往返、非空 Nonce 唯一、平台盐/userToken 缺一不可解、AAD 绑定跨键拘束。
- 单测声明解析：`x-login-exchange` 必填校验、`capture` 解析、白名单计算。
- 集成（targeted）：`_tool_call` 带/不带 `session_id` 的 actor 核对；`do_http_request` 注入 cookie/header；受控跳转停止在名单外。
- 对齐 PRD 第 9 节 12 条验收标准逐条 mapping。

## 已收敛决策（评审对齐后）

### D1. 登录态上下文注入 `ApiTool` 的通道

**结论**：不扩 `ToolRuntime` 公共字段，走 request-scoped 上下文对象。

**理由与依据**：
- `ToolRuntime`（`__base/tool_runtime.py:10`）是 pydantic BaseModel，被 `fork_tool_runtime`、MCP 工具、插件工具全量共享；加登录态字段会把登录态概念泄漏进所有工具的共基类，且须改动 `get_tool_runtime` / `get_agent_tool_runtime` / `get_workflow_tool_runtime` / `get_tool_runtime_from_plugin` 四条构造链。
- `user_id` 语义已固定为「请求者 Account.id / EndUser.id」（`http_surface.py:728` 注释），不能被登录态上下文假借；`credentials` 是已验证的工具配置凭证，加密域不同。
- 登录态天然是「一次工具调用一个、仅 `ApiTool` 用」，不属于工具运行时元数据。

**落地**：新增 `LoginForwardContext`（含 actor 身份、userToken、已解密登录态、允许名单、session_id、加密钥上下文）。`_tool_call` 核对 actor 后构造它，经 `ApiTool.fork_tool_runtime` 挂到 `self._login_forward_ctx` 私有属性，`do_http_request` 读取。它不进入 `ToolRuntime` 公共结构，只在 `ApiTool` 两个点可见。

### D2. 受控跳转的落地范围

**结论**：仅登录工具走受控跟随，非登录工具保持 `follow_redirects=True`。

**理由与依据**：
- 现状 `do_http_request` 发请求写死 `follow_redirects=True`（`tool.py:304`），httpx 一口气跟随到位，拿不到「逐跳核对 + 逐跳 Set-Cookie 按来源主机归属」的时机。
- 验收标准第 9 条要求「未使用 x-login-exchange / x-login-forward 的现有工具行为不变」；全局改受控跟随会波及所有自定义 API 工具的跳转时序与 cookie 行为，超出本需求。

**落地**：登录工具发请求时传 `follow_redirects=False`，在 `do_http_request` 加登录工具专用的受控跳转循环——逐跳核对协议/主机/端口在允许名单、按来源主机沉淀 `Set-Cookie`、再手动发下一跳，不在名单内即停止。

### D3. 运行键 Redis 的删除时机

**结论**：主动删除挂在**回调进程每次 login tool-call 结束**（`http_surface._execute` 的 `finally`，D3），TTL 兜底并存；运行终态跨进程收口（runner `_finish_run`）因 runner 无 tenant 上下文，本期不做端到端删除。

**理由与依据**：
- `/internal/completions` 回调（`http_surface.py`）只服务附件 claim 的 commit/rollback，**不是通用「运行结束」通知**，不能挂。
- `SessionActor._finish_run` 虽汇聚 success/failed/aborted 三类终态，但 runner 进程只有 `session_id`，**不持有 tenant_id**（actor `__init__` 无 tenant 字段），无法直接构造 `run_binding:{tenant}:{session}` 键名；跨进程删键需要额外的 tenant 接线面，成本高于收益。
- 运行键明文存 userToken、是 HKDF 输入材料（读到即能推导钥匙），必须主动短命删除；但登录键的消费是**单次 tool-call**（一次调用出站即完成），因此「每次 login tool-call 结束 DEL」既满足短命、又保证 15 分钟内不残留；纯 TTL 作为崩溃兜底。

**落地**：`http_surface._execute` 在 login tool body 结束（success/failed/aborted 皆到 `finally`）后，经 `_delete_login_run_binding` 按可信 `session_id`（再次 `_session_actor` 核对归属、不信任 body）执行 `DEL run_binding:{tenant}:{session}`；非登录工具零 Redis 读写。进程/容器崩溃路径靠 Redis 绝对 TTL（≤15 分钟）兜底。两条路径并存。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| 登录态上下文跨进程丢失（运行键若误用进程内 dict） | 工具回调拿不到 userToken，永久失败 | 运行键强制 Redis + 15min TTL；单测覆盖跨进程读取 |
| 现网 `follow_redirects=True` 与「跳转核对名单」冲突 | 登录工具可能跟随跳转到名单外 | 登录工具走受控跟随；非登录工具保持既有行为 |
| 低熵 userToken 当 IKMS 的误用 | 若被当高熵密钥源，密文强度不足 | 定位为身份绑定，高熵来自平台盐；文档 + 单测锁定契约 |
| 登录态值/userToken 泄入日志或模型可见字段 | 凭证泄露 | 禁止写入日志与模型参数；review 覆盖日志路径 |
| 平台盐不可版本化 | 将来轮换会全量失效 | 本期 `info` 预埋 `salts-version`，真轮换后置（salt-rotation 需求） |
| 运行键被跨会话读取（伪造 session_id） | 持 runner token 读他人登录态 | 运行键键名含 run 归属、命中比对「session + run 实例」一致，从可信 run 状态重建，不信任回调 body（B2） |
| 交换地址并入业务名单构成 SSRF 出口 | 工具作者写 schema 即控制出站白名单 | 交换地址与业务出站分两个名单，交换地址仅交换阶段可用且单独 SSRF 检查（B3) |
| 未配 Squid 时出站退化为直连 | DNS rebinding 无拦截 | `is_ssrf_proxy_configured()` 为假时登录工具一律拒绝，不退直连（B4） |